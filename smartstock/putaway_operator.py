"""Operator put-away for accepted stock in a dedicated incoming hold."""

from decimal import Decimal, InvalidOperation
from uuid import uuid4

import frappe

from smartstock.access import AccessError, public_uuid
from smartstock.putaway_movement import verified_putaway_movement
from smartstock.putaway_register import operation_key, recover_registered_putaway
from smartstock.putaway_route import resolve_putaway_route
from smartstock.receipt_rules import batch_name, serial_numbers, stock_identity
from smartstock.receiving import receiving_warehouse_scope

PROFILE = "smartstock_putaway_holds"
DOCTYPE = "SmartStock Putaway"


def _holds(company_id):
    config = frappe.conf.get(PROFILE)
    holds = config.get(company_id) if isinstance(config, dict) else None
    return holds if isinstance(holds, dict) else {}


def _scope(company_id, warehouse_id):
    company_id = public_uuid(company_id, "company_id")
    warehouse_id = public_uuid(warehouse_id, "warehouse_id")
    hold = _holds(company_id).get(warehouse_id)
    if not isinstance(hold, str) or not hold or hold.strip() != hold:
        raise AccessError("permission_denied", 403, "Put-away is not enabled for this warehouse.")
    company, _, warehouse = receiving_warehouse_scope(company_id, warehouse_id)
    if warehouse.active != 1:
        raise AccessError("permission_denied", 403, "Warehouse is inactive.")
    return company, warehouse, hold


def enabled_warehouses(company_id):
    result = []
    for warehouse_id in _holds(company_id):
        try:
            _scope(company_id, warehouse_id)
        except AccessError:
            continue
        result.append(warehouse_id)
    return result


def _invalid():
    return AccessError("putaway_evidence_unverified", 409, "The selected receipt, hold or transfer needs review.")


def _identifier(value):
    if not isinstance(value, str) or not 0 < len(value) <= 140 or not value.isprintable() or value != value.strip():
        raise AccessError("validation_error", 400, "Expected a receipt identifier.")
    return value


def _units(raw):
    try:
        value = Decimal(str(raw))
    except (InvalidOperation, ValueError):
        raise _invalid() from None
    if not value.is_finite() or not 0 <= value <= 2_147_483_647 or value != value.to_integral_value():
        raise _invalid()
    return int(value)


def _rows(dt, filters, fields, lock=False):
    if lock:
        return frappe.qb.get_query(dt, filters=filters, fields=fields, for_update=True,
                                   ignore_permissions=True, order_by="name").run(as_dict=True)
    return frappe.get_all(dt, filters=filters, fields=fields, order_by="name")


