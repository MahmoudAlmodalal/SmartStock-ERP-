"""Read-only workspace entry for the opted-in blind count rehearsal."""

import frappe

from smartstock.access import AccessError, public_uuid
from smartstock.blind_count_capture import _active_stock_scope, _assigned_shelf, _rehearsal_access
from smartstock.orders import _invalid
from smartstock.stock_reads import LOCATION, PRODUCT, WAREHOUSE

WORKSPACE_PROFILE = "smartstock_blind_count_workspace"


def preview_scope(company_id: str, location_id: str, product_id: str) -> dict:
    """Return labels for an exact assigned scope, never balances or expected serials."""
    company_id = public_uuid(company_id, "company_id")
    access = _rehearsal_access(company_id, lock=False)
    profile = frappe.conf.get(WORKSPACE_PROFILE)
    if not isinstance(profile, dict) or profile.get(company_id) is not True:
        raise AccessError("permission_denied", 403, "The blind count workspace is not enabled for this company.")

    location_id = public_uuid(location_id, "location_id")
    product_id = public_uuid(product_id, "product_id")
    shelf = _assigned_shelf(access, location_id)
    if not frappe.db.exists(WAREHOUSE, {"name": shelf.warehouse, "company": company_id, "active": 1}):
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
        "location_id": location_id, "warehouse_id": shelf.warehouse,
        "location_code": shelf_details.location_code, "location_label": shelf_details.label or "",
        "product_id": product_id, "sku": product.sku, "unit_code": product.unit_code,
    }
