"""Min/max replenishment based on saleable shelves and open supplier orders."""

from collections import defaultdict
from decimal import Decimal
from math import ceil

import frappe

from smartstock.access import COMPANY, AccessError, public_uuid
from smartstock.catalog import PRODUCT
from smartstock.members import _record_audit
from smartstock.orders import _invalid, _shelves
from smartstock.receipt_rules import format_quantity
from smartstock.suppliers import SUPPLIER, SUPPLIER_ORDER, _lines, _manager, _order_row, _received, create_supplier_order

LIMIT = 1000000
FIELDS = ["name", "item", "sku", "reorder_supplier", "reorder_minimum", "reorder_target", "reorder_lead_days"]


def _whole(value, field, maximum):
    if type(value) is not int or not 0 <= value <= maximum:
        raise _invalid(field, f"Send a whole number from 0 to {maximum}.")
    return value


def set_rule(payload):
    allowed = {"company_id", "product_id", "supplier_id", "minimum", "target", "lead_days"}
    if unknown := sorted(set(payload) - allowed):
        raise _invalid(unknown[0], "Not accepted.")
    access = _manager(public_uuid(payload.get("company_id"), "company_id"))
    product_id = public_uuid(payload.get("product_id"), "product_id")
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    previous = frappe.db.get_value(PRODUCT, {"name": product_id, "company": access.company_id, "active": 1}, FIELDS, as_dict=True)
    if not previous:
        raise _invalid("product_id", "Choose an active product of this company.")
    supplier_id = payload.get("supplier_id")
    minimum = target = lead = 0
    if supplier_id is not None:
        supplier_id = public_uuid(supplier_id, "supplier_id")
        if not frappe.db.exists(SUPPLIER, {"name": supplier_id, "company": access.company_id, "active": 1}):
            raise _invalid("supplier_id", "Choose an active supplier of this company.")
        minimum = _whole(payload.get("minimum"), "minimum", LIMIT)
        target = _whole(payload.get("target"), "target", LIMIT)
        lead = _whole(payload.get("lead_days"), "lead_days", 365)
        if target <= minimum:
            raise _invalid("target", "Choose a target above the minimum.")
    values = {"reorder_supplier": supplier_id, "reorder_minimum": minimum, "reorder_target": target, "reorder_lead_days": lead}
    frappe.db.set_value(PRODUCT, product_id, dict(values))
    _record_audit(access.company_id, product_id, previous.sku, access.actor, "reorder_rule_changed",
                  {field: previous[field] for field in values}, values)
    return {"product_id": product_id}


def _rules(company_id, product_id=None, *, for_update=False):
    filters = {"company": company_id, "active": 1, "reorder_target": [">", 0]}
    if product_id:
        filters["name"] = product_id
    products = frappe.db.get_values(PRODUCT, filters, FIELDS, as_dict=True, order_by="sku asc", for_update=for_update)
    if not products:
        return []
    available, _ = shelf_availability(company_id, products, for_update=for_update)
    return _suggestions(company_id, products, available, for_update)


def shelf_availability(company_id, products, *, for_update=False):
    warehouses = list(_shelves(company_id))
    updated = {}
    available = defaultdict(Decimal)
    if warehouses:
        for row in frappe.db.get_values("Bin", {"item_code": ["in", [p.item for p in products]], "warehouse": ["in", warehouses]},
                                       ["item_code", "actual_qty", "reserved_stock", "modified"], as_dict=True, for_update=for_update):
            updated[row.item_code] = max(updated.get(row.item_code, row.modified), row.modified)
            available[row.item_code] += Decimal(str(row.actual_qty or 0)) - Decimal(str(row.reserved_stock or 0))
    return available, updated


def _suggestions(company_id, products, available, for_update):
    incoming = defaultdict(int)
    selected = {product.name for product in products}
    open_orders = frappe.db.get_values(SUPPLIER_ORDER, {"company": company_id, "status": ["in", ["draft", "partial"]]},
                                      ["name", "status"], as_dict=True, for_update=for_update)
    for order in open_orders:
        received = _received(order.name, for_update=for_update) if order.status == "partial" else {}
        for product, quantity in _lines(order.name, for_update=for_update):
            if product in selected:
                incoming[product] += max(0, quantity - received.get(product, 0))
    suppliers = frappe.db.get_values(SUPPLIER, {"company": company_id, "active": 1}, ["name", "supplier_name"],
                                     as_dict=True, for_update=for_update)
    names = {row.name: row.supplier_name for row in suppliers}
    rows = []
    for p in products:
        sellable = available[p.item]
        inbound = incoming[p.name]
        projected = sellable + inbound
        supplier_name = names.get(p.reorder_supplier)
        suggested = min(LIMIT, ceil(p.reorder_target - projected)) if supplier_name and projected <= p.reorder_minimum else 0
        rows.append({
            "product_id": p.name, "sku": p.sku, "supplier_id": p.reorder_supplier, "supplier": supplier_name,
            "minimum": p.reorder_minimum, "target": p.reorder_target, "lead_days": p.reorder_lead_days,
            "available": format_quantity(sellable), "incoming": inbound, "suggested": suggested,
        })
    return rows


def list_rules(company_id):
    access = _manager(public_uuid(company_id, "company_id"))
    return {"rules": _rules(access.company_id)}


def create_draft(payload):
    allowed = {"company_id", "product_id", "supplier_id", "quantity", "operation_reference"}
    if unknown := sorted(set(payload) - allowed):
        raise _invalid(unknown[0], "Not accepted.")
    access = _manager(public_uuid(payload.get("company_id"), "company_id"))
    product = public_uuid(payload.get("product_id"), "product_id")
    supplier = public_uuid(payload.get("supplier_id"), "supplier_id")
    reference = public_uuid(payload.get("operation_reference"), "operation_reference")
    quantity = _whole(payload.get("quantity"), "quantity", LIMIT)
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    prior = frappe.db.get_value(SUPPLIER_ORDER, {"company": access.company_id, "reorder_reference": reference},
                               ["name", "product", "supplier", "quantity"], as_dict=True, for_update=True)
    if prior:
        if (prior.product, prior.supplier, prior.quantity) != (product, supplier, quantity):
            raise AccessError("idempotency_conflict", 409, "Another draft uses this reference.")
        return _order_row(prior.name, for_update=True)
    rules = _rules(access.company_id, product, for_update=True)
    if not rules or not quantity or (rules[0]["supplier_id"], rules[0]["suggested"]) != (supplier, quantity):
        raise AccessError("reorder_changed", 409, "Stock or inbound quantities changed. Refresh the suggestion.")
    draft = create_supplier_order({"company_id": access.company_id, "supplier_id": supplier, "product_id": product, "quantity": quantity})
    frappe.db.set_value(SUPPLIER_ORDER, draft["order_id"], "reorder_reference", reference)
    return draft
