"""Workspace entry for the opted-in blind count rehearsal."""

import json

import frappe

from smartstock.access import AccessError, public_uuid
from smartstock.blind_count_attempts import submit_first_count
from smartstock.blind_count_baseline import (
    BASELINE, _snapshot, baseline_has_successor, open_quantity_baseline, quantity_baseline_current,
)
from smartstock.blind_count_capture import _active_stock_scope, _assigned_shelf, _rehearsal_access
from smartstock.blind_count_discrepancies import ATTEMPT
from smartstock.blind_count_lease import quantity_count_lease_status, refresh_quantity_count_lease
from smartstock.blind_count_profiles import WORKSPACE_PROFILE, enabled_for_company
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


def _owned_workspace_baseline(company_id: str, baseline_id: str):
    access = _workspace_access(company_id, lock=True)
    baseline_id = public_uuid(baseline_id, "baseline_id")
    baseline = frappe.db.get_value(
        BASELINE, {"name": baseline_id, "company": access.company_id, "opened_by": access.actor},
        ["location", "product"], as_dict=True, for_update=True,
    )
    if not baseline:
        raise AccessError("permission_denied", 403, "This count is not available to the signed-in counter.")
    _scope_labels(access, baseline.location, baseline.product)
    return access.company_id, baseline_id


def resume_count(payload: dict) -> dict:
    """Explicitly revalidate the private snapshot before restoring a lease."""
    if not isinstance(payload, dict) or set(payload) != {"company_id", "baseline_id"}:
        raise _invalid("baseline", "Choose an existing count to resume.")
    company_id, baseline_id = _owned_workspace_baseline(payload["company_id"], payload["baseline_id"])
    return refresh_quantity_count_lease(company_id, baseline_id)


def save_first_count(payload: dict) -> dict:
    """Record only observed units, preserving exact retries after the lease closes."""
    fields = {"company_id", "baseline_id", "operation_reference", "quantity"}
    if not isinstance(payload, dict) or set(payload) != fields:
        raise _invalid("count", "Submit the observed quantity, baseline and operation reference.")
    _owned_workspace_baseline(payload["company_id"], payload["baseline_id"])
    return submit_first_count(payload, require_lease=True)


def count_status(company_id: str, baseline_id: str) -> dict:
    """Check freshness and timing without extending the lease or exposing stock."""
    company_id, baseline_id = _owned_workspace_baseline(company_id, baseline_id)
    timing = quantity_count_lease_status(company_id, baseline_id)
    if timing["state"] == "closed":
        return timing
    if not quantity_baseline_current(company_id, baseline_id):
        return {"state": "changed"}
    return timing

def recount_status(company_id: str, baseline_id: str) -> dict:
    """Locate one assigned recount without revealing observed, expected or delta quantities."""
    access = _workspace_access(company_id, lock=True)
    baseline_id = public_uuid(baseline_id, "baseline_id")
    baseline = frappe.db.get_value(
        BASELINE, {"name": baseline_id, "company": access.company_id},
        ["location", "product", "snapshot_json"], as_dict=True, for_update=True,
    )
    if not baseline:
        raise AccessError("permission_denied", 403, "This count is not available for recount.")
    scope = _scope_labels(access, baseline.location, baseline.product)
    if baseline_has_successor(access.company_id, baseline_id):
        return {"state": "superseded"}

    first_state = frappe.db.get_value(
        ATTEMPT, {"company": access.company_id, "baseline": baseline_id, "phase": "first"}, "review_state", for_update=True,
    )
    if first_state != "recount_required":
        return {"state": "not_required"}
    if frappe.db.get_value(
        ATTEMPT, {"company": access.company_id, "baseline": baseline_id, "phase": "recount"}, "name", for_update=True,
    ):
        return {"state": "recorded"}

    shelf = _assigned_shelf(access, baseline.location)
    if json.loads(baseline.snapshot_json) != _snapshot(access, shelf, baseline.product):
        return {"state": "changed"}
    return {"state": "required", "scope": scope}
