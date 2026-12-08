"""Picking: the internal pick list and the move of reserved stock from shelves to staging."""

from typing import Any

import frappe

from smartstock.access import COMPANY, AccessError, public_uuid
from smartstock.members import _record_audit
from smartstock.orders import ORDER, _as_erpnext, _invalid, _locked_order, _manager, _shelves

STAGING_NAME = "SmartStock Staging"


def _reservations(sales_order: str) -> list:
    return frappe.get_all(
        "Stock Reservation Entry",
        {"voucher_type": "Sales Order", "voucher_no": sales_order, "docstatus": 1},
        ["name", "warehouse", "item_code", "reserved_qty", "voucher_detail_no"],
        order_by="creation asc, name asc",
    )


def _staging(erp_company: str) -> str:
    abbr = frappe.db.get_value("Company", erp_company, "abbr")
    name = f"{STAGING_NAME} - {abbr}"
    if frappe.db.exists("Warehouse", name):
        return name
    parent = frappe.db.get_value("Warehouse", {"company": erp_company, "is_group": 1, "parent_warehouse": ["is", "not set"]})
    doc = frappe.get_doc(
        {"doctype": "Warehouse", "company": erp_company, "warehouse_name": STAGING_NAME, "parent_warehouse": parent, "is_group": 0, "disabled": 0}
    )
    doc.flags.ignore_permissions = True
    return doc.insert().name


PUBLIC = ("sku", "name", "location_code", "quantity")


def _view(order, status: str, rows: list[dict]) -> dict[str, Any]:
    rows = [{k: r[k] for k in PUBLIC} for r in rows]
    return {
        "order_id": order.name,
        "external_order_id": order.external_order_id,
        "status": status,
        "lines": rows,
    }


def get_pick_list(company_id: str, order_id: str) -> dict[str, Any]:
    """The internal Kommissionierliste: item, quantity and shelf. Reads only."""
    access = _manager(public_uuid(company_id, "company_id"))
    order, status = _locked_order(access, order_id)
    if status not in ("confirmed", "picked", "return_pending", "dispatched"):
        raise AccessError("order_state", 409, "Only an order with reserved stock has a pick list.")
    if status != "confirmed":
        return _view(order, status, frappe.parse_json(order.pick_record or "[]"))
    shelf_of = _shelves(access.company_id)
    rows = [
        {
            "sku": frappe.db.get_value("SmartStock Company Product", {"company": access.company_id, "item": e.item_code}, "sku"),
            "name": frappe.db.get_value("Item", e.item_code, "item_name"),
            "location_code": shelf_of[e.warehouse]["code"],
            "quantity": int(e.reserved_qty),
        }
        for e in _reservations(order.sales_order)
    ]
    return _view(order, status, rows)


