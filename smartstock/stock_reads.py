"""Company-scoped catalog and stock reads. Authorization runs before filters, counts and pages."""

from datetime import timezone
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import frappe

from smartstock.access import AccessError, public_uuid, require_company_access
from smartstock.receipt_rules import format_quantity, page_window
from smartstock.shelf_rules import items_view, product_matches, shelf_view, summarize

PRODUCT = "SmartStock Company Product"
LOCATION = "SmartStock Location"
QUARANTINE = "SmartStock Returns Quarantine"
WAREHOUSE = "SmartStock Warehouse"
ASSIGNMENT = "SmartStock Warehouse Assignment"


def movement_timestamp(posted, zone):
    """ERPNext stores the ledger's posting day and time in the site's local zone."""
    if posted.tzinfo is None:
        posted = posted.replace(tzinfo=zone)
    return posted.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def movement_site_timestamp(posted, zone):
    """Keep the ERPNext site's calendar day and the applicable UTC offset."""
    return (posted.replace(tzinfo=zone) if posted.tzinfo is None else posted.astimezone(zone)).isoformat(timespec="seconds")


def _require(company_id: str, capability: str):
    company = require_company_access(company_id)
    if capability not in company.capabilities:
        raise AccessError("permission_denied", 403, "This view is forbidden.")
    return company


def quarantine_stock(company):
    """Company-wide quarantine is visible to inventory managers only."""
    if "manage_catalog" not in company.capabilities:
        return []
    warehouse = frappe.db.get_value("Warehouse", {
        "company": company.erpnext_company, "warehouse_name": QUARANTINE, "is_group": 0,
    })
    if not warehouse:
        return []
    return frappe.get_all(
        "Bin", {"warehouse": warehouse, "actual_qty": [">", 0]}, ["item_code", "actual_qty", "stock_value", "warehouse"],
    )


def _assigned_warehouses(company) -> dict[str, dict[str, str]]:
    """Warehouses this membership is assigned to, keyed by public ID."""
    ids = frappe.get_all(
        ASSIGNMENT, {"membership": company.membership}, pluck="warehouse"
    )
    if not ids:
        return {}
    rows = frappe.get_all(
        WAREHOUSE,
        {"name": ["in", ids], "company": company.company_id},
        ["name", "warehouse"],
    )
    return {row.name: {"erpnext": row.warehouse, "name": row.warehouse} for row in rows}


def _warehouse_names(company, assigned, warehouse_ids):
    """Resolve the distinct authorized parents used by the current page."""
    parents = {wid: assigned[wid]["erpnext"] for wid in warehouse_ids}
    if not parents:
        return {}
    names = {
        warehouse.name: warehouse.warehouse_name
        for warehouse in frappe.get_all(
            "Warehouse",
            {"name": ["in", sorted(set(parents.values()))], "company": company.erpnext_company},
            ["name", "warehouse_name"],
        )
    }
    return {wid: names.get(parent, "") for wid, parent in parents.items()}


def _scope_warehouse(assigned: dict, warehouse_id: str | None) -> list[str]:
    if warehouse_id is None:
        return list(assigned)
    warehouse_id = public_uuid(warehouse_id, "warehouse_id")
    if warehouse_id not in assigned:
        raise AccessError("permission_denied", 403, "This warehouse is forbidden.")
    return [warehouse_id]


def _locations(company, assigned, warehouse_ids, *, search=None, location_id=None):
    if not warehouse_ids:
        return []
    filters: dict[str, Any] = {"warehouse": ["in", warehouse_ids]}
    if location_id is not None:
        filters["name"] = public_uuid(location_id, "location_id")
    rows = frappe.get_all(
        LOCATION,
        filters,
        ["name", "warehouse", "location_code", "label", "erpnext_warehouse", "active"],
        order_by="location_code asc, name asc",
    )
    if search:
        needle = search.strip().upper()
        rows = [
            r
            for r in rows
            if needle in r.location_code or needle in (r.label or "").upper()
        ]
    return rows


