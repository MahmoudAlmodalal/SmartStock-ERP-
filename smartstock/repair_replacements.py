"""Explicit, slot-scoped replacement evidence; not a stock or configuration update."""

import json
from re import fullmatch

import frappe

from smartstock.access import AccessError, public_uuid
from smartstock.catalog import PRODUCT
from smartstock.inventory_trace import _original_assembly
from smartstock.orders import _invalid
from smartstock.receipt_rules import stock_identity
from smartstock.repair_component_checks import CHECK, _components
from smartstock.repairs import (
    ACTIVITY, INSTALLATION, _audit, _fields, _issued_serial_matches, _part_issue_states, _repair,
    _repair_profile, _require_repair_posting, _staff,
)

REPLACEMENT = "SmartStock Repair Replacement"


def record(payload):
    _fields(payload, {"repair_id", "installation_id", "before_check_id", "after_check_id", "operation_reference",
                      "slot", "removed_serial", "evidence_reference", "physical_replacement_confirmed"})
    access = _staff(payload.get("company_id"), lock=True)
    repair = _repair(access, payload.get("repair_id"), write=True)
    if payload.get("physical_replacement_confirmed") is not True:
        raise _invalid("physical_replacement_confirmed", "Confirm that you checked the removal and replacement.")
    installation_id = public_uuid(payload.get("installation_id"), "installation_id")
    before = public_uuid(payload.get("before_check_id"), "before_check_id")
    after = public_uuid(payload.get("after_check_id"), "after_check_id")
    reference = public_uuid(payload.get("operation_reference"), "operation_reference")
    removed = stock_identity(payload.get("removed_serial"), "removed_serial")
    slot = payload.get("slot")
    if not isinstance(slot, str) or not fullmatch(r"[A-Z0-9][A-Z0-9_-]{0,31}", slot.strip().upper()):
        raise _invalid("slot", "Use the exact slot label from both checks.")
    slot = slot.strip().upper()
    evidence = payload.get("evidence_reference")
    if not isinstance(evidence, str) or not fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", evidence):
        raise _invalid("evidence_reference", "Enter only an opaque replacement evidence reference.")

    scope = {"company": access.company_id, "reference": reference}
    fields = {"repair": repair.name, "installation": installation_id, "before_check": before, "after_check": after,
              "slot": slot, "removed_serial": removed, "evidence_reference": evidence}
    old = frappe.db.get_value(REPLACEMENT, scope, ["name", *fields], as_dict=True, for_update=True)
    if old:
        if any(old[field] != value for field, value in fields.items()):
            raise AccessError("idempotency_conflict", 409, "This replacement reference already has different evidence.")
        return {"replacement_id": old.name, "repair_id": repair.name, "installation_id": installation_id,
            "operation_reference": reference}
    _require_repair_posting(_repair_profile(access.company_id))
    if repair.status != "in_repair":
        raise AccessError("repair_state", 409, "Document the replacement while the repair is in progress.")
    install = frappe.db.get_value(INSTALLATION, {"company": access.company_id, "repair": repair.name, "name": installation_id},
                                  ["issue_activity", "stock_entry", "part_serial", "device_serial", "creation"], as_dict=True,
                                  for_update=True)
    if not install or install.device_serial != repair.serial_number or removed.casefold() == install.part_serial.casefold():
        raise _invalid("installation_id", "Choose a different removed part and a documented installation on this device.")
    if frappe.db.exists(REPLACEMENT, {"company": access.company_id, "installation": installation_id}) or frappe.db.exists(
        REPLACEMENT, {"company": access.company_id, "before_check": before, "slot": slot},
    ):
        raise AccessError("repair_state", 409, "This installation or prior slot observation already documents a replacement.")

    product = _verified_issue_product(access, repair, install, write=True)
    previous, following, pairs = _observations(access, repair, install, product)
    if (previous.name, following.name) != (before, after):
        raise _invalid("before_check_id", "Use the physical checks immediately before and after this installation.")
    if pairs.get(slot) != removed:
        raise _invalid("slot", "The same slot must show the removed serial before and the installed part after.")

    record = frappe.get_doc({"doctype": REPLACEMENT, **scope, **fields,
                             "installed_serial": install.part_serial, "device_serial": repair.serial_number}).insert(ignore_permissions=True)
    _audit(access, repair, "repair_replacement_recorded", {"replacement": record.name, "installation": installation_id,
                                                           "slot": slot})
    return {"replacement_id": record.name, "repair_id": repair.name, "installation_id": installation_id,
            "operation_reference": reference}


