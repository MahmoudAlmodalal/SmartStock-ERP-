"""Reconcile component swaps against the original ERPNext transfer and the audit trail."""

from collections import defaultdict
from uuid import uuid4

import frappe

from smartstock.access import AccessError
from smartstock.members import AUDIT, _record_audit
from smartstock.orders import _allocate, _as_erpnext, _invalid, _shelves
from smartstock.receipt_rules import stock_identity
from smartstock.shipment_returns import inspection_quantities
from smartstock.stock_reads import LOCATION, PRODUCT, QUARANTINE

FAILED = "build_component_failed"
REPLACED = "build_component_replaced"


def conflict(message):
    return AccessError("work_order_state", 409, message)


def history(access, wo):
    events = frappe.get_all(
        AUDIT, {"company": access.company_id, "membership": wo.name, "action": ["in", [FAILED, REPLACED]]},
        ["action", "after"], order_by="creation asc, name asc",
    )
    return [(event.action, frappe.parse_json(event.after)) for event in events]


def parts(wo, events):
    """One row per source shelf and batch. Never infer a build's units from the shared WIP bin."""
    from smartstock.assembly import _entry

    lines, failures = [], []
    for name in _entry(wo.name, "Material Transfer for Manufacture"):
        for row in frappe.get_all("Stock Entry Detail", {"parent": name}, [
            "item_code", "s_warehouse", "qty", "serial_and_batch_bundle",
        ], order_by="idx asc"):
            for split in inspection_quantities(row):
                lines.append({"item_code": row.item_code, "source": row.s_warehouse,
                              "quantity": int(split["qty"]), "batch": split.get("batch_no"),
                              "serials": (split.get("serial_no") or "").splitlines()})
    for action, event in events:
        request = event["request"]
        if action == FAILED:
            remove_unit(lines, request["item_code"], request["serial"])
            failures.append({**request, "replacement_serial": None})
        else:
            failures[-1]["replacement_serial"] = request["serial"]
            lines.append({"item_code": request["item_code"], "source": event["source"], "quantity": 1,
                          "batch": event["batch"], "serials": [request["serial"]] if request["serial"] else []})
    return lines, failures


def remove_unit(lines, item, serial):
    for line in lines:
        if line["item_code"] != item:
            continue
        if serial and serial not in line["serials"]:
            continue
        if line["serials"] and not serial:
            raise _invalid("serial", "Select the serial picked for this build.")
        if serial:
            line["serials"].remove(serial)
        line["quantity"] -= 1
        if not line["quantity"]:
            lines.remove(line)
        return line["batch"]
    raise _invalid("item_code", "Choose a component and serial picked for this build.")


def skus(access, items):
    return {row.item: row.sku for row in frappe.get_all(
        PRODUCT, {"company": access.company_id, "item": ["in", list(items)]}, ["item", "sku"]
    )}


def view(access, wo, events=None):
    from smartstock.assembly import _view

    if wo.company != access.erpnext_company:
        raise AccessError("work_order_not_found", 404, "The Work Order was not found in this company.")
    events = history(access, wo) if events is None else events
    lines, failures = parts(wo, events)
    summary = {}
    for line in lines:
        item = line["item_code"]
        row = summary.setdefault(item, {"item_code": item, "quantity": 0, "serials": []})
        row["quantity"] += line["quantity"]
        row["serials"].extend(line["serials"])
    result = _view(wo)
    shortages = []
    if result["status"] == "picked" and events and events[-1][0] == FAILED:
        result["status"] = "paused"
        shortages.append({"item_code": failures[-1]["item_code"], "missing": 1})
    finished = finished_units(wo) if result["status"] == "completed" else []
    return {**result, "can_cancel": "manage_stock_counts" in access.capabilities,
            "skus": skus(access, [row.item_code for row in wo.required_items]),
            "finished_serials": [serial for serial, _batch in finished],
            "components": list(summary.values()), "failures": failures, "shortages": shortages}


def finished_units(wo):
    from smartstock.assembly import _entry

    units = []
    for name in _entry(wo.name, "Manufacture"):
        rows = frappe.get_all("Stock Entry Detail", {"parent": name, "item_code": wo.production_item,
                                                       "is_finished_item": 1}, ["qty", "serial_and_batch_bundle"])
        for row in rows:
            for split in inspection_quantities(row):
                units.extend((serial, split.get("batch_no")) for serial in (split.get("serial_no") or "").splitlines())
    return units


def transfer(access, wo, rows, purpose):
    if not rows:
        return None
    entry = frappe.get_doc({
        "doctype": "Stock Entry", "stock_entry_type": "Material Transfer", "company": access.erpnext_company,
        "remarks": f"SmartStock {purpose} of {wo.name} by {access.actor}", "items": rows,
    })
    entry.flags.ignore_permissions = True
    entry.insert()
    entry.submit()
    return entry.name


def tracked(serials, batch):
    if not serials and not batch:
        return {}
    return {"use_serial_batch_fields": 1, "serial_no": "\n".join(serials), "batch_no": batch}


def return_parts(access, wo, lines):
    return transfer(access, wo, [
        {"item_code": line["item_code"], "qty": line["quantity"], "s_warehouse": wo.wip_warehouse,
         "t_warehouse": line["source"], **tracked(line["serials"], line["batch"])}
        for line in lines
    ], "return")