def list_products(company_id, search=None, active=None, page=None, page_size=None, exact=None):
    from smartstock.catalog import tracking_mode
    company = _require(company_id, "view_catalog")
    page, size, offset = page_window(page, page_size)
    filters: dict[str, Any] = {"company": company.company_id}
    if active not in (None, ""):
        if str(active) not in ("0", "1"):
            raise AccessError(
                "validation_error", 400, "Invalid request.", {"active": "Use 0 or 1."}
            )
        filters["active"] = int(active)
    if search and search.strip():
        product = frappe.qb.DocType(PRODUCT)
        item = frappe.qb.DocType("Item")
        term = search.strip()
        pattern = f"%{term}%"
        condition = (product.sku == term.upper()) | (product.barcode == term)
        if str(exact) != "1":
            condition = condition | product.sku.like(pattern) | item.item_name.like(pattern)
        matches = (
            frappe.qb.from_(product).join(item).on(product.item == item.name)
            .select(product.name)
            .where(product.company == company.company_id)
            .where(condition)
            .run(pluck=True)
        )
        if not matches:
            return {"products": [], "page": page, "page_size": size, "total": 0}
        filters["name"] = ["in", matches]
    total = frappe.db.count(PRODUCT, filters)
    rows = frappe.get_all(
        PRODUCT,
        filters,
        ["name", "sku", "item", "unit_code", "active", "modified", "barcode"],
        order_by="sku asc, name asc",
        limit_start=offset,
        limit_page_length=size,
    )
    items = {r.name: r for r in frappe.get_all("Item", {"name": ["in", [p.item for p in rows]]},
                                              ["name", "item_name", "has_serial_no", "has_batch_no"])} if rows else {}
    return {
        "products": [
            {
                "product_id": r.name,
                "sku": r.sku,
                "name": items[r.item].item_name,
                "unit_code": r.unit_code,
                "active": bool(r.active),
                "tracking": tracking_mode(items[r.item]),
                "revision": str(r.modified),
                "barcode": r.barcode or "",
            }
            for r in rows
        ],
        "page": page,
        "page_size": size,
        "total": total,
    }


def list_locations(
    company_id, warehouse_id=None, search=None, page=None, page_size=None
):
    company = _require(company_id, "view_stock")
    page, size, offset = page_window(page, page_size)
    assigned = _assigned_warehouses(company)
    scope = _scope_warehouse(assigned, warehouse_id)
    rows = _locations(company, assigned, scope, search=search)
    selected = rows[offset : offset + size]
    names = _warehouse_names(company, assigned, {row.warehouse for row in selected})
    return {
        "locations": [
            {
                "location_id": r.name,
                "warehouse_id": r.warehouse,
                "warehouse_name": names[r.warehouse],
                "location_code": r.location_code,
                "label": r.label or "",
                "active": bool(r.active),
            }
            for r in selected
        ],
        "page": page,
        "page_size": size,
        "total": len(rows),
    }


def list_balances(
    company_id,
    product_id=None,
    warehouse_id=None,
    location_id=None,
    page=None,
    page_size=None,
    search=None,
):
    company = _require(company_id, "view_stock")
    page, size, offset = page_window(page, page_size)
    assigned = _assigned_warehouses(company)
    scope = _scope_warehouse(assigned, warehouse_id)
    locations = {
        r.erpnext_warehouse: r
        for r in _locations(company, assigned, scope, location_id=location_id)
    }
    products = frappe.get_all(
        PRODUCT,
        {
            "company": company.company_id,
            **({"name": public_uuid(product_id, "product_id")} if product_id else {}),
        },
        ["name", "sku", "item", "unit_code", "barcode"],
        order_by="sku asc, name asc",
    )
    by_item = {p.item: p for p in products}
    bins = (
        frappe.get_all(
            "Bin",
            {"warehouse": ["in", list(locations)], "item_code": ["in", list(by_item)]},
            ["item_code", "warehouse", "actual_qty", "reserved_stock"],
        )
        if locations and by_item
        else []
    )
    staged: dict[str, Decimal] = {}
    if not assigned and not warehouse_id and not location_id and by_item:
        abbr = frappe.db.get_value("Company", company.erpnext_company, "abbr")
        for row in frappe.get_all("Bin", {"warehouse": f"SmartStock Staging - {abbr}", "item_code": ["in", list(by_item)]}, ["item_code", "actual_qty"]):
            staged[row.item_code] = Decimal(str(row.actual_qty))
    grouped: dict[str, list] = {}
    for row in bins:
        grouped.setdefault(row.item_code, []).append(row)
    # Total the whole authorized balance first, then page at product level.
    rows = []
    term = (search or "").strip()
    needle = term.casefold()
    names = {}
    # General balance rows only exist for products with a Bin in scope.
    # An explicit product may still be displayed with zero stock.
    if needle:
        name_items = list(by_item) if product_id is not None else list(grouped)
        if name_items:
            names = dict(frappe.get_all("Item", {"name": ["in", name_items]},
                                        ["name", "item_name"], as_list=True))
    for item, product in by_item.items():
        entries = grouped.get(item, [])
        if product_id is None and not entries:
            continue
        if needle and product.barcode != term and not any(needle in str(value).casefold() for value in (
            product.sku, names.get(item, ""), *(locations[e.warehouse].location_code for e in entries)
        )):
            continue
        total = sum((Decimal(str(e.actual_qty)) for e in entries), Decimal(0))
        reserved = sum((Decimal(str(e.reserved_stock or 0)) for e in entries), Decimal(0))
        rows.append(
            {
                "product_id": product.name,
                "sku": product.sku,
                "unit_code": product.unit_code,
                "name": names.get(item, ""),
                "total_quantity": format_quantity(total),
                "reserved_quantity": format_quantity(reserved),
                "available_quantity": format_quantity(total - reserved),
                "staged_quantity": format_quantity(staged.get(item, Decimal(0))),
                "locations": [
                    {
                        "location_id": locations[e.warehouse].name,
                        "warehouse_id": locations[e.warehouse].warehouse,
                        "location_code": locations[e.warehouse].location_code,
                        "quantity": format_quantity(Decimal(str(e.actual_qty))),
                        "reserved_quantity": format_quantity(Decimal(str(e.reserved_stock or 0))),
                    }
                    for e in sorted(
                        entries, key=lambda e: locations[e.warehouse].location_code
                    )
                ],
            }
        )
    return {
        "balances": rows[offset : offset + size],
        "page": page,
        "page_size": size,
        "total": len(rows),
    }


