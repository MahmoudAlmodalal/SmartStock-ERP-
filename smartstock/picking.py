"""Picking: the internal pick list and the move of reserved stock from shelves to staging."""

import re
from typing import Any

import frappe

from smartstock import assembly_inspections, notifications, pick_serials, shipments
from smartstock.access import COMPANY, AccessError, public_uuid
from smartstock.blind_count_discrepancies import rehearsal_movement_guard_enabled
from smartstock.fulfillment_access import check_assignment, operator
from smartstock.members import _record_audit
from smartstock.printouts import address_block, identifier, labels, page
from smartstock.receipt_rules import serial_numbers
from smartstock.orders import (
    ORDER,
    _address_html,
    _as_erpnext,
    _invalid,
    _locked_order,
    _manager,
    _shelves,
    require_marketplace_clearance,
)
from smartstock.printouts import identifier, labels, page
from smartstock.receipt_rules import serial_numbers

STAGING_NAME = "SmartStock Staging"
PICK_GUARD_PROFILE = "smartstock_blind_count_pick_guard"
FULFILLMENT_REHEARSAL_PROFILE = "smartstock_order_fulfillment_rehearsal"


def _reservations(sales_order: str) -> list:
    return frappe.db.get_values(
        "Stock Reservation Entry",
        {"voucher_type": "Sales Order", "voucher_no": sales_order, "docstatus": 1},
        ["name", "company", "warehouse", "item_code", "reserved_qty", "delivered_qty", "voucher_detail_no"],
        order_by="creation asc, name asc", as_dict=True, for_update=True,
    )


def _staging(erp_company: str) -> str:
    abbr = frappe.db.get_value("Company", erp_company, "abbr")
    name = f"{STAGING_NAME} - {abbr}"
    if frappe.db.get_value("Warehouse", name, "name", for_update=True):
        return name
    parent = frappe.db.get_value("Warehouse", {"company": erp_company, "is_group": 1, "parent_warehouse": ["is", "not set"]})
    doc = frappe.get_doc(
        {"doctype": "Warehouse", "company": erp_company, "warehouse_name": STAGING_NAME, "parent_warehouse": parent, "is_group": 0, "disabled": 0}
    )
    doc.flags.ignore_permissions = True
    return doc.insert().name


PUBLIC = ("sku", "name", "location_code", "location_id", "quantity")


def _view(order, status: str, rows: list[dict], picked: list[dict] | None = None) -> dict[str, Any]:
    out = {
        "order_id": order.name,
        "external_order_id": order.external_order_id, "display_code": order.portal_reference,
        "status": status,
        "lines": [_public_line(r) for r in rows],
    }
    if picked is not None:
        out["picked"] = [_public_line(r) for r in picked]
    return out


def _public_line(row):
    result = {key: row[key] for key in PUBLIC}
    if row.get("reservation_id"):
        result["reservation_id"] = row["reservation_id"]
    if row.get("requires_serials"):
        result["requires_serials"] = True
    if row.get("picked_serials"):
        result["serial_numbers"] = [serial for serial, _batch in row["picked_serials"]]
    return result


def _line(access, shelf_of: dict, e) -> dict[str, Any]:
    item = frappe.get_cached_value("Item", e.item_code, ["item_name", "has_serial_no"], as_dict=True)
    return {
        "sku": frappe.db.get_value("SmartStock Company Product", {"company": access.company_id, "item": e.item_code}, "sku"),
        "name": item.item_name,
        "location_code": shelf_of[e.warehouse]["code"],
        "location_id": shelf_of[e.warehouse]["location_id"],
        "reservation_id": e.name,
        "quantity": int(e.reserved_qty),
        "item_code": e.item_code,
        "shelf": e.warehouse,
        "requires_serials": bool(item.has_serial_no),
    }


def _record(order) -> list[dict]:
    return frappe.parse_json(order.pick_record or "[]")


def _operator_order(access, order_id):
    order, status = _locked_order(access, order_id)
    delegated = "manage_orders" not in access.capabilities
    if delegated:
        order = frappe.get_doc(ORDER, order.name, for_update=True)
    entries = []
    if order.sales_order and (status in ("confirmed", "picking") or (delegated and status == "picked")):
        entries = _reservations(order.sales_order)
    if delegated:
        staging = f"{STAGING_NAME} - {frappe.db.get_value('Company', access.erpnext_company, 'abbr')}"
        check_assignment(access, order, _record(order), entries, staging)
    return order, status, entries


