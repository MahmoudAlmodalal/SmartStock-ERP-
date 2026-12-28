"""Company-scoped replenishment transfers of unallocated, whole, untracked units.

Reservation physically segregates free stock into a dedicated ERPNext outbound
warehouse. The validated buffer warehouses are outside SmartStock shelves.
"""
import json
from decimal import Decimal

import frappe

from smartstock import access
from smartstock.access import AccessError, public_uuid
from smartstock.transfer_wiring import parse_approvers

TRANSFER = "SmartStock Transfer"
EVENT = "SmartStock Transfer Event"
BUFFER_NAMES = {"reserved": "Transfer Outbound", "transit": "Transfer Transit", "received": "Transfer Inbound"}
BUFFERS = tuple(BUFFER_NAMES)
_WRITE = object()


def _config(company_id):
    config = frappe.conf.get("smartstock_interwarehouse")
    route = config.get(company_id) if isinstance(config, dict) else None
    return route if isinstance(route, dict) else {}


def _approvers(company_id):
    return parse_approvers(frappe.conf.get("smartstock_transfer_approvers"), company_id)


def enabled(company):
    route = _config(company.company_id)
    actors = route.get("operators")
    return (
        route.get("enabled") is True
        and isinstance(actors, list) and company.actor in actors
        and bool({"dispatch_orders", "manage_orders"}.intersection(company.capabilities))
        and all(isinstance(route.get(k), str) and route[k].strip() for k in ("source", "destination", *BUFFERS))
        and route["source"] != route["destination"]
        and len({route[k] for k in BUFFERS}) == 3
        and bool(_approvers(company.company_id))
    )


def _conflict():
    raise AccessError("transfer_conflict", 409, "Check the transfer status, route and available stock.")


def _denied():
    raise AccessError("permission_denied", 403, "Transfer access denied.")


def _invalid():
    raise AccessError("validation_error", 400, "Invalid transfer request.")


def _context(company_id, *, write=False):
    company = access.require_company_access(company_id)
    if write:
        # Lock membership and the company before checking assignments or posting.
        company = access._require_company_access(company.actor, company.company_id, for_update=True)
    if not enabled(company):
        _denied()
    route = _config(company.company_id)
    for key in ("source", "destination"):
        wh = public_uuid(route[key], key)
        if not frappe.db.get_value("SmartStock Warehouse Assignment", {
            "membership": company.membership, "warehouse": wh,
        }, "name", for_update=write):
            _denied()
        parent = frappe.db.get_value("SmartStock Warehouse", {
            "company": company.company_id, "active": 1, "name": wh,
        }, "warehouse", for_update=write)
        if not parent or not frappe.db.get_value("Warehouse", {
            "name": parent, "company": company.erpnext_company, "disabled": 0, "is_group": 1,
        }, "name", for_update=write):
            _conflict()
    return company, route


def _route_key(route):
    return json.dumps([route[k] for k in ("source", "destination", *BUFFERS)])


def _location(company, warehouse, location):
    row = frappe.db.get_value("SmartStock Location", {
        "warehouse": warehouse, "name": location, "active": 1,
    }, ["erpnext_warehouse", "location_code"], as_dict=True, for_update=True)
    parent = frappe.db.get_value("SmartStock Warehouse", warehouse, "warehouse", for_update=True)
    if not row or not frappe.db.get_value("Warehouse", {
        "name": row["erpnext_warehouse"], "parent_warehouse": parent,
        "company": company.erpnext_company, "disabled": 0, "is_group": 0,
    }, "name", for_update=True):
        _conflict()
    return row


def _product(company, sku):
    product = frappe.db.get_value("SmartStock Company Product", {
        "company": company.company_id, "sku": sku, "active": 1,
    }, ["name", "item", "sku"], as_dict=True, for_update=True)
    if not product or product["sku"] != sku:
        _conflict()
    if not frappe.db.get_value("Item", {
        "name": product["item"], "disabled": 0, "is_stock_item": 1,
        "has_serial_no": 0, "has_batch_no": 0,
    }, "name", for_update=True):
        raise AccessError("transfer_item", 409, "Only active untracked stock items are supported.")
    return product


