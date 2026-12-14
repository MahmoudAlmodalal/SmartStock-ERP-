"""Internal append-only capture for isolated blind count rehearsals.

This is not an API. It neither reads expected balances nor holds, reserves, or
posts stock. The default stock count behavior and roles are unchanged.
"""

import json

import frappe

from smartstock.access import AccessError, COMPANY, MEMBERSHIP, public_uuid, require_company_access
from smartstock.blind_count_rules import Observation
from smartstock.members import _record_audit
from smartstock.orders import _invalid
from smartstock.stock_reads import LOCATION, PRODUCT, _assigned_warehouses

OBSERVATION = "SmartStock Blind Count Observation"
REHEARSAL_PROFILE = "smartstock_blind_count_rehearsal"


def _rehearsal_access(company_id: str, *, lock: bool = True):
    access = require_company_access(company_id)
    profile = frappe.conf.get(REHEARSAL_PROFILE)
    if not isinstance(profile, dict) or profile.get(company_id) is not True:
        raise AccessError("permission_denied", 403, "Blind count capture is not enabled for this rehearsal company.")
    if lock:
        frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
        access = require_company_access(company_id)
    if frappe.db.get_value(MEMBERSHIP, access.membership, "role") not in {"Owner", "Administrator", "Warehouse Employee"}:
        raise AccessError("permission_denied", 403, "Blind count capture is not allowed.")
    return access


def _assigned_shelf(access, location_id):
    shelf = frappe.db.get_value(LOCATION, location_id, ["warehouse", "active", "erpnext_warehouse"], as_dict=True)
    if not shelf or shelf.warehouse not in _assigned_warehouses(access):
        raise AccessError("permission_denied", 403, "The shelf is outside the counter's assigned warehouses.")
    return shelf


def _active_stock_scope(access, shelf, product_id):
    if not shelf.active or not frappe.db.exists("Warehouse", {
        "name": shelf.erpnext_warehouse, "company": access.erpnext_company, "disabled": 0, "is_group": 0,
    }):
        raise _invalid("location_id", "Choose an active shelf mapped to this ERPNext company.")
    product = frappe.db.get_value(PRODUCT, {"name": product_id, "company": access.company_id, "active": 1}, "item")
    if not product:
        raise _invalid("product_id", "Choose an active product in this company.")
    item = frappe.db.get_value("Item", product, ["has_serial_no", "has_batch_no", "disabled", "stock_uom"], as_dict=True)
    if not item or item.disabled or item.has_batch_no:
        raise _invalid("product_id", "This rehearsal supports active ordinary or serial-only stock, not batches.")
    return product, item


def record_observation(payload: dict) -> dict:
    fields = {"company_id", "location_id", "product_id", "operation_reference", "quantity", "serials"}
    if not isinstance(payload, dict) or set(payload) - fields:
        raise _invalid("observation", "Send only the observed quantity and identities for one product at one shelf.")
    company_id = public_uuid(payload.get("company_id"), "company_id")
    access = _rehearsal_access(company_id)
    location_id = public_uuid(payload.get("location_id"), "location_id")
    product_id = public_uuid(payload.get("product_id"), "product_id")
    reference = public_uuid(payload.get("operation_reference"), "operation_reference")
    shelf = _assigned_shelf(access, location_id)
    raw_serials = payload.get("serials")
    if raw_serials is not None and not isinstance(raw_serials, list):
        raise _invalid("serials", "Send an array of scanned serials or omit it for ordinary stock.")
    try:
        observation = Observation(payload.get("quantity"), None if raw_serials is None else tuple(raw_serials))
    except ValueError as error:
        raise _invalid("observation", str(error)) from None
    observed_json = json.dumps({"quantity": observation.quantity, "serials": observation.serials}, separators=(",", ":"))
    key = f"{company_id}:{reference}"
    old = frappe.db.get_value(
        OBSERVATION, {"operation_key": key}, ["name", "observed_by", "location", "product", "observed_json"],
        as_dict=True, for_update=True,
    )
    if old:
        if (old.observed_by, old.location, old.product, old.observed_json) != (access.actor, location_id, product_id, observed_json):
            raise AccessError("idempotency_conflict", 409, "This reference belongs to different count evidence.")
        return {"observation_id": old.name}

    _, item = _active_stock_scope(access, shelf, product_id)
    if bool(item.has_serial_no) != (observation.serials is not None):
        raise _invalid("serials", "Record exactly one serial for each serialized unit, and none for ordinary stock.")

    record = frappe.get_doc({
        "doctype": OBSERVATION, "company": company_id, "operation_key": key, "location": location_id, "product": product_id,
        "observed_by": access.actor, "observed_json": observed_json,
    }).insert(ignore_permissions=True)
    _record_audit(company_id, access.membership, access.actor, access.actor, "blind_count_observed", {},
                  {"observation_id": record.name, "product_id": product_id, "location_id": location_id})
    return {"observation_id": record.name}
