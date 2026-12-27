"""Stock count: compare a counted quantity with the system and post the difference with ERPNext's own Stock Entry."""

from typing import Any

import frappe

from smartstock.access import AccessError, public_uuid, require_company_access
from smartstock.members import _record_audit
from smartstock.orders import _as_erpnext, _invalid

COUNT = "SmartStock Stock Count"
LOCATION = "SmartStock Location"
PRODUCT = "SmartStock Company Product"
WAREHOUSE = "SmartStock Warehouse"
SUPERVISED_COUNT_PROFILE = "smartstock_supervised_count_required"


def _require_legacy_posting(company_id: str) -> None:
    # Evidence capture is a separate opt-in. Only this setting changes the
    # legacy path; malformed configured policy never enables direct posting.
    profiles = getattr(frappe, "conf", {}).get(SUPERVISED_COUNT_PROFILE)
    if profiles is None or (isinstance(profiles, dict) and profiles.get(company_id, False) is False):
        return
    raise AccessError("count_review_required", 409, "This company requires independent count review. No adjustment was posted.")


def _counter(company_id: str):
    access = require_company_access(company_id)
    if "manage_stock_counts" not in access.capabilities:
        raise AccessError("permission_denied", 403, "Stock counts are not allowed.")
    return access


def _view(row, *, replayed: bool = False) -> dict[str, Any]:
    return {
        "count_id": row.name,
        "location_id": row.location,
        "product_id": row.product,
        "system_quantity": int(row.system_quantity),
        "counted_quantity": int(row.counted_quantity),
        "difference": int(row.difference),
        "stock_entry": row.stock_entry or None,
        "replayed": replayed,
    }


def _acknowledgement(row, *, replayed=False) -> dict[str, Any]:
    return {**_view(row, replayed=replayed), "company_id": row.company, "operation_reference": row.operation_reference}


def _whole(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, str)) or (isinstance(value, str) and not value.strip().isdigit()):
        raise _invalid(field, "Enter a whole number, zero or more.")
    number = int(value)
    if number < 0 or number > 1_000_000:
        raise _invalid(field, "Enter a whole number, zero or more.")
    return number


def _reference(payload: dict[str, Any]) -> str:
    ref = payload.get("operation_reference")
    if not isinstance(ref, str) or not 1 <= len(ref.strip()) <= 100:
        raise _invalid("operation_reference", "Send a reference of 1 to 100 characters.")
    return ref.strip()