def assigned_pick_list(company_id: str, reference: str):
    """Exact reference lookup exposes only the authorized pick list, never order pricing."""
    access = operator(public_uuid(company_id, "company_id"))
    if not isinstance(reference, str) or not 1 <= len(reference.strip()) <= 140:
        raise _invalid("reference", "Enter one order number or external reference.")
    matches = frappe.get_all(
        ORDER, filters={"company": access.company_id},
        or_filters={"portal_reference": reference.strip(), "external_order_id": reference.strip()},
        pluck="name", limit_page_length=2,
    )
    if len(matches) == 1:
        try:
            return _pick_list(access, matches[0])
        except AccessError as error:
            if error.code != "permission_denied":
                raise
    raise AccessError("order_not_found", 404, "No assigned order matches this reference.")


def get_pick_list(company_id: str, order_id: str) -> dict[str, Any]:
    """The internal Kommissionierliste: item, quantity and shelf. Reads only.

    While an order is only partly picked, `lines` are the pieces still to collect and `picked` the ones in staging.
    """
    return _pick_list(operator(public_uuid(company_id, "company_id")), order_id)


def _pick_list(access, order_id):
    order, status, entries = _operator_order(access, order_id)
    if status not in ("confirmed", "picking", "picked", "return_pending", "partially_dispatched", "dispatched"):
        raise AccessError("order_state", 409, "Only an order with reserved stock has a pick list.")
    if status in ("picked", "return_pending", "partially_dispatched", "dispatched"):
        data = _view(order, status, _record(order))
    else:
        shelf_of = _shelves(access.company_id)
        shelf_rows = [_line(access, shelf_of, e) for e in entries if e.warehouse in shelf_of]
        data = _view(order, status, shelf_rows, _record(order) if status == "picking" else None)
    return {**data, "company_id": access.company_id}


def _reserve(access, so_name: str, item_code: str, warehouse: str, detail_no: str, quantity: int, units=()) -> None:
    sre = frappe.new_doc("Stock Reservation Entry")
    sre.flags.ignore_permissions = True
    sre.item_code = item_code
    sre.warehouse = warehouse
    sre.voucher_type = "Sales Order"
    sre.voucher_no = so_name
    sre.voucher_detail_no = detail_no
    sre.voucher_qty = frappe.db.get_value("Sales Order Item", detail_no, "stock_qty")
    sre.reserved_qty = quantity
    sre.available_qty = frappe.db.get_value("Bin", {"item_code": item_code, "warehouse": warehouse}, "actual_qty")
    sre.company = access.erpnext_company
    item = frappe.get_cached_value("Item", item_code, ["stock_uom", "has_serial_no", "has_batch_no"], as_dict=True)
    sre.stock_uom = item.stock_uom
    sre.reservation_based_on = "Serial and Batch" if units else "Qty"
    if units:
        sre.has_serial_no = item.has_serial_no
        sre.has_batch_no = item.has_batch_no
    for serial, batch in units:
        sre.append("sb_entries", {"serial_no": serial, "batch_no": batch, "qty": 1, "warehouse": warehouse})
    sre.save()
    sre.submit()


