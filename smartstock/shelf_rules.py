"""Shelf-first warehouse grouping and totals. Pure logic, no database access.

The warehouse view answers one question: what sits on each shelf, and where?
Every quantity comes from the Bin rows, so a withdrawal lowers the shelf and
warehouse totals on the next read.
"""

from decimal import Decimal
from typing import Any

from smartstock.receipt_rules import format_quantity


def _quantity(value: Any) -> Decimal:
    return Decimal(str(value or 0))


def _matches(needle: str, *values: str | None) -> bool:
    return any(needle in (value or "").upper() for value in values)


def product_matches(search: str, sku: str | None, name: str | None, barcode: str | None) -> bool:
    """Keep text search broad and treat a barcode as an exact identifier."""
    return _matches(search.upper(), sku, name) or (bool(barcode) and barcode == search)


def _item(row: dict) -> dict:
    """One shelf line with exact on-hand, reserved and available quantities."""
    on_hand = _quantity(row.get("quantity"))
    reserved = _quantity(row.get("reserved_quantity"))
    return {
        "product_id": row.get("product_id"),
        "sku": row.get("sku") or "",
        "name": row.get("name") or "",
        "unit_code": row.get("unit_code") or "",
        "quantity": format_quantity(on_hand),
        "reserved_quantity": format_quantity(reserved),
        "available_quantity": format_quantity(on_hand - reserved),
    }


def items_view(rows: list[dict]) -> list[dict]:
    """Format and sort item rows by SKU. Shared by shelves and staging."""
    return sorted(
        (_item(row) for row in rows),
        key=lambda i: (i["sku"], i["product_id"] or ""),
    )


def summarize(items: list[dict]) -> dict:
    """Total a set of item rows. Accepts raw decimals or formatted strings."""
    on_hand = sum((_quantity(i["quantity"]) for i in items), Decimal(0))
    reserved = sum((_quantity(i["reserved_quantity"]) for i in items), Decimal(0))
    return {
        "lines": len(items),
        "on_hand": format_quantity(on_hand),
        "reserved": format_quantity(reserved),
        "available": format_quantity(on_hand - reserved),
    }


def shelf_view(
    shelves: list[dict],
    items_by_shelf: dict[str, list[dict]],
    search: str | None = None,
) -> tuple[list[dict], dict]:
    """Group item rows by shelf, filter them and total each shelf.

    ``shelves`` rows carry ``location_id``, ``location_code``, ``label``,
    ``warehouse_id``, ``warehouse_name`` and ``active``. ``items_by_shelf``
    maps a location ID to rows with ``product_id``, ``sku``, ``name``,
    ``unit_code``, ``quantity``, ``reserved_quantity`` and optional ``barcode``.

    A shelf code, label or warehouse name keeps the whole shelf. A SKU,
    product name or exact barcode keeps only the matching items.
    """
    term = (search or "").strip()
    needle = term.upper()
    rows = []
    for shelf in sorted(
        shelves,
        key=lambda s: ((s.get("warehouse_name") or ""), s["location_code"]),
    ):
        items = items_by_shelf.get(shelf["location_id"], [])
        shelf_hit = not needle or _matches(
            needle,
            shelf["location_code"],
            shelf.get("label"),
            shelf.get("warehouse_name"),
        )
        shown = (
            items
            if shelf_hit
            else [i for i in items if product_matches(term, i.get("sku"), i.get("name"), i.get("barcode"))]
        )
        if needle and not shelf_hit and not shown:
            continue
        shown = items_view(shown)
        rows.append(
            {
                "location_id": shelf["location_id"],
                "location_code": shelf["location_code"],
                "label": shelf.get("label") or "",
                "warehouse_id": shelf["warehouse_id"],
                "warehouse_name": shelf.get("warehouse_name") or "",
                "active": bool(shelf.get("active", True)),
                "items": shown,
                "totals": summarize(shown),
            }
        )
    totals = summarize([item for row in rows for item in row["items"]])
    totals["shelves"] = len(rows)
    return rows, totals
