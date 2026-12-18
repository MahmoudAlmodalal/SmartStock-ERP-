"""Trace native serial and batch ledger entries inside one company."""

from collections import defaultdict
from decimal import Decimal

import frappe
from frappe.query_builder.functions import Sum
from frappe.utils import get_datetime
from pypika.enums import Order

from smartstock.access import public_uuid
from smartstock.catalog import PRODUCT, _manager
from smartstock.orders import _invalid
from smartstock.receipt_rules import batch_name, format_quantity, page_window, stock_identity


def delivery_identities(company, delivery_note):
    ledger = frappe.qb.DocType("Stock Ledger Entry")
    entry = frappe.qb.DocType("Serial and Batch Entry")
    rows = (
        frappe.qb.from_(ledger).join(entry).on(entry.parent == ledger.serial_and_batch_bundle)
        .select(ledger.voucher_detail_no, ledger.item_code, entry.serial_no, entry.batch_no)
        .where((ledger.company == company) & (ledger.voucher_type == "Delivery Note")
               & (ledger.voucher_no == delivery_note) & (ledger.is_cancelled == 0)
               & (entry.parenttype == "Serial and Batch Bundle"))
        .run(as_dict=True)
    )
    collected = defaultdict(lambda: {"serial_numbers": set(), "batch_numbers": set()})
    for row in rows:
        fields = collected[row.voucher_detail_no]
        if row.serial_no:
            fields["serial_numbers"].add(row.serial_no)
        if row.batch_no:
            fields["batch_numbers"].add(row.batch_no.removeprefix(batch_name(row.item_code, "")))
    return {name: {field: sorted(values) for field, values in fields.items() if values} for name, fields in collected.items()}


def trace(company_id, product_id, kind, identifier, page=None, page_size=None, after_movement=None):
    access = _manager(public_uuid(company_id, "company_id"))
    product_id = public_uuid(product_id, "product_id")
    product = frappe.db.get_value(PRODUCT, {"company": access.company_id, "name": product_id}, ["item", "sku"], as_dict=True)
    if not product:
        raise _invalid("product_id", "Choose a product from this company.")
    if kind not in ("serial", "batch"):
        raise _invalid("kind", "Choose serial or batch.")
    identifier = stock_identity(identifier, "identifier")
    page, size, offset = page_window(page, page_size)
    ledger = frappe.qb.DocType("Stock Ledger Entry")
    entry = frappe.qb.DocType("Serial and Batch Entry")
    condition = entry.serial_no == identifier if kind == "serial" else entry.batch_no.isin([identifier, batch_name(product.item, identifier)])
    query = (
        frappe.qb.from_(ledger).join(entry).on(entry.parent == ledger.serial_and_batch_bundle)
        .where((ledger.company == access.erpnext_company) & (ledger.item_code == product.item)
               & (ledger.is_cancelled == 0) & (entry.parenttype == "Serial and Batch Bundle") & condition)
    )
    if after_movement is not None:
        if page <= 1 or not isinstance(after_movement, str) or not 0 < len(after_movement) <= 140:
            raise _invalid("after_movement", "Restart movement history from the first page.")
        anchors = (
            query.select(ledger.posting_datetime, ledger.creation, ledger.name)
            .where(ledger.name == after_movement).distinct().limit(1).run(as_dict=True)
        )
        if not anchors or anchors[0].name != after_movement or not anchors[0].posting_datetime or not anchors[0].creation:
            raise _invalid("after_movement", "Restart movement history from the first page.")
        anchor = anchors[0]
        # Match the same descending sort used for every page, including ties.
        query = query.where(
            (ledger.posting_datetime < anchor.posting_datetime)
            | ((ledger.posting_datetime == anchor.posting_datetime) & (
                (ledger.creation < anchor.creation)
                | ((ledger.creation == anchor.creation) & (ledger.name < anchor.name))
            ))
        )
        offset = 0
    movement_fields = (ledger.name, ledger.posting_date, ledger.posting_datetime, ledger.creation, ledger.warehouse,
                       ledger.voucher_type, ledger.voucher_no, ledger.voucher_detail_no)
    movements = (
        query.select(*movement_fields, Sum(entry.qty).as_("quantity"))
        .groupby(*movement_fields).orderby(ledger.posting_datetime, ledger.creation, ledger.name, order=Order.desc)
        .limit(size + 1).offset(offset).run(as_dict=True)
    )
    has_more = len(movements) > size
    movements = movements[:size]
    invoices = _invoices(access.erpnext_company, movements)
    works = _work_orders(access.erpnext_company, movements)
    warranty = None
    if kind == "serial" and movements:
        expiry = frappe.db.get_value("Serial No", {"name": identifier, "item_code": product.item}, "warranty_expiry_date")
        warranty = str(expiry) if expiry else None
    original_assembly = _original_assembly(access, product.item, identifier) if kind == "serial" else None
    repair_history = installation_history = component_check = None
    if original_assembly is not None:
        from smartstock.repair_component_checks import latest
        from smartstock.repairs import device_installation_summary, device_trace_summary

        repair_history = device_trace_summary(access, identifier)
        installation_history = device_installation_summary(access, identifier)
        component_check = latest(access, product_id, identifier)
    return {
        "product_id": product_id, "kind": kind, "sku": product.sku, "identifier": identifier, "warranty_expiry": warranty, "page": page, "has_more": has_more,
        "next_after_movement": movements[-1].name if has_more and movements[-1].posting_datetime and movements[-1].creation else None,
        "original_assembly": original_assembly, "repair_history": repair_history, "installation_history": installation_history, "latest_component_check": component_check,
        "movements": [{
            "movement_id": row.name, "posting_date": str(row.posting_date), "warehouse": row.warehouse,
            "posting_datetime": get_datetime(row.posting_datetime).strftime("%Y-%m-%dT%H:%M:%S")
            if row.posting_datetime else None,
            "voucher_type": row.voucher_type, "voucher_no": row.voucher_no, "quantity": format_quantity(Decimal(str(row.quantity))),
            "invoices": invoices.get(row.voucher_detail_no, []), "work_order": works.get(row.voucher_no),
        } for row in movements],
    }


