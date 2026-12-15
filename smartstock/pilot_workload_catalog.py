"""Seed one bounded catalog slice on the dedicated synthetic performance site."""

from decimal import Decimal
from unittest.mock import patch

from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A
from smartstock.pilot_workload_plan import MAX_BATCH, catalog_skus
from smartstock.pilot_workload_posting import _guard

PRODUCT = "SmartStock Company Product"


def _selection(start, count):
    if type(start) is not int or type(count) is not int or start < 0 or not 1 <= count <= MAX_BATCH:
        raise ValueError("Provide a zero-based catalog start and a count of one to 100.")
    skus = catalog_skus()
    if start + count > len(skus):
        raise ValueError("The requested catalog batch exceeds the fixture plan.")
    return skus[start : start + count]


def _payload(sku):
    return {"company_id": COMPANY_A, "sku": sku, "name": f"Synthetic workload {sku}", "barcode": sku,
            "unit_code": "pcs", "approved_rate": "10.00", "sales_rate": "10.00"}


def _matches(db, row, payload):
    return (bool(row.active) and row.sku == payload["sku"] and row.barcode == payload["barcode"]
            and row.unit_code == payload["unit_code"]
            and Decimal(str(row.approved_rate or 0)) == Decimal(payload["approved_rate"])
            and Decimal(str(row.sales_rate or 0)) == Decimal(payload["sales_rate"])
            and db.exists("Item", {"name": row.item, "item_name": payload["name"], "stock_uom": "Nos",
                                   "is_stock_item": 1, "disabled": 0, "has_serial_no": 0, "has_batch_no": 0}))


def seed_catalog(start, count=MAX_BATCH):
    """Bench-only. Commit one bounded slice and never silently update a colliding SKU."""
    import frappe

    _guard(frappe.local.site, frappe.conf.get("allow_tests"), frappe.conf.get("smartstock_perf_fixture"))
    skus = _selection(start, count)
    from smartstock.catalog import create_product

    db = frappe.db
    created = reused = 0
    try:
        if db.get_value("SmartStock Company", {"name": COMPANY_A, "active": 1}, "company",
                        for_update=True) != "Fixture Company A":
            raise ValueError("The synthetic performance company is missing.")
        # Only the fixed disposable actor is supplied to the normal catalog permission path.
        with patch("smartstock.access._active_actor", return_value={"login": ADMINISTRATOR, "name": ADMINISTRATOR}):
            for sku in skus:
                payload = _payload(sku)
                row = db.get_value(PRODUCT, {"company": COMPANY_A, "sku": sku},
                                   ["sku", "item", "active", "barcode", "unit_code", "approved_rate", "sales_rate"],
                                   as_dict=True)
                if row:
                    if not _matches(db, row, payload):
                        raise ValueError("An existing fixture SKU does not match the catalog plan.")
                    reused += 1
                else:
                    create_product(payload)
                    created += 1
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"created": created, "reused": reused}
