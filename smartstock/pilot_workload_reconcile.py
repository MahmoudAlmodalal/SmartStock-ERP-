"""Independently reconcile a complete, synthetic native stock seed before timing."""

from collections import Counter
from datetime import date
from decimal import Decimal

from smartstock.fixture_data import COMPANY_A, WAREHOUSE_A1
from smartstock.pilot_workload_plan import MAX_BATCH, OPENING_SHELF, OTHER_SHELF, catalog_skus, stock_batches
from smartstock.pilot_workload_posting import (
    RECEIPT, REMARK_PREFIX, TRANSFER, _guard, _lock_fixture_company, _native_lines, _seal_plan, _shelf, _verify,
)

VOUCHERS = 275
LEDGER_ROWS = 50_000


def _match_vouchers(batches, observed):
    expected = {f"{REMARK_PREFIX}{batch.operation_ref}]": batch for batch in batches}
    if Counter(row.remarks for row in observed) != Counter(expected.keys()) or any(row.docstatus != 1 for row in observed):
        raise ValueError("Expected exactly the submitted vouchers in the pinned stock manifest.")
    return {row.remarks: row.name for row in observed}


def _expect_shelf_balances(products, rows, source, target, *, threshold):
    actual = {}
    for row in rows:
        key = (row.item_code, row.warehouse)
        if key in actual:
            raise ValueError("Native shelf balances contain duplicate bins.")
        actual[key] = Decimal(str(row.actual_qty))
    remaining = {
        (item, target if index < threshold else source): Decimal(1)
        for index, item in enumerate(products)
    }
    if {key: qty for key, qty in actual.items() if qty != 0} != remaining:
        raise ValueError("Native ending shelf balances differ from the synthetic plan.")


def _verify_plan(frappe, company, batches, planned_skus, ending_target_count):
    db = frappe.db
    vouchers = frappe.get_all("Stock Entry", {
        "company": company, "remarks": ["like", REMARK_PREFIX + "%"],
    }, ["name", "remarks", "docstatus"])
    names = _match_vouchers(batches, vouchers)
    parent = db.get_value("SmartStock Warehouse", {"name": WAREHOUSE_A1, "company": COMPANY_A, "active": 1}, "warehouse")
    opening = _shelf(db, OPENING_SHELF, parent, company)
    other = _shelf(db, OTHER_SHELF, parent, company)
    if not parent or not opening or not other or opening == other:
        raise ValueError("Expected two separate native fixture shelves.")
    shelves = {None: None, OPENING_SHELF: opening, OTHER_SHELF: other}
    items = {}
    balances = []
    for offset in range(0, len(planned_skus), 250):
        group = planned_skus[offset : offset + 250]
        products = frappe.get_all("SmartStock Company Product", {
            "company": COMPANY_A, "sku": ["in", group], "active": 1,
        }, ["sku", "item"])
        if Counter(p.sku for p in products) != Counter(group):
            raise ValueError("Expected each planned synthetic SKU exactly once.")
        items.update((product.sku, product.item) for product in products)
        balances.extend(frappe.get_all("Bin", {
            "item_code": ["in", [p.item for p in products]], "warehouse": ["in", [opening, other]],
        }, ["item_code", "warehouse", "actual_qty"]))
    if len(set(items.values())) != len(planned_skus):
        raise ValueError("Synthetic SKUs must map to different native items.")

    actual_rows = 0
    for batch in batches:
        _, expected = _native_lines(batch, {sku: items[sku] for sku in batch.skus},
                                    shelves[batch.source], shelves[batch.destination])
        voucher = names[f"{REMARK_PREFIX}{batch.operation_ref}]"]
        _verify(frappe, voucher, company, batch, TRANSFER if batch.source else RECEIPT, expected)
        actual_rows += sum(expected.values())  # _verify compared every native row, including multiplicity.
    _expect_shelf_balances([items[sku] for sku in planned_skus], balances, opening, other,
                           threshold=ending_target_count)
    return {"synthetic_stock_vouchers": len(names), "synthetic_native_ledger_rows": actual_rows,
            "ending_shelf_balances_verified": True}


def _verify_stock(frappe, company, order_day):
    batches = tuple(stock_batches(date.fromisoformat(order_day), MAX_BATCH))
    planned_skus = catalog_skus()
    result = _verify_plan(frappe, company, batches, planned_skus, len(planned_skus) // 2)
    if (result["synthetic_stock_vouchers"], result["synthetic_native_ledger_rows"]) != (VOUCHERS, LEDGER_ROWS):
        raise ValueError("Native fixture voucher or ledger-row count does not match the reference workload.")
    return result


def reconcile(order_day):
    """Bench-only; read the dedicated stock seed before any benchmark operations."""
    import frappe

    _guard(frappe.local.site, frappe.conf.get("allow_tests"), frappe.conf.get("smartstock_perf_fixture"))
    try:
        company = _lock_fixture_company(frappe.db)
        _seal_plan(frappe, company, order_day, MAX_BATCH, require_existing=True)
        return _verify_stock(frappe, company, order_day)
    finally:
        # Release the company lock; the reconciliation never writes application data.
        frappe.db.rollback()
