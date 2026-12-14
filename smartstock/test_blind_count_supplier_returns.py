"""Supplier return rehearsal: a guarded shelf blocks both goods and credit."""

from datetime import datetime, timedelta
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.blind_count_attempts import submit_first_count
from smartstock.blind_count_baseline import open_quantity_baseline
from smartstock.blind_count_capture import REHEARSAL_PROFILE
from smartstock.blind_count_lease import refresh_quantity_count_lease
from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, LOCATION_A1_A01, LOCATION_A1_B03, PRODUCT_A, SINGLE_RECEIVER
from smartstock.orders import _as_erpnext
from smartstock.suppliers import (
    RETURN_COUNT_GUARD_PROFILE, add_supplier, create_supplier_order, receive_supplier_order, record_supplier_invoice,
    reverse_supplier_order,
)
from smartstock.test_blind_count_attempts import attempt_request
from smartstock.test_blind_count_baseline import baseline_request
from smartstock.test_invitations import acting_as
from smartstock.test_orders import balance, code
from smartstock.test_receiving import signed_in_as
from smartstock.test_suppliers import reversal

START = datetime(2026, 12, 14, 8, 0)
CLOCK = "smartstock.blind_count_lease._utc_now"


def supplier_delivery():
    supplier_id = add_supplier({"company_id": COMPANY_A, "name": "Count return fixture"})["supplier_id"]
    order_id = create_supplier_order({"company_id": COMPANY_A, "supplier_id": supplier_id,
                                      "product_id": PRODUCT_A, "quantity": 4})["order_id"]
    for shelf, reference in ((LOCATION_A1_A01, "FIXTURE-LOT-ONE"), (LOCATION_A1_B03, "FIXTURE-LOT-TWO")):
        receive_supplier_order({"company_id": COMPANY_A, "order_id": order_id, "location_id": shelf,
                                "lines": [{"product_id": PRODUCT_A, "quantity": 2}], "reference": reference})
    return supplier_id, order_id


class TestBlindCountSupplierReturns(IntegrationTestCase):
    def test_mixed_shelf_return_posts_no_issue_or_credit_until_the_count_lease_expires(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(
            frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}, RETURN_COUNT_GUARD_PROFILE: {COMPANY_A: True}},
        ):
            supplier_id, order_id = supplier_delivery()
            company = frappe.db.get_value("SmartStock Company", COMPANY_A, "company")
            accounts = frappe.get_doc("Company", company)
            with _as_erpnext():
                supplier = frappe.get_doc({
                    "doctype": "Supplier", "supplier_name": "Synthetic count return supplier",
                    "supplier_group": frappe.db.get_value("Supplier Group", {"is_group": 0}, "name"), "supplier_type": "Company",
                }).insert()
            settings = {"suppliers": {supplier_id: supplier.name}, "receipt_clearing_account": accounts.stock_adjustment_account,
                        "payable_account": accounts.default_payable_account}
            with patch.dict(frappe.conf, {"smartstock_supplier_payables": {COMPANY_A: settings}}):
                invoice = record_supplier_invoice({"company_id": COMPANY_A, "order_id": order_id,
                                                    "amount": "40", "reference": "FIXTURE-COUNT-INVOICE"})["purchase_invoice"]
            with acting_as(SINGLE_RECEIVER), patch(CLOCK, return_value=START):
                baseline = open_quantity_baseline(baseline_request())["baseline_id"]
                refresh_quantity_count_lease(COMPANY_A, baseline)
            request = reversal(order_id, "return", "received")
            before = (balance(), frappe.db.count("Stock Ledger Entry"))
            with patch(CLOCK, return_value=START + timedelta(minutes=10)):
                self.assertEqual(code(self, lambda: reverse_supplier_order(request)), "count_lease_busy")
                self.assertEqual((balance(), frappe.db.count("Stock Ledger Entry")), before)
                self.assertEqual(frappe.db.count("Purchase Invoice", {"return_against": invoice}), 0)
                self.assertEqual(frappe.db.get_value("SmartStock Supplier Order", order_id, "status"), "received")
            with patch(CLOCK, return_value=START + timedelta(minutes=15)):
                returned = reverse_supplier_order(request)
                self.assertEqual(returned["status"], "returned")
                self.assertTrue(returned["purchase_credit"])
                self.assertEqual(frappe.db.count("Purchase Invoice", {"return_against": invoice}), 1)
                self.assertEqual(reverse_supplier_order(request)["return_stock_entry"], returned["return_stock_entry"])

    def test_open_discrepancy_still_blocks_return_when_the_timer_has_expired(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(
            frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}, RETURN_COUNT_GUARD_PROFILE: {COMPANY_A: True}},
        ):
            _, order_id = supplier_delivery()
            before = (balance(), frappe.db.count("Stock Ledger Entry"))
            observed = int(before[0][0]) - 1
            with acting_as(SINGLE_RECEIVER), patch(CLOCK, return_value=START):
                baseline = open_quantity_baseline(baseline_request())["baseline_id"]
                refresh_quantity_count_lease(COMPANY_A, baseline)
                submit_first_count(attempt_request(baseline, observed))
            with patch(CLOCK, return_value=START + timedelta(days=1)):
                request = reversal(order_id, "return", "received")
                self.assertEqual(code(self, lambda: reverse_supplier_order(request)), "count_discrepancy_pending")
                self.assertEqual((balance(), frappe.db.count("Stock Ledger Entry")), before)
