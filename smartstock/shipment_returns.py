"""Quantities and history for installment returns against one ERPNext delivery."""

from collections import Counter
from decimal import Decimal

import frappe

from smartstock import return_identities
from smartstock.access import AccessError
from smartstock.orders import PRODUCT, _invalid
from smartstock.receipt_rules import serial_numbers
from smartstock.return_quantities import ReturnQuantityConflict, remaining_by_delivery_detail, require_identity_totals

SHIPMENT_RETURN = "SmartStock Shipment Return"


def remaining(order):
    original = frappe.get_doc("Delivery Note", order.delivery_note)
    names = frappe.get_all("Delivery Note", {"return_against": original.name, "is_return": 1, "docstatus": 1}, pluck="name")
    returned = frappe.get_all("Delivery Note Item", {"parent": ["in", names], "parenttype": "Delivery Note"},
                              ["dn_detail", "item_code", "qty"]) if names else ()
    try:
        remaining = remaining_by_delivery_detail(((item.name, item.item_code, item.qty) for item in original.items),
                                                ((item.dn_detail, item.item_code, item.qty) for item in returned))
    except ReturnQuantityConflict:
        raise AccessError("return_quantity_conflict", 409, "The recorded returns do not match the original delivery quantities.") from None
    counts = Counter()
    for item in original.items:
        if item.name in remaining:
            counts[item.item_code] += remaining[item.name]
    return original, dict(counts)


def _remaining_installment(order):
    if not order.sales_invoice or frappe.db.get_value("Sales Invoice", order.sales_invoice, "docstatus") != 1:
        raise AccessError("order_state", 409, "Issue the shipment invoice before requesting an installment return.")
    original, counts = remaining(order)
    if original.packed_items or any(row.conversion_factor != 1 for row in original.items):
        raise AccessError("order_state", 409, "Installment returns require individually shipped items in their stock units.")
    if any(qty != int(qty) for qty in counts.values()):
        raise AccessError("order_state", 409, "Installment returns require whole quantities.")
    return original, {item: int(qty) for item, qty in counts.items()}


def _returnable_tracking(original, remaining_counts):
    stock = return_identities.stock_by_detail(original)
    tracked = return_identities.grouped(original, stock)
    try:
        require_identity_totals(remaining_counts, tracked)
    except ReturnQuantityConflict:
        raise AccessError("return_quantity_conflict", 409, "The available serials or lots do not match this delivery.") from None
    return stock, tracked


def available(order):
    original, counts = _remaining_installment(order)
    labels = {row.item: row.sku for row in frappe.get_all(PRODUCT, {"company": order.company}, ["item", "sku"])}
    _, tracked = _returnable_tracking(original, counts)
    return [{"item_code": item, "sku": labels.get(item, item), "quantity": qty, **return_identities.public(item, tracked.get(item))}
            for item, qty in sorted(counts.items())]


def plan(order, requests):
    original, available = _remaining_installment(order)
    wanted = available if requests is None else {
        item: choice["quantity"] if isinstance(choice, dict) else choice for item, choice in requests.items()
    }
    if not wanted or any(qty > available.get(item, 0) for item, qty in wanted.items()):
        raise _invalid("lines", "A return quantity exceeds the amount still available.")
    stock, choices = _returnable_tracking(original, available)
    tracked, mapped = return_identities.allocate(original, stock, choices, wanted, requests or {})
    return wanted, tracked, mapped


def requested(lines):
    if lines is None:
        return None
    if not isinstance(lines, list) or not 1 <= len(lines) <= 100:
        raise _invalid("lines", "Send at least one return quantity.")
    counts = {}
    for line in lines:
        if not isinstance(line, dict) or not {"item_code", "quantity"} <= set(line) or set(line) - {"item_code", "quantity", "serial_numbers", "batches"}:
            raise _invalid("lines", "Provide an item and its quantity.")
        item, quantity = line["item_code"], line["quantity"]
        if not isinstance(item, str) or not item or len(item) > 140 or item in counts or type(quantity) is not int or not 1 <= quantity <= 999999:
            raise _invalid("lines", "Send different items and positive whole quantities.")
        serials, batches = "serial_numbers" in line, "batches" in line
        if serials and batches:
            raise _invalid("lines", "Choose serial numbers or batch quantities.")
        if serials:
            counts[item] = {"quantity": quantity, "serial_numbers": serial_numbers(line["serial_numbers"])}
        elif batches:
            raw = line["batches"]
            if not isinstance(raw, dict) or not 1 <= len(raw) <= 100 or any(
                not isinstance(batch, str) or not 1 <= len(batch) <= 140 or type(qty) is not int or not 1 <= qty <= 999999
                for batch, qty in raw.items()
            ):
                raise _invalid("lines", "Use valid batches with positive whole quantities.")
            counts[item] = {"quantity": quantity, "batches": raw}
        else:
            counts[item] = quantity
    return counts


def restrict_document(doc, wanted, tracked=(), detail_quantities=None):
    """Keep the native return links and rates while limiting quantity to this receipt."""
    left = dict(wanted)
    details = dict(detail_quantities or {})
    kept = []
    for item in doc.items:
        take = min(left.get(item.item_code, 0), abs(Decimal(str(item.qty))))
        if item.item_code in tracked:
            take = min(take, details.get(item.dn_detail, 0))
        if take:
            item.qty = -float(take)
            item.stock_qty = -float(take)
            kept.append(item)
            left[item.item_code] -= take
            if item.dn_detail in details:
                details[item.dn_detail] -= take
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
    return split_batches(entries)


def split_batches(entries):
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