def _insert(doctype, fields):
    doc = frappe.get_doc({"doctype": doctype, **fields})
    doc.flags.transfer_command = _WRITE
    return doc.insert(ignore_permissions=True).name


def _saved(company, route, ref, body=None):
    event = frappe.db.get_value(EVENT, {
        "company": company.company_id, "operation_ref": ref,
    }, ["actor", "request_body", "response", "route_key"], as_dict=True, for_update=body is not None)
    if not event:
        return None
    if (event["actor"] != company.actor or event["route_key"] != _route_key(route)
            or (body is not None and json.loads(event["request_body"]) != body)):
        raise AccessError("idempotency_conflict", 409, "Transfer reference is already used.")
    return json.loads(event["response"])


def transfer_result(company_id, operation_ref):
    company, route = _context(company_id)
    saved = _saved(company, route, public_uuid(operation_ref, "operation_ref"))
    return {"status": "recorded", "result": saved} if saved else {"status": "unconfirmed"}


def _record(company, route, body, transfer_id, status, revision, entry=None):
    result = {"transfer_id": transfer_id, "operation_ref": body["operation_ref"],
              "status": status, "revision": revision, "stock_entry": entry}
    _insert(EVENT, {
        "company": company.company_id, "actor": company.actor, "transfer": transfer_id,
        "operation_ref": body["operation_ref"], "request_body": json.dumps(body),
        "response": json.dumps(result), "route_key": _route_key(route), "stock_entry": entry,
    })
    return result


def _quantity(value):
    if type(value) is not int or not 1 <= value <= 999999999:
        _invalid()
    return value


def request_transfer(payload):
    if set(payload) != {"company_id", "operation_ref", "source_location", "destination_location", "sku", "quantity"}:
        _invalid()
    company, route = _context(payload["company_id"], write=True)
    ref = public_uuid(payload["operation_ref"], "operation_ref")
    src = public_uuid(payload["source_location"], "source_location")
    dst = public_uuid(payload["destination_location"], "destination_location")
    sku, qty = payload["sku"], _quantity(payload["quantity"])
    if not isinstance(sku, str) or not 1 <= len(sku.strip()) <= 64 or sku.strip() != sku:
        _invalid()
    body = {**payload, "operation_ref": ref}
    if replay := _saved(company, route, ref, body):
        return replay
    product = _product(company, sku)
    source = _location(company, route["source"], src)
    destination = _location(company, route["destination"], dst)
    transfer_id = _insert(TRANSFER, {
        "company": company.company_id, "requested_by": company.actor, "quantity": qty, "received_qty": 0,
        "product": product["name"], "sku": sku, "item": product["item"], "source_location": src,
        "destination_location": dst, "source_stock": source["erpnext_warehouse"],
        "destination_stock": destination["erpnext_warehouse"], "route_key": _route_key(route),
        "status": "requested", "revision": 1,
    })
    return _record(company, route, body, transfer_id, "requested", 1)


def _stock(item, warehouse):
    row = frappe.db.get_value("Bin", {"item_code": item, "warehouse": warehouse},
                              ["actual_qty", "reserved_stock"], as_dict=True, for_update=True)
    if not row:
        return Decimal(0), Decimal(0)
    return Decimal(str(row["actual_qty"])), Decimal(str(row["reserved_stock"] or 0))


def _check_buffers(company, route, item):
    # Never draw from another transfer to conceal lost goods or an external posting.
    expected = dict.fromkeys(BUFFERS, 0)
    rows = frappe.db.get_values(TRANSFER, {"company": company.company_id, "item": item},
                                ["route_key", "quantity", "received_qty", "status"],
                                as_dict=True, for_update=True)
    for row in rows:
        if row["status"] in ("requested", "closed", "cancelled", "returned"):
            continue
        if row["route_key"] != _route_key(route):
            _conflict()
        if row["status"] in ("reserved", "prepared"):
            expected["reserved"] += row["quantity"]
        elif row["status"] in ("in_transit", "received", "loss_hold", "damage_hold"):
            expected["transit"] += row["quantity"] - row["received_qty"]
            expected["received"] += row["received_qty"]
        else:
            _conflict()
    for key in BUFFERS:
        if _stock(item, route[key]) != (expected[key], 0):
            _conflict()


