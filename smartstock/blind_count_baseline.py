"""Private point-in-time ordinary-stock snapshots for count rehearsals.

No API, lasting lock, hold, or approval is provided here. The stock revision
is a conservative recheck, not permission to post; a future posting workflow
must coordinate with conflicting stock operations and revalidate atomically.
"""

import json
from decimal import Decimal, InvalidOperation

import frappe

from smartstock.access import AccessError, MEMBERSHIP, public_uuid
from smartstock.blind_count_capture import _active_stock_scope, _assigned_shelf, _rehearsal_access
from smartstock.blind_count_discrepancies import ATTEMPT, require_no_open_discrepancy
from smartstock.blind_count_rules import Observation, validate_investigation_reference
from smartstock.members import _record_audit
from smartstock.orders import _invalid

BASELINE = "SmartStock Blind Count Baseline"


def _snapshot(access, shelf, product_id):
    item_code, item = _active_stock_scope(access, shelf, product_id)
    if item.has_serial_no or item.stock_uom != "Nos":
        raise _invalid("product_id", "The baseline rehearsal currently supports ordinary stock counted in pieces.")
    scope = {"item_code": item_code, "warehouse": shelf.erpnext_warehouse}
    bin_ = frappe.db.get_value("Bin", scope, ["name", "actual_qty", "modified"], as_dict=True, for_update=True)
    try:
        value = Decimal(str(bin_.actual_qty)) if bin_ else Decimal(0)
        if not value.is_finite() or value != value.to_integral_value() or not 0 <= value <= 1_000_000:
            raise ValueError("Unsupported baseline quantity.")
        expected = Observation(int(value))
    except (InvalidOperation, ValueError) as error:
        raise _invalid("product_id", "The current quantity is not a supported whole-number baseline.") from error
    latest = frappe.db.get_value(
        "Stock Ledger Entry", {**scope, "company": access.erpnext_company},
        ["name", "modified"], as_dict=True, order_by="creation desc, name desc", for_update=True,
    )
    if latest and not bin_:
        raise _invalid("location_id", "The shelf ledger exists but its current balance could not be verified.")
    return {
        "item": item_code, "warehouse": shelf.erpnext_warehouse, "quantity": expected.quantity,
        "bin": [bin_.name, str(bin_.modified)] if bin_ else None,
        "last_ledger": [latest.name, str(latest.modified)] if latest else None,
    }


def open_quantity_baseline(payload: dict) -> dict:
    if not isinstance(payload, dict) or set(payload) != {"company_id", "location_id", "product_id", "operation_reference"}:
        raise _invalid("baseline", "Choose one company, shelf and product with an operation reference.")
    company_id = public_uuid(payload["company_id"], "company_id")
    access = _rehearsal_access(company_id)
    location_id = public_uuid(payload["location_id"], "location_id")
    product_id = public_uuid(payload["product_id"], "product_id")
    key = f'{company_id}:{public_uuid(payload["operation_reference"], "operation_reference")}'
    shelf = _assigned_shelf(access, location_id)
    previous = frappe.db.get_value(
        BASELINE, {"operation_key": key}, ["name", "opened_by", "location", "product", "recaptured_from"], as_dict=True, for_update=True,
    )
    if previous:
        if previous.recaptured_from or (previous.opened_by, previous.location, previous.product) != (access.actor, location_id, product_id):
            raise AccessError("idempotency_conflict", 409, "This baseline reference belongs to a different count scope.")
        return {"baseline_id": previous.name}
    require_no_open_discrepancy(company_id, location_id, product_id)
    snapshot = _snapshot(access, shelf, product_id)
    record = frappe.get_doc({
        "doctype": BASELINE, "company": company_id, "operation_key": key, "location": location_id,
        "product": product_id, "opened_by": access.actor, "snapshot_json": json.dumps(snapshot, separators=(",", ":")),
    }).insert(ignore_permissions=True)
    _record_audit(company_id, access.membership, access.actor, access.actor, "blind_count_baseline_opened", {},
                  {"baseline_id": record.name, "product_id": product_id, "location_id": location_id})
    return {"baseline_id": record.name}


def baseline_has_successor(company_id: str, baseline_id: str) -> bool:
    return bool(frappe.db.exists(BASELINE, {"company": company_id, "recaptured_from": baseline_id}))


