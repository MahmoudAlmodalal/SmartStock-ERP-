"""Bind scanned shelf units to native reservations and outgoing delivery rows."""

from collections import defaultdict

import frappe

from smartstock.orders import _invalid


def select(entry, quantity, serials):
    from erpnext.stock.doctype.stock_reservation_entry.stock_reservation_entry import get_available_serial_nos_to_reserve

    if serials is None or len(serials) != quantity:
        raise _invalid("serial_numbers", "Scan one serial number for each picked unit.")
    has_serial, has_batch = frappe.db.get_value("Item", entry.item_code, ["has_serial_no", "has_batch_no"])
    if not has_serial:
        raise _invalid("serial_numbers", "This item does not take serial numbers.")
    available = {row[0]: row[2] if has_batch else None for row in get_available_serial_nos_to_reserve(
        entry.item_code, entry.warehouse, bool(has_batch), ignore_sre=entry.name,
    ) or []}
    if any(serial not in available for serial in serials):
        raise _invalid("serial_numbers", "A scanned serial is unavailable on the selected shelf or reserved for another order.")
    return [(serial, available[serial]) for serial in serials]


def transfer_rows(item, quantity, source, target, units):
    common = {"item_code": item, "s_warehouse": source, "t_warehouse": target}
    if not units:
        return [{**common, "qty": quantity}]
    lots = defaultdict(list)
    for serial, batch in units:
        lots[batch].append(serial)
    return [{**common, "qty": len(serials), "serial_no": "\n".join(serials), "batch_no": batch,
             "use_serial_batch_fields": 1} for batch, serials in lots.items()]


def dispatch(note, record):
    picked = defaultdict(set)
    for line in record:
        picked[line["item_code"]].update(s for s, _ in line.get("picked_serials", []))
    expected = []
    used = set()
    for row in note.items:
        if not frappe.get_cached_value("Item", row.item_code, "has_serial_no"):
            expected.append([])
            continue
        reservation = frappe.qb.DocType("Stock Reservation Entry")
        entry = frappe.qb.DocType("Serial and Batch Entry")
        reserved = (
            frappe.qb.from_(reservation).join(entry).on(entry.parent == reservation.name)
            .select(entry.serial_no)
            .where((reservation.voucher_type == "Sales Order") & (reservation.voucher_no == row.against_sales_order)
                   & (reservation.docstatus == 1) & (reservation.warehouse == row.warehouse)
                   & (entry.parenttype == "Stock Reservation Entry") & (entry.parentfield == "sb_entries")
                   & (reservation.voucher_detail_no == row.so_detail) & (entry.delivered_qty < entry.qty))
            .orderby(reservation.creation, reservation.name, entry.idx).run(pluck=True)
        )
        count = int(row.stock_qty or row.qty)
        serials = [serial for serial in reserved if serial not in used][:count]
        if len(set(serials)) != count or not set(serials) <= picked[row.item_code]:
            raise _invalid("serial_numbers", "The staged serials no longer match the shipment.")
        expected.append(sorted(serials))
        used.update(serials)
        row.update({"serial_no": "\n".join(serials), "batch_no": None, "use_serial_batch_fields": 1})
    return expected


def verify_delivery(note, expected):
    if any(expected):
        from smartstock.inventory_trace import delivery_identities

        posted = delivery_identities(note.company, note.name)
        if [posted.get(r.name, {}).get("serial_numbers", []) for r in note.items] != expected:
            raise _invalid("serial_numbers", "Delivery serials differ from the confirmed pick.")
