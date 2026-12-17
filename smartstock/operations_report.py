"""Scoped ERPNext totals and the SmartStock operational audit trail."""

import csv
import io
from decimal import Decimal

import frappe

from smartstock.access import AccessError, public_uuid, require_company_access
from smartstock.datev import _date
from smartstock.members import AUDIT
from smartstock.orders import ORDER, WAITING, _invalid
from smartstock.receipt_rules import page_window
from smartstock.stock_reads import LOCATION, PRODUCT, WAREHOUSE, _assigned_warehouses
from smartstock.stock_report import _cell, stock_totals
from smartstock.suppliers import SUPPLIER_ORDER


def _access(company_id):
    access = require_company_access(public_uuid(company_id, "company_id"))
    if not ({"manage_memberships", "manage_non_owner_memberships"} & set(access.capabilities)):
        raise AccessError("permission_denied", 403, "Operational reporting requires company administration access.")
    return access


# UNION deduplicates documents referenced by more than one operational record.
# Supplier bill lots are receipt-line evidence for the single supplier order
# invoice. A partial receipt preview does not post a second bill.
_SALES = """
    SELECT sales_invoice AS document FROM `tabSmartStock Order` WHERE company = %(company)s
    UNION SELECT credit_note FROM `tabSmartStock Order` WHERE company = %(company)s
    UNION SELECT sales_invoice FROM `tabSmartStock Shipment` WHERE company = %(company)s
    UNION SELECT credit_note FROM `tabSmartStock Shipment` WHERE company = %(company)s
    UNION SELECT sales_invoice FROM `tabSmartStock Repair` WHERE company = %(company)s
    UNION SELECT credit_note FROM `tabSmartStock Shipment Return` WHERE company = %(company)s
"""
_PURCHASES = """
    SELECT purchase_invoice AS document FROM `tabSmartStock Supplier Order` WHERE company = %(company)s
    UNION SELECT purchase_credit FROM `tabSmartStock Supplier Order` WHERE company = %(company)s
"""


def _financial_totals(access, start, end, *, sales):
    # Only static table names and SQL fragments enter the query text.
    table, references = ("tabSales Invoice", _SALES) if sales else ("tabPurchase Invoice", _PURCHASES)
    rows = frappe.db.sql(
        f"""SELECT i.currency, SUM(i.grand_total), SUM(i.base_grand_total)
            FROM `{table}` i JOIN ({references}) refs ON refs.document = i.name
            WHERE i.company = %(erp_company)s AND i.docstatus = 1
              AND i.posting_date BETWEEN %(start)s AND %(end)s
            GROUP BY i.currency ORDER BY i.currency""",
        {"company": access.company_id, "erp_company": access.erpnext_company, "start": start, "end": end},
    )
    result = [{"currency": currency, "total": str(value)} for currency, value, _ in rows]
    base = frappe.get_cached_value("Company", access.erpnext_company, "default_currency")
    if any(currency != base for currency, _, _ in rows):
        result[0].update(base_currency=base, base_total=str(sum(Decimal(str(value)) for _, _, value in rows)))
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
    return {
        "business_date": str(business_date), "period_start": str(start), "period_end": str(end),
        "sales": _financial_totals(access, start, end, sales=True),
        "purchases": _financial_totals(access, start, end, sales=False),
        "orders_waiting": frappe.db.count(ORDER, {"company": access.company_id, "status": ["in", list(WAITING)]}),
        "supplier_orders_waiting": frappe.db.count(SUPPLIER_ORDER, {"company": access.company_id, "status": ["in", ["draft", "partial"]]}),
        "stock": stock_totals(access.company_id),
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
        parents = {w.name: w.parent_warehouse or w.name for w in frappe.get_all(
            "Warehouse", {"company": access.erpnext_company, "name": ["in", list(shelves)]},
            ["name", "parent_warehouse"],
        )}
        for row in rows:
            data = dict(zip(names, row))
            warehouse, sku = data.get("warehouse"), skus.get(data.get("item_code"))
            if warehouse in parents and sku:
                writer.writerow([_cell(sku), _cell(parents[warehouse]), _cell(shelves[warehouse]), *(data[field] for field in fields)])
    return {"filename": f"stock-ageing-{cutoff}.csv", "csv": output.getvalue()}