def linked_discrepancy_root(access, baseline_id: str, baseline) -> str | None:
    """Validate an open parent investigation before counting or reviewing its replacement."""
    root = baseline.investigation_root
    if not root and not baseline.recaptured_from:
        return None
    if not root or not baseline.recaptured_from or root == baseline_id:
        raise AccessError("count_evidence_invalid", 409, "The investigation history could not be verified.")
    records = frappe.db.sql(
        """
        select b.name from `tabSmartStock Blind Count Baseline` b
        inner join `tabSmartStock Blind Count Attempt` a on a.baseline = b.name and a.company = b.company
        where b.name = %s and b.company = %s and b.location = %s and b.product = %s
          and nullif(b.recaptured_from, '') is null and nullif(b.investigation_root, '') is null
          and a.phase = 'first' and a.review_state = 'recount_required'
        limit 1 for update
        """,
        (root, access.company_id, baseline.location, baseline.product),
    )
    if not records:
        raise AccessError("count_evidence_invalid", 409, "The open investigation could not be verified.")
    return root


def recapture_quantity_baseline(payload: dict) -> dict:
    """Start a fresh, still-blind baseline in the same unresolved investigation."""
    fields = {"company_id", "baseline_id", "operation_reference", "investigation_reference"}
    if not isinstance(payload, dict) or set(payload) != fields:
        raise _invalid("baseline", "Choose an existing baseline and give an investigation and operation reference.")
    company_id = public_uuid(payload["company_id"], "company_id")
    access = _rehearsal_access(company_id)
    if frappe.db.get_value(MEMBERSHIP, access.membership, "role") not in {"Owner", "Administrator"}:
        raise AccessError("permission_denied", 403, "Only an assigned supervisor may recapture the baseline.")
    prior_id = public_uuid(payload["baseline_id"], "baseline_id")
    key = f'{company_id}:{public_uuid(payload["operation_reference"], "operation_reference")}'
    try:
        reference = validate_investigation_reference(payload["investigation_reference"])
    except ValueError as error:
        raise _invalid("investigation_reference", str(error)) from None
    prior = frappe.db.get_value(
        BASELINE, {"company": company_id, "name": prior_id},
        ["location", "product", "opened_by", "snapshot_json", "investigation_root"], as_dict=True, for_update=True,
    )
    if not prior:
        raise AccessError("permission_denied", 403, "This baseline is not available for recapture.")
    shelf = _assigned_shelf(access, prior.location)
    old = frappe.db.get_value(
        BASELINE, {"operation_key": key}, ["name", "recaptured_from", "recaptured_by", "investigation_reference"],
        as_dict=True, for_update=True,
    )
    if old:
        if (old.recaptured_from, old.recaptured_by, old.investigation_reference) != (prior_id, access.actor, reference):
            raise AccessError("idempotency_conflict", 409, "This reference belongs to different recapture evidence.")
        return {"baseline_id": old.name}
    root = prior.investigation_root or prior_id
    if not frappe.db.exists(ATTEMPT, {
        "company": company_id, "baseline": root, "phase": "first", "review_state": "recount_required",
    }):
        raise AccessError("count_recapture_unavailable", 409, "Recapture requires an unresolved first count discrepancy.")
    if baseline_has_successor(company_id, prior_id):
        raise AccessError("count_baseline_superseded", 409, "This baseline already has a linked recapture.")
    require_no_open_discrepancy(company_id, prior.location, prior.product, investigation_root=root)
    snapshot = _snapshot(access, shelf, prior.product)
    if snapshot == json.loads(prior.snapshot_json):
        raise AccessError("count_recapture_unavailable", 409, "The baseline is still current.")
    record = frappe.get_doc({
        "doctype": BASELINE, "company": company_id, "operation_key": key, "location": prior.location,
        "product": prior.product, "opened_by": prior.opened_by, "snapshot_json": json.dumps(snapshot, separators=(",", ":")),
        "recaptured_from": prior_id, "recaptured_by": access.actor, "investigation_root": root,
        "investigation_reference": reference,
    }).insert(ignore_permissions=True)
    _record_audit(company_id, access.membership, prior.opened_by, access.actor, "blind_count_baseline_recaptured", {},
                  {"baseline_id": record.name, "previous_baseline": prior_id, "investigation_root": root,
                   "investigation_reference": reference})
    return {"baseline_id": record.name}


def quantity_baseline_current(company_id: str, baseline_id: str) -> bool:
    """Return validity only; neither the expected quantity nor the variance is revealed."""
    access = _rehearsal_access(public_uuid(company_id, "company_id"))
    baseline = frappe.db.get_value(
        BASELINE, {"name": public_uuid(baseline_id, "baseline_id"), "company": access.company_id, "opened_by": access.actor},
        ["location", "product", "snapshot_json"], as_dict=True, for_update=True,
    )
    if not baseline:
        raise AccessError("permission_denied", 403, "This baseline is not available to the signed-in counter.")
    shelf = _assigned_shelf(access, baseline.location)
    return (not baseline_has_successor(access.company_id, baseline_id)
            and json.loads(baseline.snapshot_json) == _snapshot(access, shelf, baseline.product))
