"""Reconcile component swaps against the original ERPNext transfer and the audit trail."""

from collections import defaultdict
from hashlib import sha256
from json import dumps

import frappe

from smartstock.access import AccessError
from smartstock.assembly_posting import posting
from smartstock.members import AUDIT, _record_audit
from smartstock.orders import _allocate, _invalid, _shelves
from smartstock.receipt_rules import stock_identity
from smartstock.shipment_returns import split_batches
from smartstock.stock_reads import LOCATION, PRODUCT, QUARANTINE

FAILED = "build_component_failed"
REPLACED = "build_component_replaced"


def conflict(message):
    return AccessError("work_order_state", 409, message)


def histories(access, names):
    grouped = defaultdict(list)
    for event in frappe.get_all(
        AUDIT, {"company": access.company_id, "membership": ["in", names], "action": ["in", [FAILED, REPLACED]]},
        ["membership", "action", "after"], order_by="creation asc, name asc",
    ):
        grouped[event.membership].append((event.action, frappe.parse_json(event.after)))
    return grouped


def history(access, wo):
    return histories(access, [wo.name])[wo.name]


def movements(names, purposes):
    """Load a page of submitted movements and their serials in three bounded queries."""
    entries = frappe.get_all("Stock Entry", {"work_order": ["in", names], "docstatus": 1,
                             "purpose": ["in", purposes]}, ["name", "work_order", "purpose"],
                             order_by="creation asc, name asc")
    grouped = defaultdict(list)
    if not entries:
        return grouped
    details = defaultdict(list)
    bundles = set()
    for row in frappe.get_all("Stock Entry Detail", {"parent": ["in", [e.name for e in entries]],
                              "parenttype": "Stock Entry", "parentfield": "items"},
                              ["parent", "item_code", "s_warehouse", "qty", "serial_and_batch_bundle",
                               "is_finished_item"], order_by="parent asc, idx asc"):
        if row.serial_and_batch_bundle:
            bundles.add(row.serial_and_batch_bundle)
        details[row.parent].append(row)
    units = defaultdict(list)
    if bundles:
        for unit in frappe.get_all("Serial and Batch Entry", {"parent": ["in", list(bundles)],
                                   "parenttype": "Serial and Batch Bundle", "parentfield": "entries"},
                                   ["parent", "serial_no", "batch_no", "qty"], order_by="parent asc, idx asc"):
            units[unit.parent].append(unit)
    for entry in entries:
        for row in details[entry.name]:
            if entry.purpose == "Manufacture" and not row.is_finished_item:
                continue
            bundle = row.serial_and_batch_bundle
            for split in split_batches(units[bundle]) if bundle else [{"qty": abs(row.qty)}]:
                grouped[entry.work_order, entry.purpose].append({
                    "item_code": row.item_code, "source": row.s_warehouse, "quantity": int(split["qty"]),
                    "batch": split.get("batch_no"), "serials": (split.get("serial_no") or "").splitlines(),
                })
    return grouped


TRANSFER = "Material Transfer for Manufacture"


def replacement_line(request, source, batch):
    return {"item_code": request["item_code"], "source": source, "quantity": 1, "batch": batch,
            "serials": [request["serial"]] if request["serial"] else []}


