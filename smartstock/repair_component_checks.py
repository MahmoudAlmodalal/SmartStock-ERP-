"""Append-only observations of individual component slots on a verified device."""

import json
from re import fullmatch

import frappe

from smartstock.access import AccessError, public_uuid
from smartstock.catalog import PRODUCT
from smartstock.inventory_trace import _original_assembly
from smartstock.orders import _invalid
from smartstock.receipt_rules import stock_identity
from smartstock.repairs import _audit, _fields, _repair, _repair_profile, _require_repair_posting, _staff

CHECK = "SmartStock Repair Component Check"
LIMIT = 24


def _components(value):
    if not isinstance(value, list) or not 1 <= len(value) <= LIMIT:
        raise _invalid("components", f"Record between 1 and {LIMIT} physically checked slots.")
    components = []
    slots, serials = set(), set()
    for row in value:
        if not isinstance(row, dict) or set(row) != {"slot", "product_id", "part_serial"}:
            raise _invalid("components", "Each observed slot needs a product and a part serial.")
        slot = row["slot"]
        if not isinstance(slot, str) or not fullmatch(r"[A-Z0-9][A-Z0-9_-]{0,31}", slot.strip().upper()):
            raise _invalid("slot", "Use a short slot label such as MEMORY-1.")
        slot = slot.strip().upper()
        serial = stock_identity(row["part_serial"], "part_serial")
        if slot in slots or serial.casefold() in serials:
            raise _invalid("components", "List each checked slot and each scanned part only once.")
        slots.add(slot)
        serials.add(serial.casefold())
        components.append({"slot": slot, "product_id": public_uuid(row["product_id"], "product_id"), "part_serial": serial})
    return sorted(components, key=lambda row: row["slot"])


def record(payload):
    _fields(payload, {"repair_id", "host_product_id", "device_serial", "operation_reference", "evidence_reference",
                      "physical_check_confirmed", "components"})
    access = _staff(payload.get("company_id"), lock=True)
    repair = _repair(access, payload.get("repair_id"), write=True)
    if payload.get("physical_check_confirmed") is not True:
        raise _invalid("physical_check_confirmed", "Confirm that you physically checked these slots.")
    host = public_uuid(payload.get("host_product_id"), "host_product_id")
    serial = stock_identity(payload.get("device_serial"), "device_serial")
    reference = public_uuid(payload.get("operation_reference"), "operation_reference")
    evidence = payload.get("evidence_reference")
    if not isinstance(evidence, str) or not fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", evidence):
        raise _invalid("evidence_reference", "Enter only an opaque evidence reference.")
    components = _components(payload.get("components"))
    if any(row["part_serial"].casefold() == serial.casefold() for row in components):
        raise _invalid("components", "The device label is not a component serial.")
    encoded = json.dumps(components, sort_keys=True, separators=(",", ":"))
    scope = {"company": access.company_id, "reference": reference}
    old = frappe.db.get_value(CHECK, scope, ["name", "repair", "host_product", "device_serial", "components_json", "evidence_reference"],
                              as_dict=True, for_update=True)
    if old:
        if (old.repair, old.host_product, old.device_serial, old.components_json, old.evidence_reference) != (
            repair.name, host, serial, encoded, evidence,
        ):
            raise AccessError("idempotency_conflict", 409, "This physical check reference already has different evidence.")
        return {"component_check_id": old.name, "repair_id": repair.name, "operation_reference": reference}
    _require_repair_posting(_repair_profile(access.company_id))
    if repair.status != "in_repair":
        raise AccessError("repair_state", 409, "Record checked slots while the repair is in progress.")
    host_item = frappe.db.get_value(PRODUCT, {"company": access.company_id, "name": host}, "item")
    if repair.serial_number != serial or not host_item or _original_assembly(access, host_item, serial) is None:
        raise _invalid("device_serial", "Use the repair's exact verified manufactured device label.")
    part_ids = {row["product_id"] for row in components}
    if host in part_ids:
        raise _invalid("components", "The host product cannot be one of its own components.")
    # A component's label is an observation, not a claim about its ERPNext stock pedigree.
    items = frappe.get_all(PRODUCT, {"company": access.company_id, "name": ["in", sorted(part_ids)]}, ["name", "item"])
    if len(items) != len(part_ids) or any(not frappe.db.get_value("Item", row.item, "has_serial_no") for row in items):
        raise _invalid("components", "Choose company products tracked by serial number.")
    row = frappe.get_doc({"doctype": CHECK, **scope, "repair": repair.name, "host_product": host, "device_serial": serial,
                          "evidence_reference": evidence, "components_json": encoded}).insert(ignore_permissions=True)
    _audit(access, repair, "repair_component_slots_checked", {"component_check": row.name, "observed_count": len(components)})
    return {"component_check_id": row.name, "repair_id": repair.name, "operation_reference": reference}


def latest(access, host_product, serial):
    if "manage_orders" not in access.capabilities:
        return None
    # New checks are snapshots of the observed slots, not patches to older checks.
    checks = frappe.db.sql(
        """
        select c.name, r.portal_reference, c.repair, c.creation, c.components_json from `tabSmartStock Repair Component Check` c
        join `tabSmartStock Repair` r on r.name = c.repair and r.company = c.company
        where c.company = %s and c.host_product = %s and c.device_serial = %s
          and binary c.device_serial = binary %s and binary r.serial_number = binary %s
        order by c.creation desc, c.name desc limit 1
        """,
        (access.company_id, host_product, serial, serial, serial), as_dict=True,
    )
    if not checks:
        return None
    row = checks[0]
    try:
        components = _components(json.loads(row.components_json))
    except (AccessError, TypeError, ValueError):
        return None
    ids = sorted({part["product_id"] for part in components})
    skus = {part.name: part.sku for part in frappe.get_all(PRODUCT, {
        "company": access.company_id, "name": ["in", ids],
    }, ["name", "sku"])}
    return {"component_check_id": row.name, "repair_id": row.repair, "display_code": row.portal_reference, "checked_at": str(row.creation),
            "observed_slots": [{**part, "sku": skus.get(part["product_id"])} for part in components]}