def confirm_pick(payload: dict[str, Any]) -> dict[str, Any]:
    """Move the whole reserved order from its shelves to staging and keep it allocated there."""
    unknown = sorted(set(payload) - {"company_id", "order_id"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = _manager(public_uuid(payload.get("company_id"), "company_id"))
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    order, status = _locked_order(access, payload.get("order_id"))
    if status == "picked":
        return _view(order, status, frappe.parse_json(order.pick_record or "[]"))
    if status != "confirmed" or not order.sales_order:
        raise AccessError("order_state", 409, "Only an order with reserved stock can be picked.")
    entries = _reservations(order.sales_order)
    if not entries:
        raise AccessError("reservation_failed", 409, "The order has no reservations to pick.")
    shelf_of = _shelves(access.company_id)
    staging = _staging(access.erpnext_company)
    record = [
        {
            "sku": frappe.db.get_value("SmartStock Company Product", {"company": access.company_id, "item": e.item_code}, "sku"),
            "name": frappe.db.get_value("Item", e.item_code, "item_name"),
            "location_code": shelf_of[e.warehouse]["code"],
            "quantity": int(e.reserved_qty),
            "item_code": e.item_code,
            "shelf": e.warehouse,
        }
        for e in entries
    ]
    from erpnext.stock.doctype.stock_reservation_entry.stock_reservation_entry import cancel_stock_reservation_entries

    with _as_erpnext():
        # ERPNext will not move reserved stock, so release the shelf reservation, move the pieces, and reserve them again at staging.
        cancel_stock_reservation_entries(voucher_type="Sales Order", voucher_no=order.sales_order, notify=False)
        transfer = frappe.get_doc(
            {
                "doctype": "Stock Entry",
                "stock_entry_type": "Material Transfer",
                "company": access.erpnext_company,
                "remarks": f"SmartStock pick of order {order.external_order_id} by {access.actor}",
                "items": [
                    {"item_code": e.item_code, "qty": e.reserved_qty, "s_warehouse": e.warehouse, "t_warehouse": staging}
                    for e in entries
                ],
            }
        )
        transfer.flags.ignore_permissions = True
        transfer.insert()
        transfer.submit()
        for e in entries:
            sre = frappe.new_doc("Stock Reservation Entry")
            sre.flags.ignore_permissions = True
            sre.item_code = e.item_code
            sre.warehouse = staging
            sre.voucher_type = "Sales Order"
            sre.voucher_no = order.sales_order
            sre.voucher_detail_no = e.voucher_detail_no
            sre.voucher_qty = frappe.db.get_value("Sales Order Item", e.voucher_detail_no, "stock_qty")
            sre.reserved_qty = e.reserved_qty
            sre.available_qty = frappe.db.get_value("Bin", {"item_code": e.item_code, "warehouse": staging}, "actual_qty")
            sre.company = access.erpnext_company
            sre.stock_uom = frappe.db.get_value("Item", e.item_code, "stock_uom")
            sre.reservation_based_on = "Qty"
            sre.save()
            sre.submit()
    staged = _reservations(order.sales_order)
    if sorted((e.item_code, e.warehouse, int(e.reserved_qty)) for e in staged) != sorted((e.item_code, staging, int(e.reserved_qty)) for e in entries):
        raise AccessError("reservation_failed", 409, "The staged reservation does not match the pick.")
    frappe.db.set_value(ORDER, order.name, {"status": "picked", "pick_record": frappe.as_json(record)})
    _record_audit(access.company_id, order.name, order.external_order_id, access.actor, "order_picked", {"status": status}, {"status": "picked", "stock_entry": transfer.name})
    return _view(order, "picked", record)


def dispatch_order(payload: dict[str, Any]) -> dict[str, Any]:
    """Ship the whole staged order through one ERPNext Delivery Note. A repeat returns the same note."""
    unknown = sorted(set(payload) - {"company_id", "order_id"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = _manager(public_uuid(payload.get("company_id"), "company_id"))
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    order, status = _locked_order(access, payload.get("order_id"))
    if status == "dispatched":
        return {"order_id": order.name, "status": status, "delivery_note": order.delivery_note}
    if status != "picked":
        raise AccessError("order_state", 409, "Only a picked order can be dispatched.")
    staging = _staging(access.erpnext_company)
    from erpnext.selling.doctype.sales_order.sales_order import make_delivery_note

    with _as_erpnext():
        note = make_delivery_note(order.sales_order)
        for row in note.items:
            row.warehouse = staging
        note.flags.ignore_permissions = True
        note.insert()
        note.submit()
    left = frappe.db.sql(
        "select coalesce(sum(actual_qty), 0) from `tabBin` where warehouse = %s", staging
    )[0][0]
    if note.docstatus != 1 or left < 0:
        raise AccessError("reservation_failed", 409, "The delivery did not match the staged stock.")
    frappe.db.set_value(ORDER, order.name, {"status": "dispatched", "delivery_note": note.name})
    _record_audit(access.company_id, order.name, order.external_order_id, access.actor, "order_dispatched", {"status": status}, {"status": "dispatched", "delivery_note": note.name})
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
    record = frappe.parse_json(order.pick_record or "[]")
    staging = _staging(access.erpnext_company)
    from erpnext.stock.doctype.stock_reservation_entry.stock_reservation_entry import cancel_stock_reservation_entries

    with _as_erpnext():
        cancel_stock_reservation_entries(voucher_type="Sales Order", voucher_no=order.sales_order, notify=False)
        transfer = frappe.get_doc(
            {
                "doctype": "Stock Entry",
                "stock_entry_type": "Material Transfer",
                "company": access.erpnext_company,
                "remarks": f"SmartStock return of order {order.external_order_id} by {access.actor}",
                "items": [{"item_code": r["item_code"], "qty": r["quantity"], "s_warehouse": staging, "t_warehouse": r["shelf"]} for r in record],
            }
        )
        transfer.flags.ignore_permissions = True
        transfer.insert()
        transfer.submit()
        so = frappe.get_doc("Sales Order", order.sales_order)
        if so.docstatus == 1:
            so.flags.ignore_permissions = True
            so.cancel()
    frappe.db.set_value(ORDER, order.name, {"status": "cancelled"})
    _record_audit(access.company_id, order.name, order.external_order_id, access.actor, "order_returned", {"status": status}, {"status": "cancelled", "stock_entry": transfer.name})
    return {"order_id": order.name, "status": "cancelled"}


def _page(title: str, reference: str, head: list[str], rows: list[list[str]]) -> str:
    esc = frappe.utils.escape_html
    cells = "".join(f"<th>{esc(h)}</th>" for h in head)
    body = "".join("<tr>" + "".join(f"<td>{esc(str(c))}</td>" for c in row) + "</tr>" for row in rows)
    return (
        f"<!doctype html><meta charset=utf-8><title>{esc(title)}</title>"
        "<style>body{font-family:sans-serif}table{border-collapse:collapse}td,th{border:1px solid #555;padding:4px 8px;text-align:left}</style>"
        f"<h1>{esc(title)}</h1><p>{esc(reference)}</p><table><tr>{cells}</tr>{body}</table>"
    )


def print_pick_list(company_id: str, order_id: str) -> dict[str, Any]:
    """The internal Kommissionierliste. Reads only: it changes no stock."""
    data = get_pick_list(company_id, order_id)
    rows = [[l["location_code"], l["sku"], l["name"], l["quantity"]] for l in data["lines"]]
    html = _page("Kommissionierliste", f"Bestellung {data['external_order_id']}", ["Lagerplatz", "Artikelnummer", "Bezeichnung", "Menge"], rows)
    return {"order_id": data["order_id"], "document": "pick_list", "html": html}


def print_delivery_note(company_id: str, order_id: str) -> dict[str, Any]:
    """The customer Lieferschein, built from the Delivery Note and without shelf codes. Reads only."""
    access = _manager(public_uuid(company_id, "company_id"))
    order, status = _locked_order(access, order_id)
    if status != "dispatched" or not order.delivery_note:
        raise AccessError("order_state", 409, "Only a dispatched order has a Lieferschein.")
    note = frappe.get_doc("Delivery Note", order.delivery_note)
    totals: dict[str, int] = {}
    names: dict[str, str] = {}
    for row in note.items:
        totals[row.item_code] = totals.get(row.item_code, 0) + int(row.qty)
        names[row.item_code] = row.item_name
    skus = {i: frappe.db.get_value("SmartStock Company Product", {"company": access.company_id, "item": i}, "sku") for i in totals}
    rows = [[skus[i], names[i], totals[i]] for i in totals]
    html = _page("Lieferschein", f"Bestellung {order.external_order_id} · {note.posting_date}", ["Artikelnummer", "Bezeichnung", "Menge"], rows)
    return {"order_id": order.name, "document": "delivery_note", "html": html}