def count_stock(payload: dict[str, Any]) -> dict[str, Any]:
    """Record one count of one product at one shelf and post the correction. An exact repeat with the same reference returns the first result."""
    unknown = sorted(set(payload) - {"company_id", "location_id", "product_id", "counted_quantity", "operation_reference"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = _counter(public_uuid(payload.get("company_id"), "company_id"))
    location_id = public_uuid(payload.get("location_id"), "location_id")
    product_id = public_uuid(payload.get("product_id"), "product_id")
    counted = _whole(payload.get("counted_quantity"), "counted_quantity")
    ref = _reference(payload)
    key = f"{access.company_id}:{ref}"
    # One count at a time per company, so the reference check and the balance read cannot interleave.
    frappe.db.get_value("SmartStock Company", access.company_id, "name", for_update=True)
    done = frappe.get_all(COUNT, filters={"count_key": key}, pluck="name")
    if done:
        saved = frappe.get_doc(COUNT, done[0])
        if (saved.location, saved.product, int(saved.counted_quantity)) != (location_id, product_id, counted):
            raise AccessError("idempotency_conflict", 409, "This count reference was used for a different count.")
        return _acknowledgement(saved, replayed=True)
    _require_legacy_posting(access.company_id)
    location = frappe.db.get_value(LOCATION, location_id, ["name", "warehouse", "erpnext_warehouse", "active"], as_dict=True)
    if not location or frappe.db.get_value(WAREHOUSE, location.warehouse, "company") != access.company_id:
        raise AccessError("location_not_found", 404, "The location was not found in this company.")
    product = frappe.db.get_value(PRODUCT, {"name": product_id, "company": access.company_id}, ["name", "item", "approved_rate"], as_dict=True)
    if not product:
        raise AccessError("product_not_found", 404, "The product was not found in this company.")
    bin_ = frappe.db.get_value("Bin", {"warehouse": location.erpnext_warehouse, "item_code": product.item}, ["actual_qty", "reserved_stock", "valuation_rate"], as_dict=True, for_update=True)
    system = int(bin_.actual_qty) if bin_ else 0
    reserved = int(bin_.reserved_stock or 0) if bin_ else 0
    if counted < reserved:
        raise AccessError("count_below_reserved", 409, "The count is below the quantity reserved for orders.", {"counted_quantity": "Lower than the reserved quantity."})
    difference = counted - system
    entry_name = None
    if difference:
        rate = product.approved_rate or (bin_.valuation_rate if bin_ else None)
        if difference > 0 and not rate:
            raise AccessError("count_rate_missing", 409, "The product has no approved rate, so a surplus cannot be valued.")
        entry_type = "Material Receipt" if difference > 0 else "Material Issue"
        warehouse_key = "t_warehouse" if difference > 0 else "s_warehouse"
        line = {"item_code": product.item, "qty": abs(difference), warehouse_key: location.erpnext_warehouse}
        if difference > 0:
            line.update({"basic_rate": float(rate), "set_basic_rate_manually": 1})
        with _as_erpnext():
            entry = frappe.get_doc(
                {
                    "doctype": "Stock Entry",
                    "stock_entry_type": entry_type,
                    "company": frappe.db.get_value("Warehouse", location.erpnext_warehouse, "company"),
                    "remarks": f"SmartStock count [{ref}] by {access.actor}",
                    "items": [line],
                }
            )
            entry.flags.ignore_permissions = True
            entry.insert()
            entry.submit()
        entry_name = entry.name
    row = frappe.get_doc(
        {
            "doctype": COUNT,
            "company": access.company_id,
            "location": location.name,
            "product": product.name,
            "count_key": key,
            "operation_reference": ref,
            "system_quantity": system,
            "counted_quantity": counted,
            "difference": difference,
            "stock_entry": entry_name,
            "counted_by": access.actor,
        }
    ).insert(ignore_permissions=True)
    _record_audit(access.company_id, row.name, product.name, access.actor, "stock_counted", {"quantity": system}, {"quantity": counted, "stock_entry": entry_name, "reference": ref})
    return _acknowledgement(row)


def list_counts(company_id: str, location_id: str | None = None) -> dict[str, Any]:
    """Counts of this company, newest first, with the quantity the system holds now beside each one."""
    access = _counter(public_uuid(company_id, "company_id"))
    filters: dict[str, Any] = {"company": access.company_id}
    if location_id:
        filters["location"] = public_uuid(location_id, "location_id")
    rows = frappe.get_all(COUNT, filters=filters, fields=["name", "location", "product", "system_quantity", "counted_quantity", "difference", "stock_entry"], order_by="creation desc", limit=100)
    if not rows:
        return {"counts": []}
    locations = {
        r.name: r for r in frappe.get_all(
            LOCATION, {"name": ["in", list({r.location for r in rows})]},
            ["name", "warehouse", "erpnext_warehouse", "location_code"],
        )
    }
    warehouses = {
        r.name: r.warehouse for r in frappe.get_all(
            WAREHOUSE, {"name": ["in", list({r.warehouse for r in locations.values()}) or [""]],
                        "company": access.company_id}, ["name", "warehouse"],
        )
    }
    warehouse_names = {
        r.name: r.warehouse_name for r in frappe.get_all(
            "Warehouse", {"name": ["in", list(warehouses.values()) or [""]], "company": access.erpnext_company},
            ["name", "warehouse_name"],
        )
    }
    products = {
        r.name: r for r in frappe.get_all(
            PRODUCT, {"name": ["in", list({r.product for r in rows})], "company": access.company_id},
            ["name", "item", "sku"],
        )
    }
    out = []
    balances = {}
    for r in rows:
        shelf = locations.get(r.location)
        warehouse = warehouses.get(shelf.warehouse) if shelf else None
        product = products.get(r.product)
        now = 0
        if warehouse and product:
            key = (shelf.erpnext_warehouse, product.item)
            if key not in balances:
                balances[key] = frappe.db.get_value("Bin", {"warehouse": key[0], "item_code": key[1]}, "actual_qty")
            now = int(balances[key] or 0)
        out.append(_view(frappe._dict(r)) | {
            "quantity_now": now,
            "warehouse_name": warehouse_names.get(warehouse),
            "location_code": shelf.location_code if warehouse else None,
            "sku": product.sku if product else None,
        })
    return {"counts": out}
