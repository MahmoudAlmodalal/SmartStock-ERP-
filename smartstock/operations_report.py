"""Scoped ERPNext totals and the SmartStock operational audit trail."""

import csv
import io
from collections import defaultdict
from decimal import Decimal

import frappe

from smartstock.access import AccessError, public_uuid, require_company_access
from smartstock.datev import _date
from smartstock.members import AUDIT
from smartstock.orders import ORDER, WAITING, _invalid
from smartstock.receipt_rules import page_window
from smartstock.shipment_returns import credit_notes
from smartstock.shipments import financial_rows
from smartstock.repairs import financial_rows as repair_financial_rows
from smartstock.stock_reads import LOCATION, PRODUCT, WAREHOUSE, _assigned_warehouses
from smartstock.stock_report import _cell, stock_report
from smartstock.suppliers import SUPPLIER_ORDER


def _access(company_id):
    access = require_company_access(public_uuid(company_id, "company_id"))
    if not ({"manage_memberships", "manage_non_owner_memberships"} & set(access.capabilities)):
        raise AccessError("permission_denied", 403, "Operational reporting requires company administration access.")
    return access


def _financial_totals(doctype, identifiers, access, start, end):
    if not identifiers:
        return []
    rows = frappe.get_all(doctype, {
        "company": access.erpnext_company, "name": ["in", sorted(identifiers)],
        "docstatus": 1, "posting_date": ["between", [start, end]],
    }, ["currency", "grand_total", "base_grand_total"])
    currencies = defaultdict(Decimal)
    base = frappe.db.get_value("Company", access.erpnext_company, "default_currency")
    for row in rows:
        currencies[row.currency] += Decimal(str(row.grand_total))
    result = [{"currency": currency, "total": str(value)} for currency, value in sorted(currencies.items())]
    if any(c != base for c in currencies):
        result[0].update(base_currency=base, base_total=str(sum(Decimal(str(r.base_grand_total)) for r in rows)))
    return result


def summary(company_id, period_start=None, period_end=None):
    access = _access(company_id)
    business_date = frappe.utils.getdate()
    if period_start is None and period_end is None:
        start, end = business_date.replace(day=1), business_date
    else:
        start, end = _date(period_start, "period_start"), _date(period_end, "period_end")
    if end < start:
        raise _invalid("period_end", "Choose an end date on or after the start date.")
    orders = frappe.get_all(ORDER, {"company": access.company_id}, ["status", "sales_invoice", "credit_note"])
    purchases = frappe.get_all(SUPPLIER_ORDER, {"company": access.company_id}, ["status", "purchase_invoice", "purchase_credit"])
    shipments = financial_rows(access.company_id)
    sales_docs = {ref for row in orders + shipments + repair_financial_rows(access.company_id) for ref in (row.sales_invoice, row.credit_note) if ref}
    sales_docs.update(row.credit_note for row in credit_notes(access.company_id))
    purchase_docs = {ref for row in purchases for ref in (row.purchase_invoice, row.purchase_credit) if ref}
    inventory = stock_report(access.company_id)
    return {
        "business_date": str(business_date), "period_start": str(start), "period_end": str(end),
        "sales": _financial_totals("Sales Invoice", sales_docs, access, start, end),
        "purchases": _financial_totals("Purchase Invoice", purchase_docs, access, start, end),
        "orders_waiting": sum(row.status in WAITING for row in orders),
        "supplier_orders_waiting": sum(row.status in ("draft", "partial") for row in purchases),
        "stock": {"on_hand": inventory["total_on_hand"], "reserved": inventory["total_reserved"], "unavailable": inventory["total_unavailable"],
                  "value": inventory["stock_value"], "currency": inventory["currency"]},
    }


def audit(company_id, page=None, page_size=None):
    access = _access(company_id)
    page, size, offset = page_window(page, page_size)
    filters = {"company": access.company_id}
    rows = frappe.get_all(AUDIT, filters, ["name", "creation", "action", "actor", "target_user"], order_by="creation desc, name asc", limit_start=offset, limit_page_length=size)
    return {"rows": rows, "page": page, "page_size": size, "total": frappe.db.count(AUDIT, filters)}


def stock_ageing(company_id, as_of):
    access = _access(company_id)
    cutoff = _date(as_of, "as_of")
    if cutoff > frappe.utils.getdate():
        raise _invalid("as_of", "Choose today or an earlier date.")
    warehouses = (
        frappe.get_all(WAREHOUSE, {"company": access.company_id}, pluck="name")
        if "manage_catalog" in access.capabilities else list(_assigned_warehouses(access))
    )
    shelves = {
        row.erpnext_warehouse: row.location_code
        for row in frappe.get_all(LOCATION, {"warehouse": ["in", warehouses]}, ["erpnext_warehouse", "location_code"])
    } if warehouses else {}
    skus = {
        row.item: row.sku for row in frappe.get_all(PRODUCT, {"company": access.company_id}, ["item", "sku"])
    }
    fields = ["qty", "average_age", "range1", "range2", "range3", "range4", "range1value", "range2value", "range3value", "range4value"]
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["sku", "warehouse", "shelf", "quantity", "average_age_days", "qty_0_30", "qty_31_60", "qty_61_90", "qty_91_plus", "value_0_30", "value_31_60", "value_61_90", "value_91_plus"])
    if shelves and skus:
        from erpnext.stock.report.stock_ageing.stock_ageing import execute

        # Keep every company warehouse in the calculation to preserve the age of stock transferred onto a visible shelf.
        columns, rows, *_ = execute(frappe._dict(
            company=access.erpnext_company, to_date=str(cutoff), range="30, 60, 90", show_warehouse_wise_stock=1,
        ))
        names = [column["fieldname"] for column in columns]
        for row in rows:
            data = dict(zip(names, row))
            warehouse, sku = data.get("warehouse"), skus.get(data.get("item_code"))
            if warehouse in shelves and sku:
                label = frappe.get_cached_value("Warehouse", warehouse, "parent_warehouse") or warehouse
                writer.writerow([_cell(sku), _cell(label), _cell(shelves[warehouse]), *(data[field] for field in fields)])
    return {"filename": f"stock-ageing-{cutoff}.csv", "csv": output.getvalue()}
