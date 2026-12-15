"""Workspace entry for the opted-in blind count rehearsal."""

import json

import frappe

from smartstock.access import AccessError, MEMBERSHIP, public_uuid
from smartstock.blind_count_attempts import submit_first_count, submit_recount
from smartstock.blind_count_baseline import (
    BASELINE, _snapshot, baseline_has_successor, linked_discrepancy_root, open_quantity_baseline, quantity_baseline_current,
)
from smartstock.blind_count_capture import _active_stock_scope, _assigned_shelf, _rehearsal_access
from smartstock.blind_count_discrepancies import ATTEMPT
from smartstock.blind_count_lease import quantity_count_lease_status, refresh_quantity_count_lease
from smartstock.blind_count_profiles import REVIEWER_ROLES, WORKSPACE_PROFILE, enabled_for_company
from smartstock.blind_count_review import preview_quantity_review
from smartstock.orders import _invalid
from smartstock.stock_reads import LOCATION, PRODUCT, WAREHOUSE


def _workspace_access(company_id: str, *, lock: bool):
    company_id = public_uuid(company_id, "company_id")
    access = _rehearsal_access(company_id, lock=lock)
    if not enabled_for_company(WORKSPACE_PROFILE, company_id):
        raise AccessError("permission_denied", 403, "The blind count workspace is not enabled for this company.")
    return access


def _scope_labels(access, location_id: str, product_id: str) -> dict:
    company_id = access.company_id
    location_id = public_uuid(location_id, "location_id")
    product_id = public_uuid(product_id, "product_id")
    shelf = _assigned_shelf(access, location_id)
    erp_warehouse = frappe.db.get_value(WAREHOUSE, {"name": shelf.warehouse, "company": company_id, "active": 1}, "warehouse")
    warehouse_name = frappe.db.get_value("Warehouse", {
        "name": erp_warehouse, "company": access.erpnext_company, "disabled": 0,
    }, "warehouse_name") if erp_warehouse else None
    if not warehouse_name:
        raise AccessError("permission_denied", 403, "The assigned warehouse is unavailable.")
    _item_code, item = _active_stock_scope(access, shelf, product_id)
    if item.has_serial_no or item.stock_uom != "Nos":
        raise _invalid("product_id", "The workspace rehearsal currently supports ordinary stock counted in pieces.")

    shelf_details = frappe.db.get_value(LOCATION, location_id, ["location_code", "label"], as_dict=True)
    product = frappe.db.get_value(PRODUCT, {"name": product_id, "company": company_id, "active": 1},
                                  ["sku", "unit_code"], as_dict=True)
    if not shelf_details or not product or product.unit_code != "pcs":
        raise _invalid("scope", "Choose an active shelf and product counted in pieces.")
    return {
        "location_id": location_id, "warehouse_id": shelf.warehouse, "warehouse_name": warehouse_name,
        "location_code": shelf_details.location_code, "location_label": shelf_details.label or "",
        "product_id": product_id, "sku": product.sku, "unit_code": product.unit_code,
    }


def preview_scope(company_id: str, location_id: str, product_id: str) -> dict:
    """Return labels for an exact assigned scope, never balances or expected serials."""
    return _scope_labels(_workspace_access(company_id, lock=False), location_id, product_id)


def start_count(payload: dict) -> dict:
    """Open the private baseline and lease in one request transaction."""
    fields = {"company_id", "location_id", "product_id", "operation_reference"}
    if not isinstance(payload, dict) or set(payload) != fields:
        raise _invalid("baseline", "Choose one company, shelf and product with an operation reference.")
    access = _workspace_access(payload["company_id"], lock=True)
    _scope_labels(access, payload["location_id"], payload["product_id"])
    reference = public_uuid(payload["operation_reference"], "operation_reference")
    already_opened = frappe.db.get_value(
        BASELINE, {"operation_key": f"{access.company_id}:{reference}"}, "name", for_update=True,
    )
    opened = open_quantity_baseline(payload)
    baseline_id = opened["baseline_id"]
    # A start retry never renews an existing lease or reopens submitted evidence.
    lease = (quantity_count_lease_status if already_opened else refresh_quantity_count_lease)(
        access.company_id, baseline_id,
    )
    return {**opened, **lease}


