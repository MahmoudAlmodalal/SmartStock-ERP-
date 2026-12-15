"""Trace invoice coverage from submitted stock movements, including installed parts."""
import frappe

from smartstock import assembly_parts, inventory_trace, repairs
from smartstock.access import AccessError, public_uuid
from smartstock.members import AUDIT, _record_audit
from smartstock.orders import ORDER, PRODUCT, _manager
from smartstock.receipt_rules import stock_identity


def snapshot(access, invoice, note):
    identities = inventory_trace.delivery_identities(invoice.company, note.name)
    for line in note.items:
        serials = identities.get(line.name, {}).get("serial_numbers", [])
        if not serials:
            continue
        days = frappe.utils.cint(frappe.get_cached_value("Item", line.item_code, "warranty_period"))
        for serial in serials:
            periods = {serial: days}
            build = inventory_trace._original_assembly(access, line.item_code, serial)
            for part in (build or {}).get("components", []):
                period = frappe.utils.cint(frappe.get_cached_value("Item", part["item_code"], "warranty_period")) or days
                periods.update(dict.fromkeys(part["serial_numbers"], period))
            _record_audit(access.company_id, invoice.name, serial, access.actor, "warranty_terms", {},
                          {"periods": periods, "date": str(invoice.posting_date)})


def _device(company, item, serial):
    rows = frappe.db.sql("""
        select distinct finished.serial_no, output.item_code
        from `tabSerial and Batch Entry` part
        join `tabStock Ledger Entry` input_row on input_row.serial_and_batch_bundle = part.parent
        join `tabStock Entry` m on m.name = input_row.voucher_no and input_row.voucher_type='Stock Entry'
        join `tabStock Ledger Entry` output on output.voucher_no=m.name and output.voucher_type='Stock Entry'
        join `tabSerial and Batch Entry` finished on finished.parent=output.serial_and_batch_bundle
        where input_row.company=%s and input_row.item_code=%s and part.serial_no=%s
        and input_row.actual_qty<0 and input_row.is_cancelled=0 and output.is_cancelled=0
        and output.company=input_row.company and output.actual_qty=1 and m.purpose='Manufacture'
        and m.docstatus=1 and finished.serial_no is not null
    """, (company, item, serial), as_dict=True)
    return (rows[0].item_code, rows[0].serial_no) if len(rows) == 1 else (item, serial)


def lookup(company_id, serial):
    access = _manager(public_uuid(company_id, "company_id"))
    serial = stock_identity(serial, "serial")
    native = frappe.db.get_value("Serial No", {"name": serial, "company": access.erpnext_company},
                                 ["name", "item_code", "warranty_expiry_date"], as_dict=True)
    sku = native and frappe.db.get_value(PRODUCT, {"company": company_id, "item": native.item_code}, "sku")
    if not sku or native.name != serial:
        raise AccessError("serial_not_found", 404, "Serial not found.")
    item, device = _device(access.erpnext_company, native.item_code, serial)
    build = inventory_trace._original_assembly(access, item, device)
    if device != serial and not any(serial in p["serial_numbers"] for p in (build or {}).get("components", [])):
        raise AccessError("serial_not_found", 404, "Assembly identity is ambiguous.")
    if build:
        order = frappe.db.get_value(ORDER, {"company": company_id, "work_order": build["work_order"]},
                                    ["name", "portal_reference"], as_dict=True)
        build["order_id"] = order.name if order else None
        build["display_code"] = order.portal_reference if order else None
        events = assembly_parts.histories(access, [build["work_order"]])[build["work_order"]]
        build["changes"] = [event["request"] for _, event in events]
        codes = assembly_parts.skus(access, [p["item_code"] for p in build["components"]])
        for part in build["components"]:
            part["sku"] = codes.get(part["item_code"], part["item_code"])
    movements = frappe.db.sql("""
        select distinct l.voucher_no, l.voucher_detail_no, l.voucher_type, l.posting_datetime, l.creation, l.actual_qty
        from `tabStock Ledger Entry` l join `tabSerial and Batch Entry` s on s.parent=l.serial_and_batch_bundle
        where l.company=%s and l.item_code=%s and s.serial_no=%s and l.is_cancelled=0
        and l.voucher_type='Delivery Note' order by l.posting_datetime desc, l.creation desc
    """, (access.erpnext_company, item, device), as_dict=True)
    invoices = inventory_trace._invoices(access.erpnext_company, movements)
    sales, returns = [], []
    for movement in movements:
        if movement.actual_qty > 0:
            returns.append(movement.voucher_no)
            continue
        for name in invoices.get(movement.voucher_detail_no, []):
            sale = frappe.db.get_value("Sales Invoice", name, ["name", "posting_date", "customer", "customer_name"], as_dict=True)
            sale.delivery = movement.voucher_no
            saved = frappe.db.get_value(AUDIT, {"company": company_id, "membership": name, "target_user": device,
                                                "action": "warranty_terms"}, "after")
            days = frappe.parse_json(saved)["periods"].get(serial) if saved else None
            days = frappe.utils.cint(days)
            expiry = frappe.utils.add_days(sale.posting_date, days) if days > 0 else None
            if not saved and device == serial and len(invoices) == 1:
                expiry = native.warranty_expiry_date
            remaining = frappe.utils.date_diff(expiry, frappe.utils.today()) if expiry else None
            sale.update({"expiry": str(expiry) if expiry else None, "days": max(0, remaining) if expiry else None,
                         "coverage": "unknown" if not expiry else "active" if remaining >= 0 else "expired"})
            sales.append(sale)
    return {"serial": serial, "sku": sku, "device": device, "build": build, "sales": sales,
            "returns": returns, "repairs": repairs.device_trace_summary(access, device),
            "installations": repairs.device_installation_summary(access, device)}
