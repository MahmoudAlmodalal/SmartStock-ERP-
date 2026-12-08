"""Company-scoped stock report as a CSV. Same authorization as the stock view, checked again on every download."""

import csv
import io
from decimal import Decimal
from typing import Any

import frappe

from smartstock.access import public_uuid
from smartstock.receipt_rules import format_quantity
from smartstock.stock_reads import LOCATION, PRODUCT, WAREHOUSE, _assigned_warehouses, _require

HEADER = ["warehouse", "shelf", "sku", "unit", "on_hand", "reserved", "available"]


def _cell(value: Any) -> str:
    """Stop a spreadsheet from running a cell as a formula."""
    text = str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def stock_report(company_id: str) -> dict[str, Any]:
    company = _require(public_uuid(company_id, "company_id"), "view_stock")
    assigned = _assigned_warehouses(company)
    # Whoever manages the catalog (Administrators) sees the whole company. Everyone else sees assigned warehouses only.
    if "manage_catalog" in company.capabilities:
        scope = frappe.get_all(WAREHOUSE, {"company": company.company_id}, pluck="name")
    else:
        scope = list(assigned)
    names = {w.name: frappe.db.get_value("Warehouse", w.warehouse, "warehouse_name") for w in frappe.get_all(WAREHOUSE, {"name": ["in", scope or [""]]}, ["name", "warehouse"])}
    shelves = {s.erpnext_warehouse: s for s in frappe.get_all(LOCATION, {"warehouse": ["in", scope or [""]]}, ["name", "warehouse", "location_code", "erpnext_warehouse"])}
    products = {p.item: p for p in frappe.get_all(PRODUCT, {"company": company.company_id}, ["name", "sku", "item", "unit_code"])}
    bins = frappe.get_all("Bin", {"warehouse": ["in", list(shelves) or [""]], "item_code": ["in", list(products) or [""]]}, ["item_code", "warehouse", "actual_qty", "reserved_stock"]) if shelves and products else []
    lines = []
    for b in bins:
        on_hand, reserved = Decimal(str(b.actual_qty)), Decimal(str(b.reserved_stock or 0))
        if not on_hand and not reserved:
            continue
        shelf, product = shelves[b.warehouse], products[b.item_code]
        lines.append((names[shelf.warehouse], shelf.location_code, product.sku, product.unit_code, on_hand, reserved, on_hand - reserved))
    lines.sort(key=lambda r: (r[0], r[1], r[2]))
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(HEADER)
    for r in lines:
        writer.writerow([_cell(r[0]), _cell(r[1]), _cell(r[2]), r[3], format_quantity(r[4]), format_quantity(r[5]), format_quantity(r[6])])
    totals = {"on_hand": sum((r[4] for r in lines), Decimal(0)), "reserved": sum((r[5] for r in lines), Decimal(0))}
    return {
        "filename": "stock-report.csv",
        "content_type": "text/csv",
        "rows": len(lines),
        "total_on_hand": format_quantity(totals["on_hand"]),
        "total_reserved": format_quantity(totals["reserved"]),
        "csv": out.getvalue(),
    }
