"""Accounting connector: deliver pending transfers once to the single accounting destination.

The destination is a callable named in the site config `smartstock_accounting_destination`
(dotted path). It gets `(transfer_key, payload)` and returns the external reference. It raises
`DeliveryRejected` when it is sure nothing was posted and `DeliveryUnknown` when the outcome is
unclear. A destination that enforces the transfer key sets `idempotent = True`, then an unclear
outcome is retried with the same key. Otherwise Finance must settle the earlier attempt first.
"""

import json
from typing import Any

import frappe
from frappe.utils import add_to_date, now_datetime

from smartstock.access import AccessError, public_uuid
from smartstock.invoice import TRANSFER, _finance, _reference, transfer_state
from smartstock.members import _record_audit
from smartstock.orders import _invalid

STALE_MINUTES = 10


class DeliveryRejected(Exception):
    """The destination refused the transfer and posted nothing."""


class DeliveryUnknown(Exception):
    """The destination may or may not have posted: lost acknowledgement, timeout."""


def _external_reference(value: Any) -> str:
    # The destination may use a numeric document number. Never persist "None" or a truncated identifier.
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return ""
    reference = str(value).strip()
    return reference if len(reference) <= 140 else ""


def commit() -> None:
    """The connector commits its own claims and results; tests switch this off."""
    frappe.db.commit()


def _destination():
    if frappe.conf.get("smartstock_migration_target"):
        return None
    path = frappe.conf.get("smartstock_accounting_destination")
    return frappe.get_attr(path) if path else None


def _locked(key: str):
    table = frappe.qb.DocType(TRANSFER)
    rows = frappe.qb.from_(table).select(table.name, table.status, table.payload, table.company, table.invoice).where(table.name == key).for_update().run(as_dict=True)
    return rows[0] if rows else None


def _claim(key: str):
    """Atomically move one pending row to in_flight and commit, so concurrent jobs skip it."""
    row = _locked(key)
    if not row or row.status != "pending":
        commit()
        return None
    if getattr(row, "company", None):
        from smartstock import datev, exports
        if any(row.invoice in frappe.parse_json(batch.documents)
               for table in (exports.BATCH, datev.BATCH) for batch in exports._claims(row.company, table)):
            commit()
            return None
    frappe.db.set_value(TRANSFER, key, {"status": "in_flight", "last_failure_code": None})
    commit()
    return row


def _settle_unclear(key: str, destination) -> str:
    status = "pending" if getattr(destination, "idempotent", False) else "needs_reconciliation"
    frappe.db.set_value(TRANSFER, key, "status", status)
    commit()
    return status


def deliver(key: str) -> str:
    """Deliver one transfer. Returns the resulting status or "skipped"."""
    destination = _destination()
    if destination is None:
        return "not_configured"
    row = _claim(key)
    if row is None:
        return "skipped"
    try:
        reference = _external_reference(destination(key, json.loads(row.payload)))
        if not reference:
            raise DeliveryUnknown()
    except DeliveryRejected as rejection:
        # Only known codes are safe to publish. Connector messages can contain secrets.
        code = rejection.args[0] if rejection.args else None
        if not isinstance(code, str) or code not in ("missing_account_mapping", "closed_period"):
            code = "destination_rejected"
        frappe.db.set_value(TRANSFER, key, {"status": "pending", "last_failure_code": code})
        commit()
        return "pending"
    except Exception:  # noqa: BLE001 - an unexpected connector failure can follow a successful posting
        frappe.log_error(f"Accounting delivery outcome unclear for {key}")
        return _settle_unclear(key, destination)
    frappe.db.set_value(TRANSFER, key, {"status": "confirmed", "external_reference": reference})
    commit()
    return "confirmed"


def _abandoned(destination) -> None:
    """A claim that stayed in flight is an unclear outcome."""
    table = frappe.qb.DocType(TRANSFER)
    cutoff = add_to_date(now_datetime(), minutes=-STALE_MINUTES)
    for name in frappe.qb.from_(table).select(table.name).where((table.status == "in_flight") & (table.modified < cutoff)).run(pluck="name"):
        row = _locked(name)
        if row and row.status == "in_flight":
            _settle_unclear(name, destination)


def scan() -> dict[str, int]:
    """Periodic job: handle abandoned claims, then deliver every pending transfer."""
    destination = _destination()
    if destination is None:
        return {"delivered": 0, "pending": 0}
    _abandoned(destination)
    keys = frappe.get_all(TRANSFER, filters={"status": "pending"}, pluck="name", order_by="creation asc", limit=200)
    delivered = sum(1 for key in keys if deliver(key) == "confirmed")
    return {"delivered": delivered, "pending": len(keys) - delivered}


def enqueue_after_commit(key: str) -> None:
    if frappe.conf.get("smartstock_migration_target"):
        return
    frappe.enqueue("smartstock.accounting.deliver", key=key, queue="short", enqueue_after_commit=True)


def retry_transfer(payload: dict[str, Any]) -> dict[str, Any]:
    """Authorized retry from the existing record. After an unclear outcome Finance states what happened first."""
    access = _finance(public_uuid(payload.get("company_id"), "company_id"))
    if frappe.conf.get("smartstock_migration_target"):
        raise AccessError("transfer_rehearsal_disabled", 409, "Accounting delivery is disabled on a migration rehearsal target.")
    ref = _reference(payload)
    invoice = payload.get("invoice")
    if not isinstance(invoice, str) or not invoice:
        raise _invalid("invoice", "Send the invoice.")
    found = frappe.get_all(TRANSFER, filters={"company": access.company_id, "invoice": invoice}, pluck="name")
    key = found[0] if found else None
    row = _locked(key) if key else None
    if not row:
        raise AccessError("transfer_not_found", 404, "This invoice has no transfer.")
    if row.status == "needs_reconciliation":
        earlier = payload.get("earlier_posting")
        if earlier == "posted":
            external = payload.get("external_reference")
            if not isinstance(external, str) or not _external_reference(external):
                raise _invalid("external_reference", "Send the earlier posting reference of 1 to 140 characters.")
            frappe.db.set_value(TRANSFER, key, {"status": "confirmed", "external_reference": external.strip()})
            action = "transfer_reconciled_posted"
        elif earlier == "not_posted":
            frappe.db.set_value(TRANSFER, key, "status", "pending")
            action = "transfer_reconciled_retry"
        else:
            raise _invalid("earlier_posting", "State whether the earlier attempt was posted or not_posted.")
    elif row.status == "pending":
        action = "transfer_retry"
    else:
        raise AccessError("transfer_not_retryable", 409, "This transfer is in flight or already confirmed.")
    _record_audit(access.company_id, key, invoice, access.actor, action, {"status": row.status}, {"reference": ref})
    commit()
    if frappe.db.get_value(TRANSFER, key, "status") == "pending":
        deliver(key)
    return {"invoice": invoice, **transfer_state(key)}
