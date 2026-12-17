"""Warehouse and location management. Administrators work across the whole company."""

import re
from typing import Any

import frappe

from smartstock.access import COMPANY, AccessError, public_uuid, require_company_access
from smartstock.members import _record_audit
from smartstock.subscriptions import require_warehouse_expansion

WAREHOUSE = "SmartStock Warehouse"
LOCATION = "SmartStock Location"
CODE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z\-._/]{0,31}$")
LABEL_LIMIT = 100


def _invalid(field: str, message: str) -> AccessError:
    return AccessError("validation_error", 400, "Invalid request.", {field: message})


def _manager(company_id: str):
    access = require_company_access(company_id)
    if "manage_locations" not in access.capabilities:
        raise AccessError("permission_denied", 403, "Location changes are not allowed.")
    return access


def _text(payload: dict, field: str, limit: int, *, required: bool) -> str | None:
    if field not in payload:
        if required:
            raise _invalid(field, "Required.")
        return None
    value = payload[field]
    if not isinstance(value, str) or (required and not value.strip()) or len(value.strip()) > limit:
        raise _invalid(field, f"Use up to {limit} characters.")
    return value.strip()


def _lock_company(company_id: str) -> None:
    frappe.db.get_value(COMPANY, company_id, "name", for_update=True)


def _warehouse(access, warehouse_id: str):
    row = frappe.db.get_value(WAREHOUSE, {"name": warehouse_id, "company": access.company_id}, ["name", "warehouse", "active"], as_dict=True)
    if not row:
        # The same answer for a missing warehouse and one owned by another company.
        raise AccessError("permission_denied", 403, "This warehouse is forbidden.")
    return row


def _warehouse_view(name: str) -> dict[str, Any]:
    row = frappe.db.get_value(WAREHOUSE, name, ["warehouse", "active"], as_dict=True)
    return {
        "warehouse_id": name,
        "name": frappe.db.get_value("Warehouse", row.warehouse, "warehouse_name"),
        "active": bool(row.active),
        "locations": frappe.db.count(LOCATION, {"warehouse": name}),
    }


def _location_view(name: str) -> dict[str, Any]:
    row = frappe.db.get_value(LOCATION, name, ["warehouse", "location_code", "label", "active"], as_dict=True)
    return {
        "location_id": name,
        "warehouse_id": row.warehouse,
        "location_code": row.location_code,
        "label": row.label or "",
        "active": bool(row.active),
    }


def _stock_in(erpnext_warehouse: str) -> bool:
    return bool(frappe.db.exists("Bin", {"warehouse": erpnext_warehouse, "actual_qty": ["!=", 0]}))


def list_warehouses(company_id: str) -> dict[str, Any]:
    access = _manager(public_uuid(company_id, "company_id"))
    names = frappe.get_all(WAREHOUSE, {"company": access.company_id}, pluck="name")
    rows = sorted((_warehouse_view(n) for n in names), key=lambda w: (w["name"], w["warehouse_id"]))
    return {"warehouses": rows, "total": len(rows)}


def list_company_locations(company_id: str, warehouse_id: str) -> dict[str, Any]:
    access = _manager(public_uuid(company_id, "company_id"))
    warehouse = _warehouse(access, public_uuid(warehouse_id, "warehouse_id"))
    names = frappe.get_all(LOCATION, {"warehouse": warehouse.name}, pluck="name")
    rows = sorted((_location_view(n) for n in names), key=lambda r: (r["location_code"], r["location_id"]))
    return {"warehouse_id": warehouse.name, "locations": rows, "total": len(rows)}


