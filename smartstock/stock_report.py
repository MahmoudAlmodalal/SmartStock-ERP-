"""Current stock exports. XLSX and PDF require an explicit reporting grant."""

import base64
import csv
import io
from decimal import Decimal
from typing import Any

import frappe

from smartstock.access import AccessError, public_uuid
from smartstock.receipt_rules import format_quantity
from smartstock.security_wiring import _config_users
from smartstock.stock_reads import QUARANTINE, WAREHOUSE, _require

HEADER = ["warehouse", "shelf", "sku", "unit", "on_hand", "reserved", "available", "unavailable", "stock_value", "currency"]


def _cell(value: Any) -> str:
    """Stop a spreadsheet from running a cell as a formula."""
    text = str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


# The summary and export share exactly the same scope. EXISTS keeps duplicate
# assignments from multiplying quantities. Only catalog managers see quarantine.
_STOCK = """
    SELECT facility.warehouse_name AS warehouse, shelf.location_code AS shelf,
           p.sku, p.unit_code, b.actual_qty AS on_hand, COALESCE(b.reserved_stock, 0) AS reserved,
           0 AS unavailable, COALESCE(b.stock_value, 0) AS stock_value
    FROM `tabSmartStock Warehouse` w
    JOIN `tabWarehouse` facility ON facility.name = w.warehouse AND facility.company = %(erp_company)s
    JOIN `tabSmartStock Location` shelf ON shelf.warehouse = w.name
    JOIN `tabBin` b ON b.warehouse = shelf.erpnext_warehouse
    JOIN `tabSmartStock Company Product` p ON p.item = b.item_code AND p.company = w.company
    WHERE w.company = %(company)s AND (b.actual_qty <> 0 OR b.reserved_stock <> 0)
      AND (%(all_warehouses)s = 1 OR EXISTS (
          SELECT 1 FROM `tabSmartStock Warehouse Assignment` a
          WHERE a.membership = %(membership)s AND a.warehouse = w.name
      ))
    UNION ALL
    SELECT q.warehouse_name, '', p.sku, p.unit_code, b.actual_qty, 0, b.actual_qty, COALESCE(b.stock_value, 0)
    FROM `tabWarehouse` q
    JOIN `tabBin` b ON b.warehouse = q.name
    JOIN `tabSmartStock Company Product` p ON p.item = b.item_code AND p.company = %(company)s
    WHERE %(all_warehouses)s = 1 AND q.company = %(erp_company)s
      AND (q.warehouse_name = %(quarantine)s
           OR q.name IN (%(outbound)s, %(in_transit)s, %(inbound)s))
      AND q.is_group = 0 AND b.actual_qty > 0
      AND NOT EXISTS (SELECT 1 FROM `tabSmartStock Location` l WHERE l.erpnext_warehouse = q.name)
"""


def _scope(company):
    config = frappe.conf.get("smartstock_interwarehouse")
    route = config.get(company.company_id) if isinstance(config, dict) else None
    def buffer(key):
        name = route.get(key) if isinstance(route, dict) else None
        return name if isinstance(name, str) and name else None

    return {
        "outbound": buffer("reserved"), "in_transit": buffer("transit"), "inbound": buffer("received"),
        "company": company.company_id, "erp_company": company.erpnext_company,
        "membership": company.membership, "all_warehouses": int("manage_catalog" in company.capabilities),
        "quarantine": QUARANTINE,
    }


def _can_view_value(company):
    return bool({"manage_catalog", "manage_memberships"}.intersection(company.capabilities))


def _currency(company):
    return frappe.get_cached_value("Company", company.erpnext_company, "default_currency") if _can_view_value(company) else ""


def stock_totals(company_id: str) -> dict[str, Any]:
    company = _require(public_uuid(company_id, "company_id"), "view_stock")
    totals = frappe.db.sql(
        "SELECT SUM(on_hand), SUM(reserved), SUM(unavailable), SUM(stock_value) FROM (" + _STOCK + ") stock",
        _scope(company),
    )[0]
    on_hand, reserved, unavailable, value = [format_quantity(Decimal(str(n or 0))) for n in totals]
    return {
        "on_hand": on_hand, "reserved": reserved, "unavailable": unavailable,
        "value": value if _can_view_value(company) else None, "currency": _currency(company),
    }
def _warehouse_names(scope) -> dict[str, str]:
    """Public display labels for the already authorized SmartStock warehouses."""
    rows = frappe.get_all(WAREHOUSE, {"name": ["in", scope or [""]]}, ["name", "warehouse"])
    return {row.name: frappe.db.get_value("Warehouse", row.warehouse, "warehouse_name") for row in rows}


def _stock_lines(company, limit=None):
    lines = []
    query = _STOCK if limit is None else _STOCK + f" LIMIT {limit + 1}"
    for warehouse, shelf, sku, unit, *values in frappe.db.sql(query, _scope(company)):
        if limit is not None and len(lines) >= limit:
            raise AccessError("validation_error", 413, "Stock document too large. Use the CSV export.")
        on_hand, reserved, unavailable, value = (Decimal(str(v)) for v in values)
        lines.append((warehouse, shelf, sku, unit, on_hand, reserved, on_hand - reserved - unavailable, unavailable, value))
    lines.sort(key=lambda r: (r[0], r[1], r[2]))
    return lines


def document_export_enabled(company):
    configured = frappe.conf.get("smartstock_export_grant_users")
    grants = _config_users(frappe.conf, "smartstock_export_grant_users")
    return bool(
        "view_stock" in company.capabilities
        and {"manage_memberships", "manage_non_owner_memberships"}.intersection(company.capabilities)
        and isinstance(configured, list) and all(isinstance(user, str) and user in grants for user in configured)
        and company.actor in grants
    )


def stock_report_document(company_id: str, format: str, locale: str = "de"):
    company = _require(public_uuid(company_id, "company_id"), "view_stock")
    if not document_export_enabled(company):
        raise AccessError("permission_denied", 403, "A reporting administrator and export grant are required.")
    if format not in ("pdf", "xlsx") or locale not in ("de", "en", "ar"):
        raise AccessError("validation_error", 400, "Choose XLSX or PDF and a supported language.")
    from smartstock.stock_documents import render

    lines = _stock_lines(company, 1500 if format == "pdf" else 50000)
    currency = _currency(company)
    rows = [(*line[:8], line[8] if currency else None, currency) for line in lines]
    stamp = str(frappe.utils.now_datetime())[:19]
    data = render(company.erpnext_company, stamp, rows, format, locale)
    return {
        "company_id": company.company_id, "format": format, "locale": locale,
        "filename": f"stock-report.{format}", "rows": len(rows), "captured": stamp,
        "file_base64": base64.b64encode(data).decode("ascii"),
    }


def stock_report(company_id: str) -> dict[str, Any]:
    company = _require(public_uuid(company_id, "company_id"), "view_stock")
    can_view_value = _can_view_value(company)
    lines = _stock_lines(company)
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(HEADER)
    currency = _currency(company)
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