def _workspace_baseline(company_id: str, baseline_id: str, *, owned: bool = False, with_snapshot: bool = False):
    access = _workspace_access(company_id, lock=True)
    baseline_id = public_uuid(baseline_id, "baseline_id")
    filters = {"name": baseline_id, "company": access.company_id}
    if owned:
        filters["opened_by"] = access.actor
    fields = ["location", "product"]
    if with_snapshot:
        fields.extend(["snapshot_json", "recaptured_from", "investigation_root"])
    baseline = frappe.db.get_value(BASELINE, filters, fields, as_dict=True, for_update=True)
    if not baseline:
        raise AccessError("permission_denied", 403, "This count is not available to the signed-in counter.")
    scope = _scope_labels(access, baseline.location, baseline.product)
    return access, baseline_id, baseline, scope


def resume_count(payload: dict) -> dict:
    """Explicitly revalidate the private snapshot before restoring a lease."""
    if not isinstance(payload, dict) or set(payload) != {"company_id", "baseline_id"}:
        raise _invalid("baseline", "Choose an existing count to resume.")
    access, baseline_id, _, _ = _workspace_baseline(payload["company_id"], payload["baseline_id"], owned=True)
    return refresh_quantity_count_lease(access.company_id, baseline_id)


def _require_submission(payload: dict) -> None:
    fields = {"company_id", "baseline_id", "operation_reference", "quantity"}
    if not isinstance(payload, dict) or set(payload) != fields:
        raise _invalid("count", "Submit the observed quantity, baseline and operation reference.")


def save_first_count(payload: dict) -> dict:
    """Record only observed units, preserving exact retries after the lease closes."""
    _require_submission(payload)
    _workspace_baseline(payload["company_id"], payload["baseline_id"], owned=True)
    return submit_first_count(payload, require_lease=True)


def save_recount(payload: dict) -> dict:
    """Record a fresh physical observation only; do not approve or post stock."""
    _require_submission(payload)
    _workspace_baseline(payload["company_id"], payload["baseline_id"])
    # The recorder validates the discrepancy and current baseline for new evidence.
    # It must see exact retries first, even after the recount has been recorded.
    return submit_recount(payload)


def count_status(company_id: str, baseline_id: str) -> dict:
    """Check freshness and timing without extending the lease or exposing stock."""
    access, baseline_id, _, _ = _workspace_baseline(company_id, baseline_id, owned=True)
    company_id = access.company_id
    timing = quantity_count_lease_status(company_id, baseline_id)
    if timing["state"] == "closed":
        return timing
    if not quantity_baseline_current(company_id, baseline_id):
        return {"state": "changed"}
    return timing


def recount_status(company_id: str, baseline_id: str) -> dict:
    """Locate one assigned recount without revealing observed, expected or delta quantities."""
    access, baseline_id, baseline, scope = _workspace_baseline(company_id, baseline_id, with_snapshot=True)
    return _recount_status(access, baseline_id, baseline, scope)


def _recount_status(access, baseline_id, baseline, scope):
    if baseline_has_successor(access.company_id, baseline_id):
        return {"state": "superseded"}

    first_state = frappe.db.get_value(
        ATTEMPT, {"company": access.company_id, "baseline": baseline_id, "phase": "first"}, "review_state", for_update=True,
    )
    linked = linked_discrepancy_root(access, baseline_id, baseline)
    if first_state != "recount_required" and not (linked and first_state == "matched"):
        return {"state": "not_required"}
    if frappe.db.get_value(
        ATTEMPT, {"company": access.company_id, "baseline": baseline_id, "phase": "recount"}, "name", for_update=True,
    ):
        return {"state": "recorded"}

    shelf = _assigned_shelf(access, baseline.location)
    if json.loads(baseline.snapshot_json) != _snapshot(access, shelf, baseline.product):
        return {"state": "changed"}
    return {"state": "required", "scope": scope}


