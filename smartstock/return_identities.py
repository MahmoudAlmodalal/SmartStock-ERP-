"""Select specific serials or lots from the ERPNext return history of a delivery."""

from collections import Counter, defaultdict

import frappe

from smartstock.orders import _invalid
from smartstock.receipt_rules import batch_name


def stock_by_detail(original):
    from erpnext.controllers.sales_and_purchase_return import get_available_serial_batches

    if not original.items:
        return {}
    return get_available_serial_batches("dn_detail", "Delivery Note Item", [row.name for row in original.items])


def grouped(original, stock):
    result = defaultdict(lambda: {"serial_numbers": set(), "batches": Counter()})
    for row in original.items:
        flags = frappe.get_cached_value("Item", row.item_code, ["has_serial_no", "has_batch_no"], as_dict=True)
        if not (flags.has_serial_no or flags.has_batch_no):
            continue
        item = result[row.item_code]
        item["kind"] = "serial" if flags.has_serial_no else "batch"
        data = stock.get(row.name)
        if not data:
            continue
        item["serial_numbers"].update(serial for serial, qty in data.serial_nos.items() if qty > 0)
        item["batches"].update({batch: qty for batch, qty in data.batches.items() if qty > 0})
    return result


def public(item, choice):
    if not choice:
        return {}
    if choice["kind"] == "serial":
        return {"tracking": "serial", "serial_numbers": sorted(choice["serial_numbers"])}
    return {"tracking": "batch", "batches": [
        {"batch_id": batch, "batch_number": batch.removeprefix(batch_name(item, "")), "quantity": int(qty)}
        for batch, qty in sorted(choice["batches"].items()) if qty > 0
    ]}


def allocate(original, stock, wanted, requests):
    choices = grouped(original, stock)
    if any(key not in choices for key, request in requests.items() if isinstance(request, dict)):
        raise _invalid("lines", "This item does not use serial numbers or batches.")
    mapped = {}
    for item, quantity in wanted.items():
        if item not in choices:
            continue
        choice = choices[item]
        request = requests.get(item) or {}
        if not isinstance(request, dict):
            raise _invalid("lines", "Select the returned serial numbers or batches.")
        # With no selection, receive the remainder of the delivery while retaining its identities.
        all_remaining = item not in requests
        if choice["kind"] == "serial":
            names = set(request.get("serial_numbers", choice["serial_numbers"] if all_remaining else []))
            if len(names) != quantity or not names <= choice["serial_numbers"]:
                raise _invalid("lines", "Use one still-returnable serial from this shipment for each unit.")
            for row in original.items:
                data = stock.get(row.name)
                if row.item_code != item or not data:
                    continue
                picked = sorted(names & {serial for serial, qty in data.serial_nos.items() if qty > 0})
                if picked:
                    mapped[row.name] = frappe._dict(quantity=len(picked), serial_nos=picked, batches={},
                                                   serial_nos_valuation=data.serial_nos_valuation, batches_valuation={})
                    names.difference_update(picked)
            if names:
                raise _invalid("lines", "A serial could not be matched to its original delivery line.")
        else:
            batches = dict(request.get("batches", choice["batches"] if all_remaining else {}))
            if sum(batches.values()) != quantity or any(qty > choice["batches"].get(batch, 0) for batch, qty in batches.items()):
                raise _invalid("lines", "Select quantities from the remaining original batches.")
            for row in original.items:
                data = stock.get(row.name)
                if row.item_code != item or not data:
                    continue
                picked = {batch: min(qty, data.batches.get(batch, 0)) for batch, qty in batches.items()
                          if qty > 0 and data.batches.get(batch, 0) > 0}
                if picked:
                    mapped[row.name] = frappe._dict(quantity=sum(picked.values()), serial_nos=[], batches=picked,
                                                   serial_nos_valuation={}, batches_valuation=data.batches_valuation)
                    for batch, qty in picked.items():
                        batches[batch] -= qty
            if any(batches.values()):
                raise _invalid("lines", "A batch could not be matched to its original delivery line.")
    return {item for item in wanted if item in choices}, mapped


def attach_to_return(back, mapped):
    from erpnext.controllers.sales_and_purchase_return import make_serial_batch_bundle_for_return

    for row in back.items:
        info = mapped.get(row.dn_detail)
        if info:
            bundle = make_serial_batch_bundle_for_return(info, row, back)
            row.db_set("serial_and_batch_bundle", bundle)
