"""Suppliers: a company-scoped list, the first step toward purchasing (BUY-001)."""

import re
from typing import Any

import frappe

from smartstock.access import AccessError, public_uuid, require_company_access
from smartstock.members import _record_audit
from smartstock.orders import _invalid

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
