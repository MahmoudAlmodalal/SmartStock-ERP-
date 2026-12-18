"""Company-scoped stock report as a CSV. Same authorization as the stock view, checked again on every download."""

import csv
import io
from decimal import Decimal
from typing import Any

import frappe

from smartstock.access import public_uuid
from smartstock.receipt_rules import format_quantity
from smartstock.stock_reads import LOCATION, PRODUCT, QUARANTINE, WAREHOUSE, _assigned_warehouses, _require, quarantine_stock

HEADER = ["warehouse", "shelf", "sku", "unit", "on_hand", "reserved", "available", "unavailable", "stock_value", "currency"]


def _cell(value: Any) -> str:
    """Stop a spreadsheet from running a cell as a formula."""
    text = str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _warehouse_names(scope) -> dict[str, str]:
    """Public display labels for the already authorized SmartStock warehouses."""
    rows = frappe.get_all(WAREHOUSE, {"name": ["in", scope or [""]]}, ["name", "warehouse"])
    return {row.name: frappe.db.get_value("Warehouse", row.warehouse, "warehouse_name") for row in rows}


def stock_report(company_id: str) -> dict[str, Any]:
    company = _require(public_uuid(company_id, "company_id"), "view_stock")
    can_view_value = "manage_catalog" in company.capabilities or "manage_memberships" in company.capabilities
    assigned = _assigned_warehouses(company)
    # Whoever manages the catalog (Administrators) sees the whole company. Everyone else sees assigned warehouses only.
    if "manage_catalog" in company.capabilities:
        scope = frappe.get_all(WAREHOUSE, {"company": company.company_id}, pluck="name")
    else:
        scope = list(assigned)
    names = _warehouse_names(scope)
    shelves = {s.erpnext_warehouse: s for s in frappe.get_all(LOCATION, {"warehouse": ["in", scope or [""]]}, ["name", "warehouse", "location_code", "erpnext_warehouse"])}
    products = {p.item: p for p in frappe.get_all(PRODUCT, {"company": company.company_id}, ["name", "sku", "item", "unit_code"])}
    bins = frappe.get_all("Bin", {"warehouse": ["in", list(shelves) or [""]], "item_code": ["in", list(products) or [""]]}, ["item_code", "warehouse", "actual_qty", "reserved_stock", "stock_value"]) if shelves and products else []
    lines = []
    for b in bins:
        on_hand, reserved = Decimal(str(b.actual_qty)), Decimal(str(b.reserved_stock or 0))
        if not on_hand and not reserved:
            continue
        shelf, product = shelves[b.warehouse], products[b.item_code]
        lines.append((names[shelf.warehouse], shelf.location_code, product.sku, product.unit_code, on_hand, reserved, on_hand - reserved, Decimal(0), Decimal(str(b.stock_value or 0))))
    for row in quarantine_stock(company):
        product = products.get(row.item_code)
        if product:
            quantity = Decimal(str(row.actual_qty))
            lines.append((QUARANTINE, "", product.sku, product.unit_code, quantity, Decimal(0), Decimal(0), quantity, Decimal(str(row.stock_value or 0))))
    lines.sort(key=lambda r: (r[0], r[1], r[2]))
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(HEADER)
    currency = frappe.get_cached_value("Company", company.erpnext_company, "default_currency") if can_view_value else ""
    for r in lines:
        writer.writerow([
            *(_cell(value) for value in r[:4]), *(format_quantity(value) for value in r[4:8]),
            format_quantity(r[8]) if can_view_value else "", _cell(currency),
        ])
    totals = {"on_hand": sum((r[4] for r in lines), Decimal(0)), "reserved": sum((r[5] for r in lines), Decimal(0))}
    return {
        "company_id": company.company_id,
        "filename": "stock-report.csv",
        "content_type": "text/csv",
        "rows": len(lines),
        "total_on_hand": format_quantity(totals["on_hand"]),
        "total_reserved": format_quantity(totals["reserved"]),
        "total_unavailable": format_quantity(sum((r[7] for r in lines), Decimal(0))),
        "stock_value": format_quantity(sum((r[8] for r in lines), Decimal(0))) if can_view_value else None,
        "currency": currency,
        "csv": out.getvalue(),
    }