def _post(company, row, ref, source, target, qty):
    from smartstock.orders import _as_erpnext

    item = row["item"]
    with _as_erpnext():
        entry = frappe.get_doc({
            "doctype": "Stock Entry", "stock_entry_type": "Material Transfer",
            "company": company.erpnext_company,
            "remarks": f"SmartStock transfer {row['name']}, operation {ref} by {company.actor}",
            "items": [{"item_code": item, "qty": qty, "s_warehouse": source, "t_warehouse": target}],
        })
        entry.flags.ignore_permissions = True
        entry.insert()
        entry.submit()
    movements = frappe.db.get_values("Stock Ledger Entry", {
        "voucher_type": "Stock Entry", "voucher_no": entry.name, "is_cancelled": 0,
    }, ["item_code", "warehouse", "actual_qty"], as_dict=True, for_update=True)
    if len(movements) != 2 or {(r["item_code"], r["warehouse"], Decimal(str(r["actual_qty"])))
                               for r in movements} != {(item, source, -qty), (item, target, qty)}:
        _conflict()
    return entry.name


def _check_route(company, route, row):
    product = _product(company, row["sku"])
    if (product["name"], product["item"]) != (row["product"], row["item"]):
        _conflict()
    for key in ("source", "destination"):
        shelf = _location(company, route[key], row[key + "_location"])
        if shelf["erpnext_warehouse"] != row[key + "_stock"]:
            _conflict()
    for key in BUFFERS:
        warehouse = route[key]
        actual = frappe.db.get_value("Warehouse", {
            "name": warehouse, "company": company.erpnext_company, "disabled": 0, "is_group": 0,
        }, ["name", "warehouse_name"], as_dict=True, for_update=True)
        if (not actual or actual["name"] != warehouse or actual["warehouse_name"] != BUFFER_NAMES[key]
                or frappe.db.get_value("SmartStock Location", {"erpnext_warehouse": warehouse},
                                       "name", for_update=True)):
            _conflict()


def _can_approve(company, row):
    return (company.actor in _approvers(company.company_id)
            and "approve_operations" in company.capabilities and company.actor != row["requested_by"])


def _step(company, route, row, body):
    action, status, qty = body["action"], row["status"], row["quantity"]
    received = row["received_qty"]
    reserve, truck, inbound = (route[k] for k in BUFFERS)
    if action == "reserve" and status == "requested":
        if not _can_approve(company, row):
            _denied()
        return "reserved", (row["source_stock"], reserve, qty)
    if action == "prepare" and status == "reserved":
        return "prepared", None
    if action == "dispatch" and status == "prepared":
        return "in_transit", (reserve, truck, qty)
    if action == "receive" and status == "in_transit":
        if received + body["quantity"] > qty:
            _conflict()
        return ("received" if received + body["quantity"] == qty else "in_transit"), (truck, inbound, body["quantity"])
    if action == "close" and status == "received" and received == qty:
        return "closed", (inbound, row["destination_stock"], qty)
    if action in ("damage", "loss") and status == "in_transit":
        return action + "_hold", None
    if action == "clear" and status in ("damage_hold", "loss_hold"):
        if not _can_approve(company, row) or company.actor == row["reported_by"]:
            _denied()
        _check_route(company, route, row)
        _check_buffers(company, route, row["item"])
        return "in_transit", None
    if action == "cancel" and status in ("requested", "reserved", "prepared"):
        if company.actor != row["requested_by"] and not _can_approve(company, row):
            _denied()
        return "cancelled", None if status == "requested" else (reserve, row["source_stock"], qty)
    if action == "return" and status == "in_transit" and not received:
        if not _can_approve(company, row):
            _denied()
        return "returned", (truck, row["source_stock"], qty)
    _conflict()


