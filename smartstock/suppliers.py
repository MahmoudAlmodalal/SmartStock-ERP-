"""Suppliers: a company-scoped list, the first step toward purchasing (BUY-001)."""

import re
from decimal import Decimal, InvalidOperation
from typing import Any

import frappe

from smartstock.access import AccessError, public_uuid, require_company_access
from smartstock.members import _record_audit
from smartstock.catalog import PRODUCT
from smartstock.locations import LOCATION, WAREHOUSE
from smartstock.orders import _as_erpnext, _invalid

SUPPLIER = "SmartStock Supplier"
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,63}$")


def _manager(company_id: str):
    access = require_company_access(company_id)
    if "manage_catalog" not in access.capabilities:
        raise AccessError("permission_denied", 403, "Supplier changes are not allowed.")
    return access


def _row(name: str) -> dict[str, Any]:
    r = frappe.db.get_value(SUPPLIER, name, ["supplier_name", "email", "active"], as_dict=True)
    return {"supplier_id": name, "name": r.supplier_name, "email": r.email or "", "active": bool(r.active)}


def list_suppliers(company_id: str) -> dict[str, Any]:
    access = require_company_access(public_uuid(company_id, "company_id"))
    if "view_catalog" not in access.capabilities:
        raise AccessError("permission_denied", 403, "Not allowed.")
    names = frappe.get_all(SUPPLIER, {"company": access.company_id, "active": 1}, pluck="name", order_by="creation asc")
    return {"suppliers": [_row(name) for name in names]}


