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


def _manufactured_serials(erp_company, work_order, stock_entry, *, for_update=False):
    """Read only serials on the positive finished-product movement, never components."""
    item = frappe.db.get_value("Work Order", {"name": work_order, "company": erp_company, "docstatus": 1},
                               "production_item", for_update=for_update)
    if not item or not frappe.db.get_value("Item", item, "has_serial_no"):
        return []
    entry = frappe.db.get_value("Stock Entry", {"name": stock_entry, "company": erp_company,
                                                "work_order": work_order, "purpose": "Manufacture", "docstatus": 1},
                                "name", for_update=for_update)
    if not entry:
        return []
    ledger = frappe.qb.DocType("Stock Ledger Entry")
    identity = frappe.qb.DocType("Serial and Batch Entry")
    query = (
        frappe.qb.from_(ledger).join(identity).on(identity.parent == ledger.serial_and_batch_bundle)
        .select(identity.serial_no)
        .where((ledger.company == erp_company) & (ledger.item_code == item)
               & (ledger.voucher_type == "Stock Entry") & (ledger.voucher_no == entry)
               & (ledger.actual_qty > 0) & (ledger.is_cancelled == 0)
               & (identity.parenttype == "Serial and Batch Bundle") & (identity.qty > 0))
    )
    if for_update:
        query = query.for_update()
    return sorted({serial for serial in query.run(pluck=True) if serial})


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

    # Untracked pilot builds may retain observations but cannot earn serial clearance.
    if status != "picked" or not order.work_order or len(order.lines) != 1 or order.lines[0].quantity != 1:
        raise AccessError("assembly_inspection_state", 409, "Inspect a completed, staged, single-device build.")
    build = frappe.db.get_value("Work Order", {"name": order.work_order, "company": access.erpnext_company, "docstatus": 1},
                                ["name", "qty", "produced_qty"], as_dict=True, for_update=True)
    entries = frappe.db.get_values("Stock Entry", {"company": access.erpnext_company, "work_order": order.work_order,
                                                   "purpose": "Manufacture", "docstatus": 1},
                                   "name", as_dict=True, for_update=True) or []
    if not build or build.qty != 1 or build.produced_qty != 1 or len(entries) != 1:
        raise AccessError("assembly_inspection_state", 409, "The finished unit does not have one posted manufacturing entry.")

    native = _manufactured_serials(access.erpnext_company, build.name, entries[0].name, for_update=True)
    if native and native != [serial]:
        raise AccessError("assembly_inspection_serial", 409, "The label does not match the native finished-device movement.")

    history = frappe.db.get_values(
        INSPECTION, {"company": access.company_id, "work_order": build.name},
        ["device_serial", "checks_json"], as_dict=True, order_by="creation desc, name desc", for_update=True,
    )
    for existing in history:
        if existing.device_serial != serial:
            raise AccessError("assembly_inspection_serial", 409, "The retest must use the original device label.")
        if not checklist.passes:
            break
        try:
            latest_checks = parse_pc_checklist(json.loads(existing.checks_json))
        except (TypeError, ValueError):
            raise AccessError("assembly_inspection_state", 409, "This inspection needs review.") from None
        if latest_checks.passes:
            break
        try:
            checklist.validate_retest(latest_checks)
        except ChecklistError as exc:
            raise _invalid("checks", str(exc)) from None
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
        ["name", "work_order", "manufacturing_entry", "device_serial", "passed", "checks_json", "creation"],
        order_by="creation desc, name desc", as_dict=True,
    )
    if not row:
        return {"work_order": order.work_order, "can_record": can_record, "latest": None}
    try:
        checks = parse_pc_checklist(json.loads(row.checks_json))
    except (ChecklistError, TypeError, ValueError):
        raise AccessError("assembly_inspection_state", 409, "This inspection needs review.") from None
    native = _manufactured_serials(access.erpnext_company, row.work_order, row.manufacturing_entry)
    serial_status = "matched" if native == [row.device_serial] else ("mismatch" if native else "unverified")
    return {"work_order": order.work_order, "can_record": can_record, "latest": {**_result(row), "passed": checks.passes,
            "serial_status": serial_status, "recorded_at": str(row.creation), "checks": [asdict(check) for check in checks.checks]}}


def ready_for_pickup(access, order, lines, build):
    if order.status != "picked" or not build or build["status"] != "completed" or order.marketplace_hold:
        return False
    try:
        _clearance(access, order, lines, for_update=False)
    except AccessError:
        return False
    return True


def clearance_for_dispatch(access, order):
    """Under the existing company and order locks, require a real match before a new delivery."""
    return _clearance(access, order, order.lines, for_update=True)


def _clearance(access, order, lines, *, for_update):
    policies = frappe.conf.get("smartstock_require_assembly_inspection")
    if not order.work_order or not isinstance(policies, dict) or policies.get(access.company_id) is not True:
        return None
    row = frappe.db.get_value(
        INSPECTION, {"company": access.company_id, "order": order.name, "work_order": order.work_order},
        ["name", "manufacturing_entry", "device_serial", "checks_json"],
        order_by="creation desc, name desc", as_dict=True, for_update=for_update,
    )
    if row:
        try:
            if not parse_pc_checklist(json.loads(row.checks_json)).passes:
                raise ChecklistError("The latest device inspection did not pass.")
        except (TypeError, ValueError):
            raise AccessError("assembly_dispatch_inspection", 409, "The latest device inspection must pass before shipping.") from None
    else:
        raise AccessError("assembly_dispatch_inspection", 409, "Record a complete device inspection before shipping.")
    native = _manufactured_serials(access.erpnext_company, order.work_order, row.manufacturing_entry, for_update=for_update)
    if len(lines) != 1 or lines[0].get("quantity") != 1 or native != [row.device_serial]:
        raise AccessError("assembly_dispatch_serial", 409, "The inspected serial was not verified against the single manufactured unit.")
    return {"inspection_id": row.name, "serial": row.device_serial}


def check_delivery_serials(access, note, clearance, *, posted=False):
    if not clearance:
        return
    if posted:
        from smartstock.inventory_trace import delivery_identities

        rows = delivery_identities(access.erpnext_company, note.name)
        serials = [serial for fields in rows.values() for serial in fields.get("serial_numbers", [])]
    else:
        serials = [serial for row in note.items for serial in (row.serial_no or "").split()]
    if len(note.items) != 1 or (note.items[0].stock_qty or note.items[0].qty) != 1 or serials != [clearance["serial"]]:
        raise AccessError("assembly_dispatch_serial", 409, "ERPNext did not select the verified serial for this delivery.")