_PUBLIC = ["name", "sku", "source_location", "destination_location", "quantity", "reported_by", "hold_reason",
           "received_qty", "requested_by", "status", "revision"]


def advance_transfer(payload):
    action = payload.get("action")
    fields = {"company_id", "transfer_id", "operation_ref", "revision", "action"}
    if action == "receive":
        fields.add("quantity")
        _quantity(payload.get("quantity"))
    if action in ("cancel", "return", "damage", "loss", "clear"):
        fields.add("reason")
        reason = payload.get("reason")
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 140:
            _invalid()
    if set(payload) != fields or not isinstance(action, str):
        _invalid()
    company, route = _context(payload["company_id"], write=True)
    ref = public_uuid(payload["operation_ref"], "operation_ref")
    transfer_id = public_uuid(payload["transfer_id"], "transfer_id")
    revision = _quantity(payload["revision"])
    body = {**payload, "operation_ref": ref}
    if replay := _saved(company, route, ref, body):
        return replay
    row = frappe.db.get_value(TRANSFER, {"name": transfer_id, "company": company.company_id},
                              [*_PUBLIC, "route_key", "product", "item", "source_stock", "destination_stock"],
                              as_dict=True, for_update=True)
    if not row or row["route_key"] != _route_key(route) or row["revision"] != revision:
        _conflict()
    status, movement = _step(company, route, row, body)
    entry = None
    if movement:
        _check_route(company, route, row)
        _check_buffers(company, route, row["item"])
        on_hand, reserved = _stock(row["item"], movement[0])
        if movement[0] == movement[1] or reserved < 0 or on_hand - reserved < movement[2]:
            _conflict()
        from smartstock.blind_count_receipt_guard import require_stock_scope_clear
        for key in ("source", "destination"):
            if row[key + "_stock"] in movement[:2]:
                require_stock_scope_clear(company.company_id, row[key + "_location"], row["product"])
        entry = _post(company, row, ref, *movement)
    changes = {"status": status, "revision": revision + 1}
    if action == "receive":
        changes["received_qty"] = row["received_qty"] + body["quantity"]
    if action == "reserve":
        changes["approved_by"] = company.actor
    if action in ("damage", "loss"):
        changes.update(reported_by=company.actor, hold_reason=body["reason"])
    if action == "clear":
        changes.update(reported_by=None, hold_reason=None)
    frappe.db.set_value(TRANSFER, transfer_id, changes)
    return _record(company, route, body, transfer_id, status, revision + 1, entry)


def list_transfer_options(company_id):
    company, route = _context(company_id)
    result = {}
    for side in ("source", "destination"):
        result[side] = {
            "name": frappe.db.get_value("SmartStock Warehouse", route[side], "warehouse"),
            "locations": frappe.get_all("SmartStock Location", {"warehouse": route[side], "active": 1},
                                        ["name", "location_code"], order_by="location_code asc"),
        }
    return result


def list_transfers(company_id):
    company, route = _context(company_id)
    rows = frappe.get_all(TRANSFER, {"company": company.company_id, "route_key": _route_key(route)},
                          _PUBLIC, order_by="modified desc")
    active = []
    for row in rows:
        status = row["status"]
        if status in ("closed", "cancelled", "returned"):
            continue
        approve = _can_approve(company, row)
        actions = []
        if status == "requested" and approve:
            actions.append("reserve")
        if status == "reserved":
            actions.append("prepare")
        if status == "prepared":
            actions.append("dispatch")
        if status in ("requested", "reserved", "prepared") and (approve or company.actor == row["requested_by"]):
            actions.append("cancel")
        if status == "in_transit":
            actions.extend(["receive", "damage", "loss"])
            if not row["received_qty"] and approve:
                actions.append("return")
        if status == "received":
            actions.append("close")
        if status in ("damage_hold", "loss_hold") and approve and company.actor != row["reported_by"]:
            actions.append("clear")
        active.append({**row, "actions": actions})
    return {"transfers": active}
