"""SS-02 wiring (#38): catalog_policy against live rows and site config.

Persistence/API layer following the ``approval_wiring`` pattern (#37).
Price rules and the minimum margin come from site config
(``smartstock_price_rules`` / ``smartstock_min_margin_bps``, keyed by
company id or ``"*"``); malformed config rows are dropped, an unconfigured
price never resolves, and a margin check without a configured minimum
requires approval instead of silently passing. Barcode identity and bulk
import validation read the live ``SmartStock Company Product`` rows on
every call, so archived products keep blocking SKU/barcode reuse while
staying unsellable. Product kind/tracking fields are not persisted yet,
so live products map to ``ordinary``/``none`` here; kind-aware capture
stays with the policy module until those fields land.
"""

from datetime import date

import frappe

from smartstock.access import AccessError, require_company_access
from smartstock.catalog_policy import (
    BarcodeMapping,
    BarcodeRegistry,
    CatalogError,
    PriceRule,
    Product,
    can_sell,
    check_margin,
    freeze_price,
    historical_view,
    resolve_price,
    validate_bulk_import,
)

PRODUCT = "SmartStock Company Product"
MAX_IMPORT_ROWS = 500


def _invalid(field, message="Invalid."):
    return AccessError("validation_error", 400, "Invalid request.", {field: message})


def _int(value):
    """Strict int from an int or digit string; bools and floats never pass."""
    if type(value) is int:
        return value
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None


def _date(value):
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            return None
    return None


def _config_rows(config, company_id):
    if not isinstance(config, dict):
        return []
    rows = []
    for key in (company_id, "*"):
        value = config.get(key)
        if isinstance(value, list):
            rows.extend(value)
    return rows


def parse_price_rules(config, company_id):
    """Config rows -> PriceRule tuple; malformed rows are dropped (no price)."""
    rules = []
    for row in _config_rows(config, company_id):
        if not isinstance(row, dict):
            continue
        price = _int(row.get("unit_price_cents"))
        min_quantity = _int(row.get("min_quantity", 1))
        valid_from = _date(row.get("valid_from")) if row.get("valid_from") else None
        valid_to = _date(row.get("valid_to")) if row.get("valid_to") else None
        if price is None or min_quantity is None:
            continue
        if (row.get("valid_from") and valid_from is None) or (
            row.get("valid_to") and valid_to is None
        ):
            continue
        customer_id = row.get("customer_id")
        branch_id = row.get("branch_id")
        try:
            rules.append(
                PriceRule(
                    sku=row.get("sku"),
                    unit_price_cents=price,
                    customer_id=customer_id if isinstance(customer_id, str) and customer_id else None,
                    branch_id=branch_id if isinstance(branch_id, str) and branch_id else None,
                    min_quantity=min_quantity,
                    valid_from=valid_from,
                    valid_to=valid_to,
                )
            )
        except CatalogError:
            continue
    return tuple(rules)


def parse_min_margin_bps(config, company_id):
    """Configured minimum margin in bps, or None (margin then needs approval)."""
    value = config
    if isinstance(config, dict):
        value = config.get(company_id, config.get("*"))
    parsed = _int(value)
    if parsed is None or not -10000 <= parsed <= 10000:
        return None
    return parsed


def _access(body, capability):
    if not isinstance(body, dict):
        raise AccessError("validation_error", 400, "Invalid request.")
    access = require_company_access(body.get("company_id") or "")
    if capability not in access.capabilities:
        raise AccessError("permission_denied", 403, "This catalog action is not allowed.")
    return access


def _live_products(company_id):
    return frappe.db.get_all(
        PRODUCT,
        filters={"company": company_id},
        fields=["name", "sku", "barcode", "unit_code", "active"],
    )


def barcode_registry(company_id, rows=None):
    """Approved barcode identity from live rows; duplicates fail closed."""
    registry = BarcodeRegistry()
    for row in _live_products(company_id) if rows is None else rows:
        barcode = (row.get("barcode") or "").strip() if isinstance(row, dict) else (row.barcode or "")
        if not barcode:
            continue
        sku = row.get("sku") if isinstance(row, dict) else row.sku
        unit = row.get("unit_code") if isinstance(row, dict) else row.unit_code
        # A duplicate live barcode raises CatalogError instead of resolving
        # to whichever product happened to be read first.
        registry.register(
            BarcodeMapping(company_id, barcode, sku, unit or "pcs", "approved")
        )
    return registry