def find_recount(company_id: str, location_id: str, product_id: str) -> dict:
    """Find the current recount for an assigned exact shelf/SKU, without another worker's evidence."""
    access = _workspace_access(company_id, lock=True)
    scope = _scope_labels(access, location_id, product_id)
    # Prefer the current leaf of the investigation, never a replaced baseline.
    # Two current disagreements indicate inconsistent evidence and must not be selected silently.
    cases = frappe.db.sql(
        """
        select b.name, successor.name as successor
        from `tabSmartStock Blind Count Attempt` a
        inner join `tabSmartStock Blind Count Baseline` b on b.name = a.baseline and b.company = a.company
        left join `tabSmartStock Blind Count Baseline` successor
          on successor.recaptured_from = b.name and successor.company = b.company
        where b.company = %s and b.location = %s and b.product = %s
          and a.phase = 'first'
          and (a.review_state = 'recount_required' or (
            a.review_state = 'matched' and nullif(b.investigation_root, '') is not null
            and nullif(b.recaptured_from, '') is not null
          ))
        order by (successor.name is not null), b.creation desc, b.name desc
        limit 2 for update
        """,
        (access.company_id, scope["location_id"], scope["product_id"]),
        as_dict=True,
    )
    if not cases:
        return {"state": "not_required"}
    if cases[0].successor:
        return {"state": "superseded"}
    if len(cases) > 1 and not cases[1].successor:
        raise AccessError("count_recount_conflict", 409, "More than one recount exists for this shelf and product. Ask a supervisor to investigate.")

    baseline_id = cases[0].name
    baseline = frappe.db.get_value(
        BASELINE, {"name": baseline_id, "company": access.company_id},
        ["location", "product", "snapshot_json", "recaptured_from", "investigation_root"],
        as_dict=True, for_update=True,
    )
    result = _recount_status(access, baseline_id, baseline, scope)
    if result["state"] == "required":
        return {**result, "baseline_id": baseline_id}
    return result


def review_count(company_id: str, baseline_id: str) -> dict:
    """Return only the current paired observations to an assigned independent reviewer."""
    access = _reviewer_workspace_access(company_id)
    return _review_current_count(access, baseline_id)


def _reviewer_workspace_access(company_id: str):
    access = _workspace_access(company_id, lock=True)
    if frappe.db.get_value(MEMBERSHIP, access.membership, "role") not in REVIEWER_ROLES:
        raise AccessError("permission_denied", 403, "Independent review is not available to this member.")
    return access


def _review_current_count(access, baseline_id: str) -> dict:
    from smartstock.blind_count_disposition import _recorded_for_current_proof

    baseline_id = public_uuid(baseline_id, "baseline_id")
    proof = preview_quantity_review(access.company_id, baseline_id)
    state = proof["state"]
    if state not in {"independent_review", "investigation_required"}:
        return {"state": state}
    result = {
        "state": state,
        "scope": _scope_labels(access, proof["location_id"], proof["product_id"]),
        "expected_quantity": proof["expected_quantity"],
        "first_quantity": proof["first"]["quantity"],
        "recount_quantity": proof["recount"]["quantity"],
    }
    if "final" in proof:
        result["final_quantity"] = proof["final"]["quantity"]
    if "reservation_context" in proof:
        result["reservation_context"] = proof["reservation_context"]
    if _recorded_for_current_proof(access.company_id, baseline_id, proof):
        result["zero_adjustment_rehearsed"] = True
    return result

def find_review(company_id: str, location_id: str, product_id: str) -> dict:
    """Find the current baseline in one unresolved assigned investigation."""
    access = _reviewer_workspace_access(company_id)
    scope = _scope_labels(access, location_id, product_id)
    leaves = frappe.db.sql(
        """
        select leaf.name
        from `tabSmartStock Blind Count Baseline` leaf
        inner join `tabSmartStock Blind Count Baseline` root
          on root.name = coalesce(nullif(leaf.investigation_root, ''), leaf.name)
          and root.company = leaf.company and root.location = leaf.location and root.product = leaf.product
        inner join `tabSmartStock Blind Count Attempt` first_evidence
          on first_evidence.baseline = root.name and first_evidence.company = root.company
          and first_evidence.phase = 'first' and first_evidence.review_state = 'recount_required'
        where leaf.company = %s and leaf.location = %s and leaf.product = %s
          and not exists (
            select 1 from `tabSmartStock Blind Count Baseline` child
            where child.recaptured_from = leaf.name and child.company = leaf.company
          )
        order by leaf.creation desc, leaf.name desc
        limit 2 for update
        """,
        (access.company_id, scope["location_id"], scope["product_id"]),
        as_dict=True,
    )
    if not leaves:
        return {"state": "not_found"}
    if len(leaves) > 1:
        raise AccessError("count_evidence_invalid", 409, "More than one current count exists. The investigation needs review.")
    return _review_current_count(access, leaves[0].name)
