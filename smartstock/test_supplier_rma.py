"""Run against a SmartStock fixture site with bench run-tests."""
from uuid import uuid4

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.assembly import _warehouse
from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, ITEM_A, LOCATION_A1_A01
from smartstock.orders import _as_erpnext
from smartstock.stock_reads import QUARANTINE, list_shelf_contents
from smartstock.supplier_rma import RMA, advance
from smartstock.test_receiving import signed_in_as


class TestSupplierRMA(IntegrationTestCase):
    def test_credit_against_original_purchase_receipt(self):
        with signed_in_as(ADMINISTRATOR):
            shelf = frappe.db.get_value("SmartStock Location", LOCATION_A1_A01, "erpnext_warehouse")
            company = frappe.db.get_value("Warehouse", shelf, "company")
            with _as_erpnext():
                supplier = frappe.get_doc({
                    "doctype": "Supplier", "supplier_name": f"Vendor {uuid4()}",
                    "supplier_group": frappe.db.get_value("Supplier Group", {"is_group": 0}),
                }).insert()
                quarantine = _warehouse(company, QUARANTINE)
                receipt = frappe.get_doc({
                    "doctype": "Purchase Receipt", "company": company, "supplier": supplier.name,
                    "items": [{"item_code": ITEM_A, "qty": 1, "rate": 100, "warehouse": quarantine}],
                }).insert()
                receipt.submit()
            rows = list_shelf_contents(COMPANY_A)["supplier_rmas"]
            case = next(row for row in rows if any(
                source["receipt"] == receipt.name for source in row["options"] or []
            ))
            advance(COMPANY_A, case["unit_key"], "sent", receipt.name)
            advance(COMPANY_A, case["unit_key"], "credited")
            self.assertEqual(frappe.db.get_value(RMA, {"unit_key": case["unit_key"]},
                             ["receipt_type", "receipt", "supplier_type", "supplier", "status"]),
                             ("Purchase Receipt", receipt.name, "Supplier", supplier.name, "credited"))