def _sources(company, warehouse, hold, receipt, *, lock=False):
    native = company.erpnext_company
    header = frappe.db.get_value("Purchase Receipt",
                                 {"name": _identifier(receipt), "company": native, "docstatus": 1, "is_return": 0},
                                 "name", for_update=lock)
    if header != receipt:
        raise _invalid()
    parent = frappe.db.get_value("Warehouse", {"name": warehouse.warehouse, "company": native,
                                                "disabled": 0, "is_group": 1}, "warehouse_name", for_update=lock)
    incoming = frappe.db.get_value("Warehouse", {"name": hold, "company": native,
                                                  "parent_warehouse": warehouse.warehouse, "is_group": 0, "disabled": 0},
                                   ["name", "warehouse_name"], as_dict=True, for_update=lock)
    if (not parent or not incoming or incoming.name != hold or incoming.warehouse_name != f"{parent} Incoming Hold"
            or frappe.db.exists("SmartStock Location", {"erpnext_warehouse": hold})
            or frappe.db.exists("SmartStock Warehouse", {"warehouse": hold})):
        raise _invalid()

    rows = _rows("Purchase Receipt Item",
                 {"parent": receipt, "parenttype": "Purchase Receipt", "parentfield": "items",
                  "docstatus": 1, "warehouse": hold},
                 ["name", "item_code", "warehouse", "qty", "stock_qty", "received_qty", "rejected_qty",
                  "conversion_factor", "stock_uom", "uom", "serial_and_batch_bundle", "quality_inspection"], lock)
    result = []
    for row in rows:
        product = frappe.db.get_value("SmartStock Company Product",
                                      {"company": company.company_id, "item": row.item_code, "active": 1},
                                      ["name", "sku", "item"], as_dict=True, for_update=lock)
        item = frappe.db.get_value("Item", {"name": row.item_code, "is_stock_item": 1, "disabled": 0},
                                   ["name", "stock_uom", "has_serial_no", "has_batch_no", "inspection_required_before_purchase"],
                                   as_dict=True, for_update=lock)
        if not item or not product or product.item != row.item_code or item.name != row.item_code or row.warehouse != hold:
            raise _invalid()
        if item.has_serial_no not in (0, 1) or item.has_batch_no not in (0, 1):
            raise _invalid()
        if bool(item.has_serial_no or item.has_batch_no) != bool(row.serial_and_batch_bundle):
            continue
        if (item.inspection_required_before_purchase or row.quality_inspection) and (
            not row.quality_inspection or frappe.db.get_value(
                "Quality Inspection", {"name": row.quality_inspection, "docstatus": 1, "status": "Accepted",
                                       "item_code": row.item_code}, "name", for_update=lock,
            ) != row.quality_inspection
        ):
            continue
        qty = _units(row.stock_qty)
        if (qty == 0 or row.conversion_factor != 1 or not row.uom == row.stock_uom == item.stock_uom
                or _units(row.qty) != qty or _units(row.received_qty) != qty or _units(row.rejected_qty or 0)):
            continue
        entries = _rows("Stock Ledger Entry", {"voucher_type": "Purchase Receipt", "voucher_no": receipt,
                                               "voucher_detail_no": row.name, "is_cancelled": 0},
                        ["company", "warehouse", "item_code", "actual_qty"], lock)
        if (len(entries) != 1 or entries[0].company != native or entries[0].warehouse != hold
                or entries[0].item_code != row.item_code or _units(entries[0].actual_qty) != qty):
            raise _invalid()
        result.append({"receipt_detail": row.name, "product_id": product.name, "sku": product.sku, "accepted": qty,
                       "serials": bool(item.has_serial_no), "batch": bool(item.has_batch_no)})
    if not result:
        raise _invalid()
    return result


def putaway_sources(company_id, warehouse_id, receipt):
    scope = _scope(company_id, warehouse_id)
    return {"receipt": receipt, "lines": _sources(*scope, receipt)}


def _route(company_id, warehouse_id, product_id, location_id):
    return resolve_putaway_route(company_id, warehouse_id, product_id, location_id, profile_key=PROFILE)


