"""Persist evidence for a finished single-unit build without posting inventory."""

from dataclasses import asdict
import json

import frappe

from smartstock.access import COMPANY, AccessError, public_uuid
from smartstock.assembly_quality_rules import ChecklistError, parse_pc_checklist
from smartstock.members import _record_audit
from smartstock.orders import ORDER, _invalid, _locked_order, _manager
from smartstock.receipt_rules import stock_identity

INSPECTION = "SmartStock Assembly Inspection"


def _result(row):
    return {"inspection_id": row.name, "device_serial": row.device_serial,
            "passed": bool(row.passed), "work_order": row.work_order}


def record(payload):
    allowed = {"company_id", "order_id", "operation_reference", "device_serial", "checks"}
    if unknown := sorted(set(payload) - allowed):
        raise _invalid(unknown[0], "Not accepted.")
    access = _manager(public_uuid(payload.get("company_id"), "company_id"))
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    order, status = _locked_order(access, payload.get("order_id"))
    reference = public_uuid(payload.get("operation_reference"), "operation_reference")
    serial = stock_identity(payload.get("device_serial"), "device_serial")
    try:
        checklist = parse_pc_checklist(payload.get("checks"))
    except ChecklistError as exc:
        raise _invalid("checks", str(exc)) from None
    evidence = json.dumps([asdict(row) for row in checklist.checks], sort_keys=True, separators=(",", ":"))
    scope = {"company": access.company_id, "reference": reference}
    previous = frappe.db.get_value(INSPECTION, scope,
                                   ["name", "order", "work_order", "device_serial", "checks_json", "passed"],
                                   as_dict=True, for_update=True)
    if previous:
        if (previous.order, previous.device_serial, previous.checks_json) != (order.name, serial, evidence):
            raise AccessError("idempotency_conflict", 409, "This inspection reference already has different results.")
        return _result(previous)

    # The pilot slice records a scanned physical label for a single finished unit.
    # It is not yet a native ERPNext serial match or a fulfillment clearance.
    if status != "picked" or not order.work_order or len(order.lines) != 1 or order.lines[0].quantity != 1:
        raise AccessError("assembly_inspection_state", 409, "Inspect a completed, staged, single-device build.")
    build = frappe.db.get_value("Work Order", {"name": order.work_order, "company": access.erpnext_company, "docstatus": 1},
                                ["name", "qty", "produced_qty"], as_dict=True, for_update=True)
    entries = frappe.db.get_values("Stock Entry", {"company": access.erpnext_company, "work_order": order.work_order,
                                                   "purpose": "Manufacture", "docstatus": 1},
                                   "name", as_dict=True, for_update=True) or []
    if not build or build.qty != 1 or build.produced_qty != 1 or len(entries) != 1:
        raise AccessError("assembly_inspection_state", 409, "The finished unit does not have one posted manufacturing entry.")

    existing = frappe.db.get_value(INSPECTION, {"company": access.company_id, "work_order": build.name},
                                   "device_serial", for_update=True)
    if existing and existing != serial:
        raise AccessError("assembly_inspection_serial", 409, "The retest must use the original device label.")
    if frappe.db.get_value(INSPECTION, {"company": access.company_id, "serial_key": serial.casefold(),
                                      "work_order": ["!=", build.name]}, "name", for_update=True):
        raise AccessError("assembly_inspection_serial", 409, "This label is already linked to another work order.")

    row = frappe.get_doc({"doctype": INSPECTION, **scope, "order": order.name, "work_order": build.name,
                          "manufacturing_entry": entries[0].name, "device_serial": serial, "serial_key": serial.casefold(),
                          "technician": access.actor,
                          "passed": int(checklist.passes), "checks_json": evidence}).insert(ignore_permissions=True)
    _record_audit(access.company_id, order.name, order.external_order_id, access.actor, "assembly_inspected", {},
                  {"inspection": row.name, "work_order": build.name, "passed": checklist.passes})
    return _result(row)


def latest(company_id, order_id):
    """Read the latest recorded attempt, not a declaration of shipment clearance."""
    access = _manager(public_uuid(company_id, "company_id"))
    order_name = public_uuid(order_id, "order_id")
    order = frappe.db.get_value(ORDER, {"name": order_name, "company": access.company_id}, ["work_order", "status"], as_dict=True)
    if not order:
        raise AccessError("order_not_found", 404, "The order was not found in this company.")
    if not order.work_order:
        return {"work_order": None, "can_record": False, "latest": None}
    can_record = order.status == "picked" and bool(frappe.db.exists("Work Order", {
        "name": order.work_order, "company": access.erpnext_company, "docstatus": 1, "qty": 1, "produced_qty": 1,
    }))
    row = frappe.db.get_value(
        INSPECTION, {"company": access.company_id, "order": order_name, "work_order": order.work_order},
        ["name", "work_order", "device_serial", "passed", "checks_json", "creation"],
        order_by="creation desc, name desc", as_dict=True,
    )
    if not row:
        return {"work_order": order.work_order, "can_record": can_record, "latest": None}
    try:
        checks = parse_pc_checklist(json.loads(row.checks_json))
    except (ChecklistError, TypeError, ValueError):
        raise AccessError("assembly_inspection_state", 409, "This inspection needs review.") from None
    return {"work_order": order.work_order, "can_record": can_record, "latest": {**_result(row), "passed": checks.passes,
            "recorded_at": str(row.creation), "checks": [asdict(check) for check in checks.checks]}}
