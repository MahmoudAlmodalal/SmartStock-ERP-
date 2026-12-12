"""Opt-in Amazon merchant order intake, using the existing SmartStock importer."""

import hashlib
import os
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone

import frappe
from redis.exceptions import LockNotOwnedError

from smartstock import amazon_orders, order_import_rules as rules, orders
from smartstock.access import COMPANY, AccessError, public_uuid

CURSOR = "SmartStock Amazon Cursor"
ACTIVE_STATES = {"imported", "shortage", "confirmed", "picking", "picked", "assembling", "partially_dispatched"}
REMOTE_STATES = {
    "PENDING_AVAILABILITY", "PENDING", "UNSHIPPED", "PARTIALLY_SHIPPED", "SHIPPED", "CANCELLED", "UNFULFILLABLE",
}


def _profiles():
    return frappe.conf.get("smartstock_amazon") or {}


def scan() -> None:
    if frappe.conf.get("smartstock_migration_target"):
        return
    for company_id in amazon_orders.enabled_profiles(_profiles()):
        frappe.enqueue(sync, company_id=company_id, job_id=f"smartstock-amazon-{company_id}", deduplicate=True, timeout=160)


def _credentials(profile):
    values = {}
    for field in ("client_id", "client_secret", "refresh_token"):
        name = profile.get(f"{field}_env")
        value = os.environ.get(name, "") if isinstance(name, str) else ""
        if not value:
            raise amazon_orders.AmazonError("credentials_not_configured")
        values[field] = value
    return values


def _profile(company_id):
    profile = _profiles().get(company_id)
    if not isinstance(profile, dict) or profile.get("enabled") is not True:
        return None
    for field, pattern in (("seller_account", rules.SELLER), ("marketplace", rules.MARKETPLACE), ("marketplace_id", rules.MARKETPLACE)):
        value = profile.get(field)
        if not isinstance(value, str) or not pattern.fullmatch(value):
            raise amazon_orders.AmazonError("invalid_configuration")
    if profile.get("region") not in amazon_orders.ENDPOINTS or not isinstance(profile.get("actor"), str):
        raise amazon_orders.AmazonError("invalid_configuration")
    return profile


def _record_review(company, key, order_id, detail):
    filters = {"company": company, "dedupe_key": key, "reason": "marketplace_review", "detail": detail}
    # Replays must not repeatedly reopen a review acknowledged by the operator.
    if not frappe.db.exists(orders.REVIEW, filters):
        frappe.get_doc({"doctype": orders.REVIEW, **filters, "external_order_id": order_id, "row_number": 1,
                        "source_ref": str(uuid.uuid4()), "status": "open"}).insert(ignore_permissions=True)


def _same_order(existing, text):
    imported = rules.parse(text)
    if imported.malformed:
        return False
    rows = imported.orders.get(existing.external_order_id, [])
    received, current = Counter(), Counter()
    for row in rows:
        received[row.sku.upper()] += row.quantity
    for row in existing.lines:
        current[row.seller_sku] += row.quantity
    recipient = orders._recipient(rows)
    return received == current and recipient and recipient.as_text() == existing.shipping_address


def _apply_order(company_id, profile, source):
    order_id = source.get("orderId")
    channel = source.get("salesChannel") or {}
    fulfillment = source.get("fulfillment") or {}
    if not isinstance(order_id, str) or not rules.ORDER_ID.fullmatch(order_id):
        raise amazon_orders.AmazonError("invalid_order_id")
    if channel.get("marketplaceId") != profile["marketplace_id"] or fulfillment.get("fulfilledBy") != "MERCHANT":
        raise amazon_orders.AmazonError("order_outside_configured_marketplace")
    status = fulfillment.get("fulfillmentStatus")
    if status not in REMOTE_STATES:
        raise amazon_orders.AmazonError("unknown_fulfillment_status")
    updated_at = amazon_orders.parse_time(source.get("lastUpdatedTime"))
    key = rules.dedupe_key(company_id, profile["seller_account"], profile["marketplace"], order_id)
    existing_id = frappe.db.get_value(orders.ORDER, {"company": company_id, "dedupe_key": key}, "name")
    existing = frappe.get_doc(orders.ORDER, existing_id) if existing_id else None
    if existing and existing.marketplace_updated_at and updated_at < amazon_orders.parse_time(existing.marketplace_updated_at):
        return
    if existing and existing.status not in ACTIVE_STATES:
        return
    note = None
    if status == "UNSHIPPED":
        try:
            text = amazon_orders.seller_file(source)
        except amazon_orders.AmazonError as error:
            descriptions = {"missing_recipient": "Amazon did not provide a complete shipping address.",
                            "invalid_order_items": "Amazon returned unavailable or invalid order lines.",
                            "invalid_timestamp": "Amazon returned an invalid purchase date."}
            if error.code not in descriptions:
                raise
            note = descriptions[error.code]
        else:
            if existing:
                if not _same_order(existing, text):
                    note = "The Amazon shipping address or quantities differ from the local order."
            else:
                orders.import_orders({"company_id": company_id, "seller_account": profile["seller_account"],
                                      "marketplace": profile["marketplace"], "file_text": text})
                existing_id = frappe.db.get_value(orders.ORDER, {"company": company_id, "dedupe_key": key}, "name")
    elif existing:
        if status == "CANCELLED" and existing.status in orders.ORDER_STATES_OPEN:
            orders.cancel_order({"company_id": company_id, "order_id": existing.name})
        else:
            note = f"Amazon reports {status}. Reconcile the local order before shipping."
    if note:
        _record_review(company_id, key, order_id, note)
    elif existing_id:
        for review in frappe.get_all(orders.REVIEW, {"company": company_id, "dedupe_key": key, "reason": "marketplace_review", "status": "open"}, pluck="name"):
            frappe.db.set_value(orders.REVIEW, review, "status", "resolved")
    if existing_id:
        frappe.db.set_value(orders.ORDER, existing_id, {"marketplace_updated_at": updated_at.isoformat(), "marketplace_hold": note})