def _read_warehouses(company, warehouse_id=None) -> list[str]:
    """Catalog managers read the whole company; everyone else reads assigned warehouses."""
    assigned = _assigned_warehouses(company)
    if "manage_catalog" not in company.capabilities:
        return _scope_warehouse(assigned, warehouse_id)
    scope = frappe.get_all(WAREHOUSE, {"company": company.company_id}, pluck="name")
    if warehouse_id is None:
        return scope
    warehouse_id = public_uuid(warehouse_id, "warehouse_id")
    if warehouse_id not in scope:
        raise AccessError("permission_denied", 403, "This warehouse is forbidden.")
    return [warehouse_id]


def list_shelf_contents(
    company_id,
    warehouse_id=None,
    search=None,
    page=None,
    page_size=None,
    location_id=None,
):
    """Shelf-first warehouse contents: what sits where, with live totals.

    Quantities come straight from the Bin rows, so a withdrawal lowers the
    shelf and warehouse statistics on the next read.
    """
    company = _require(company_id, "view_stock")
    page, size, offset = page_window(page, page_size)
    scope = _read_warehouses(company, warehouse_id)
    names = {
        row.name: frappe.db.get_value("Warehouse", row.warehouse, "warehouse_name")
        for row in frappe.get_all(
            WAREHOUSE, {"name": ["in", scope or [""]]}, ["name", "warehouse"]
        )
    }
    location_filters: dict[str, Any] = {"warehouse": ["in", scope or [""]]}
    if location_id:
        location_filters["name"] = public_uuid(location_id, "location_id")
    locations = frappe.get_all(
        LOCATION,
        location_filters,
        ["name", "warehouse", "location_code", "label", "erpnext_warehouse", "active"],
        order_by="location_code asc, name asc",
    )
    if location_id and not locations:
        raise AccessError("location_not_found", 404, "The shelf was not found in this warehouse.")
    products = {
        p.item: p
        for p in frappe.get_all(
            PRODUCT,
            {"company": company.company_id},
            ["name", "sku", "item", "unit_code", "barcode"],
        )
    }
    # Batch names for the authorized company's products; large catalogs should
    # not issue a separate Item read for every SKU on each shelf search.
    item_names = dict(frappe.get_all(
        "Item", {"name": ["in", list(products)]}, ["name", "item_name"], as_list=True,
    )) if products else {}
    by_erp = {row.erpnext_warehouse: row for row in locations}
    bins = (
        frappe.get_all(
            "Bin",
            {"warehouse": ["in", list(by_erp)], "item_code": ["in", list(products)]},
            ["item_code", "warehouse", "actual_qty", "reserved_stock"],
        )
        if by_erp and products
        else []
    )
    grouped: dict[str, list] = {}
    for row in bins:
        if not row.actual_qty and not row.reserved_stock:
            continue
        product = products[row.item_code]
        grouped.setdefault(by_erp[row.warehouse].name, []).append(
            {
                "product_id": product.name,
                "sku": product.sku,
                "name": item_names.get(product.item),
                "barcode": product.barcode,
                "unit_code": product.unit_code,
                "quantity": row.actual_qty,
                "reserved_quantity": row.reserved_stock or 0,
            }
        )
    shelves = [
        {
            "location_id": row.name,
            "location_code": row.location_code,
            "label": row.label or "",
            "warehouse_id": row.warehouse,
            "warehouse_name": names.get(row.warehouse, ""),
            "active": bool(row.active),
        }
        for row in locations
    ]
    rows, totals = shelf_view(shelves, grouped, search)
    rmas = []
    if not warehouse_id and not location_id and "manage_catalog" in company.capabilities:
        from smartstock.supplier_rma import listing

        rmas = listing(company, products, search)
    term = (search or "").strip()
    if not warehouse_id and not location_id:
        needle = term.casefold()
        matching_products = {
            product.item for product in products.values()
            if needle in " ".join([product.sku, item_names.get(product.item) or "", QUARANTINE]).casefold()
            or product.barcode == term
        }
        totals["unavailable"] = format_quantity(sum(
            (Decimal(str(row.actual_qty)) for row in quarantine_stock(company) if row.item_code in matching_products),
            Decimal(0),
        ))
    staging = None
    if not warehouse_id and not location_id and products:
        abbr = frappe.db.get_value("Company", company.erpnext_company, "abbr")
        staging_rows = frappe.get_all(
            "Bin",
            {
                "warehouse": f"SmartStock Staging - {abbr}",
                "item_code": ["in", list(products)],
            },
            ["item_code", "actual_qty", "reserved_stock"],
        )
        staging_rows = [
            row
            for row in staging_rows
            if (row.actual_qty or row.reserved_stock)
            and product_matches(
                term,
                products[row.item_code].sku,
                item_names.get(row.item_code),
                products[row.item_code].barcode,
            )
        ]
        if staging_rows:
            items = items_view(
                [
                    {
                        "product_id": products[row.item_code].name,
                        "sku": products[row.item_code].sku,
                        "name": item_names.get(row.item_code),
                        "unit_code": products[row.item_code].unit_code,
                        "quantity": row.actual_qty,
                        "reserved_quantity": row.reserved_stock or 0,
                    }
                    for row in staging_rows
                ]
            )
            staging = {
                "warehouse": "SmartStock Staging",
                "items": items,
                "totals": summarize(items),
            }
    return {
        "shelves": rows[offset : offset + size],
        "supplier_rmas": rmas,
        "staging": staging,
        "totals": totals,
        "page": page,
        "page_size": size,
        "total": len(rows),
    }