def resolve_barcode(body):
    """Resolve one barcode to its product+packaging, or report it unknown."""
    access = _access(body, "view_catalog")
    barcode = body.get("barcode")
    if not isinstance(barcode, str) or not barcode.strip():
        raise _invalid("barcode", "Enter a barcode.")
    try:
        mapping = barcode_registry(access.company_id).resolve(
            access.company_id, barcode.strip()
        )
    except CatalogError as error:
        raise AccessError("catalog_conflict", 409, str(error)) from error
    if mapping is None:
        return {"status": "unknown", "barcode": barcode.strip(), "approval_required": True}
    return {
        "status": "resolved",
        "barcode": mapping.barcode,
        "sku": mapping.sku,
        "packaging_code": mapping.packaging_code,
        "approval_required": False,
    }


def resolve_catalog_price(body):
    """Price + margin + frozen total for one SKU, fail-closed throughout."""
    access = _access(body, "view_catalog")
    sku = body.get("sku")
    quantity = _int(body.get("quantity", 1))
    on = _date(body.get("on")) if body.get("on") else date.today()
    if not isinstance(sku, str) or not sku.strip():
        raise _invalid("sku", "Enter a SKU.")
    if quantity is None or quantity < 1:
        raise _invalid("quantity", "Use a positive whole number.")
    if on is None:
        raise _invalid("on", "Use an ISO date.")
    customer_id = body.get("customer_id") or None
    branch_id = body.get("branch_id") or None
    if customer_id is not None and not isinstance(customer_id, str):
        raise _invalid("customer_id", "Expected text.")
    if branch_id is not None and not isinstance(branch_id, str):
        raise _invalid("branch_id", "Expected text.")

    rules = parse_price_rules(
        frappe.conf.get("smartstock_price_rules"), access.company_id
    )
    try:
        decision = resolve_price(
            rules,
            sku,
            customer_id=customer_id,
            branch_id=branch_id,
            quantity=quantity,
            on=on,
        )
    except CatalogError as error:
        raise _invalid("sku", str(error)) from error

    result = {
        "status": decision.status,
        "sku": sku.strip().upper(),
        "quantity": quantity,
        "on": on.isoformat(),
        "unit_price_cents": decision.unit_price_cents,
        "conflicting_prices": list(decision.conflicting_prices),
        "requires_explicit_resolution": decision.requires_explicit_resolution,
        "margin": None,
        "frozen_total_cents": None,
    }
    if decision.status != "resolved":
        return result

    frozen = freeze_price(decision, sku, quantity, on)
    result["frozen_total_cents"] = frozen.total_cents

    if body.get("unit_cost_cents") is not None:
        cost = _int(body.get("unit_cost_cents"))
        if cost is None or cost < 0:
            raise _invalid("unit_cost_cents", "Use a non-negative whole number.")
        min_margin = parse_min_margin_bps(
            frappe.conf.get("smartstock_min_margin_bps"), access.company_id
        )
        if min_margin is None:
            result["margin"] = {
                "allowed": False,
                "approval_required": True,
                "margin_bps": None,
                "reason": "min_margin_not_configured",
            }
        else:
            margin = check_margin(decision.unit_price_cents, cost, min_margin)
            result["margin"] = {
                "allowed": margin.allowed,
                "approval_required": margin.approval_required,
                "margin_bps": margin.margin_bps,
                "reason": margin.reason,
            }
    return result


def validate_catalog_import(body):
    """Policy bulk-import check against live SKUs/barcodes; writes nothing."""
    access = _access(body, "manage_catalog")
    rows = body.get("rows")
    if not isinstance(rows, list) or not rows or len(rows) > MAX_IMPORT_ROWS:
        raise _invalid("rows", f"Send 1 to {MAX_IMPORT_ROWS} rows.")
    live = _live_products(access.company_id)
    existing_skus = [row.sku for row in live if row.sku]
    existing_barcodes = [row.barcode for row in live if row.barcode]
    scoped = [
        {**row, "company_id": access.company_id} if isinstance(row, dict) else row
        for row in rows
    ]
    validation = validate_bulk_import(
        scoped, existing_skus=existing_skus, existing_barcodes=existing_barcodes
    )
    return {
        "posting_allowed": validation.posting_allowed,
        "rows": [
            {"row": row.row, "sku": row.sku, "errors": list(row.errors), "valid": row.valid}
            for row in validation.rows
        ],
    }


def product_sellability(body):
    """Archived products stay in history but cannot be sold (live row)."""
    access = _access(body, "view_catalog")
    sku = body.get("sku")
    if not isinstance(sku, str) or not sku.strip():
        raise _invalid("sku", "Enter a SKU.")
    row = frappe.db.get_value(
        PRODUCT,
        {"company": access.company_id, "sku": sku.strip().upper()},
        ["sku", "active"],
        as_dict=True,
    )
    if row is None:
        raise AccessError("product_not_found", 404, "The product was not found in this company.")
    product = Product(
        company_id=access.company_id,
        sku=row.sku,
        name=row.sku,
        archived=row.active != 1,
    )
    view = historical_view(product)
    view["sellable"] = can_sell(product)
    return view