def add_supplier(payload: dict[str, Any]) -> dict[str, Any]:
    unknown = sorted(set(payload) - {"company_id", "name", "email"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = _manager(public_uuid(payload.get("company_id"), "company_id"))
    name = payload.get("name")
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 140:
        raise _invalid("name", "Use 1 to 140 characters.")
    name = name.strip()
    email = payload.get("email", "")
    if not isinstance(email, str) or len(email.strip()) > 140:
        raise _invalid("email", "Use up to 140 characters.")
    email = email.strip()
    if email and not EMAIL.match(email):
        raise _invalid("email", "Enter an email address.")
    frappe.db.get_value("SmartStock Company", access.company_id, "name", for_update=True)
    if frappe.db.exists(SUPPLIER, {"company": access.company_id, "supplier_name": name, "active": 1}):
        raise _invalid("name", "This supplier already exists.")
    doc = frappe.get_doc({"doctype": SUPPLIER, "company": access.company_id, "supplier_name": name, "email": email, "active": 1}).insert(ignore_permissions=True)
    _record_audit(access.company_id, access.membership, f"supplier {name}", access.actor, "supplier_added", {}, {"name": name, "email": email})
    return _row(doc.name)


SUPPLIER_ORDER = "SmartStock Supplier Order"


def list_supplier_orders(company_id: str) -> dict[str, Any]:
    access = require_company_access(public_uuid(company_id, "company_id"))
    if "view_catalog" not in access.capabilities:
        raise AccessError("permission_denied", 403, "Not allowed.")
    names = frappe.get_all(SUPPLIER_ORDER, {"company": access.company_id}, pluck="name", order_by="creation asc")
    return {"orders": [_order_row(name) for name in names]}


def create_supplier_order(payload: dict[str, Any]) -> dict[str, Any]:
    """A draft supplier order: supplier, product, quantity. No receipt or payable yet."""
    unknown = sorted(set(payload) - {"company_id", "supplier_id", "product_id", "quantity"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = _manager(public_uuid(payload.get("company_id"), "company_id"))
    supplier_id = public_uuid(payload.get("supplier_id"), "supplier_id")
    product_id = public_uuid(payload.get("product_id"), "product_id")
    quantity = payload.get("quantity")
    if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity < 1 or quantity > 1000000:
        raise _invalid("quantity", "Send a whole number from 1 to 1000000.")
    frappe.db.get_value("SmartStock Company", access.company_id, "name", for_update=True)
    supplier = frappe.db.get_value(SUPPLIER, supplier_id, ["company", "active", "supplier_name"], as_dict=True)
    if not supplier or supplier.company != access.company_id or not supplier.active:
        raise _invalid("supplier_id", "Choose an active supplier of this company.")
    product = frappe.db.get_value(PRODUCT, product_id, ["company", "active", "sku"], as_dict=True)
    if not product or product.company != access.company_id or not product.active:
        raise _invalid("product_id", "Choose an active product of this company.")
    doc = frappe.get_doc({"doctype": SUPPLIER_ORDER, "company": access.company_id, "supplier": supplier_id, "product": product_id, "quantity": quantity, "status": "draft"}).insert(ignore_permissions=True)
    _record_audit(access.company_id, access.membership, f"supplier order {supplier.supplier_name}", access.actor, "supplier_order_created", {}, {"supplier": supplier.supplier_name, "sku": product.sku, "quantity": quantity})
    return _order_row(doc.name)


def _order_row(name: str) -> dict[str, Any]:
    r = frappe.db.get_value(SUPPLIER_ORDER, name, ["supplier", "product", "quantity", "status", "location", "stock_entry", "invoice_amount", "invoice_reference"], as_dict=True)
    amount = float(r.invoice_amount or 0)
    return {"order_id": name, "supplier_id": r.supplier, "supplier": frappe.db.get_value(SUPPLIER, r.supplier, "supplier_name"), "product_id": r.product, "quantity": int(r.quantity), "status": r.status, "location_id": r.location, "stock_entry": r.stock_entry, "invoice_amount": str(r.invoice_amount) if amount else None, "invoice_reference": r.invoice_reference}


def _locked_order(company_id: str, order_id: str):
    table = frappe.qb.DocType(SUPPLIER_ORDER)
    rows = (
        frappe.qb.from_(table)
        .select(table.name, table.company, table.product, table.quantity, table.status, table.stock_entry, table.invoice_amount, table.invoice_reference)
        .where(table.name == order_id)
        .for_update()
        .run(as_dict=True)
    )
    if not rows or rows[0].company != company_id:
        raise AccessError("order_not_found", 404, "The supplier order was not found in this company.")
    return rows[0]


def receive_supplier_order(payload: dict[str, Any]) -> dict[str, Any]:
    """Receive a draft onto one shelf: one Material Receipt, posted once. A repeat returns the same receipt."""
    unknown = sorted(set(payload) - {"company_id", "order_id", "location_id"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = _manager(public_uuid(payload.get("company_id"), "company_id"))
    frappe.db.get_value("SmartStock Company", access.company_id, "name", for_update=True)
    order = _locked_order(access.company_id, public_uuid(payload.get("order_id"), "order_id"))
    if order.status == "received":
        return _order_row(order.name)
    if order.status != "draft":
        raise AccessError("order_state", 409, "Only a draft supplier order can be received.")
    location_id = public_uuid(payload.get("location_id"), "location_id")
    location = frappe.db.get_value(LOCATION, location_id, ["name", "warehouse", "erpnext_warehouse", "active", "location_code"], as_dict=True)
    if not location or not location.active or frappe.db.get_value(WAREHOUSE, location.warehouse, "company") != access.company_id:
        raise AccessError("location_not_found", 404, "The location was not found in this company.")
    product = frappe.db.get_value(PRODUCT, order.product, ["item", "approved_rate", "sku"], as_dict=True)
    try:
        rate = frappe.utils.flt(product.approved_rate)
    except Exception:
        rate = 0
    if not rate:
        raise AccessError("receipt_rate_missing", 409, "The product has no approved rate, so the receipt cannot be valued.")
    with _as_erpnext():
        entry = frappe.get_doc(
            {
                "doctype": "Stock Entry",
                "stock_entry_type": "Material Receipt",
                "company": frappe.db.get_value("Warehouse", location.erpnext_warehouse, "company"),
                "remarks": f"SmartStock supplier order [{order.name}] by {access.actor}",
                "items": [{"item_code": product.item, "qty": int(order.quantity), "t_warehouse": location.erpnext_warehouse, "basic_rate": rate, "set_basic_rate_manually": 1}],
            }
        )
        entry.flags.ignore_permissions = True
        entry.insert()
        entry.submit()
    frappe.db.set_value(SUPPLIER_ORDER, order.name, {"status": "received", "location": location.name, "stock_entry": entry.name})
    _record_audit(access.company_id, access.membership, f"supplier order {order.name}", access.actor, "supplier_order_received", {"status": "draft"}, {"status": "received", "quantity": int(order.quantity), "location": location.location_code, "stock_entry": entry.name})
    return _order_row(order.name)


def record_supplier_invoice(payload: dict[str, Any]) -> dict[str, Any]:
    """Record the supplier's invoice against a received order. The amount must match quantity x approved rate."""
    unknown = sorted(set(payload) - {"company_id", "order_id", "amount", "reference"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = require_company_access(public_uuid(payload.get("company_id"), "company_id"))
    if "manage_invoices" not in access.capabilities:
        raise AccessError("permission_denied", 403, "Invoice changes are not allowed.")
    frappe.db.get_value("SmartStock Company", access.company_id, "name", for_update=True)
    order = _locked_order(access.company_id, public_uuid(payload.get("order_id"), "order_id"))
    reference = payload.get("reference")
    if not isinstance(reference, str) or not reference.strip() or len(reference.strip()) > 64:
        raise _invalid("reference", "Use 1 to 64 characters.")
    reference = reference.strip()
    try:
        amount = Decimal(str(payload.get("amount"))).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        raise _invalid("amount", "Enter an amount.") from None
    if amount <= 0:
        raise _invalid("amount", "Enter an amount above zero.")
    if order.invoice_amount and float(order.invoice_amount) != 0:
        if Decimal(str(order.invoice_amount)).quantize(Decimal("0.01")) == amount and order.invoice_reference == reference:
            return _order_row(order.name)
        raise AccessError("idempotency_conflict", 409, "This order already has a different invoice.")
    if order.status != "received":
        raise AccessError("order_state", 409, "Only a received order can be billed.")
    product = frappe.db.get_value(PRODUCT, order.product, ["approved_rate"], as_dict=True)
    expected = (Decimal(str(product.approved_rate)) * int(order.quantity)).quantize(Decimal("0.01"))
    if amount != expected:
        raise _invalid("amount", f"The invoice must match the order: {expected}.")
    frappe.db.set_value(SUPPLIER_ORDER, order.name, {"invoice_amount": float(amount), "invoice_reference": reference})
    _record_audit(access.company_id, access.membership, f"supplier order {order.name}", access.actor, "supplier_invoice_recorded", {}, {"amount": str(amount), "reference": reference})
    return _order_row(order.name)


def reverse_supplier_order(payload: dict[str, Any]) -> dict[str, Any]:
    """Roll a supplier order back. A draft is cancelled. A received order without an invoice is returned:
    one Material Issue takes the goods off the shelf they were received onto. A repeat changes nothing."""
    unknown = sorted(set(payload) - {"company_id", "order_id"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = _manager(public_uuid(payload.get("company_id"), "company_id"))
    frappe.db.get_value("SmartStock Company", access.company_id, "name", for_update=True)
    order = _locked_order(access.company_id, public_uuid(payload.get("order_id"), "order_id"))
    if order.status in ("cancelled", "returned"):
        return _order_row(order.name)
    if order.invoice_amount and float(order.invoice_amount) != 0:
        raise AccessError("order_state", 409, "An order with a supplier invoice cannot be rolled back here.")
    if order.status == "draft":
        frappe.db.set_value(SUPPLIER_ORDER, order.name, {"status": "cancelled"})
        _record_audit(access.company_id, access.membership, f"supplier order {order.name}", access.actor, "supplier_order_cancelled", {"status": "draft"}, {"status": "cancelled"})
        return _order_row(order.name)
    location = frappe.db.get_value(SUPPLIER_ORDER, order.name, "location")
    shelf = frappe.db.get_value(LOCATION, location, ["erpnext_warehouse", "location_code"], as_dict=True)
    item = frappe.db.get_value(PRODUCT, order.product, "item")
    bins = frappe.qb.DocType("Bin")
    rows = (
        frappe.qb.from_(bins).select(bins.actual_qty, bins.reserved_stock)
        .where((bins.warehouse == shelf.erpnext_warehouse) & (bins.item_code == item)).for_update().run(as_dict=True)
    )
    free = int(rows[0].actual_qty - (rows[0].reserved_stock or 0)) if rows else 0
    if free < int(order.quantity):
        raise AccessError("stock_in_use", 409, "The received goods are no longer free on the shelf, so the order cannot be returned.")
    with _as_erpnext():
        entry = frappe.get_doc(
            {
                "doctype": "Stock Entry",
                "stock_entry_type": "Material Issue",
                "company": frappe.db.get_value("Warehouse", shelf.erpnext_warehouse, "company"),
                "remarks": f"SmartStock supplier order return [{order.name}] by {access.actor}",
                "items": [{"item_code": item, "qty": int(order.quantity), "s_warehouse": shelf.erpnext_warehouse}],
            }
        )
        entry.flags.ignore_permissions = True
        entry.insert()
        entry.submit()
    frappe.db.set_value(SUPPLIER_ORDER, order.name, {"status": "returned"})
    _record_audit(access.company_id, access.membership, f"supplier order {order.name}", access.actor, "supplier_order_returned", {"status": "received"}, {"status": "returned", "quantity": int(order.quantity), "location": shelf.location_code, "stock_entry": entry.name})
    return _order_row(order.name)