def _chosen(payload: dict[str, Any], lines: list[dict]):
    """Quantity collected for each open pick line. Without `picked` the whole line is collected."""
    picked = payload.get("picked")
    if picked is None:
        return [(line["quantity"], None) for line in lines]
    if not isinstance(picked, list) or not picked:
        raise _invalid("picked", "Send a list of collected lines.")
    out = [(0, None)] * len(lines)
    seen = set()
    for item in picked:
        if not isinstance(item, dict) or set(item) - {"location_id", "sku", "quantity", "serial_numbers", "reservation_id"}:
            raise _invalid("picked", "Each line needs location_id, sku and quantity.")
        key = (item.get("location_id"), str(item.get("sku", "")).upper())
        quantity = item.get("quantity")
        if "reservation_id" in item and (not isinstance(item["reservation_id"], str) or not item["reservation_id"]):
            raise _invalid("picked", "Choose an open reservation from this pick list.")
        matches = [i for i, line in enumerate(lines) if (line["location_id"], line["sku"]) == key
                   and ("reservation_id" not in item or line.get("reservation_id") == item["reservation_id"])]
        if not matches and "reservation_id" in item:
            raise AccessError("pick_reservation_changed", 409, "The pick reservation changed. Reopen the pick list and review the remaining quantities.")
        if len(matches) != 1:
            raise _invalid("picked", "Refresh the pick list and choose a distinct open reservation for each picked line.")
        index = matches[0]
        if index in seen or type(quantity) is not int or not 0 <= quantity <= lines[index]["quantity"]:
            raise _invalid("picked", "Use each open line once, with a whole quantity from 0 to the reserved quantity.")
        seen.add(index)
        serials = serial_numbers(item["serial_numbers"]) if "serial_numbers" in item else None
        if serials is not None and len(serials) != quantity:
            raise _invalid("serial_numbers", "Scan one serial number for each picked unit.")
        out[index] = (quantity, serials)
    if not any(quantity for quantity, _serials in out):
        raise _invalid("picked", "Collect at least one piece.")
    return out


