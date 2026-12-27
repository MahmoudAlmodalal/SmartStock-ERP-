"""Assembly to order: release a Work Order and reserve its BOM components in one transaction."""

from math import isclose
from typing import Any

import frappe

from smartstock import assembly_parts, assembly_posting, pick_serials, pc_builds
from smartstock.access import COMPANY, AccessError, public_uuid
from smartstock.blind_count_discrepancies import rehearsal_movement_guard_enabled
from smartstock.catalog import PRODUCT
from smartstock.members import _record_audit
from smartstock.orders import (
    ORDER,
    _allocate,
    _as_erpnext,
    _invalid,
    _locked_order,
    _manager,
    _shelves,
    require_marketplace_clearance,
)
from smartstock.receipt_rules import serial_numbers, stock_identity

ASSEMBLY_NAME = "SmartStock Assembly"
MAX_BUILD = 9999
ASSEMBLY_COUNT_GUARD_PROFILE = "smartstock_blind_count_assembly_guard"


def _count_scope_product(company_id: str, item: str) -> str:
    product_id = frappe.db.get_value(PRODUCT, {"company": company_id, "item": item}, "name")
    if not product_id:
        raise _invalid("bom", "A component does not have a SmartStock product mapping for count protection.")
    return product_id


def _warehouse(erp_company: str, title: str) -> str:
    abbr = frappe.db.get_value("Company", erp_company, "abbr")
    name = f"{title} - {abbr}"
    if frappe.db.get_value("Warehouse", name, "name", for_update=True):
        return name
    parent = frappe.db.get_value("Warehouse", {"company": erp_company, "is_group": 1, "parent_warehouse": ["is", "not set"]})
    doc = frappe.get_doc({"doctype": "Warehouse", "company": erp_company, "warehouse_name": title, "parent_warehouse": parent, "is_group": 0, "disabled": 0})
    doc.flags.ignore_permissions = True
    return doc.insert().name


def _approved_bom(erp_company: str, bom_name: Any) -> Any:
    if not isinstance(bom_name, str) or not bom_name:
        raise _invalid("bom", "Send the approved bill of materials.")
    bom = frappe.db.get_value("BOM", bom_name, ["name", "item", "company", "docstatus", "is_active"], as_dict=True)
    if not bom or bom.company != erp_company or bom.docstatus != 1 or not bom.is_active:
        raise AccessError("bom_not_approved", 409, "Use an active, submitted bill of materials of this company.")
    return bom


