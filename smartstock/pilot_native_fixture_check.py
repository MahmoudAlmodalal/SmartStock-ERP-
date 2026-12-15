"""Verify one tiny end-to-end native seed on a fresh dedicated CI fixture."""

from datetime import timedelta
from decimal import Decimal

from smartstock.fixture_data import COMPANY_A, WAREHOUSE_A1
from smartstock.pilot_workload_catalog import seed_catalog
from smartstock.pilot_workload_plan import OPENING_SHELF, OTHER_SHELF, SKU_COUNT, catalog_skus
from smartstock.pilot_workload_posting import _guard, _shelf, post_batch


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
    for index, rows in ((0, 2), (SKU_COUNT // 2, 4)):
        _expect(post_batch(order_day, index, batch_size=2), {"batch_index": index, "ledger_rows": rows, "replayed": False},
                "The planned stock batch did not post the expected native rows.")
        _expect(post_batch(order_day, index, batch_size=2), {"batch_index": index, "ledger_rows": rows, "replayed": True},
                "The planned stock batch was not safely reused.")
    _expect(tuple(end - start for start, end in zip(before, counts())), (2, 2, 6),
            "The dedicated probe added unexpected products, vouchers or ledger rows.")

    for sku in catalog_skus()[:2]:
        item = db.get_value("SmartStock Company Product", {"company": COMPANY_A, "sku": sku}, "item")
        for leaf, expected in ((source, 0), (target, 1)):
            quantity = db.get_value("Bin", {"item_code": item, "warehouse": leaf}, "actual_qty")
            _expect(Decimal(str(quantity or 0)), Decimal(expected), "The final fixture shelf balance differs.")
    print("PASS dedicated pilot fixture: 2 SKUs, 2 vouchers, 6 native ledger rows, no duplicate on replay")