def confirm_pick(payload: dict[str, Any]) -> dict[str, Any]:
    """Move collected pieces from their shelves to staging and keep them allocated there.

    Without `picked` the whole order is collected. With it, a short pick keeps the missing pieces reserved on their shelf and the order stays `picking`.
    """
    unknown = sorted(set(payload) - {"company_id", "order_id", "picked"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = operator(public_uuid(payload.get("company_id"), "company_id"), "pick_orders")
    order, status, reservations = _operator_order(access, payload.get("order_id"))
    if status == "picked":
        return _view(order, status, _record(order))
    require_marketplace_clearance(order)
    if status not in ("confirmed", "picking") or not order.sales_order:
        raise AccessError("order_state", 409, "Only an order with reserved stock can be picked.")
    shelf_of = _shelves(access.company_id)
    entries = [e for e in reservations if e.warehouse in shelf_of]
    if not entries:
        raise AccessError("reservation_failed", 409, "The order has no reservations to pick.")
    lines = [_line(access, shelf_of, e) for e in entries]
    take = _chosen(payload, lines)
    if rehearsal_movement_guard_enabled(access.company_id, PICK_GUARD_PROFILE):
        from smartstock.blind_count_receipt_guard import require_stock_scope_clear

        scopes = set()
        for entry, line, (quantity, _scanned) in zip(entries, lines, take, strict=True):
            if not quantity:
                continue
            product_id = frappe.db.get_value("SmartStock Company Product",
                                             {"company": access.company_id, "item": entry.item_code}, "name")
            if not product_id:
                raise AccessError("validation_error", 409, "The reserved product does not have a SmartStock mapping.")
            scopes.add((line["location_id"], product_id))
        for location_id, product_id in sorted(scopes):
            require_stock_scope_clear(access.company_id, location_id, product_id)
    staging = _staging(access.erpnext_company)
    moved = [(e, line, qty, pick_serials.select(e, qty, scanned) if line["requires_serials"] or scanned else [])
             for e, line, (qty, scanned) in zip(entries, lines, take, strict=True) if qty > 0]
    leftover = {}
    with _as_erpnext():
        # ERPNext will not move reserved stock: release the reservations of the collected lines, move the pieces, then reserve them again.
        for e, _line_, quantity, units in moved:
            old = frappe.get_doc("Stock Reservation Entry", e.name)
            collected = {serial for serial, _batch in units}
            left = int(e.reserved_qty) - quantity
            leftover[e.name] = [(r.serial_no, r.batch_no) for r in old.sb_entries if r.serial_no and r.serial_no not in collected][:left]
            old.flags.ignore_permissions = True
            old.cancel()
        transfer = frappe.get_doc(
            {
                "doctype": "Stock Entry",
                "stock_entry_type": "Material Transfer",
                "company": access.erpnext_company,
                "remarks": f"SmartStock pick of order {order.external_order_id} by {access.actor}",
                "items": [row for e, _l, q, units in moved for row in pick_serials.transfer_rows(e.item_code, q, e.warehouse, staging, units)],
            }
        )
        transfer.flags.ignore_permissions = True
        transfer.insert()
        transfer.submit()
        for e, _l, q, units in moved:
            _reserve(access, order.sales_order, e.item_code, staging, e.voucher_detail_no, q, units)
            if q < int(e.reserved_qty):
                _reserve(access, order.sales_order, e.item_code, e.warehouse, e.voucher_detail_no, int(e.reserved_qty) - q, leftover[e.name])
    record = _record(order) + [{**line, "quantity": q, "picked_serials": units} for _e, line, q, units in moved]
    ordered = sum(line.quantity for line in order.lines)
    now = _reservations(order.sales_order)
    on_shelves = sum(int(e.reserved_qty) for e in now if e.warehouse in shelf_of)
    in_staging = sum(int(e.reserved_qty) for e in now if e.warehouse == staging)
    if in_staging != sum(r["quantity"] for r in record) or on_shelves + in_staging != ordered:
        raise AccessError("reservation_failed", 409, "The staged reservation does not match the pick.")
    new_status = "picked" if not on_shelves else "picking"
    frappe.db.set_value(ORDER, order.name, {"status": new_status, "pick_record": frappe.as_json(record)})
    _record_audit(access.company_id, order.name, order.external_order_id, access.actor, "order_picked", {"status": status}, {"status": new_status, "stock_entry": transfer.name, "short": on_shelves})
    if new_status == "picked":
        return _view(order, new_status, record)
    remaining = [_line(access, shelf_of, e) for e in now if e.warehouse in shelf_of]
    return _view(order, new_status, remaining, record)


def _order_line_quantity_evidence(company_id: str, order_id: str) -> dict[str, Any]:
    """Internal read of recorded fulfillment for one ordinary stocked order."""
    access = _manager(public_uuid(company_id, "company_id"))
    # Take locks in the same order as the shipment writers. This read does
    # not create staging, post a voucher, or change any fulfillment state.
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    order, status = _locked_order(access, order_id)

    def unverified():
        return AccessError("order_state", 409, "The recorded order quantities need review.")

    if (status not in ("confirmed", "picking", "picked", "partially_dispatched", "dispatched")
            or not order.sales_order or order.get("work_order") or order.get("delivery_return")):
        raise unverified()
    native_company = access.erpnext_company
    sales = frappe.get_doc("Sales Order", order.sales_order)
    if sales.company != native_company or sales.docstatus != 1 or sales.packed_items or not 1 <= len(sales.items) <= 100:
        raise unverified()
    items = {row.item_code for row in sales.items}
    if not all(isinstance(item, str) and item for item in items):
        raise unverified()
    plain_stock = set(frappe.get_all("Item", {"name": ["in", sorted(items)], "is_stock_item": 1,
                                             "has_serial_no": 0, "has_batch_no": 0}, pluck="name"))
    if items != plain_stock:
        raise unverified()

    suffix = frappe.db.get_value("Company", native_company, "abbr")
    stage = frappe.db.get_value("Warehouse", {"name": f"{STAGING_NAME} - {suffix}", "company": native_company,
                                               "is_group": 0, "disabled": 0}, "name")
    shelves = _shelves(access.company_id)
    if stage in shelves:
        raise unverified()
    reservations = frappe.get_all("Stock Reservation Entry", {
        "voucher_type": "Sales Order", "voucher_no": sales.name, "docstatus": 1,
    }, ["name", "company", "warehouse", "item_code", "voucher_detail_no", "reserved_qty", "delivered_qty"],
        limit_page_length=501)
    if len(reservations) > 500:
        raise unverified()
    locations = {row.warehouse for row in reservations}
    if not all(isinstance(location, str) and location for location in locations):
        raise unverified()
    native_locations = set(frappe.get_all("Warehouse", {"name": ["in", sorted(locations)], "company": native_company,
                                                         "is_group": 0, "disabled": 0}, pluck="name")) if locations else set()
    if (locations != native_locations or any(row.company != native_company or
            (row.warehouse != stage and row.warehouse not in shelves) for row in reservations)):
        raise unverified()

    registered = frappe.get_all(shipments.SHIPMENT, {"company": access.company_id, "order": order.name},
        ["delivery_note", "status", "delivery_return", "partial_return_id"], limit_page_length=51)
    if (len(registered) > 50 or (order.delivery_note and registered) or
            any(row.status != "dispatched" or row.delivery_return or row.partial_return_id for row in registered)):
        raise unverified()
    notes = [row.delivery_note for row in registered] if registered else ([order.delivery_note] if order.delivery_note else [])
    details = []
    if notes:
        if not all(notes) or len(set(notes)) != len(notes):
            raise unverified()
        posted = set(frappe.get_all("Delivery Note", {"name": ["in", notes], "company": native_company,
            "customer": sales.customer, "docstatus": 1, "is_return": 0, "is_internal_customer": 0}, pluck="name"))
        if (posted != set(notes)
                or frappe.db.exists("Delivery Note", {"docstatus": 1, "is_return": 1, "return_against": ["in", notes]})
                or frappe.db.exists("Packed Item", {"parenttype": "Delivery Note", "parent": ["in", notes]})):
            raise unverified()
        details = frappe.get_all("Delivery Note Item", {"parenttype": "Delivery Note", "parent": ["in", notes]},
            ["name", "parent", "item_code", "stock_qty", "conversion_factor", "so_detail", "against_sales_order"],
            limit_page_length=501)
        if len(details) > 500 or any(row.against_sales_order != sales.name for row in details):
            raise unverified()
    other = {"parenttype": "Delivery Note", "docstatus": 1, "against_sales_order": sales.name}
    if notes:
        other["parent"] = ["not in", notes]
    if frappe.db.exists("Delivery Note Item", other):
        raise unverified()
    evidence = shipments.line_quantity_evidence(
        sales.items, [row for row in reservations if row.warehouse != stage],
        [row for row in reservations if row.warehouse == stage], details, notes,
    )
    return {"company_id": access.company_id, "order_id": order.name, "lines": evidence}


def _fulfillment_rehearsal_enabled(company_id: str, site: str | None) -> bool:
    profile = frappe.conf.get(FULFILLMENT_REHEARSAL_PROFILE)
    return (isinstance(site, str)
            and re.fullmatch(r"fixture-[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?-a\.smartstock\.localhost", site) is not None
            and isinstance(profile, dict) and profile.get(company_id) is True)


def order_fulfillment_rehearsal(company_id: str, order_id: str) -> dict[str, Any]:
    """Read the fixture projection without returning native row or voucher identifiers."""
    access = _manager(public_uuid(company_id, "company_id"))
    order_id = public_uuid(order_id, "order_id")
    if not _fulfillment_rehearsal_enabled(access.company_id, getattr(frappe.local, "site", None)):
        raise AccessError("order_state", 404, "The order fulfillment rehearsal is unavailable.")
    source = _order_line_quantity_evidence(access.company_id, order_id)
    ordered = source["lines"]
    items = {line["item_code"] for line in ordered.values()}
    products = frappe.get_all("SmartStock Company Product",
        {"company": access.company_id, "item": ["in", sorted(items)]},
        ["item", "sku"], limit_page_length=101)
    skus = {product.item: product.sku for product in products}
    if set(skus) != items or len(skus) != len(products) or not all(skus.values()):
        raise AccessError("order_state", 409, "The order's product mapping needs review.")
    fields = ("ordered", "shelf_reserved", "staged", "shipped", "unclassified")
    return {"company_id": access.company_id, "order_id": order_id, "lines": [
        {"line_number": index, "sku": skus[line["item_code"]], **{key: line[key] for key in fields}}
        for index, line in enumerate(ordered.values(), 1)
    ]}


def shipment_options(company_id, order_id):
    access = _manager(public_uuid(company_id, "company_id"))
    order, status = _locked_order(access, order_id)
    require_marketplace_clearance(order)
    if status not in ("picked", "partially_dispatched"):
        raise AccessError("order_state", 409, "Pick the order before shipping it.")
    warehouse = _staging(access.erpnext_company)
    reservations = shipments.open_reservations(order, warehouse)
    return {"company_id": access.company_id, "order_id": order.name,
            "lines": shipments.lines(access.company_id, shipments.pending(reservations, "item_code"))}


def dispatch_result(company_id: str, order_id: str, operation_reference: str) -> dict[str, Any]:
    """Read back the exact historical shipment; an absent row is not a definitive refusal."""
    access = _manager(public_uuid(company_id, "company_id"))
    order_id = public_uuid(order_id, "order_id")
    reference = public_uuid(operation_reference, "operation_reference")
    if not frappe.db.exists(ORDER, {"name": order_id, "company": access.company_id}):
        raise AccessError("order_not_found", 404, "The order was not found in this company.")
    result = {"company_id": access.company_id, "order_id": order_id, "operation_reference": reference}
    row = frappe.db.get_value(
        shipments.SHIPMENT, {"company": access.company_id, "order": order_id, "reference": reference},
        ["name", "delivery_note"], as_dict=True,
    )
    if not row or not row.delivery_note:
        return {**result, "status": "unconfirmed"}
    return {**result, "status": "recorded", "shipment_id": row.name, "delivery_note": row.delivery_note}


def _shipment_dispatch_result(shipment, order_status):
    return {**shipments.public(shipment), "company_id": shipment.company, "order_id": shipment.order,
            "operation_reference": shipment.reference, "status": order_status}


def dispatch_order(payload: dict[str, Any]) -> dict[str, Any]:
    """Post one Delivery Note from staged stock and repeat an earlier shipment by reference."""
    unknown = sorted(set(payload) - {"company_id", "order_id", "operation_reference", "lines"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = operator(public_uuid(payload.get("company_id"), "company_id"), "dispatch_orders")
    order, status, _ = _operator_order(access, payload.get("order_id"))
    split = "operation_reference" in payload or "lines" in payload
    if split and "manage_orders" not in access.capabilities:
        raise AccessError("permission_denied", 403, "Partial shipments require order management.")
    selected = shipments.quantities(payload.get("lines")) if split else None
    ref = public_uuid(payload.get("operation_reference"), "operation_reference") if split else None
    if split:
        prior = frappe.db.get_value(shipments.SHIPMENT, {"company": access.company_id, "order": order.name, "reference": ref}, "name", for_update=True)
        if prior:
            shipment = frappe.get_doc(shipments.SHIPMENT, prior)
            if frappe.parse_json(shipment.request_json)["requested"] != selected:
                raise AccessError("idempotency_conflict", 409, "A different shipment already uses this reference.")
            return _shipment_dispatch_result(shipment, status)
    if status == "dispatched":
        if not split and order.delivery_note:
            return {"order_id": order.name, "status": status, "delivery_note": order.delivery_note}
        raise AccessError("order_state", 409, "The order has already been dispatched.")
    require_marketplace_clearance(order)
    if status not in ("picked", "partially_dispatched") or (status == "partially_dispatched" and not split):
        raise AccessError("order_state", 409, "Only a picked order can be dispatched.")
    clearance = assembly_inspections.clearance_for_dispatch(access, order)
    staging = _staging(access.erpnext_company)
    from erpnext.selling.doctype.sales_order.sales_order import make_delivery_note

    wanted = None
    remaining = {}
    if split:
        reserved = shipments.open_reservations(order, staging, for_update=True)
        remaining = shipments.pending(reserved, "item_code")
        wanted = remaining if selected is None else selected
        if not wanted or any(qty > remaining.get(item, 0) for item, qty in wanted.items()):
            raise _invalid("lines", "The shipment exceeds the remaining staged quantities.")
    if clearance:
        frappe.db.savepoint("smartstock_inspected_dispatch")
    try:
        with _as_erpnext():
            from smartstock.commerce import apply_rate
            note = make_delivery_note(order.sales_order)
            apply_rate(note, order)
            if split:
                shipments.select_note_lines(note, wanted, shipments.pending(reserved, "voucher_detail_no"))
            note.shipping_address = _address_html(order.shipping_address) or note.shipping_address
            for row in note.items:
                row.warehouse = staging
            expected = pick_serials.dispatch(note, _record(order))
            assembly_inspections.check_delivery_serials(access, note, clearance)
            note.flags.ignore_permissions = True
            note.insert()
            note.submit()
            pick_serials.verify_delivery(note, expected)
        assembly_inspections.check_delivery_serials(access, note, clearance, posted=True)
    except Exception:
        if clearance:
            frappe.db.rollback(save_point="smartstock_inspected_dispatch")
        raise
    left = frappe.db.sql(
        "select coalesce(sum(actual_qty), 0) from `tabBin` where warehouse = %s", staging
    )[0][0]
    if note.docstatus != 1 or left < 0:
        raise AccessError("reservation_failed", 409, "The delivery did not match the staged stock.")
    evidence = {"inspection": clearance["inspection_id"], "device_serial": clearance["serial"]} if clearance else {}
    if split:
        expected = {item: quantity - wanted.get(item, 0) for item, quantity in remaining.items() if quantity > wanted.get(item, 0)}
        actual = shipments.pending(shipments.open_reservations(order, staging, for_update=True), "item_code")
        if actual != expected:
            raise AccessError("reservation_failed", 409, "The delivery did not consume its staged reservations.")
        shipment = frappe.get_doc({
            "doctype": shipments.SHIPMENT, "company": access.company_id, "order": order.name, "reference": ref,
            "request_json": frappe.as_json({"requested": selected, "lines": shipments.lines(access.company_id, wanted)}),
            "delivery_note": note.name, "status": "dispatched",
        }).insert(ignore_permissions=True)
        completed = "partially_dispatched" if expected else "dispatched"
        frappe.db.set_value(ORDER, order.name, "status", completed)
        if not expected:
            notifications.queue_dispatched(access.company_id, order)
        _record_audit(access.company_id, order.name, order.external_order_id, access.actor, "order_dispatched",
                      {"status": status}, {"status": completed, "delivery_note": note.name, "shipment_id": shipment.name, "reference": ref, **evidence})
        return _shipment_dispatch_result(shipment, completed)
    frappe.db.set_value(ORDER, order.name, {"status": "dispatched", "delivery_note": note.name})
    notifications.queue_dispatched(access.company_id, order)
    _record_audit(access.company_id, order.name, order.external_order_id, access.actor, "order_dispatched", {"status": status}, {"status": "dispatched", "delivery_note": note.name, **evidence})
    return {"order_id": order.name, "status": "dispatched", "delivery_note": note.name}


def confirm_return(payload: dict[str, Any]) -> dict[str, Any]:
    """Put the staged pieces of a cancelled picked order back on their shelves and close the order."""
    unknown = sorted(set(payload) - {"company_id", "order_id"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = _manager(public_uuid(payload.get("company_id"), "company_id"))
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    order, status = _locked_order(access, payload.get("order_id"))
    if status == "cancelled":
        return {"order_id": order.name, "status": status}
    if status != "return_pending":
        raise AccessError("order_state", 409, "Only an order waiting for its return can be confirmed returned.")
    record = _record(order)
    staging = _staging(access.erpnext_company)
    from erpnext.stock.doctype.stock_reservation_entry.stock_reservation_entry import (
        cancel_stock_reservation_entries,
    )

    with _as_erpnext():
        cancel_stock_reservation_entries(voucher_type="Sales Order", voucher_no=order.sales_order, notify=False)
        transfer = frappe.get_doc(
            {
                "doctype": "Stock Entry",
                "stock_entry_type": "Material Transfer",
                "company": access.erpnext_company,
                "remarks": f"SmartStock return of order {order.external_order_id} by {access.actor}",
                "items": [row for r in record if r["shelf"] != staging for row in pick_serials.transfer_rows(
                    r["item_code"], r["quantity"], staging, r["shelf"], r.get("picked_serials") or [],
                )],
            }
        )
        # A finished device already sits in staging: cancelling the order only frees it for sale.
        if transfer.items:
            transfer.flags.ignore_permissions = True
            transfer.insert()
            transfer.submit()
        so = frappe.get_doc("Sales Order", order.sales_order)
        if so.docstatus == 1:
            so.flags.ignore_permissions = True
            so.cancel()
    frappe.db.set_value(ORDER, order.name, {"status": "cancelled"})
    _record_audit(access.company_id, order.name, order.external_order_id, access.actor, "order_returned", {"status": status}, {"status": "cancelled", "stock_entry": transfer.name if transfer.items else None})
    return {"order_id": order.name, "status": "cancelled"}


def _document(order_id: str, document: str, html: str, format: str) -> dict[str, Any]:
    if format == "html":
        return {"order_id": order_id, "document": document, "html": html}
    if format != "pdf":
        raise _invalid("format", "Use html or pdf.")
    import base64

    import pdfkit

    try:
        # SmartStock printouts are self-contained and do not use Frappe's site print assets.
        pdf = pdfkit.from_string(html, options={
            "encoding": "UTF-8",
            "page-size": "A4",
            "margin-left": "15mm",
            "margin-right": "15mm",
            "disable-javascript": None,
            "disable-local-file-access": None,
        })
    except Exception as error:  # wkhtmltopdf missing or failing
        raise AccessError("pdf_unavailable", 503, "The PDF could not be produced.") from error
    return {"order_id": order_id, "document": document, "pdf_base64": base64.b64encode(pdf).decode()}


def print_pick_list(company_id: str, order_id: str, format: str = "html", locale: str = "de") -> dict[str, Any]:
    """The internal Kommissionierliste. Reads only: it changes no stock."""
    data = get_pick_list(company_id, order_id)
    t = labels(locale)
    rows = [
        [identifier(line["location_code"], locale), identifier(line["sku"], locale), line["name"], line["quantity"]]
        for line in data["lines"]
    ]
    html = page(t["pick"], f"{t['order']} {identifier(data['display_code'], locale)}",
                [t["location"], t["sku"], t["description"], t["quantity"]], rows, locale=locale)
    return {**_document(data["order_id"], "pick_list", html, format), "scope": {
        "company_id": company_id, "order_id": data["order_id"], "locale": locale,
    }}


def print_delivery_note(company_id: str, order_id: str, format: str = "html", shipment_id=None, locale: str = "de") -> dict[str, Any]:
    """The customer Lieferschein, built from the Delivery Note and without shelf codes. Reads only."""
    access = _manager(public_uuid(company_id, "company_id"))
    order, _status = _locked_order(access, order_id)
    shipment = shipments.locate(order, shipment_id)
    from smartstock.receivables import balance
    printed = render_delivery_note(order, shipment, format, locale, balance(access.erpnext_company, order))
    return {**printed, "scope": {
        "company_id": access.company_id, "order_id": order.name,
        "shipment_id": shipment.name if shipment else None,
        "delivery_note": (shipment or order).delivery_note, "locale": locale,
    }}


def render_delivery_note(order, shipment, format, locale="de", payment=None):
    from smartstock.printouts import payment_html
    t = labels(locale)
    reference = (shipment or order).delivery_note
    if not reference:
        raise AccessError("order_state", 409, "Only a dispatched order has a Lieferschein.")
    note = frappe.get_doc("Delivery Note", reference)
    from smartstock.inventory_trace import delivery_identities

    identities = delivery_identities(note.company, note.name)
    totals: dict[str, int] = {}
    names: dict[str, str] = {}
    for row in note.items:
        totals[row.item_code] = totals.get(row.item_code, 0) + int(row.qty)
        names.setdefault(row.item_code, row.item_name)
        units = identities.get(row.name, {}).get("serial_numbers", [])
        if units:
            names[row.item_code] += f" · {t['serials']} " + ", ".join(identifier(s, locale) for s in units)
    skus = {i: frappe.db.get_value("SmartStock Company Product", {"company": order.company, "item": i}, "sku") for i in totals}
    rows = [[identifier(skus[i], locale), names[i], totals[i]] for i in totals]
    details = address_block(order.shipping_address, t["address"], locale)
    from smartstock.carrier_labels import tracking_for_delivery

    tracking = tracking_for_delivery(order.company, note.name)
    if tracking:
        label = t["test_tracking" if tracking.credential_id == "test" else "tracking"]
        number = identifier(tracking.tracking_number, locale)
        details += f"<p>{label} {frappe.utils.escape_html(tracking.carrier)} · {frappe.utils.escape_html(number)}</p>"
    reference = f"{t['order']} {identifier(order.portal_reference, locale)} · {identifier(note.posting_date, locale)}"
    details += payment_html(payment or {}, locale, order=True)
    html = page(t["delivery"], reference, [t["sku"], t["description"], t["quantity"]], rows, details, locale=locale)
    return _document(shipment.name if shipment else order.name, "delivery_note", html, format)
