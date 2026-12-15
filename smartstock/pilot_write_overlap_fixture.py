"""Prepare four independent synthetic orders for a later write-overlap probe."""

import json
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, WAREHOUSE_A1
from smartstock.pilot_native_fixture_check import _expect
from smartstock.pilot_workload_catalog import seed_catalog
from smartstock.pilot_workload_orders import HEADER, _verified_counts
from smartstock.pilot_workload_plan import OTHER_SHELF, SKU_COUNT, catalog_skus
from smartstock.pilot_workload_posting import PLAN_KEY, _guard, _lock_fixture_company, _seal_plan, _shelf, post_batch

SELLER = "Synthetic Overlap Control"
MARKET = "DE"
CASES = ("CONTROL-PICK", "CONTROL-SHIP", "OVERLAP-PICK", "OVERLAP-SHIP")


def _planned_orders(day):
    date.fromisoformat(day)
    return tuple((f"BENCH-{case}", sku, case.endswith("-SHIP"))
                 for case, sku in zip(CASES, catalog_skus()[:4], strict=True))


def _payload(day, orders):
    lines = [HEADER, *(f"{ref}\tfixture-line-1\t{day}\t{sku}\t1" for ref, sku, _ in orders)]
    return {"company_id": COMPANY_A, "seller_account": SELLER, "marketplace": MARKET,
            "file_text": "\n".join(lines) + "\n"}


def prepare():
    """Bench-only. Creates four reservations, stages two, and does not ship anything."""
    import frappe
    from smartstock.orders import confirm_order, import_orders
    from smartstock.picking import _staging, confirm_pick

    _guard(frappe.local.site, frappe.conf.get("allow_tests"), frappe.conf.get("smartstock_perf_fixture"))
    if frappe.conf.get("smartstock_perf_overlap_prep") not in (1, True):
        raise ValueError("Opt in to write-overlap preparation only on a dedicated synthetic fixture.")
    db = frappe.db
    try:
        company = _lock_fixture_company(db)
        raw_manifest = db.get_value("DefaultValue", {"parent": "__default", "defkey": PLAN_KEY},
                                    "defvalue", cache=False, for_update=True)
        manifest = json.loads(raw_manifest or "{}")
        day = manifest.get("order_day")
        _seal_plan(frappe, company, day, 2, require_existing=True)
        if db.get_value("SmartStock Company", COMPANY_A, "notify_dispatch"):
            raise ValueError("Dispatch notifications must remain disabled.")
        if db.exists("SmartStock Order", {"company": COMPANY_A, "seller_account": SELLER, "marketplace": MARKET}):
            raise ValueError("Expected fresh overlap and control orders, not a replay.")
        # Release the precheck lock; the stock helpers take the same lock and verify exact replays.
        db.rollback()
        seed_catalog(2, 2)
        for index in (1, SKU_COUNT // 2 + 1):
            post_batch(day, index, batch_size=2)
        company = _lock_fixture_company(db)
        planned = _planned_orders(day)
        parent = db.get_value("SmartStock Warehouse", {"name": WAREHOUSE_A1, "company": COMPANY_A, "active": 1}, "warehouse")
        shelf = _shelf(db, OTHER_SHELF, parent, company)
        staging = _staging(company)
        if not shelf or shelf == staging:
            raise ValueError("Expected a separate staging warehouse.")
        with patch("smartstock.access._active_actor", return_value={"login": ADMINISTRATOR, "name": ADMINISTRATOR}):
            _expect(_verified_counts(import_orders(_payload(day, planned)), len(planned)), (4, 0), "Expected four fresh synthetic orders.")
            for ref, sku, stage in planned:
                order = db.get_value("SmartStock Order", {"company": COMPANY_A, "seller_account": SELLER,
                                                          "marketplace": MARKET, "external_order_id": ref})
                item = db.get_value("SmartStock Company Product", {"company": COMPANY_A, "sku": sku, "active": 1}, "item")
                if not order or not item:
                    raise ValueError("A planned synthetic order or product is missing.")
                request = {"company_id": COMPANY_A, "order_id": order}
                _expect(confirm_order(request)["status"], "confirmed", "Expected one fresh reserved unit.")
                if stage:
                    _expect(confirm_pick(request)["status"], "picked", "Expected one fresh staged unit.")
                quantities = tuple(Decimal(str(db.get_value("Bin", {"item_code": item, "warehouse": warehouse},
                                                            "actual_qty") or 0)) for warehouse in (shelf, staging))
                _expect(quantities, (0, 1) if stage else (1, 0), "Native balances do not match the order's setup state.")
                if db.exists("Stock Ledger Entry", {"company": company, "item_code": item, "voucher_type": "Delivery Note",
                                                     "is_cancelled": 0}):
                    raise ValueError("Overlap and control cases must not have been shipped.")
        db.commit()
    except Exception:
        db.rollback()
        raise
    print("PASS write-overlap fixture preparation: four disjoint orders, two reserved and two staged, none shipped")
