"""Quantities and history for installment returns against one ERPNext delivery."""

from collections import Counter
from decimal import Decimal

import frappe

from smartstock.access import AccessError
from smartstock.orders import PRODUCT, _invalid

SHIPMENT_RETURN = "SmartStock Shipment Return"


def remaining(order):
    original = frappe.get_doc("Delivery Note", order.delivery_note)
    counts = Counter()
    for item in original.items:
        counts[item.item_code] += Decimal(str(item.qty))
    names = frappe.get_all("Delivery Note", {"return_against": original.name, "is_return": 1, "docstatus": 1}, pluck="name")
    if names:
        for item in frappe.get_all("Delivery Note Item", {"parent": ["in", names], "parenttype": "Delivery Note"}, ["item_code", "qty"]):
            counts[item.item_code] -= abs(Decimal(str(item.qty)))
    return original, +counts


def available(order):
    if not order.sales_invoice or frappe.db.get_value("Sales Invoice", order.sales_invoice, "docstatus") != 1:
        raise AccessError("order_state", 409, "Issue the shipment invoice before requesting an installment return.")
    original, counts = remaining(order)
    if original.packed_items or any(row.conversion_factor != 1 for row in original.items):
        raise AccessError("order_state", 409, "Installment returns require individually shipped items in their stock units.")
    if any(row.serial_and_batch_bundle for row in original.items):
        raise AccessError("order_state", 409, "Tracked items require a return of the delivery's original serials and batches.")
    labels = {row.item: row.sku for row in frappe.get_all(PRODUCT, {"company": order.company}, ["item", "sku"])}
    if any(qty != int(qty) for qty in counts.values()):
        raise AccessError("order_state", 409, "Installment returns require whole quantities.")
    return [{"item_code": item, "sku": labels.get(item, item), "quantity": int(qty)} for item, qty in sorted(counts.items())]


def requested(lines):
    if lines is None:
        return None
    if not isinstance(lines, list) or not 1 <= len(lines) <= 100:
        raise _invalid("lines", "Send at least one return quantity.")
    counts = {}
    for line in lines:
        if not isinstance(line, dict) or set(line) != {"item_code", "quantity"}:
            raise _invalid("lines", "Provide an item and its quantity.")
        item, quantity = line["item_code"], line["quantity"]
        if not isinstance(item, str) or not item or len(item) > 140 or item in counts or type(quantity) is not int or not 1 <= quantity <= 999999:
            raise _invalid("lines", "Send different items and positive whole quantities.")
        counts[item] = quantity
    return counts


def restrict_document(doc, wanted):
    """Keep the native return links and rates while limiting quantity to this receipt."""
    left = dict(wanted)
    kept = []
    for item in doc.items:
        take = min(left.get(item.item_code, 0), abs(Decimal(str(item.qty))))
        if take:
            item.qty = -float(take)
            item.stock_qty = -float(take)
            kept.append(item)
            left[item.item_code] -= take
    if any(left.values()):
        raise _invalid("lines", "A return quantity exceeds the amount still available.")
    doc.set("items", kept)


def credit_notes(company_id):
    return frappe.get_all(SHIPMENT_RETURN, {"company": company_id, "credit_note": ["is", "set"]}, ["order", "shipment", "credit_note"])


def inspection_quantities(row):
    if not row.get("serial_and_batch_bundle"):
        return [{"qty": abs(row.get("stock_qty") or row.qty)}]
    entries = frappe.get_all("Serial and Batch Entry", {"parent": row.serial_and_batch_bundle}, ["serial_no", "batch_no", "qty"],
                             order_by="idx asc")
    batches = {}
    for entry in entries:
        line = batches.setdefault(entry.batch_no, {"qty": 0, "serials": []})
        line["qty"] += abs(entry.qty)
        if entry.serial_no:
            line["serials"].append(entry.serial_no)
    if not batches:
        raise AccessError("order_state", 409, "The return's original serial or batch entries are missing.")
    return [{"qty": line["qty"], "serial_no": "\n".join(line["serials"]), "batch_no": batch,
             "use_serial_batch_fields": 1} for batch, line in batches.items()]