def _remaining(scope, route, receipt, detail, *, lock=False):
    access = route.access
    product_id = access.product.product_id
    item = access.product.erpnext_item
    exact = [line for line in _sources(*scope, receipt, lock=lock)
             if line["receipt_detail"] == _identifier(detail) and line["product_id"] == product_id]
    if len(exact) != 1:
        raise _invalid()
    # An unrelated withdrawal (including a supplier return) invalidates attribution
    # in a shared untracked bin. Never fill that gap from a later delivery.
    outgoing = _rows("Stock Ledger Entry", {"company": access.erpnext_company, "warehouse": route.incoming_hold,
                                            "item_code": item, "actual_qty": ["<", 0], "is_cancelled": 0},
                     ["voucher_type", "voucher_no", "voucher_detail_no", "actual_qty"], lock)
    history = _rows(DOCTYPE, {"company": access.company_id, "product": product_id, "incoming_hold": route.incoming_hold},
                    ["source_receipt", "source_detail", "location", "operation_ref", "stock_entry", "stock_entry_detail",
                     "quantity"], lock)
    actual = {(row.voucher_type, row.voucher_no, row.voucher_detail_no): _units(-row.actual_qty) for row in outgoing}
    if len(actual) != len(outgoing) or len(history) != len(actual):
        raise _invalid()
    remaining = exact[0]["accepted"]
    for row in history:
        if actual.pop(("Stock Entry", row.stock_entry, row.stock_entry_detail), None) != row.quantity:
            raise _invalid()
        if (row.source_receipt, row.source_detail) == (receipt, detail):
            original = _route(access.company_id, access.warehouse_id, product_id, row.location)
            if not recover_registered_putaway(original, row.operation_ref, receipt, detail, row.quantity,
                                              for_update=lock, doctype=DOCTYPE):
                raise _invalid()
            remaining -= row.quantity
    stock = frappe.db.get_value("Bin", {"warehouse": route.incoming_hold, "item_code": item},
                                ["actual_qty", "reserved_stock", "reserved_qty"], as_dict=True, for_update=lock)
    if not stock or _units(stock.actual_qty) < remaining or remaining < 0 or stock.reserved_stock or stock.reserved_qty:
        raise _invalid()
    return {**exact[0], "remaining": remaining, "held": _units(stock.actual_qty)}


def preview_putaway(company_id, warehouse_id, receipt, receipt_detail, product_id, location_id):
    scope = _scope(company_id, warehouse_id)
    route = _route(company_id, warehouse_id, product_id, location_id)
    return {**_remaining(scope, route, receipt, receipt_detail), "receipt": receipt, "location_id": route.location_id}


def _result(route, ref, receipt, detail, qty, move, tracking):
    return {"company_id": route.access.company_id, "warehouse_id": route.access.warehouse_id, "location_id": route.location_id,
                "product_id": route.access.product.product_id, "receipt": receipt, "receipt_detail": detail, "quantity": qty,
                "operation_ref": ref, "stock_entry": move.voucher, **tracking}


def putaway_result(company_id, warehouse_id, operation_ref):
    company, _, _ = _scope(company_id, warehouse_id)
    row = frappe.db.get_value(DOCTYPE, {"company": company.company_id, "warehouse": warehouse_id,
                                       "operation_key": operation_key(company.company_id, operation_ref)},
                              ["product", "location", "source_receipt", "source_detail", "quantity", "operation_ref"],
                              as_dict=True)
    if not row:
        raise AccessError("putaway_not_found", 404, "No confirmed put-away was found.")
    route = _route(company_id, warehouse_id, row.product, row.location)
    move = recover_registered_putaway(route, operation_ref, row.source_receipt, row.source_detail,
                                      row.quantity, doctype=DOCTYPE)
    if not move:
        raise _invalid()
    return _result(route, row.operation_ref, row.source_receipt, row.source_detail, row.quantity, move,
                   _movement_tracking(route, move))


def _lock(scope, route):
    from smartstock.access import RECEIVE_STOCK, _require_company_access

    access = route.access
    company = _require_company_access(access.actor, access.company_id, for_update=True)
    if (company != scope[0] or RECEIVE_STOCK not in company.capabilities
            or not frappe.db.get_value("User", {"name": access.actor, "enabled": 1}, "name", for_update=True)
            or not frappe.db.get_value("SmartStock Warehouse Assignment",
                                       {"membership": company.membership, "warehouse": access.warehouse_id},
                                       "name", for_update=True)):
        raise AccessError("permission_denied", 403, "Receiving access changed.")
    for dt, filters in (
        ("SmartStock Warehouse", {"name": access.warehouse_id, "company": company.company_id,
                                  "warehouse": access.erpnext_warehouse, "active": 1}),
        ("SmartStock Location", {"name": route.location_id, "warehouse": access.warehouse_id,
                                 "erpnext_warehouse": route.shelf, "active": 1}),
        ("Warehouse", {"name": route.shelf, "company": access.erpnext_company, "disabled": 0,
                       "is_group": 0, "parent_warehouse": access.erpnext_warehouse}),
        ("SmartStock Company Product", {"name": access.product.product_id, "company": access.company_id,
                                        "item": access.product.erpnext_item, "active": 1}),
    ):
        if frappe.db.get_value(dt, filters, "name", for_update=True) != filters["name"]:
            raise _invalid()


