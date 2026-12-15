"""Verify one tiny end-to-end native seed on a fresh dedicated CI fixture."""

from datetime import timedelta
from decimal import Decimal

from smartstock.fixture_data import COMPANY_A, WAREHOUSE_A1
from smartstock.pilot_workload_catalog import seed_catalog
from smartstock.pilot_workload_plan import OPENING_SHELF, OTHER_SHELF, SKU_COUNT, catalog_skus
from smartstock.pilot_workload_posting import REMARK_PREFIX, _guard, _select, _shelf, post_batch
from smartstock.pilot_workload_reconcile import _expect_shelf_balances, _match_vouchers


def _expect(value, expected, reason):
    if value != expected:
        raise ValueError(reason)


def verify():
    """Bench-only integration check. It deliberately does not seed a full workload."""
    import frappe
    from frappe.utils import getdate

    _guard(frappe.local.site, frappe.conf.get("allow_tests"), frappe.conf.get("smartstock_perf_fixture"))
    db = frappe.db
    company = db.get_value("SmartStock Company", {"name": COMPANY_A, "active": 1}, "company")
    parent = db.get_value("SmartStock Warehouse", {"name": WAREHOUSE_A1, "company": COMPANY_A, "active": 1}, "warehouse")
    _expect(company, "Fixture Company A", "Performance fixture company is absent.")
    source = _shelf(db, OPENING_SHELF, parent, company)
    target = _shelf(db, OTHER_SHELF, parent, company)
    if not parent or source == target:
        raise ValueError("Performance fixture must have two distinct shelves.")

    def counts():
        return (
            db.count("SmartStock Company Product", {"company": COMPANY_A}),
            db.count("Stock Entry", {"company": company}),
            db.count("Stock Ledger Entry", {"company": company, "is_cancelled": 0}),
        )

    before = counts()
    order_day = (getdate() + timedelta(days=1)).isoformat()
    _expect(seed_catalog(0, 2), {"created": 2, "reused": 0}, "Expected a fresh two-SKU fixture catalog.")
    _expect(seed_catalog(0, 2), {"created": 0, "reused": 2}, "Catalog replay did not reuse the exact products.")
    def reject_changed_plan(changed_day, changed_width):
        try:
            post_batch(changed_day, 0, batch_size=changed_width)
        except ValueError as exc:
            if "pinned manifest" not in str(exc):
                raise
        else:
            raise ValueError("The restarted fixture accepted a different plan.")

    for index, rows in ((0, 2), (SKU_COUNT // 2, 4)):
        _expect(post_batch(order_day, index, batch_size=2), {"batch_index": index, "ledger_rows": rows, "replayed": False},
                "The planned stock batch did not post the expected native rows.")
        _expect(post_batch(order_day, index, batch_size=2), {"batch_index": index, "ledger_rows": rows, "replayed": True},
                "The planned stock batch was not safely reused.")
        if index == 0:
            reject_changed_plan(order_day, 1)
            reject_changed_plan((getdate() + timedelta(days=2)).isoformat(), 2)
    _expect(tuple(end - start for start, end in zip(before, counts())), (2, 2, 6),
            "The dedicated probe added unexpected products, vouchers or ledger rows.")

    vouchers = frappe.get_all("Stock Entry", {
        "company": company, "remarks": ["like", REMARK_PREFIX + "%"],
    }, ["name", "remarks", "docstatus"])
    _match_vouchers((_select(order_day, index, 2) for index in (0, SKU_COUNT // 2)), vouchers)
    items = []
    for sku in catalog_skus()[:2]:
        item = db.get_value("SmartStock Company Product", {"company": COMPANY_A, "sku": sku}, "item")
        items.append(item)
        for leaf, expected in ((source, 0), (target, 1)):
            quantity = db.get_value("Bin", {"item_code": item, "warehouse": leaf}, "actual_qty")
            _expect(Decimal(str(quantity or 0)), Decimal(expected), "The final fixture shelf balance differs.")
    balances = frappe.get_all("Bin", {
        "item_code": ["in", items], "warehouse": ["in", [source, target]],
    }, ["item_code", "warehouse", "actual_qty"])
    _expect_shelf_balances(items, balances, source, target, threshold=2)
    print("PASS dedicated pilot stock reconciliation: exact voucher and ending shelf matches")
    print("PASS dedicated pilot fixture: 2 SKUs, 2 vouchers, 6 native ledger rows, no duplicate on replay")
    print("PASS pinned native seed: changed width and date rejected with unchanged shelf balances")
