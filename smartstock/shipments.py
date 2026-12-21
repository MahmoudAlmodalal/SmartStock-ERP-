"""Company-scoped shipment records for orders dispatched in installments."""

from collections import Counter
from decimal import Decimal, InvalidOperation

import frappe

from smartstock.access import AccessError, public_uuid
from smartstock.orders import PRODUCT, _invalid

SHIPMENT = "SmartStock Shipment"


def locate(order, shipment_id, *, write=False):
    if shipment_id is None:
        return None
    name = public_uuid(shipment_id, "shipment_id")
    if not frappe.db.get_value(SHIPMENT, {"name": name, "company": order.company, "order": order.name}, "name", for_update=write):
        raise AccessError("shipment_not_found", 404, "Choose a shipment of this order.")
    return frappe.get_doc(SHIPMENT, name)


def list_for_orders(company_id, order_ids):
    if not order_ids:
        return []
    return frappe.get_all(
        SHIPMENT, {"company": company_id, "order": ["in", order_ids]},
        ["name", "order", "delivery_note", "sales_invoice", "status", "partial_return_id", "delivery_return", "request_json"],
        order_by="creation asc, name asc",
    )


def financial_rows(company_id):
    return frappe.get_all(SHIPMENT, {"company": company_id}, ["name", "sales_invoice", "credit_note", "billing_snapshot"])


def public(row):
    return {
        "shipment_id": row.name, "delivery_note": row.delivery_note, "sales_invoice": row.sales_invoice or None,
        "lines": frappe.parse_json(row.request_json)["lines"], "status": row.status,
        "return_id": row.partial_return_id or None, "delivery_return": row.delivery_return or None,
    }


def quantities(lines):
    if lines is None:
        return None
    if not isinstance(lines, list) or not 1 <= len(lines) <= 100:
        raise _invalid("lines", "Send a list of quantities to ship.")
    wanted = {}
    for row in lines:
        if not isinstance(row, dict) or set(row) != {"item_code", "quantity"}:
            raise _invalid("lines", "Send an item and quantity for each shipment line.")
        item, qty = row["item_code"], row["quantity"]
        if not isinstance(item, str) or not 1 <= len(item) <= 140 or item in wanted or type(qty) is not int or not 1 <= qty <= 999999:
            raise _invalid("lines", "Use distinct items and positive whole quantities.")
        wanted[item] = qty
    return wanted


def open_reservations(order, warehouse, *, for_update=False):
    return frappe.db.get_values(
        "Stock Reservation Entry",
        {"voucher_type": "Sales Order", "voucher_no": order.sales_order, "warehouse": warehouse, "docstatus": 1},
        ["voucher_detail_no", "item_code", "reserved_qty", "delivered_qty"], as_dict=True, for_update=for_update,
    )


def pending(reservations, key):
    result = Counter()

    def unverified():
        return AccessError("reservation_failed", 409, "The staged reservations need review before shipping.")

    for row in reservations:
        identity = row.get(key)
        if not isinstance(identity, str) or not identity.strip():
            raise unverified()
        try:
            reserved = Decimal(str(row.reserved_qty))
            delivered = Decimal(str(row.delivered_qty if row.delivered_qty is not None else 0))
        except (InvalidOperation, ValueError) as error:
            raise unverified() from error
        # Reject an inconsistent row before it can hide units from another
        # reservation for the same SKU or Sales Order line in the total.
        if not reserved.is_finite() or not delivered.is_finite() or not 0 <= delivered <= reserved:
            raise unverified()
        remaining = reserved - delivered
        if remaining:
            result[identity] += remaining
    return result


def lines(company_id, counts):
    if not counts:
        return []
    products = frappe.get_all(PRODUCT, {"company": company_id, "item": ["in", list(counts)]}, ["item", "sku"])
    skus = {row.item: row.sku for row in products}
    if any(quantity != int(quantity) for quantity in counts.values()):
        raise AccessError("order_state", 409, "Split shipments require whole stock units.")
    return [{"item_code": item, "sku": skus.get(item, item), "quantity": int(quantity)} for item, quantity in sorted(counts.items())]


def select_note_lines(note, wanted, reserved):
    if note.packed_items or any(row.conversion_factor != 1 for row in note.items):
        raise AccessError("order_state", 409, "Split shipments require individually shipped items in their stock units.")
    left = dict(wanted)
    selected = []
    for row in note.items:
        qty = min(left.get(row.item_code, 0), Decimal(str(row.qty)), reserved.get(row.so_detail, 0))
        if qty:
            row.qty = row.stock_qty = float(qty)
            selected.append(row)
            left[row.item_code] -= qty
    if any(left.values()):
        raise AccessError("reservation_failed", 409, "Shipment quantities do not match the staged reservations.")
    note.set("items", selected)