def confirm_putaway(body):
    if not isinstance(body, dict) or set(body) - {"serial_numbers", "batch_number"} != {
        "company_id", "warehouse_id", "receipt", "receipt_detail", "product_id", "location_id", "quantity", "operation_ref"
    } or type(body["quantity"]) is not int or not 1 <= body["quantity"] <= 2_147_483_647:
        raise AccessError("validation_error", 400, "Use an exact receipt line and a positive whole quantity.")
    scope = _scope(body["company_id"], body["warehouse_id"])
    tracking = {}
    if "serial_numbers" in body:
        tracking["serial_numbers"] = serial_numbers(body["serial_numbers"])
    if "batch_number" in body:
        tracking["batch_number"] = stock_identity(body["batch_number"], "batch_number")
    route = _route(body["company_id"], body["warehouse_id"], body["product_id"], body["location_id"])
    access = route.access
    receipt, detail = _identifier(body["receipt"]), _identifier(body["receipt_detail"])
    qty, ref = body["quantity"], public_uuid(body["operation_ref"], "operation_ref")
    _lock(scope, route)
    existing = recover_registered_putaway(route, ref, receipt, detail, qty, for_update=True, doctype=DOCTYPE)
    if existing:
        if _movement_tracking(route, existing, lock=True) != tracking:
            raise AccessError("idempotency_conflict", 409, "The scanned identities changed.")
        return _result(route, ref, receipt, detail, qty, existing, tracking)

    from smartstock.blind_count_receipt_guard import require_stock_scope_clear
    from smartstock.orders import _as_erpnext

    require_stock_scope_clear(access.company_id, route.location_id, access.product.product_id)
    source = _remaining(scope, route, receipt, detail, lock=True)
    if source["remaining"] < qty:
        raise AccessError("putaway_quantity_unavailable", 409, "The receipt line has too few remaining units.")
    fields = _tracking_fields(route, receipt, source, tracking, qty)

    savepoint = f"putaway_{uuid4().hex}"
    frappe.db.savepoint(savepoint)
    try:
        with _as_erpnext():
            move = frappe.get_doc({"doctype": "Stock Entry", "stock_entry_type": "Material Transfer",
                                   "company": access.erpnext_company, "remarks": f"Put-away {ref} by {access.actor}",
                                   "items": [{"item_code": access.product.erpnext_item, "qty": qty,
                                              "s_warehouse": route.incoming_hold, "t_warehouse": route.shelf, **fields}]})
            move.flags.ignore_permissions = True
            move.insert()
            move.submit()
        checked = verified_putaway_movement(route, move.name, qty, for_update=True)
        if _movement_tracking(route, checked, lock=True) != tracking:
            raise _invalid()
        frappe.get_doc({"doctype": DOCTYPE, "company": access.company_id, "operation_ref": ref,
                        "operation_key": operation_key(access.company_id, ref), "product": access.product.product_id,
                        "warehouse": access.warehouse_id, "location": route.location_id, "incoming_hold": route.incoming_hold,
                        "shelf": route.shelf, "source_receipt": receipt, "source_detail": detail, "quantity": qty,
                        "stock_entry": checked.voucher, "stock_entry_detail": checked.child,
                        "actor": access.actor}).insert(ignore_permissions=True)
        return _result(route, ref, receipt, detail, qty, checked, tracking)
    except Exception:
        frappe.db.rollback(save_point=savepoint)
        raise


