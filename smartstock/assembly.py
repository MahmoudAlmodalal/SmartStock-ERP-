"""Assembly to order: release a Work Order and reserve its BOM components in one transaction."""

from typing import Any

import frappe

from smartstock.access import COMPANY, AccessError, public_uuid
from smartstock.members import _record_audit
from smartstock.orders import _allocate, _as_erpnext, _invalid, _manager, _shelves

ASSEMBLY_NAME = "SmartStock Assembly"
MAX_BUILD = 9999


def _warehouse(erp_company: str, title: str) -> str:
    abbr = frappe.db.get_value("Company", erp_company, "abbr")
    name = f"{title} - {abbr}"
    if frappe.db.exists("Warehouse", name):
        return name
    parent = frappe.db.get_value("Warehouse", {"company": erp_company, "is_group": 1, "parent_warehouse": ["is", "not set"]})
    doc = frappe.get_doc({"doctype": "Warehouse", "company": erp_company, "warehouse_name": title, "parent_warehouse": parent, "is_group": 0, "disabled": 0})
    doc.flags.ignore_permissions = True
    return doc.insert().name


def _approved_bom(erp_company: str, bom_name: Any) -> Any:
    if not isinstance(bom_name, str) or not bom_name:
        raise _invalid("bom", "Send the approved bill of materials.")
    bom = frappe.db.get_value("BOM", bom_name, ["name", "item", "company", "docstatus", "is_active"], as_dict=True)
    if not bom or bom.company != erp_company or bom.docstatus != 1 or not bom.is_active:
        raise AccessError("bom_not_approved", 409, "Use an active, submitted bill of materials of this company.")
    return bom


def release_build(payload: dict[str, Any]) -> dict[str, Any]:
    """Create and submit the Work Order and reserve every component, or reserve nothing and report the shortage."""
    unknown = sorted(set(payload) - {"company_id", "bom", "quantity"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = _manager(public_uuid(payload.get("company_id"), "company_id"))
    quantity = payload.get("quantity")
    if isinstance(quantity, bool) or not isinstance(quantity, int) or not 1 <= quantity <= MAX_BUILD:
        raise _invalid("quantity", f"Use a whole number from 1 to {MAX_BUILD}.")
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    if not frappe.get_single_value("Stock Settings", "enable_stock_reservation"):
        raise AccessError("reservation_disabled", 409, "Stock reservation is switched off on this site.")
    bom = _approved_bom(access.erpnext_company, payload.get("bom"))
    with _as_erpnext():
        components = frappe.get_all("BOM Item", {"parent": bom.name}, ["item_code", "qty", "stock_qty"], order_by="idx asc")
    shelves = _shelves(access.company_id)
    plan, shortages, taken = [], [], {}
    for component in components:
        needed = int(round(float(component.stock_qty or component.qty) * quantity))
        picks, missing = _allocate(component.item_code, needed, shelves, taken)
        for warehouse, qty in picks:
            taken[(component.item_code, warehouse)] = taken.get((component.item_code, warehouse), 0) + qty
        plan.append((component.item_code, picks))
        if missing:
            shortages.append({"item_code": component.item_code, "missing": missing})
    if shortages:
        return {"work_order": None, "status": "awaiting_stock", "shortages": shortages, "reservations": []}
    wip = _warehouse(access.erpnext_company, ASSEMBLY_NAME)
    from smartstock.picking import _staging, _reserve

    wo = frappe.get_doc(
        {
            "doctype": "Work Order",
            "company": access.erpnext_company,
            "production_item": bom.item,
            "bom_no": bom.name,
            "qty": quantity,
            "wip_warehouse": wip,
            "fg_warehouse": _staging(access.erpnext_company),
            "skip_transfer": 0,
            "use_multi_level_bom": 0,
        }
    )
    with _as_erpnext():
        wo.flags.ignore_permissions = True
        wo.insert()
        # One source shelf per component row; a component split over shelves keeps its first shelf here.
        for row in wo.required_items:
            row.source_warehouse = next((w for item, picks in plan if item == row.item_code for w, _ in picks), row.source_warehouse)
        wo.save()
        wo.submit()
        wo.reload()
        reserved = []
        for row in wo.required_items:
            for item, picks in plan:
                if item != row.item_code:
                    continue
                for warehouse, qty in picks:
                    _reserve_for_work_order(access, wo, row, warehouse, qty)
                    reserved.append({"item_code": item, "warehouse": warehouse, "quantity": qty})
    _record_audit(access.company_id, wo.name, wo.name, access.actor, "build_released", {}, {"work_order": wo.name, "quantity": quantity})
    return {"work_order": wo.name, "status": "released", "shortages": [], "reservations": reserved}


def _reserve_for_work_order(access, wo, row, warehouse: str, quantity: int) -> None:
    sre = frappe.new_doc("Stock Reservation Entry")
    sre.flags.ignore_permissions = True
    sre.item_code = row.item_code
    sre.warehouse = warehouse
    sre.voucher_type = "Work Order"
    sre.voucher_no = wo.name
    sre.voucher_detail_no = row.name
    sre.voucher_qty = row.required_qty
    sre.reserved_qty = quantity
    sre.available_qty = frappe.db.get_value("Bin", {"item_code": row.item_code, "warehouse": warehouse}, "actual_qty")
    sre.company = access.erpnext_company
    sre.stock_uom = frappe.db.get_value("Item", row.item_code, "stock_uom")
    sre.reservation_based_on = "Qty"
    sre.save()
    sre.submit()
