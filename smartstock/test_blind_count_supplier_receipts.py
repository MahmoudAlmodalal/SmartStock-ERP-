"""Supplier receipt rehearsal: a blocked count scope rejects the whole delivery."""

from datetime import datetime, timedelta
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.blind_count_attempts import submit_first_count
from smartstock.blind_count_baseline import open_quantity_baseline
from smartstock.blind_count_capture import REHEARSAL_PROFILE
from smartstock.blind_count_lease import refresh_quantity_count_lease
from smartstock.catalog import create_product
from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, LOCATION_A1_A01, LOCATION_A1_B03, PRODUCT_A, SINGLE_RECEIVER
from smartstock.receipts import RECEIPT_GUARD_PROFILE
from smartstock.suppliers import SUPPLIER_RECEIPT, add_supplier, create_supplier_order, receive_supplier_order
from smartstock.test_blind_count_attempts import attempt_request
from smartstock.test_blind_count_baseline import baseline_request
from smartstock.test_invitations import acting_as
from smartstock.test_orders import balance, code
from smartstock.test_receiving import signed_in_as

START = datetime(2026, 12, 14, 8, 0)
CLOCK = "smartstock.blind_count_lease._utc_now"


class TestBlindCountSupplierReceipts(IntegrationTestCase):
    def test_mixed_delivery_is_atomic_during_a_count_and_after_a_discrepancy(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(
            frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}, RECEIPT_GUARD_PROFILE: {COMPANY_A: True}},
        ):
            supplier = add_supplier({"company_id": COMPANY_A, "name": "Count rehearsal supplier"})["supplier_id"]
            other = create_product({"company_id": COMPANY_A, "sku": "CHECK-OTHER-PART", "name": "Other part",
                                    "unit_code": "pcs", "approved_rate": "12.00"})["product_id"]
            order = create_supplier_order({"company_id": COMPANY_A, "supplier_id": supplier, "lines": [
                {"product_id": PRODUCT_A, "quantity": 2}, {"product_id": other, "quantity": 1},
            ]})["order_id"]
            scope = {"company_id": COMPANY_A, "order_id": order, "location_id": LOCATION_A1_A01}
            first = scope | {"reference": "FIRST-LOT", "lines": [{"product_id": PRODUCT_A, "quantity": 1}]}
            initial_receipt = receive_supplier_order(first)
            self.assertEqual(initial_receipt["status"], "partial")
            mixed = scope | {"reference": "SECOND-LOT", "lines": [
                {"product_id": other, "quantity": 1}, {"product_id": PRODUCT_A, "quantity": 1},
            ]}
            on_hand = int(balance()[0])
            before = (balance(), frappe.db.count("Stock Ledger Entry"), frappe.db.count(SUPPLIER_RECEIPT, {"order": order}))
            with acting_as(SINGLE_RECEIVER), patch(CLOCK, return_value=START):
                baseline = open_quantity_baseline(baseline_request())["baseline_id"]
                refresh_quantity_count_lease(COMPANY_A, baseline)
            with patch(CLOCK, return_value=START + timedelta(minutes=5)):
                self.assertEqual(code(self, lambda: receive_supplier_order(mixed)), "count_lease_busy")
                self.assertEqual(receive_supplier_order(first)["receipt_stock_entry"], initial_receipt["receipt_stock_entry"])
            with acting_as(SINGLE_RECEIVER), patch(CLOCK, return_value=START + timedelta(minutes=6)):
                submit_first_count(attempt_request(baseline, on_hand - 1))
            with patch(CLOCK, return_value=START + timedelta(minutes=20)):
                self.assertEqual(code(self, lambda: receive_supplier_order(mixed)), "count_discrepancy_pending")
                self.assertEqual((balance(), frappe.db.count("Stock Ledger Entry"), frappe.db.count(SUPPLIER_RECEIPT, {"order": order})), before)
                self.assertEqual(receive_supplier_order(mixed | {"location_id": LOCATION_A1_B03})["status"], "received")
                self.assertEqual(balance(), before[0])