def _replacement(access, item, serial):
    from erpnext.stock.doctype.stock_reservation_entry.stock_reservation_entry import (
        get_available_serial_nos_to_reserve,
    )

    shelves = _shelves(access.company_id)
    flags = frappe.get_cached_value("Item", item, ["has_serial_no", "has_batch_no"], as_dict=True)
    if bool(flags.has_serial_no) != bool(serial):
        raise _invalid("serial", "Supply a serial only for a serialized replacement.")
    if serial:
        warehouse = frappe.db.get_value("Serial No", {"item_code": item, "name": serial}, "warehouse")
        shelves = {warehouse: shelves[warehouse]} if warehouse in shelves else {}
    picks, missing = _allocate(item, 1, shelves, {})
    if missing:
        raise conflict("No available replacement on the selected shelves.")
    source = picks[0][0]
    batch = None
    if serial:
        available = {row[0]: row[2] if flags.has_batch_no else None
                     for row in get_available_serial_nos_to_reserve(item, source, bool(flags.has_batch_no)) or []}
        if serial not in available:
            raise conflict("The replacement serial is unavailable.")
        batch = available[serial]
    return source, batch


def _quarantine(access):
    from smartstock.assembly import _warehouse

    target = _warehouse(access.erpnext_company, QUARANTINE)
    if frappe.db.exists(LOCATION, {"erpnext_warehouse": target}) or not frappe.db.exists(
        "Warehouse", {"name": target, "company": access.erpnext_company, "is_group": 0, "disabled": 0},
    ):
        raise conflict("Quarantine must be active and separate from saleable stock.")
    return target


def reserve_parts(access, wo, lines):
    from smartstock.assembly import _reserve_for_work_order

    required = {row.item_code: row for row in wo.required_items}
    for line in lines:
        _reserve_for_work_order(access, wo, required[line["item_code"]], wo.wip_warehouse,
                                line["quantity"], line["serials"], line["batch"])


def verify_reserved(wo, lines, reservations):
    expected, actual = defaultdict(int), defaultdict(int)
    for line in lines:
        expected[line["item_code"]] += line["quantity"]
    for entry in reservations:
        if entry.warehouse != wo.wip_warehouse:
            raise conflict("A picked component is reserved outside the assembly warehouse.")
        actual[entry.item_code] += entry.reserved_qty
    if actual != expected:
        raise conflict("The assembly reservations no longer match the picked parts.")


def change_component(payload, action):
    """Move exactly one physical unit and replace only its SKU's WIP reservations under the company lock."""
    from smartstock.assembly import _order_lock, _reference, _reservations, _state

    fields = {"operation_reference", "item_code", "serial"}
    if action == FAILED:
        fields.add("reason")
    access, wo = _order_lock(payload, fields)
    ref = _reference(payload)
    item = payload.get("item_code")
    if not isinstance(item, str) or not item:
        raise _invalid("item_code", "Select a component.")
    serial = payload.get("serial", "")
    if serial != "":
        serial = stock_identity(serial, "serial")
    request = {"item_code": item, "serial": serial}
    if action == FAILED:
        reason = payload.get("reason")
        if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 500:
            raise _invalid("reason", "Describe the failure in 1 to 500 characters.")
        request["reason"] = reason.strip()

    events = history(access, wo)
    for prior, event in events:
        if event["reference"] == ref:
            if prior != action or event["request"] != request:
                raise conflict("This operation reference was already used for a different request.")
            return view(access, wo, events)
    if _state(wo) != "picked":
        raise conflict("Only an in-progress build accepts component changes.")
    pending = bool(events and events[-1][0] == FAILED)
    if pending != (action == REPLACED):
        raise conflict("Resolve the pending failure before reporting another, and replace only a failed unit.")
    lines, failures = parts(wo, events)
    lines = [line for line in lines if line["item_code"] == item]
    reservations = [entry for entry in _reservations(wo) if entry.item_code == item]
    verify_reserved(wo, lines, reservations)
    if action == FAILED:
        batch = remove_unit(lines, item, serial)
        source, target = wo.wip_warehouse, _quarantine(access)
    else:
        if item != failures[-1]["item_code"]:
            raise _invalid("item_code", "The replacement must match the failed component.")
        source, batch = _replacement(access, item, serial)
        target = wo.wip_warehouse
        lines.append({"item_code": item, "source": source, "quantity": 1, "batch": batch,
                      "serials": [serial] if serial else []})
    with _as_erpnext():
        for entry in reservations:
            frappe.get_doc("Stock Reservation Entry", entry.name).cancel()
        stock_entry = transfer(access, wo, [{
            "item_code": item, "qty": 1, "s_warehouse": source, "t_warehouse": target,
            **tracked([serial] if serial else [], batch),
        }], action)
        reserve_parts(access, wo, lines)
    event = {"request": request, "reference": ref, "stock_entry": stock_entry, "source": source, "batch": batch}
    _record_audit(access.company_id, wo.name, wo.name, access.actor, action, {}, event)
    return view(access, wo, [*events, (action, event)])


def bind_serials(entry, lines):
    """Manufacture must consume this build's serials, even when several builds share WIP."""
    units = defaultdict(list)
    for line in lines:
        units[line["item_code"]].extend(line["serials"])
    for row in entry.items:
        if row.is_finished_item and not row.serial_and_batch_bundle and not row.serial_no:
            flags = frappe.get_cached_value("Item", row.item_code, ["has_serial_no", "serial_no_series"], as_dict=True)
            if flags.has_serial_no and not flags.serial_no_series:
                row.update(tracked([f"PC-{uuid4()}" for _ in range(int(row.qty))], row.batch_no))
        if not row.s_warehouse or not units[row.item_code]:
            continue
        serials = units[row.item_code][:int(row.qty)]
        del units[row.item_code][:int(row.qty)]
        if len(serials) != row.qty:
            raise conflict("The serialized components do not match the manufacturing entry.")
        row.serial_and_batch_bundle = None
        row.update(tracked(serials, None))
    if any(units.values()):
        raise conflict("The manufacturing entry does not consume every picked serial.")