def release_build(payload: dict[str, Any]) -> dict[str, Any]:
    """Create and submit the Work Order and reserve every component, or reserve nothing and report the shortage."""
    unknown = sorted(set(payload) - {"company_id", "bom", "quantity"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = _manager(public_uuid(payload.get("company_id"), "company_id"))
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    return _release(access, payload.get("bom"), payload.get("quantity"))


def _check_traceability(wo):
    if wo.qty > 1 and frappe.db.exists("Item", {
        "name": ["in", [wo.production_item, *(row.item_code for row in wo.required_items)]], "has_serial_no": 1,
    }):
        raise _invalid("quantity", "Use one finished unit per Work Order for serialized builds.")


def _release(access, bom_name: Any, quantity: Any, planned_start=None) -> dict[str, Any]:
    if isinstance(quantity, bool) or not isinstance(quantity, int) or not 1 <= quantity <= MAX_BUILD:
        raise _invalid("quantity", f"Use a whole number from 1 to {MAX_BUILD}.")
    if not frappe.get_single_value("Stock Settings", "enable_stock_reservation"):
        raise AccessError("reservation_disabled", 409, "Stock reservation is switched off on this site.")
    bom = _approved_bom(access.erpnext_company, bom_name)
    multi_level = bool(frappe.db.exists("BOM Item", {"parent": bom.name, "bom_no": ["is", "set"]}))
    wo = frappe.get_doc({
        "doctype": "Work Order", "company": access.erpnext_company, "production_item": bom.item,
        "bom_no": bom.name, "qty": quantity, "skip_transfer": 0, "use_multi_level_bom": int(multi_level),
    })
    with _as_erpnext():
        if planned_start:
            wo.planned_start_date = planned_start
            wo.set_work_order_operations()
        wo.set_required_items()
    if not wo.required_items:
        raise AccessError("bom_not_approved", 409, "The bill of materials has no stock components to reserve.")
    _check_traceability(wo)
    shelves = _shelves(access.company_id)
    guarded = rehearsal_movement_guard_enabled(access.company_id, ASSEMBLY_COUNT_GUARD_PROFILE)
    eligible_by_item = {}
    plan, shortages, taken = [], [], {}
    for component in wo.required_items:
        required = float(component.required_qty)
        needed = round(required)
        if needed < 1 or not isclose(required, needed, rel_tol=0, abs_tol=1e-8):
            raise _invalid("bom", "Assembly reservations require whole quantities in the stock unit.")
        eligible = shelves
        if guarded:
            from smartstock.blind_count_allocation import available_reservation_shelves

            if component.item_code not in eligible_by_item:
                product_id = _count_scope_product(access.company_id, component.item_code)
                eligible_by_item[component.item_code] = available_reservation_shelves(access.company_id, product_id, shelves)
            eligible = eligible_by_item[component.item_code]
        picks, missing = _allocate(component.item_code, needed, eligible, taken)
        if missing and len(eligible) < len(shelves):
            _, unrestricted_missing = _allocate(component.item_code, needed, shelves, taken)
            if not unrestricted_missing:
                raise AccessError("count_reservation_blocked", 409, "Count protection leaves too few components. No build was released.")
        for warehouse, qty in picks:
            taken[(component.item_code, warehouse)] = taken.get((component.item_code, warehouse), 0) + qty
        plan.append((component.item_code, needed, picks))
        if missing:
            shortages.append({"item_code": component.item_code, "missing": missing})
    if shortages:
        return {"bom_item": bom.item, "work_order": None, "status": "awaiting_stock", "shortages": shortages, "reservations": []}
    from smartstock.picking import _staging

    wo.wip_warehouse = _warehouse(access.erpnext_company, ASSEMBLY_NAME)
    wo.fg_warehouse = _staging(access.erpnext_company)
    with _as_erpnext():
        wo.flags.ignore_permissions = True
        for row, (_, _, picks) in zip(wo.required_items, plan, strict=True):
            row.source_warehouse = picks[0][0]
        wo.insert()
        wo.submit()
        wo.reload()
        expected = [(item, needed) for item, needed, _ in plan]
        if [(row.item_code, round(row.required_qty)) for row in wo.required_items] != expected:
            raise AccessError("reservation_failed", 409, "ERPNext changed the component requirements after planning the build.")
        reserved = []
        for row, (item, _, picks) in zip(wo.required_items, plan, strict=True):
            for warehouse, qty in picks:
                _reserve_shelf(access, wo, row, warehouse, qty)
                reserved.append({"item_code": item, "warehouse": warehouse, "quantity": qty})
    _record_audit(access.company_id, wo.name, wo.name, access.actor, "build_released", {}, {"work_order": wo.name, "quantity": quantity})
    return {"bom_item": bom.item, "work_order": wo.name, "status": "released", "shortages": [], "reservations": reserved}


def _reserve_shelf(access, wo, row, warehouse, qty):
    from collections import defaultdict

    item = row.item_code
    if not frappe.get_cached_value("Item", item, "has_serial_no"):
        return _reserve_for_work_order(access, wo, row, warehouse, qty)
    available = assembly_parts.available_serials(item, warehouse)
    if len(available) < qty:
        raise assembly_parts.conflict("Insufficient available serials for the build.")
    batches = defaultdict(list)
    for serial, batch in list(available.items())[:qty]:
        batches[batch].append(serial)
    for batch, serials in batches.items():
        _reserve_for_work_order(access, wo, row, warehouse, len(serials), serials, batch)


def _reserve_for_work_order(access, wo, row, warehouse: str, quantity: int, serials=(), batch=None) -> None:
    sre = frappe.new_doc("Stock Reservation Entry")
    sre.item_code = row.item_code
    sre.warehouse = warehouse
    sre.voucher_type = "Work Order"
    sre.voucher_no = wo.name
    sre.voucher_detail_no = row.name
    sre.voucher_qty = row.required_qty
    sre.reserved_qty = quantity
    sre.available_qty = frappe.db.get_value("Bin", {"item_code": row.item_code, "warehouse": warehouse}, "actual_qty")
    sre.company = access.erpnext_company
    sre.stock_uom = frappe.db.get_value("Item", row.item_code, "stock_uom")
    sre.reservation_based_on = "Serial and Batch" if serials else "Qty"
    if serials:
        sre.has_serial_no = 1
        sre.has_batch_no = int(bool(batch))
        for serial in serials:
            sre.append("sb_entries", {"serial_no": serial, "batch_no": batch, "qty": 1, "warehouse": warehouse})
    sre.save()
    sre.submit()


RETURN_MARK = "SmartStock: return pending"
RETURNED_MARK = "SmartStock: returned"


def _order_lock(payload: dict[str, Any], extra: set[str]):
    unknown = sorted(set(payload) - {"company_id", "work_order"} - extra)
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = pc_builds.authorized(payload.get("company_id"), "assemble_pc")
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    name = payload.get("work_order")
    row = frappe.db.get_value("Work Order", {"name": name if isinstance(name, str) else "", "company": access.erpnext_company}, ["name", "docstatus"], for_update=True, as_dict=True)
    if not row:
        raise AccessError("work_order_not_found", 404, "The Work Order was not found in this company.")
    if "manage_orders" not in access.capabilities and not frappe.db.exists(
        ORDER, {"company": access.company_id, "work_order": row.name, "pc_configuration": ["is", "set"]}):
        raise AccessError("permission_denied", 403, "Only configured PC orders can be assembled.")
    return access, frappe.get_doc("Work Order", row.name)


def _reference(payload: dict[str, Any]) -> str:
    ref = payload.get("operation_reference")
    if not isinstance(ref, str) or not 1 <= len(ref.strip()) <= 100:
        raise _invalid("operation_reference", "Send a reference of 1 to 100 characters.")
    return ref.strip()


def _state(wo) -> str:
    if wo.docstatus == 2 or wo.description == RETURNED_MARK:
        return "cancelled"
    if wo.description == RETURN_MARK:
        return "return_pending"
    if wo.produced_qty >= wo.qty:
        return "completed"
    if wo.material_transferred_for_manufacturing >= wo.qty:
        return "picked"
    return "released"


def _reservations(wo) -> list:
    return frappe.get_all(
        "Stock Reservation Entry",
        {"voucher_type": "Work Order", "voucher_no": wo.name, "docstatus": 1},
        ["name", "warehouse", "item_code", "reserved_qty", "voucher_detail_no"],
        order_by="creation asc, name asc",
    )


def _entry(wo_name: str, purpose: str, reference: str | None = None):
    filters = {"work_order": wo_name, "docstatus": 1, "purpose": purpose}
    if reference:
        filters["remarks"] = ["like", f"%[{reference}]%"]
    return frappe.get_all("Stock Entry", filters, pluck="name", order_by="creation asc")


def _view(wo) -> dict[str, Any]:
    return {"work_order": wo.name, "status": _state(wo), "quantity": int(wo.qty), "produced": int(wo.produced_qty)}


def _check_component_shelves(access, components):
    if rehearsal_movement_guard_enabled(access.company_id, ASSEMBLY_COUNT_GUARD_PROFILE):
        from smartstock.blind_count_receipt_guard import require_stock_scope_clear

        shelves = _shelves(access.company_id)
        scopes = set()
        for warehouse, item in components:
            shelf = shelves.get(warehouse)
            if not shelf:
                raise _invalid("work_order", "A reserved component does not have a mapped shelf for count protection.")
            scopes.add((shelf["location_id"], _count_scope_product(access.company_id, item)))
        for location_id, product_id in sorted(scopes):
            require_stock_scope_clear(access.company_id, location_id, product_id)


def pick_build(payload: dict[str, Any]) -> dict[str, Any]:
    """Move the reserved components to the assembly warehouse and keep them reserved there."""
    access, wo = _order_lock(payload, {"operation_reference", "serial_numbers"})
    ref = _reference(payload)
    state = _state(wo)
    if state == "picked":
        return assembly_parts.view(access, wo)
    if state != "released":
        raise AccessError("work_order_state", 409, f"A {state.replace('_', ' ')} build cannot be picked.")
    _check_traceability(wo)
    from erpnext.manufacturing.doctype.work_order.work_order import make_stock_entry

    wip = wo.wip_warehouse
    entries = _reservations(wo)
    if not entries:
        raise AccessError("reservation_failed", 409, "The build has no reservations to pick.")
    _check_component_shelves(access, ((e.warehouse, e.item_code) for e in entries))
    reserved_units = assembly_parts.reservation_units(entries)
    for entry in entries:
        if (frappe.get_cached_value("Item", entry.item_code, "has_serial_no")
                and len(reserved_units[entry.name]) != entry.reserved_qty):
            raise assembly_parts.conflict("The serialized reservation is incomplete. Release a new build.")
    expected = sorted(serial for units in reserved_units.values() for serial, _ in units)
    scans = payload.get("serial_numbers", [])
    if (serial_numbers(scans) if scans != [] else []) != expected:
        raise _invalid("serial_numbers", "Scan exactly the serials reserved for this build.")
    with _as_erpnext():
        draft = frappe.get_doc(make_stock_entry(wo.name, "Material Transfer for Manufacture", wo.qty))
        template = {r.item_code: r for r in draft.items}
        for e in entries:
            frappe.get_doc("Stock Reservation Entry", e.name).cancel()
        draft.items = []
        for e in entries:
            base = template[e.item_code].as_dict()
            for k in ("name", "idx", "parent", "creation", "modified"):
                base.pop(k, None)
            base.update({"qty": e.reserved_qty, "transfer_qty": e.reserved_qty, "uom": base["stock_uom"],
                         "conversion_factor": 1, "s_warehouse": e.warehouse, "t_warehouse": wip})
            for split in pick_serials.transfer_rows(e.item_code, e.reserved_qty, e.warehouse, wip, reserved_units[e.name]):
                draft.append("items", {**base, **split, "transfer_qty": split["qty"]})
        draft.remarks = f"SmartStock pick of {wo.name} [{ref}] by {access.actor}"
        draft.flags.ignore_permissions = True
        draft.insert()
        draft.submit()
        wo.reload()
        lines, _ = assembly_parts.parts(wo, [])
        assembly_parts.reserve_parts(access, wo, lines)
    _record_audit(access.company_id, wo.name, wo.name, access.actor, "build_picked", {}, {"stock_entry": draft.name, "reference": ref})
    return _view(wo)


def completion_options(company_id, work_order):
    access = pc_builds.authorized(company_id, "assemble_pc")
    if "manage_orders" not in access.capabilities and not frappe.db.exists(
        ORDER, {"company": access.company_id, "work_order": work_order, "pc_configuration": ["is", "set"]}):
        raise AccessError("permission_denied", 403, "Only configured PC orders can be assembled.")
    wo = frappe.db.get_value("Work Order", {"name": work_order, "company": access.erpnext_company},
                            ["name", "qty", "production_item"], as_dict=True)
    if not wo:
        raise AccessError("work_order_not_found", 404, "The Work Order was not found in this company.")
    item = frappe.db.get_value("Item", wo.production_item, ["has_serial_no", "has_batch_no"], as_dict=True)
    if not item:
        raise AccessError("work_order_state", 409, "The finished item is unavailable.")
    return {"serial_mode": "none" if not item.has_serial_no else
            ("serial" if wo.qty == 1 and not item.has_batch_no else "unsupported")}


def complete_build(payload: dict[str, Any]) -> dict[str, Any]:
    """Consume the staged components once and record the finished unit."""
    from smartstock.assembly_inspections import _manufactured_serials
    from erpnext.manufacturing.doctype.work_order.work_order import make_stock_entry

    access, wo = _order_lock(payload, {"operation_reference", "device_serial"})
    ref = _reference(payload)
    state = _state(wo)
    serial = stock_identity(payload["device_serial"], "device_serial") if "device_serial" in payload else None
    if state == "completed":
        entry = (_entry(wo.name, "Manufacture") or [None])[0]
        native = _manufactured_serials(access.erpnext_company, wo.name, entry, for_update=True) if entry else []
        if serial and native != [serial]:
            raise AccessError("idempotency_conflict", 409, "This build was completed with a different finished serial.")
        return {**_view(wo), "stock_entry": entry, **({"device_serial": native[0]} if len(native) == 1 else {})}
    if state != "picked":
        raise AccessError("work_order_state", 409, "Only a picked build can be completed.")

    events = assembly_parts.history(access, wo)
    if events and events[-1][0] == assembly_parts.FAILED:
        raise assembly_parts.conflict("Replace the quarantined component before completing the build.")
    lines, _ = assembly_parts.parts(wo, events)
    reservations = _reservations(wo)
    assembly_parts.verify_reserved(wo, lines, reservations)
    _check_traceability(wo)

    item = frappe.db.get_value("Item", wo.production_item, ["has_serial_no", "has_batch_no"], as_dict=True)
    if item.has_serial_no:
        if wo.qty != 1 or item.has_batch_no:
            raise _invalid("device_serial", "Scanned completion currently supports one serial-tracked finished unit without a batch.")
        if not serial:
            raise _invalid("device_serial", "Scan the finished unit's serial before completing the build.")
        if frappe.db.exists("Serial No", serial):
            raise _invalid("device_serial", "This serial is already registered.")
    elif serial:
        raise _invalid("device_serial", "The finished item is not configured for serial tracking.")

    frappe.db.savepoint("smartstock_complete_build")
    try:
        with _as_erpnext():
            for e in reservations:
                frappe.get_doc("Stock Reservation Entry", e.name).cancel()
            entry = frappe.get_doc(make_stock_entry(wo.name, "Manufacture", wo.qty))
            assembly_parts.bind_serials(entry, lines)
            if serial:
                output = [row for row in entry.items if row.is_finished_item and row.item_code == wo.production_item and row.t_warehouse == wo.fg_warehouse]
                if len(output) != 1 or output[0].qty != 1:
                    raise AccessError("work_order_state", 409, "The finished Stock Entry does not contain the one expected unit.")
                output[0].update({"serial_no": serial, "use_serial_batch_fields": 1})
            entry.remarks = f"SmartStock completion of {wo.name} [{ref}] by {access.actor}"
            entry.flags.ignore_permissions = True
            entry.insert()
            entry.submit()
            wo.reload()
        if serial and _manufactured_serials(access.erpnext_company, wo.name, entry.name, for_update=True) != [serial]:
            raise AccessError("work_order_state", 409, "ERPNext did not post the scanned finished serial.")
        if serial:
            from smartstock.inventory_trace import _original_assembly

            actual = _original_assembly(access, wo.production_item, serial)
            if not actual or sorted(s for c in actual["components"] for s in c["serial_numbers"]) != sorted(
                    s for c in lines for s in c["serials"]):
                raise assembly_parts.conflict("Installed serials differ from the manufacturing ledger.")
        result = {"stock_entry": entry.name, **({"device_serial": serial} if serial else {})}
        _record_audit(access.company_id, wo.name, wo.name, access.actor, "build_completed", {}, {**result, "reference": ref})
        _allocate_finished(access, wo, serial=serial)
    except Exception:
        frappe.db.rollback(save_point="smartstock_complete_build")
        raise
    return {**_view(wo), **result}


def cancel_build(payload: dict[str, Any]) -> dict[str, Any]:
    """Before picking, free the reservations. After picking, the parts stay unavailable until the return is confirmed."""
    access, wo = _order_lock(payload, set())
    _require_supervisor(access)
    state = _state(wo)
    if state in ("cancelled", "return_pending"):
        return _view(wo)
    if state == "completed":
        raise AccessError("work_order_state", 409, "A completed build is not cancelled. Release the finished unit instead.")
    if state == "picked":
        # Keep the spare reserved until the inspected return clears count protection.
        frappe.db.set_value("Work Order", wo.name, "description", RETURN_MARK)
        wo.reload()
        _record_audit(access.company_id, wo.name, wo.name, access.actor, "build_return_requested", {}, {})
        return _view(wo)
    with _as_erpnext():
        for e in _reservations(wo):
            frappe.get_doc("Stock Reservation Entry", e.name).cancel()
        wo.flags.ignore_permissions = True
        wo.cancel()
    _cancel_linked_order(access, wo)
    _record_audit(access.company_id, wo.name, wo.name, access.actor, "build_cancelled", {}, {})
    return _view(wo)


def _require_supervisor(access):
    if "manage_stock_counts" not in access.capabilities:
        raise AccessError("permission_denied", 403, "Only an inventory supervisor may reverse a build.")


def _cancel_linked_order(access, wo):
    order = frappe.db.get_value(ORDER, {"company": access.company_id, "work_order": wo.name, "status": "assembling"})
    if order:
        frappe.db.set_value(ORDER, order, "status", "cancelled")
        _record_audit(access.company_id, order, wo.name, access.actor, "order_cancelled",
                      {"status": "assembling"}, {"status": "cancelled", "work_order": wo.name})


def confirm_build_return(payload: dict[str, Any]) -> dict[str, Any]:
    """Put the components back on their shelves, then close the Work Order."""
    access, wo = _order_lock(payload, {"inspected", "return_revision"})
    _require_supervisor(access)
    state = _state(wo)
    if state == "cancelled":
        return _view(wo)
    if state != "return_pending":
        raise AccessError("work_order_state", 409, "Only a build waiting for its return can be confirmed returned.")
    if payload.get("inspected") is not True:
        raise _invalid("inspected", "Confirm that all returning components have passed inspection.")
    lines, _ = assembly_parts.parts(wo, assembly_parts.history(access, wo))
    revision_policy = frappe.conf.get("smartstock_require_build_return_revision")
    revision_required = isinstance(revision_policy, dict) and revision_policy.get(access.company_id) is True
    if (revision_required or "return_revision" in payload) and (
        payload.get("return_revision") != assembly_parts.return_revision(wo.name, lines)
    ):
        raise AccessError("build_return_changed", 409, "Refresh and inspect the current list before returning parts.")
    reservations = _reservations(wo)
    assembly_parts.verify_reserved(wo, lines, [r for r in reservations if r.warehouse == wo.wip_warehouse])
    scopes = [(line["source"], line["item_code"]) for line in lines]
    scopes.extend((r.warehouse, r.item_code) for r in reservations if r.warehouse != wo.wip_warehouse)
    _check_component_shelves(access, scopes)
    # The exception identity is limited to WIP. Release untouched shelf stock
    # through the same posting context that reserved the spare.
    with _as_erpnext():
        for entry in reservations:
            if entry.warehouse != wo.wip_warehouse:
                frappe.get_doc("Stock Reservation Entry", entry.name).cancel()
    with assembly_posting.posting(wo):
        for e in reservations:
            if e.warehouse == wo.wip_warehouse:
                frappe.get_doc("Stock Reservation Entry", e.name).cancel()
        back = assembly_parts.return_parts(access, wo, lines)
    # A Work Order with submitted transfers cannot be cancelled in ERPNext, so it is closed.
    frappe.db.set_value("Work Order", wo.name, {"status": "Closed", "description": RETURNED_MARK})
    wo.reload()
    _cancel_linked_order(access, wo)
    _record_audit(access.company_id, wo.name, wo.name, access.actor, "build_returned", {}, {"stock_entry": back, "inspected": True})
    return _view(wo)


def assemble_order(payload: dict[str, Any]) -> dict[str, Any]:
    """Start the build for an imported order of one assembled device. A shortage leaves the order as it was."""
    unknown = sorted(set(payload) - {"company_id", "order_id", "bom", "components", "save_only"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    custom = "components" in payload
    if ("save_only" in payload and (not custom or type(payload["save_only"]) is not bool)) or (custom and "bom" in payload):
        raise _invalid("components", "Choose a custom configuration or an existing BOM.")
    access = pc_builds.authorized(payload.get("company_id"), "configure_pc" if custom else "manage_orders")
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    order, status = _locked_order(access, payload.get("order_id"))
    if status == "assembling":
        return {"order_id": order.name, "status": status, "work_order": order.work_order, "shortages": []}
    require_marketplace_clearance(order)
    if status not in ("imported", "shortage"):
        raise AccessError("order_state", 409, "Only an imported order can be sent to assembly.")
    if len(order.lines) != 1:
        raise _invalid("order_id", "An assembled order must have exactly one line.")
    line = order.lines[0]
    item = frappe.db.get_value("SmartStock Company Product", line.product, "item")
    if custom:
        built = pc_builds.configure(access, order, item, payload["components"], payload.get("save_only"))
        if built["status"] == "saved":
            return {"order_id": order.name, **built}
    else:
        bom_name = payload.get("bom")
        if bom_name is None:
            # The approved BOM of the ordered product: the default active, submitted one.
            rows = frappe.get_all("BOM", {"item": item, "company": access.erpnext_company, "docstatus": 1, "is_active": 1, "is_default": 1}, pluck="name")
            if len(rows) != 1:
                raise AccessError("bom_not_found", 409, "The ordered product has no single approved default bill of materials.")
            bom_name = rows[0]
        if _approved_bom(access.erpnext_company, bom_name).item != item:
            raise AccessError("bom_mismatch", 409, "The bill of materials builds a different product than the order line.")
        built = _release(access, bom_name, int(line.quantity))
    if built["status"] != "released":
        return {"order_id": order.name, "status": status, "work_order": None, "shortages": built["shortages"],
                "skus": assembly_parts.skus(access, [line["item_code"] for line in built["shortages"]])}
    frappe.db.set_value(ORDER, order.name, {"status": "assembling", "work_order": built["work_order"], "shortage": None})
    _record_audit(access.company_id, order.name, order.external_order_id, access.actor, "order_assembling", {"status": status}, {"status": "assembling", "work_order": built["work_order"]})
    return {"order_id": order.name, "status": "assembling", "work_order": built["work_order"], "shortages": []}


def _allocate_finished(access, wo, *, serial=None) -> None:
    """Give the finished units to the order that asked for them, ready for the existing dispatch."""
    name = frappe.db.get_value(ORDER, {"work_order": wo.name, "company": access.company_id, "status": "assembling"})
    if not name:
        return
    from smartstock.picking import _reserve, _staging

    order = frappe.get_doc(ORDER, name)
    units = [(serial, None)] if serial else []
    staging = _staging(access.erpnext_company)
    line = order.lines[0]
    sku = frappe.db.get_value("SmartStock Company Product", line.product, "sku")
    today = frappe.utils.nowdate()
    from smartstock.orders import _address_html, _order_customer

    so = frappe.get_doc(
        {
            "doctype": "Sales Order",
            "company": access.erpnext_company,
            "customer": _order_customer(access, order),
            "shipping_address": _address_html(order.shipping_address) or None,
            "ignore_pricing_rule": int(bool(order.agreed_currency)),
            "transaction_date": today,
            "delivery_date": frappe.utils.add_days(today, 7),
            "po_no": order.external_order_id,
            "selling_price_list": frappe.db.get_single_value("Selling Settings", "selling_price_list") or "Standard Selling",
            "items": [{"item_code": wo.production_item, "qty": int(line.quantity), "warehouse": staging, "rate": line.agreed_rate or 0, "reserve_stock": int(not serial), "delivery_date": frappe.utils.add_days(today, 7)}],
        }
    )
    with _as_erpnext():
        from smartstock.commerce import apply_rate

        apply_rate(so, order)
        so.flags.ignore_permissions = True
        so.insert()
        so.submit()
        reservations = {"voucher_type": "Sales Order", "voucher_no": so.name, "docstatus": 1}
        if serial:
            # Do not substitute a previously stocked unit for the newly built one.
            if frappe.db.count("Stock Reservation Entry", reservations):
                raise AccessError("reservation_failed", 409, "ERPNext reserved a unit before the exact serial could be staged.")
            _reserve(access, so.name, wo.production_item, staging, so.items[0].name, 1, [(serial, None)])
        elif not frappe.db.count("Stock Reservation Entry", reservations):
            so.reload()
            so._create_stock_reservation_entries(notify=False)
    record = [
        {
            "sku": sku,
            "name": frappe.db.get_value("Item", wo.production_item, "item_name"),
            "location_code": "Staging",
            "location_id": "",
            "quantity": int(line.quantity),
            "item_code": wo.production_item,
            "shelf": staging,
            "picked_serials": units,
        }
    ]
    frappe.db.set_value(ORDER, order.name, {"status": "picked", "sales_order": so.name, "pick_record": frappe.as_json(record)})
    _record_audit(access.company_id, order.name, order.external_order_id, access.actor, "order_assembled", {"status": "assembling"}, {"status": "picked", "sales_order": so.name, "work_order": wo.name})


def print_build_pick_list(company_id: str, work_order: str, format: str = "html", locale: str = "de") -> dict[str, Any]:
    """The internal parts list of a build, from its reservations or, once picked, from the transfer. Reads only."""
    access, wo = _order_lock({"company_id": company_id, "work_order": work_order}, set())
    from smartstock.picking import _document
    from smartstock.printouts import identifier, labels, page

    t = labels(locale)

    shelf_of = _shelves(access.company_id)
    state = _state(wo)
    if state == "released":
        reservations = _reservations(wo)
        units = assembly_parts.reservation_units(reservations)
        source = [(e.item_code, e.warehouse, int(e.reserved_qty), [sn for sn, _ in units[e.name]])
                  for e in reservations]
    else:
        events = assembly_parts.history(access, wo)
        parts, failures = assembly_parts.parts(wo, events)
        source = [(part["item_code"], part["source"], part["quantity"], part["serials"]) for part in parts]
        if state == "picked" and events and events[-1][0] == assembly_parts.FAILED:
            source.append((failures[-1]["item_code"], None, 1, []))
    rows = []
    for item, shelf, qty, serials in source:
        sku = frappe.db.get_value("SmartStock Company Product", {"company": access.company_id, "item": item}, "sku") or item
        location = identifier(shelf_of.get(shelf, {}).get("code", shelf), locale) if shelf else t["missing"]
        description = frappe.db.get_value("Item", item, "item_name")
        if serials:
            description += f" · {t['serials']} " + ", ".join(identifier(sn, locale) for sn in serials)
        rows.append([location, identifier(sku, locale), description, qty])
    product = frappe.db.get_value("Item", wo.production_item, "item_name")
    separator = "\u200f × " if locale == "ar" else " × "
    reference = f"{t['work_order']} {identifier(wo.name, locale)}, {product}{separator}{int(wo.qty)}"
    html = page(t["parts"], reference, [t["location"], t["sku"], t["description"], t["quantity"]], rows, locale=locale)
    return {**_document(wo.name, "build_pick_list", html, format), "scope": {
        "company_id": access.company_id, "work_order": wo.name, "locale": locale,
    }}
