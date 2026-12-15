"""Prepare one reserved order for the opted-in assigned employee phone test."""

from unittest.mock import patch

from smartstock.assigned_pick_preview import enabled
from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A
from smartstock.pilot_workload_orders import HEADER, _verified_counts
from smartstock.pilot_workload_plan import catalog_skus
from smartstock.pilot_workload_posting import _guard

REFERENCE = "BENCH-ASSIGNED-MOBILE"
SELLER = "Synthetic Mobile Preview"


def _payload(day):
    return {"company_id": COMPANY_A, "seller_account": SELLER, "marketplace": "DE",
            "file_text": HEADER + f"\n{REFERENCE}\tfixture-line-1\t{day}\t{catalog_skus()[0]}\t1\n"}


def prepare():
    import frappe
    from frappe.utils import getdate
    from smartstock.orders import confirm_order, import_orders

    _guard(frappe.local.site, frappe.conf.get("allow_tests"), frappe.conf.get("smartstock_perf_fixture"))
    if not enabled(COMPANY_A, "Warehouse Employee"):
        raise ValueError("The fixture mobile preview is not enabled.")
    db = frappe.db
    try:
        payload = _payload(getdate().isoformat())
        with patch("smartstock.access._active_actor", return_value={"login": ADMINISTRATOR, "name": ADMINISTRATOR}):
            if _verified_counts(import_orders(payload), 1) != (1, 0):
                raise ValueError("Expected one fresh synthetic mobile preview order.")
            order = db.get_value("SmartStock Order", {"company": COMPANY_A, "seller_account": SELLER,
                                                      "marketplace": "DE", "external_order_id": REFERENCE}, "name")
            if not order or confirm_order({"company_id": COMPANY_A, "order_id": order})["status"] != "confirmed":
                raise ValueError("Expected one reserved synthetic mobile preview order.")
        db.commit()
    except Exception:
        db.rollback()
        raise
    print("PASS assigned mobile preview fixture: one reserved order, no pick or dispatch")