def sync(company_id):
    # A copied queue may already contain a job even when the scheduler is paused.
    if frappe.conf.get("smartstock_migration_target"):
        return {"status": "disabled"}
    company_id = public_uuid(company_id, "company_id")
    try:
        profile = _profile(company_id)
        if not profile:
            return {"status": "disabled"}
        initial = amazon_orders.parse_time(profile.get("initial_after"))
        credentials = _credentials(profile)
    except amazon_orders.AmazonError as error:
        return {"status": error.code}
    name = hashlib.sha256(f"{company_id}:{profile['seller_account'].upper()}:{profile['marketplace_id']}".encode()).hexdigest()
    lock = frappe.cache.lock(f"smartstock:amazon:{frappe.local.site}:{name}", timeout=180)
    if not lock.acquire(blocking=False):
        return {"status": "busy"}
    previous_user = frappe.session.user
    try:
        frappe.set_user(profile["actor"])
        orders._manager(company_id)
        cursor = frappe.get_doc(CURSOR, name) if frappe.db.exists(CURSOR, name) else frappe.get_doc({
            "doctype": CURSOR, "account_key": name, "company": company_id, "through_time": initial.isoformat(),
        }).insert(ignore_permissions=True)
        frappe.db.commit()
        newest = datetime.now(timezone.utc) - timedelta(minutes=3)
        through = amazon_orders.parse_time(cursor.through_time)
        if through >= newest:
            return {"status": "current"}
        start = max(initial, through - timedelta(seconds=2))
        end = amazon_orders.parse_time(cursor.window_end) if cursor.window_end else min(newest, through + timedelta(days=1))
        if end.replace(microsecond=0) <= through.replace(microsecond=0):
            return {"status": "current"}
        page, next_token = amazon_orders.fetch_page(profile, credentials, start, end, cursor.next_token)
        frappe.db.get_value(COMPANY, company_id, "name", for_update=True)
        for source in page:
            _apply_order(company_id, profile, source)
        frappe.db.set_value(CURSOR, name, {
            "through_time": through.isoformat() if next_token else end.replace(microsecond=0).isoformat(),
            "window_end": end.isoformat() if next_token else None, "next_token": next_token,
            "last_attempt": frappe.utils.now_datetime(), "last_error": None,
        })
        frappe.db.commit()
        return {"status": "more" if next_token else "complete", "orders_seen": len(page)}
    except (amazon_orders.AmazonError, AccessError) as error:
        frappe.db.rollback()
        _record_error(name, error.code)
        return {"status": error.code}
    except Exception:
        frappe.db.rollback()
        _record_error(name, "unexpected_error")
        return {"status": "unexpected_error"}
    finally:
        frappe.set_user(previous_user)
        try:
            lock.release()
        except LockNotOwnedError:
            pass


def _record_error(name, code):
    if frappe.db.exists(CURSOR, name):
        values = {"last_attempt": frappe.utils.now_datetime(), "last_error": code}
        if code == "amazon_http_400":
            values["next_token"] = None
        frappe.db.set_value(CURSOR, name, values)
        frappe.db.commit()
    frappe.logger("smartstock.amazonsync").warning("Import failed: %s", code)