def _bundle(route, bundle, voucher_type, voucher, child, warehouse, quantity, lock):
    """Only a native bundle with the exact posting and one common lot is supported."""
    if not bundle:
        return {}
    item = route.access.product.erpnext_item
    filters = {"name": bundle, "company": route.access.erpnext_company, "warehouse": warehouse, "item_code": item,
               "voucher_type": voucher_type, "voucher_no": voucher, "voucher_detail_no": child,
               "type_of_transaction": "Inward" if quantity > 0 else "Outward", "docstatus": 1,
               "is_cancelled": 0, "is_rejected": 0, "total_qty": quantity}
    if frappe.db.get_value("Serial and Batch Bundle", filters, "name", for_update=lock) != bundle:
        raise _invalid()
    entries = _rows("Serial and Batch Entry", {"parent": bundle, "parenttype": "Serial and Batch Bundle",
                                               "parentfield": "entries", "docstatus": 1},
                    ["serial_no", "batch_no", "qty"], lock)
    batches = {row.batch_no or None for row in entries}
    if len(batches) != 1 or sum(row.qty for row in entries) != quantity:
        raise _invalid()
    result = {}
    batch = batches.pop()
    if batch:
        prefix = batch_name(item, "")
        if not batch.startswith(prefix):
            raise _invalid()
        result["batch_number"] = stock_identity(batch.removeprefix(prefix), "batch_number")
    if any(row.serial_no for row in entries):
        if len(entries) != abs(quantity) or any(row.qty != (1 if quantity > 0 else -1) for row in entries):
            raise _invalid()
        result["serial_numbers"] = serial_numbers([row.serial_no for row in entries])
    if not result:
        raise _invalid()
    return result


def _movement_tracking(route, move, *, lock=False):
    entries = _rows("Stock Ledger Entry", {"voucher_type": "Stock Entry", "voucher_no": move.voucher,
                                           "voucher_detail_no": move.child, "is_cancelled": 0},
                    ["warehouse", "serial_and_batch_bundle"], lock)
    identities = [_bundle(route, e.serial_and_batch_bundle, "Stock Entry", move.voucher, move.child, e.warehouse,
                          -move.quantity if e.warehouse == route.incoming_hold else move.quantity, lock) for e in entries]
    if len(identities) != 2 or identities[0] != identities[1]:
        raise _invalid()
    return identities[0]


def _tracking_fields(route, receipt, source, tracking, qty):
    serials = tracking.get("serial_numbers", [])
    batch = tracking.get("batch_number")
    if bool(serials) != source["serials"] or bool(batch) != source["batch"]:
        raise _invalid()
    if not tracking:
        return {}
    access = route.access
    item = access.product.erpnext_item
    detail = source["receipt_detail"]
    bundle = frappe.db.get_value("Purchase Receipt Item", {"name": detail, "parent": receipt},
                                 "serial_and_batch_bundle", for_update=True)
    if not bundle or not frappe.db.get_value(
        "Stock Ledger Entry", {"voucher_type": "Purchase Receipt", "voucher_no": receipt,
                               "voucher_detail_no": detail, "is_cancelled": 0, "serial_and_batch_bundle": bundle},
        "name", for_update=True,
    ):
        raise _invalid()
    original = _bundle(route, bundle, "Purchase Receipt", receipt, detail, route.incoming_hold, source["accepted"], True)
    if batch != original.get("batch_number") or set(original) != set(tracking):
        raise _invalid()
    fields = {"use_serial_batch_fields": 1}
    if batch:
        fields["batch_no"] = batch_name(item, batch)
    if serials:
        if len(serials) != qty or not set(serials).issubset(original["serial_numbers"]):
            raise _invalid()
        cards = _rows("Serial No", {"name": ["in", serials], "company": access.erpnext_company,
                                    "warehouse": route.incoming_hold, "status": "Active", "item_code": item},
                      ["name", "batch_no"], True)
        if sorted(card.name for card in cards) != serials or any(
            (card.batch_no or None) != fields.get("batch_no") for card in cards
        ):
            raise _invalid()
        fields["serial_no"] = "\n".join(serials)
    return fields
