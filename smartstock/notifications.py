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
    key = f"{company_id}:order_dispatched:{order.name}"
    queued = queue_message(company_id, "order_dispatched", key, row.contact_email,
                           f"Order {order.portal_reference} was dispatched.")
    if (queued and frappe.conf.get("smartstock_immediate_dispatch") is True
            and frappe.conf.get("smartstock_notification_channel")
            and not frappe.conf.get("smartstock_migration_target")):
        # Send only the key to Redis. A scheduler scan recovers committed
        # pending rows if the worker is unavailable after dispatch.
        frappe.enqueue("smartstock.notifications.deliver", key=key, enqueue_after_commit=True, queue="short")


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
    rows = frappe.qb.from_(table).select(
        table.name, table.status, table.company, table.event, table.recipient, table.message
    ).where(table.name == key).for_update().run(as_dict=True)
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
    if row.event == "order_dispatched":
        # A revoked opt-in or an address change must invalidate a queued
        # destination even when a delayed worker picks up the original job.
        contact = frappe.db.get_value(COMPANY, {"name": row.company, "active": 1, "notify_dispatch": 1},
                                      "contact_email")
        if not contact or contact != row.recipient:
            frappe.db.set_value(NOTIFICATION, key, "status", "needs_check")
            commit()
            return "needs_check"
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
    import json
    from datetime import timezone
    from zoneinfo import ZoneInfo

    from frappe.utils import get_datetime, get_system_timezone
    from smartstock import inbox_alerts
    from smartstock.delivery import LINE, _scope
    from smartstock.orders import ORDER, WAITING
    from smartstock.stock_reads import PRODUCT, _assigned_warehouses

    access = require_company_access(company_id)
    company = access.company_id
    events = []

    def names(table, ids, field):
        keys = list({key for key in ids if key})
        if not keys:
            return {}
        return {r.name: r[field] for r in frappe.get_all(table, {"company": company, "name": ["in", keys]}, ["name", field])}

    if "manage_orders" in access.capabilities:
        from smartstock.repairs import REPAIR

        orders = frappe.get_all(ORDER, {"company": company, "status": ["in", list(WAITING)]},
                                ["name", "portal_reference", "external_order_id", "seller_account", "marketplace",
                                 "status", "modified", "sales_customer", "recipient_name"],
                                order_by="modified desc", limit=50)
        buyers = names("SmartStock Sales Customer", [o.sales_customer for o in orders], "display_name")
        for row in orders:
            events.append({"id": row.name + ":" + row.status, "view": "orders", "kind": "order",
                           "record": row.name, "status": row.status,
                           "customer": buyers.get(row.sales_customer) or row.recipient_name,
                           "source": " · ".join(part for part in (row.seller_account, row.marketplace) if part),
                           "query": row.portal_reference, "label": row.portal_reference, "time": row.modified})
        for row in frappe.get_all(REPAIR, {"company": company, "status": "ready"},
                                  ["name", "portal_reference", "device", "modified"], order_by="modified desc", limit=25):
            events.append({"id": row.name + ":ready", "view": "repairs", "kind": "repair",
                           "query": row.portal_reference, "label": f"{row.portal_reference} · {row.device}", "time": row.modified})
    if "manage_catalog" in access.capabilities:
        from smartstock.suppliers import SUPPLIER, SUPPLIER_ORDER

        purchases = frappe.get_all(SUPPLIER_ORDER, {"company": company, "status": ["in", ["draft", "partial"]]},
                                   ["name", "modified", "supplier", "status"], order_by="modified desc", limit=25)
        suppliers = names(SUPPLIER, [p.supplier for p in purchases], "supplier_name")
        for row in purchases:
            events.append({"id": f"{row.name}:{row.modified}", "view": "catalog", "record": row.name,
                           "kind": "purchase", "status": row.status, "label": suppliers.get(row.supplier) or "",
                           "time": row.modified})
        events.extend(inbox_alerts.low_stock(access))
        events.extend(inbox_alerts.quarantine(access))
    if "manage_invoices" in access.capabilities:
        events.extend(inbox_alerts.finance(access))
    if "receive_stock" in access.capabilities:
        for warehouse in _assigned_warehouses(access):
            try:
                supervisor = _scope(access, warehouse).receiving_supervisor
            except AccessError:
                continue
            filters = {"company": company, "warehouse": warehouse, "result": ["is", "not set"]}
            if not supervisor:
                filters["assignee"] = access.actor
            lines = frappe.get_all(LINE, filters, ["name", "delivery", "revision", "modified", "payload"],
                                   order_by="modified desc", limit=50)
            requests = [(line, json.loads(line.payload)) for line in lines]
            skus = names(PRODUCT, [request["product_id"] for _, request in requests], "sku")
            for row, request in requests:
                events.append({"id": row.name + ":" + str(row.revision), "view": "receiving", "kind": "receipt",
                               "label": row.delivery, "delivery": row.delivery, "shelf": request["location_id"],
                               "sku": skus.get(request["product_id"]), "time": row.modified})

    zone = ZoneInfo(get_system_timezone())
    for event in events:
        timestamp = get_datetime(event["time"])
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=zone)
        event["time"] = timestamp.astimezone(timezone.utc).isoformat(timespec="milliseconds")
    events.sort(key=lambda event: (event["time"], event["id"]), reverse=True)
    # Reserve space for each alert category even during a busy receiving shift.
    reserved = {e["id"] for kind in ("lowStock", "quarantine", "sync")
                for e in [row for row in events if row["kind"] == kind][:20]}
    remaining = [e for e in events if e["id"] not in reserved][:100 - len(reserved)]
    selected = reserved | {e["id"] for e in remaining}
    return {"events": [e for e in events if e["id"] in selected]}
