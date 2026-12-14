"""Exercise only the opted-in direct receipt route against the count rehearsal."""

from datetime import datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.blind_count_attempts import submit_first_count
from smartstock.blind_count_baseline import open_quantity_baseline
from smartstock.blind_count_capture import REHEARSAL_PROFILE
from smartstock.blind_count_lease import refresh_quantity_count_lease
from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, LOCATION_A1_A01, LOCATION_A1_B03, PRODUCT_A, SINGLE_RECEIVER, WAREHOUSE_A1
from smartstock.receipts import RECEIPT_GUARD_PROFILE, post_receipt
from smartstock.test_blind_count_attempts import attempt_request
from smartstock.test_blind_count_baseline import baseline_request
from smartstock.test_invitations import acting_as
from smartstock.test_orders import balance, code
from smartstock.test_receiving import signed_in_as

START = datetime(2026, 12, 14, 8, 0)
CLOCK = "smartstock.blind_count_lease._utc_now"


def receipt_request(location=LOCATION_A1_A01):
    return {"company_id": COMPANY_A, "warehouse_id": WAREHOUSE_A1, "location_id": location, "product_id": PRODUCT_A,
            "operation_ref": str(uuid4()), "quantity": "2", "expected_unit_code": "pcs"}


class TestBlindCountReceipts(IntegrationTestCase):
    def test_active_lease_blocks_new_receipt_on_exact_scope_but_allows_old_replay_and_other_shelf(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(
            frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}, RECEIPT_GUARD_PROFILE: {COMPANY_A: True}},
        ), acting_as(SINGLE_RECEIVER):
            initial = receipt_request()
            status, saved = post_receipt(initial)
            self.assertEqual(status, 201)
            baseline = open_quantity_baseline(baseline_request())["baseline_id"]
            with patch(CLOCK, return_value=START):
                refresh_quantity_count_lease(COMPANY_A, baseline)
                before = (balance(), frappe.db.count("Stock Ledger Entry"))
                self.assertEqual(code(self, lambda: post_receipt(receipt_request())), "count_lease_busy")
                self.assertEqual(post_receipt(initial), (200, saved))
                self.assertEqual((balance(), frappe.db.count("Stock Ledger Entry")), before)
                self.assertEqual(post_receipt(receipt_request(LOCATION_A1_B03))[0], 201)
                self.assertEqual(balance(), before[0])
            with patch(CLOCK, return_value=START + timedelta(minutes=15)):
                self.assertEqual(post_receipt(receipt_request())[0], 201)

    def test_discrepancy_blocks_direct_receipt_after_expiry_without_enabling_guard_by_default(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(
            frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}, RECEIPT_GUARD_PROFILE: {COMPANY_A: True}},
        ), acting_as(SINGLE_RECEIVER):
            self.assertEqual(post_receipt(receipt_request())[0], 201)
            baseline = open_quantity_baseline(baseline_request())["baseline_id"]
            actual = int(balance()[0])
            with patch(CLOCK, return_value=START):
                refresh_quantity_count_lease(COMPANY_A, baseline)
                submit_first_count(attempt_request(baseline, actual - 1))
            with patch(CLOCK, return_value=START + timedelta(days=1)):
                ledger_before = frappe.db.count("Stock Ledger Entry")
                self.assertEqual(code(self, lambda: post_receipt(receipt_request())), "count_discrepancy_pending")
                self.assertEqual((int(balance()[0]), frappe.db.count("Stock Ledger Entry")), (actual, ledger_before))
                with patch.dict(frappe.conf, {RECEIPT_GUARD_PROFILE: {}}):
                    self.assertEqual(post_receipt(receipt_request())[0], 201)
                    self.assertEqual(int(balance()[0]), actual + 2)
