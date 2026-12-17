"""Opt-in notifications. One event, one company-scoped message, never sent twice.

The channel is a callable named in site config `smartstock_notification_channel`: it gets
`(event_key, recipient, message)` and returns a reference. It raises `NotificationRejected` when sure
nothing was sent. Any other error means the outcome is unclear. A channel that enforces the key sets
`idempotent = True` and the same key is tried again. Otherwise the row waits as `needs_check`, because
resending could notify twice. Without a channel nothing is sent and rows stay pending.
"""

import hashlib
from typing import Any

import frappe
from frappe.utils import add_to_date, now_datetime

from smartstock.access import COMPANY, AccessError, public_uuid, require_company_access
from smartstock.members import _record_audit
from smartstock.orders import _invalid

NOTIFICATION = "SmartStock Notification"
STALE_MINUTES = 10


class NotificationRejected(Exception):
    """The channel refused the message and sent nothing."""


def commit() -> None:
    frappe.db.commit()


def set_notifications(payload: dict[str, Any]) -> dict[str, Any]:
    """Owners and administrators opt the company in or out of the dispatch message."""
    unknown = sorted(set(payload) - {"company_id", "notify_dispatch"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = require_company_access(public_uuid(payload.get("company_id"), "company_id"))
    if "manage_company_profile" not in access.capabilities:
        raise AccessError("permission_denied", 403, "Notification changes are not allowed.")
    flag = payload.get("notify_dispatch")
    if not isinstance(flag, bool):
        raise _invalid("notify_dispatch", "Send true or false.")
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    before = bool(frappe.db.get_value(COMPANY, access.company_id, "notify_dispatch"))
    frappe.db.set_value(COMPANY, access.company_id, "notify_dispatch", int(flag))
    _record_audit(access.company_id, access.company_id, "notifications", access.actor, "notifications", {"notify_dispatch": before}, {"notify_dispatch": flag})
    return {"company_id": access.company_id, "notify_dispatch": flag, "recipient": frappe.db.get_value(COMPANY, access.company_id, "contact_email") or None}


def queue_dispatched(company_id: str, order) -> None:
    """Called inside the dispatch transaction. Writes the pending message only for an opted-in company with a contact email."""
    row = frappe.db.get_value(COMPANY, company_id, ["notify_dispatch", "contact_email"], as_dict=True)
    if not row or not row.notify_dispatch or not row.contact_email:
        return
    queue_message(company_id, "order_dispatched", f"{company_id}:order_dispatched:{order.name}", row.contact_email, f"Order {order.external_order_id} was dispatched.")


def queue_message(company_id, event, key, recipient, message):
    if frappe.db.exists(NOTIFICATION, key):
        return False
    frappe.get_doc(
        {"doctype": NOTIFICATION, "company": company_id, "event": event, "event_key": key, "recipient": recipient, "message": message, "status": "pending"}
    ).insert(ignore_permissions=True)
    return True


def frappe_email(key: str, recipient: str, message: str) -> str:
    """Hand off to Frappe's durable mail queue once per SmartStock notification."""
    if frappe.conf.get("smartstock_migration_target"):
        raise NotificationRejected("Email delivery is disabled on a migration rehearsal target.")
    frappe.db.get_value(NOTIFICATION, key, "name", for_update=True)
    message_id = hashlib.sha256(f"{frappe.local.site}:{key}".encode()).hexdigest() + "@smartstock.invalid"
    queued = frappe.db.get_value("Email Queue", {"message_id": message_id}, "name")
    if queued:
        return queued
    email = frappe.sendmail(
        recipients=[recipient], subject="SmartStock", message=frappe.utils.escape_html(message), message_id=message_id,
        now=False, reference_doctype=NOTIFICATION, reference_name=key,
    )
    if not email:
        raise NotificationRejected("Frappe did not create a mail queue entry.")
    return email.name


frappe_email.idempotent = True


def _channel():
    if frappe.conf.get("smartstock_migration_target"):
        return None
    path = frappe.conf.get("smartstock_notification_channel")
    return frappe.get_attr(path) if path else None


def _locked(key: str):
    table = frappe.qb.DocType(NOTIFICATION)
    rows = frappe.qb.from_(table).select(table.name, table.status, table.recipient, table.message).where(table.name == key).for_update().run(as_dict=True)
    return rows[0] if rows else None


def _unclear(key: str, channel) -> str:
    status = "pending" if getattr(channel, "idempotent", False) else "needs_check"
    frappe.db.set_value(NOTIFICATION, key, "status", status)
    commit()
    return status


def deliver(key: str) -> str:
    channel = _channel()
    if channel is None:
        return "not_configured"
    row = _locked(key)
    if not row or row.status != "pending":
        commit()
        return "skipped"
    frappe.db.set_value(NOTIFICATION, key, "status", "in_flight")
    commit()
    try:
        reference = channel(key, row.recipient, row.message)
    except NotificationRejected:
        frappe.db.set_value(NOTIFICATION, key, "status", "pending")
        commit()
        return "pending"
    except Exception:
        frappe.log_error(f"Notification outcome unclear for {key}")
        return _unclear(key, channel)
    frappe.db.set_value(NOTIFICATION, key, {"status": "sent", "channel_reference": str(reference)})
    commit()
    return "sent"


def scan() -> dict[str, int]:
    channel = _channel()
    if channel is None:
        return {"sent": 0}
    table = frappe.qb.DocType(NOTIFICATION)
    cutoff = add_to_date(now_datetime(), minutes=-STALE_MINUTES)
    for name in frappe.qb.from_(table).select(table.name).where((table.status == "in_flight") & (table.modified < cutoff)).run(pluck="name"):
        row = _locked(name)
        if row and row.status == "in_flight":
            _unclear(name, channel)
    keys = frappe.get_all(NOTIFICATION, filters={"status": "pending"}, pluck="name", order_by="creation asc", limit=200)
    return {"sent": sum(1 for key in keys if deliver(key) == "sent")}


def inbox(company_id):
    """Build links only from currently permitted records. No cached message payloads."""
    from smartstock.access import require_company_access
    from smartstock.delivery import LINE, _scope
    from smartstock.orders import ORDER, WAITING
    from smartstock.stock_reads import _assigned_warehouses

    access = require_company_access(company_id)
    events = []
    if "manage_orders" in access.capabilities:
        for row in frappe.get_all(ORDER, {"company": access.company_id, "status": ["in", list(WAITING)]},
                                  ["name", "external_order_id", "seller_account", "marketplace", "status", "modified"],
                                  order_by="modified desc", limit_page_length=50):
            events.append({"id": row.name + ":" + row.status, "view": "orders",
                           "record": row.name, "label": row.external_order_id, "time": str(row.modified),
                           "source": " · ".join(part for part in (row.seller_account, row.marketplace) if part)})
    if "manage_orders" in access.capabilities:
        from smartstock.repairs import REPAIR
        for row in frappe.get_all(REPAIR, {"company": access.company_id, "status": "ready"},
                                  ["name", "device", "serial_number", "modified"], order_by="modified desc", limit=25):
            events.append({"id": row.name + ":ready", "view": "repairs", "query": row.name,
                           "label": f"{row.device} · {row.serial_number}", "time": str(row.modified)})
    if "manage_catalog" in access.capabilities:
        from smartstock.suppliers import SUPPLIER_ORDER
        for row in frappe.get_all(SUPPLIER_ORDER, {"company": access.company_id, "status": ["in", ["draft", "partial"]]},
                                  ["name", "modified"], order_by="modified desc", limit=25):
            events.append({"id": f"{row.name}:{row.modified}", "view": "catalog", "record": row.name,
                           "label": row.name, "time": str(row.modified)})
    if "manage_invoices" in access.capabilities:
        from smartstock.datev import BATCH
        batches = frappe.get_all(BATCH, {"company": access.company_id},
                                 ["name", "status", "period_start", "period_end", "modified"],
                                 order_by="creation desc, name asc", limit=100)
        for row in batches:
            if row.status in ("prepared", "rejected"):
                events.append({"id": row.name + ":" + row.status, "view": "finance", "record": row.name,
                               "label": f"DATEV · {row.period_start} – {row.period_end}", "time": str(row.modified)})
    if "receive_stock" in access.capabilities:
        from smartstock.access import AccessError
        for warehouse in _assigned_warehouses(access):
            try:
                supervisor = _scope(access, warehouse).receiving_supervisor
            except AccessError:
                continue
            filters = {"company": access.company_id, "warehouse": warehouse, "result": ["is", "not set"]}
            if not supervisor:
                filters["assignee"] = access.actor
            for row in frappe.get_all(LINE, filters, ["name", "delivery", "revision", "modified", "payload"],
                                      order_by="modified desc", limit_page_length=50):
                import json
                events.append({"id": row.name + ":" + str(row.revision), "view": "receiving",
                               "label": row.delivery, "shelf": json.loads(row.payload)["location_id"],
                               "time": str(row.modified)})
    return {"events": sorted(events, key=lambda row: row["time"], reverse=True)[:100]}