def _original_assembly(access, finished_item, serial):
    """Attribute only posted consumption in an unambiguous single-device Manufacture voucher."""
    company = access.erpnext_company
    ledger = frappe.qb.DocType("Stock Ledger Entry")
    identity = frappe.qb.DocType("Serial and Batch Entry")
    voucher = frappe.qb.DocType("Stock Entry")
    work = frappe.qb.DocType("Work Order")
    matches = (
        frappe.qb.from_(ledger).join(identity).on(identity.parent == ledger.serial_and_batch_bundle)
        .join(voucher).on(voucher.name == ledger.voucher_no)
        .join(work).on(work.name == voucher.work_order)
        .select(voucher.name.as_("stock_entry"), work.name.as_("work_order"), identity.serial_no,
                work.qty.as_("work_quantity"), ledger.actual_qty, identity.qty.as_("serial_quantity"))
        .where((ledger.voucher_type == "Stock Entry") & (ledger.company == company)
               & (ledger.item_code == finished_item) & (ledger.actual_qty > 0) & (ledger.is_cancelled == 0)
               & (identity.parenttype == "Serial and Batch Bundle") & (identity.qty > 0) & (identity.serial_no == serial)
               & (voucher.company == company) & (voucher.docstatus == 1) & (voucher.purpose == "Manufacture")
               & (work.company == company) & (work.docstatus == 1) & (work.production_item == finished_item))
        .limit(2).run(as_dict=True)
    )
    if len(matches) != 1:
        return None
    match = matches[0]
    if match.serial_no != serial or (match.work_quantity, match.actual_qty, match.serial_quantity) != (1, 1, 1):
        return None
    scope = ((ledger.voucher_type == "Stock Entry") & (ledger.voucher_no == match.stock_entry)
             & (ledger.company == company) & (ledger.is_cancelled == 0))
    # Co-products, multiple finished units, or another positive output make per-device attribution unsafe.
    outputs = (frappe.qb.from_(ledger).select(ledger.name).where(scope & (ledger.actual_qty > 0)).limit(2).run())
    if len(outputs) != 1:
        return None
    consumed = (
        frappe.qb.from_(ledger).select(ledger.name, ledger.item_code, ledger.warehouse,
                                      ledger.actual_qty, ledger.serial_and_batch_bundle)
        .where(scope & (ledger.actual_qty < 0)).orderby(ledger.item_code, ledger.name).run(as_dict=True)
    )
    if not consumed:
        return None
    bundles = {row.serial_and_batch_bundle for row in consumed if row.serial_and_batch_bundle}
    identities = defaultdict(list)
    if bundles:
        for row in frappe.get_all("Serial and Batch Entry",
                                  filters={"parent": ["in", sorted(bundles)], "parenttype": "Serial and Batch Bundle", "qty": ["<", 0]},
                                  fields=["parent", "serial_no", "batch_no"]):
            identities[row.parent].append(row)
    return {
        "work_order": match.work_order, "stock_entry": match.stock_entry,
        "components": [{
            "item_code": row.item_code, "warehouse": row.warehouse,
            "quantity": format_quantity(-Decimal(str(row.actual_qty))),
            "serial_numbers": sorted({value.serial_no for value in identities[row.serial_and_batch_bundle] if value.serial_no}),
            "batch_numbers": sorted({
                value.batch_no.removeprefix(batch_name(row.item_code, ""))
                for value in identities[row.serial_and_batch_bundle] if value.batch_no
            }),
        } for row in consumed],
    }


def _invoices(company, movements):
    rows = {row.voucher_detail_no for row in movements if row.voucher_type == "Delivery Note"}
    if not rows:
        return {}
    invoice = frappe.qb.DocType("Sales Invoice")
    detail = frappe.qb.DocType("Sales Invoice Item")
    delivery = frappe.qb.DocType("Delivery Note Item")
    billed = (
        frappe.qb.from_(detail).join(invoice).on(invoice.name == detail.parent)
        .join(delivery).on(delivery.name == detail.dn_detail)
        .select(invoice.name, detail.dn_detail)
        .where(detail.dn_detail.isin(rows) & (invoice.company == company) & (invoice.docstatus == 1)
               & (invoice.is_return == 0) & (detail.stock_qty == delivery.stock_qty))
        .distinct().orderby(invoice.name).run(as_dict=True)
    )
    out = defaultdict(list)
    for row in billed:
        out[row.dn_detail].append(row.name)
    return out


def _work_orders(company, movements):
    vouchers = {row.voucher_no for row in movements if row.voucher_type == "Stock Entry"}
    if not vouchers:
        return {}
    return {row.name: row.work_order for row in frappe.get_all(
        "Stock Entry", filters={"name": ["in", sorted(vouchers)], "company": company, "docstatus": 1},
        fields=["name", "work_order"],
    )}