def create_warehouse(payload: dict[str, Any]) -> dict[str, Any]:
    unknown = sorted(set(payload) - {"company_id", "name"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    company_id = public_uuid(payload.get("company_id"), "company_id")
    name = _text(payload, "name", 60, required=True)
    access = _manager(company_id)
    _lock_company(access.company_id)
    parent = frappe.db.get_value("Warehouse", {"company": access.erpnext_company, "is_group": 1, "parent_warehouse": ["is", "not set"]})
    abbr = frappe.db.get_value("Company", access.erpnext_company, "abbr")
    if frappe.db.exists("Warehouse", f"{name} - {abbr}"):
        raise AccessError("duplicate_location", 409, "Already used in this company.", {"name": "Already used in this company."})
    require_warehouse_expansion()
    erp = frappe.get_doc(
        {"doctype": "Warehouse", "company": access.erpnext_company, "warehouse_name": name, "parent_warehouse": parent, "is_group": 1, "disabled": 0}
    ).insert(ignore_permissions=True)
    doc = frappe.get_doc({"doctype": WAREHOUSE, "company": access.company_id, "warehouse": erp.name, "active": 1}).insert(ignore_permissions=True)
    view = _warehouse_view(doc.name)
    _record_audit(access.company_id, doc.name, name, access.actor, "warehouse_created", {}, view)
    return view


def create_location(payload: dict[str, Any]) -> dict[str, Any]:
    unknown = sorted(set(payload) - {"company_id", "warehouse_id", "location_code", "label"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    company_id = public_uuid(payload.get("company_id"), "company_id")
    warehouse_id = public_uuid(payload.get("warehouse_id"), "warehouse_id")
    code = _text(payload, "location_code", 32, required=True)
    if not CODE.match(code):
        raise _invalid("location_code", "Use letters, digits and - . _ / up to 32 characters.")
    label = _text(payload, "label", LABEL_LIMIT, required=False) or ""
    access = _manager(company_id)
    _lock_company(access.company_id)
    warehouse = _warehouse(access, warehouse_id)
    if not warehouse.active:
        raise AccessError("validation_error", 409, "Invalid request.", {"warehouse_id": "The warehouse is archived."})
    existing = frappe.get_all(LOCATION, {"warehouse": warehouse.name}, pluck="location_code")
    if code.upper() in {c.upper() for c in existing}:
        raise AccessError("duplicate_location", 409, "Already used in this warehouse.", {"location_code": "Already used in this warehouse."})
    wname = frappe.db.get_value("Warehouse", warehouse.warehouse, "warehouse_name")
    erp = frappe.get_doc(
        {
            "doctype": "Warehouse",
            "company": access.erpnext_company,
            "warehouse_name": f"{wname} {code}",
            "parent_warehouse": warehouse.warehouse,
            "is_group": 0,
            "disabled": 0,
        }
    ).insert(ignore_permissions=True)
    doc = frappe.get_doc(
        {"doctype": LOCATION, "warehouse": warehouse.name, "location_code": code, "label": label or f"{wname} {code}", "erpnext_warehouse": erp.name, "active": 1}
    ).insert(ignore_permissions=True)
    view = _location_view(doc.name)
    _record_audit(access.company_id, doc.name, code, access.actor, "location_created", {}, view)
    return view


def update_location(payload: dict[str, Any]) -> dict[str, Any]:
    unknown = sorted(set(payload) - {"company_id", "location_id", "label", "active"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    company_id = public_uuid(payload.get("company_id"), "company_id")
    location_id = public_uuid(payload.get("location_id"), "location_id")
    changes: dict[str, Any] = {}
    label = _text(payload, "label", LABEL_LIMIT, required=False)
    if label is not None:
        changes["label"] = label
    if "active" in payload:
        if str(payload["active"]) not in ("0", "1"):
            raise _invalid("active", "Use 0 or 1.")
        changes["active"] = int(payload["active"])
    if not changes:
        raise _invalid("label", "Send a change.")
    access = _manager(company_id)
    _lock_company(access.company_id)
    row = frappe.db.get_value(LOCATION, location_id, ["warehouse", "erpnext_warehouse"], as_dict=True)
    if not row or not frappe.db.exists(WAREHOUSE, {"name": row.warehouse, "company": access.company_id}):
        raise AccessError("location_not_found", 404, "The shelf was not found in this warehouse.")
    before = _location_view(location_id)
    if changes.get("active") == 0 and _stock_in(row.erpnext_warehouse):
        raise AccessError("location_not_empty", 409, "Move the stock off this shelf first.", {"active": "The shelf still holds stock."})
    frappe.db.set_value(LOCATION, location_id, dict(changes))
    if "active" in changes:
        frappe.db.set_value("Warehouse", row.erpnext_warehouse, "disabled", 0 if changes["active"] else 1)
    after = _location_view(location_id)
    action = "location_archived" if changes.get("active") == 0 else "location_restored" if changes.get("active") == 1 else "location_updated"
    _record_audit(access.company_id, location_id, before["location_code"], access.actor, action, before, after)
    return after