def list_movements(
    company_id,
    product_id=None,
    warehouse_id=None,
    location_id=None,
    page=None,
    page_size=None,
):
    company = _require(company_id, "view_stock")
    page, size, offset = page_window(page, page_size)
    assigned = _assigned_warehouses(company)
    scope = _scope_warehouse(assigned, warehouse_id)
    locations = {
        r.erpnext_warehouse: r
        for r in _locations(company, assigned, scope, location_id=location_id)
    }
    products = frappe.get_all(
        PRODUCT,
        {
            "company": company.company_id,
            **({"name": public_uuid(product_id, "product_id")} if product_id else {}),
        },
        ["name", "sku", "item", "unit_code"],
    )
    by_item = {p.item: p for p in products}
    if not locations or not by_item:
        return {"movements": [], "page": page, "page_size": size, "total": 0}
    filters = {
        "warehouse": ["in", list(locations)],
        "item_code": ["in", list(by_item)],
        "is_cancelled": 0,
    }
    total = frappe.db.count("Stock Ledger Entry", filters)
    rows = frappe.get_all(
        "Stock Ledger Entry",
        filters,
        [
            "name",
            "posting_datetime",
            "item_code",
            "warehouse",
            "actual_qty",
            "voucher_type",
            "voucher_no",
        ],
        order_by="posting_datetime desc, name desc",
        limit_start=offset,
        limit_page_length=size,
    )
    receipts = {}
    for voucher, field in (("Stock Entry", "stock_entry"), ("Purchase Receipt", "purchase_receipt")):
        refs = [r.voucher_no for r in rows if r.voucher_type == voucher]
        if refs:
            for receipt in frappe.get_all("SmartStock Receipt", {"company": company.company_id, field: ["in", refs]},
                                          [field, "operation_ref", "actor"]):
                receipts[voucher, receipt[field]] = receipt
    out = []
    zone = ZoneInfo(frappe.utils.get_system_timezone())
    warehouse_names = _warehouse_names(company, assigned, {locations[r.warehouse].warehouse for r in rows})
    for r in rows:
        receipt = receipts.get((r.voucher_type, r.voucher_no))
        location = locations[r.warehouse]
        out.append(
            {
                "movement_id": r.name,
                "posted_at": movement_timestamp(r.posting_datetime, zone),
                "posted_at_site": movement_site_timestamp(r.posting_datetime, zone),
                "type": "receipt" if receipt else "other",
                "operation_ref": receipt.operation_ref if receipt else None,
                "actor": receipt.actor if receipt else None,
                "product_id": by_item[r.item_code].name,
                "sku": by_item[r.item_code].sku,
                "warehouse_id": location.warehouse,
                "warehouse_name": warehouse_names[location.warehouse],
                "location_id": location.name,
                "location_code": location.location_code,
                "unit": by_item[r.item_code].unit_code,
                "quantity": format_quantity(Decimal(str(r.actual_qty))),
            }
        )
    return {"movements": out, "page": page, "page_size": size, "total": total}