def _verified_issue_product(access, repair, install, *, write=False):
    issue = frappe.db.get_value(ACTIVITY, {"company": access.company_id, "repair": repair.name, "kind": "parts",
                                         "name": install.issue_activity, "stock_entry": install.stock_entry},
                                ["name", "stock_entry", "request_json"], as_dict=True, for_update=write)
    try:
        saved = frappe.parse_json(issue.request_json) if issue else None
    except (TypeError, ValueError):
        saved = None
    if not isinstance(saved, dict) or saved.get("part_serial") != install.part_serial or saved.get("quantity") != 1:
        raise _invalid("installation_id", "The serialized material issue cannot be verified.")
    product = saved.get("product_id")
    item = frappe.db.get_value(PRODUCT, {"company": access.company_id, "name": product}, "item")
    voucher = frappe.db.get_value("Stock Entry", {
        "company": access.erpnext_company, "name": install.stock_entry, "purpose": "Material Issue", "docstatus": 1,
    }, "name", for_update=write)
    if not item or not voucher or _part_issue_states(access, [{
        **saved, "activity_id": issue.name, "stock_entry": voucher,
    }], {product: item}).get(issue.name) != "posted":
        raise _invalid("installation_id", "The material issue is cancelled or unverified.")
    shelf = frappe.db.get_value("Stock Entry Detail", {"parent": voucher, "parenttype": "Stock Entry", "item_code": item},
                                "s_warehouse")
    if not shelf or not _issued_serial_matches(access.erpnext_company, voucher, item, shelf, install.part_serial):
        raise _invalid("installation_id", "ERPNext no longer verifies this issued serial.")
    return product


def _observations(access, repair, install, product):
    check_scope = {"company": access.company_id, "repair": repair.name, "device_serial": repair.serial_number}
    columns = ["name", "host_product", "device_serial", "components_json", "creation"]
    previous = frappe.get_all(CHECK, {**check_scope, "creation": ["<", install.creation]}, columns,
                              order_by="creation desc, name desc", limit_page_length=2)
    following = frappe.get_all(CHECK, {**check_scope, "creation": [">", install.creation]}, columns,
                               order_by="creation asc, name asc", limit_page_length=2)
    if any(len(rows) > 1 and rows[0].creation == rows[1].creation for rows in (previous, following)):
        raise _invalid("before_check_id", "The physical checks do not establish an unambiguous timeline.")
    if (not previous or not following
        or previous[0].host_product != following[0].host_product
        or previous[0].device_serial != repair.serial_number or following[0].device_serial != repair.serial_number):
        raise _invalid("before_check_id", "Use the physical checks immediately before and after this installation.")
    host_item = frappe.db.get_value(PRODUCT, {"company": access.company_id, "name": previous[0].host_product}, "item")
    if not host_item or _original_assembly(access, host_item, repair.serial_number) is None:
        raise _invalid("before_check_id", "The checked host is not an exact verified manufactured device.")
    try:
        older = {row["slot"]: row for row in _components(json.loads(previous[0].components_json))}
        newer = _components(json.loads(following[0].components_json))
    except (AccessError, TypeError, ValueError):
        raise _invalid("slot", "The slot evidence could not be verified.") from None
    pairs = {row["slot"]: older[row["slot"]]["part_serial"] for row in newer
             if row["part_serial"] == install.part_serial and row["product_id"] == product and row["slot"] in older
             and older[row["slot"]]["part_serial"].casefold() != install.part_serial.casefold()}
    return previous[0], following[0], pairs


def candidates(company_id, repair_id, installation_id):
    """Preview observed pairs only. Recording still requires rescanning and attestation."""
    access = _staff(company_id)
    repair = _repair(access, repair_id)
    installation_id = public_uuid(installation_id, "installation_id")
    scope = {"company": access.company_id, "repair": repair.name, "name": installation_id}
    install = frappe.db.get_value(INSTALLATION, scope, ["issue_activity", "stock_entry", "part_serial", "device_serial", "creation"],
                                 as_dict=True)
    if not install or install.device_serial != repair.serial_number:
        raise _invalid("installation_id", "Choose a documented installation on this device.")
    confirmed_scope = {"repair_id": repair.name, "installation_id": installation_id}
    if repair.status != "in_repair" or _repair_profile(access.company_id).get("diagnosis_only") is True or frappe.db.exists(
        REPLACEMENT, {"company": access.company_id, "installation": installation_id},
    ):
        return {**confirmed_scope, "candidates": []}
    try:
        product = _verified_issue_product(access, repair, install)
        previous, following, pairs = _observations(access, repair, install, product)
    except AccessError as error:
        if error.code != "validation_error":
            raise
        return {**confirmed_scope, "candidates": []}
    used = set(frappe.get_all(REPLACEMENT, {"company": access.company_id, "before_check": previous.name}, pluck="slot"))
    return {**confirmed_scope, "candidates": [{
        "slot": slot, "observed_before_serial": removed, "installed_serial": install.part_serial,
        "before_check_id": previous.name, "after_check_id": following.name,
    } for slot, removed in sorted(pairs.items()) if slot not in used]}


def history(access, repair, installation_states):
    rows = frappe.get_all(REPLACEMENT, {"company": access.company_id, "repair": repair.name},
                          ["name", "installation", "before_check", "after_check", "slot", "removed_serial",
                           "installed_serial", "evidence_reference", "owner", "creation"], order_by="creation asc, name asc")
    return [{
        "replacement_id": row.name, "installation_id": row.installation, "before_check_id": row.before_check,
        "after_check_id": row.after_check, "slot": row.slot, "removed_serial": row.removed_serial,
        "installed_serial": row.installed_serial, "evidence_reference": row.evidence_reference,
        "recorded_by": row.owner, "recorded_at": str(row.creation),
        "stock_issue_state": installation_states.get(row.installation, "unverified"),
    } for row in rows]
