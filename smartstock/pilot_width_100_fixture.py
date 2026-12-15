"""Verify one full-width opening and transfer on a fresh disposable CI site."""

from smartstock.pilot_workload_plan import MAX_BATCH, SKU_COUNT, catalog_skus
from smartstock.pilot_workload_posting import _guard, _lock_fixture_company, _seal_plan, _select
from smartstock.pilot_workload_reconcile import _verify_plan


def verify(order_day):
    """Bench-only; run after the actual driver has applied and replayed two stock batches."""
    import frappe

    _guard(frappe.local.site, frappe.conf.get("allow_tests"), frappe.conf.get("smartstock_perf_fixture"))
    try:
        company = _lock_fixture_company(frappe.db)
        _seal_plan(frappe, company, order_day, MAX_BATCH, require_existing=True)
        batches = tuple(_select(order_day, index, MAX_BATCH) for index in (0, SKU_COUNT // MAX_BATCH))
        result = _verify_plan(frappe, company, batches, catalog_skus()[:MAX_BATCH], MAX_BATCH)
        if result != {"synthetic_stock_vouchers": 2, "synthetic_native_ledger_rows": 300,
                      "ending_shelf_balances_verified": True}:
            raise ValueError("Expected 100 opening rows and 200 transfer rows, with exact ending balances.")
        print("PASS full-width pilot seed smoke: 100 SKUs, 2 vouchers, 300 ledger rows, exact replay and shelf balances")
    finally:
        frappe.db.rollback()