def return_revision(work_order, lines):
    """Identify the exact return manifest, including source shelf and tracked identity."""
    rows = sorted(dumps([
        line["item_code"], line["source"], line["quantity"], line["batch"], sorted(line["serials"]),
    ], ensure_ascii=False, separators=(",", ":")) for line in lines)
    return sha256(dumps([work_order, rows], ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def parts(wo, events):
    """One row per source shelf and batch. Never infer a build's units from the shared WIP bin."""
    return replay(movements([wo.name], [TRANSFER])[wo.name, TRANSFER], events)


def replay(lines, events):
    failures = []
    for action, event in events:
        request = event["request"]
        if action == FAILED:
            remove_unit(lines, request["item_code"], request["serial"])
            failures.append({**request, "replacement_serial": None})
        else:
            failures[-1]["replacement_serial"] = request["serial"]
            lines.append(replacement_line(request, event["source"], event["batch"]))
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


def for_orders(access, names):
    if not names:
        return {}
    orders = frappe.get_all("Work Order", {"company": access.erpnext_company, "name": ["in", names]},
                            ["name", "company", "description", "docstatus", "qty", "produced_qty",
                             "material_transferred_for_manufacturing", "production_item"])
    if len(orders) != len(set(names)):
        raise AccessError("work_order_not_found", 404, "The Work Order was not found in this company.")
    required = defaultdict(list)
    for row in frappe.get_all("Work Order Item", {"parent": ["in", names], "parenttype": "Work Order",
                              "parentfield": "required_items"}, ["parent", "item_code"]):
        required[row.parent].append(row.item_code)
    codes = skus(access, {item for items in required.values() for item in items} | {wo.production_item for wo in orders})
    events = histories(access, names)
    moves = movements(names, [TRANSFER, "Manufacture"])
    from smartstock.assembly import _state

    released = [wo.name for wo in orders if _state(wo) == "released"]
    reserved = defaultdict(list)
    required_parts = defaultdict(dict)
    if released:
        entries = frappe.get_all("Stock Reservation Entry", {"voucher_type": "Work Order",
                                 "voucher_no": ["in", released], "docstatus": 1},
                                 ["name", "voucher_no", "item_code", "reserved_qty"], order_by="creation asc, name asc")
        serials = reservation_units(entries)
        for entry in entries:
            scans = [serial for serial, _ in serials[entry.name]]
            reserved[entry.voucher_no].extend(scans)
            part = required_parts[entry.voucher_no].setdefault(entry.item_code, {
                "sku": codes.get(entry.item_code, entry.item_code), "quantity": 0, "serials": []})
            part["quantity"] += int(entry.reserved_qty)
            part["serials"].extend(scans)
    return {wo.name: summary_view(access, wo, events[wo.name], moves,
                                  {i: codes[i] for i in [*required[wo.name], wo.production_item] if i in codes}, reserved[wo.name])
                      | ({"required_parts": list(required_parts[wo.name].values())} if wo.name in required_parts else {})
            for wo in orders}


def reservation_units(entries):
    units = defaultdict(list)
    if entries:
        for row in frappe.get_all("Serial and Batch Entry", {
            "parent": ["in", [e.name for e in entries]], "parenttype": "Stock Reservation Entry",
            "parentfield": "sb_entries",
        }, ["parent", "serial_no", "batch_no"], order_by="parent asc, idx asc"):
            if row.serial_no:
                units[row.parent].append((row.serial_no, row.batch_no))
    return units


def view(access, wo, events=None):
    events = history(access, wo) if events is None else events
    moves = movements([wo.name], [TRANSFER, "Manufacture"])
    return summary_view(access, wo, events, moves, skus(access, [wo.production_item, *(r.item_code for r in wo.required_items)]), [])


def summary_view(access, wo, events, moves, codes, reserved):
    from smartstock.assembly import _view

    lines, failures = replay(moves[wo.name, TRANSFER], events)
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
    if result["status"] == "paused":
        result["replacement"] = events[-1][1].get("replacement")
    finished = finished_units(wo, moves) if result["status"] == "completed" else []
    revision = {"return_revision": return_revision(wo.name, lines)} if result["status"] == "return_pending" else {}
    return {**result, **revision, "can_cancel": "manage_stock_counts" in access.capabilities,
            "skus": codes, "reserved_serials": reserved,
            "finished_sku": codes.get(wo.production_item, wo.production_item),
            "finished_serials": [serial for serial, _batch in finished],
            "components": list(summary.values()), "failures": failures, "shortages": shortages}


def finished_units(wo, moves=None):
    if moves is None:
        moves = movements([wo.name], ["Manufacture"])
    return [(serial, line["batch"]) for line in moves[wo.name, "Manufacture"]
            if line["item_code"] == wo.production_item for serial in line["serials"]]


def transfer(access, wo, rows, purpose):
    if not rows:
        return None
    entry = frappe.get_doc({
        "doctype": "Stock Entry", "stock_entry_type": "Material Transfer", "company": access.erpnext_company,
        "remarks": f"SmartStock {purpose} of {wo.name} by {access.actor}", "items": rows,
    })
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


def available_serials(item, warehouse):
    from erpnext.stock.doctype.stock_reservation_entry.stock_reservation_entry import (
        get_available_serial_nos_to_reserve,
    )

    has_batch = bool(frappe.get_cached_value("Item", item, "has_batch_no"))
    return {row[0]: row[2] if has_batch else None
            for row in get_available_serial_nos_to_reserve(item, warehouse, has_batch) or []}


def _replacement(access, item, serial):
    shelves = _shelves(access.company_id)
    if bool(frappe.get_cached_value("Item", item, "has_serial_no")) != bool(serial):
        raise _invalid("serial", "Supply a serial only for a serialized replacement.")
    if serial:
        warehouse = frappe.db.get_value("Serial No", {"item_code": item, "name": serial}, "warehouse")
        shelves = {warehouse: shelves[warehouse]} if warehouse in shelves else {}
    from smartstock.assembly import ASSEMBLY_COUNT_GUARD_PROFILE, _count_scope_product
    from smartstock.blind_count_discrepancies import rehearsal_movement_guard_enabled

    if rehearsal_movement_guard_enabled(access.company_id, ASSEMBLY_COUNT_GUARD_PROFILE):
        from smartstock.blind_count_allocation import available_reservation_shelves

        product = _count_scope_product(access.company_id, item)
        shelves = available_reservation_shelves(access.company_id, product, shelves)
    picks, missing = _allocate(item, 1, shelves, {})
    if missing:
        raise conflict("No available replacement on the selected shelves.")
    source = picks[0][0]
    batch = None
    if serial:
        available = available_serials(item, source)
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


def hold_replacement(access, wo, item):
    from smartstock.assembly import _reserve_shelf, _reservations, ASSEMBLY_COUNT_GUARD_PROFILE, _count_scope_product
    from smartstock.blind_count_discrepancies import rehearsal_movement_guard_enabled
    from smartstock.orders import _as_erpnext

    shelves = _shelves(access.company_id)
    if rehearsal_movement_guard_enabled(access.company_id, ASSEMBLY_COUNT_GUARD_PROFILE):
        from smartstock.blind_count_allocation import available_reservation_shelves

        shelves = available_reservation_shelves(access.company_id, _count_scope_product(access.company_id, item), shelves)
    picks, missing = _allocate(item, 1, shelves, {})
    if missing:
        return None
    warehouse = picks[0][0]
    if frappe.get_cached_value("Item", item, "has_serial_no") and not available_serials(item, warehouse):
        return None
    required = next(r for r in wo.required_items if r.item_code == item)
    with _as_erpnext():
        _reserve_shelf(access, wo, required, warehouse, 1)
    held, = [r for r in _reservations(wo) if r.item_code == item and r.warehouse == warehouse]
    units = reservation_units([held])[held.name]
    return {"shelf": shelves[warehouse]["code"], "serial": units[0][0] if units else "", "reservation": held.name}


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
    inspecting = _state(wo) == "return_pending" and action == FAILED
    if inspecting:
        from smartstock.assembly import _require_supervisor

        _require_supervisor(access)
    elif _state(wo) != "picked":
        raise conflict("Only an in-progress build accepts component changes.")
    pending = bool(events and events[-1][0] == FAILED)
    if not inspecting and pending != (action == REPLACED):
        raise conflict("Resolve the pending failure before reporting another, and replace only a failed unit.")
    lines, failures = parts(wo, events)
    lines = [line for line in lines if line["item_code"] == item]
    reservations = [entry for entry in _reservations(wo) if entry.item_code == item]
    held = [r for r in reservations if r.warehouse != wo.wip_warehouse]
    reservations = [r for r in reservations if r.warehouse == wo.wip_warehouse]
    verify_reserved(wo, lines, reservations)
    if action == FAILED:
        batch = remove_unit(lines, item, serial)
        source, target = wo.wip_warehouse, _quarantine(access)
    else:
        if item != failures[-1]["item_code"]:
            raise _invalid("item_code", "The replacement must match the failed component.")
        expected = events[-1][1].get("replacement")
        if expected:
            from smartstock.orders import _as_erpnext
            from smartstock.assembly import _check_component_shelves

            units = reservation_units(held)[held[0].name] if held else []
            if (len(held) != 1 or held[0].name != expected["reservation"] or expected["serial"] != serial
                    or [s for s, _ in units] != ([serial] if serial else [])):
                raise conflict("Scan the reserved replacement.")
            try:
                _check_component_shelves(access, [(held[0].warehouse, item)])
            except AccessError as error:
                if error.code == "count_discrepancy_pending":
                    raise conflict("The reserved replacement is unavailable pending a shelf count review.") from error
                raise
            with _as_erpnext():
                frappe.get_doc("Stock Reservation Entry", held[0].name).cancel()
            source = held[0].warehouse
            batch = units[0][1] if units else None
        else:
            source, batch = _replacement(access, item, serial)
        target = wo.wip_warehouse
        lines.append(replacement_line(request, source, batch))
    with posting(wo):
        for entry in reservations:
            frappe.get_doc("Stock Reservation Entry", entry.name).cancel()
        stock_entry = transfer(access, wo, [{
            "item_code": item, "qty": 1, "s_warehouse": source, "t_warehouse": target,
            **tracked([serial] if serial else [], batch),
        }], action)
        reserve_parts(access, wo, lines)
    event = {"request": request, "reference": ref, "stock_entry": stock_entry, "source": source, "batch": batch}
    if action == FAILED and not inspecting:
        event["replacement"] = hold_replacement(access, wo, item)
    _record_audit(access.company_id, wo.name, wo.name, access.actor, action, {}, event)
    return view(access, wo, [*events, (action, event)])


def bind_serials(entry, lines):
    """Manufacture must consume this build's serials, even when several builds share WIP."""
    units = defaultdict(list)
    for line in lines:
        units[line["item_code"]].extend(line["serials"])
    for row in entry.items:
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
