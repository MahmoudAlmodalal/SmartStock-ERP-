"""Native timing and scope checks for the internal rehearsal lease."""

from datetime import datetime, timedelta
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.blind_count_attempts import submit_first_count, submit_recount
from smartstock.blind_count_baseline import open_quantity_baseline
from smartstock.blind_count_capture import REHEARSAL_PROFILE
from smartstock.blind_count_lease import LEASE, quantity_count_lease_status, refresh_quantity_count_lease
from smartstock.fixture_data import ADMINISTRATOR, BOTH_RECEIVER, COMPANY_A, LOCATION_A1_B03, SINGLE_RECEIVER
from smartstock.test_blind_count_attempts import attempt_request
from smartstock.test_blind_count_baseline import baseline_request
from smartstock.test_invitations import acting_as
from smartstock.test_orders import balance, code, put_stock
from smartstock.test_receiving import signed_in_as

START = datetime(2026, 12, 14, 8, 0)
CLOCK = "smartstock.blind_count_lease._utc_now"


class TestBlindCountLease(IntegrationTestCase):
    def test_idle_warning_does_not_renew_and_expired_lease_can_be_revalidated_by_another_counter(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}}):
            put_stock(5)
            stock_before = (balance(), frappe.db.count("Stock Ledger Entry"))
            with acting_as(SINGLE_RECEIVER):
                first = open_quantity_baseline(baseline_request())["baseline_id"]
                with patch(CLOCK, return_value=START):
                    self.assertEqual(refresh_quantity_count_lease(COMPANY_A, first), {"state": "active"})
                for elapsed, expected in ((599, "active"), (600, "idle_warning"), (899, "idle_warning"), (900, "expired")):
                    with self.subTest(elapsed=elapsed), patch(CLOCK, return_value=START + timedelta(seconds=elapsed)):
                        self.assertEqual(quantity_count_lease_status(COMPANY_A, first), {"state": expected})
                with patch(CLOCK, return_value=START + timedelta(minutes=15)):
                    self.assertEqual(code(self, lambda: submit_first_count(attempt_request(first, 3))), "count_lease_expired")
            with acting_as(BOTH_RECEIVER):
                second = open_quantity_baseline(baseline_request())["baseline_id"]
                different = open_quantity_baseline(baseline_request(location_id=LOCATION_A1_B03))["baseline_id"]
                with patch(CLOCK, return_value=START + timedelta(seconds=899)):
                    self.assertEqual(code(self, lambda: refresh_quantity_count_lease(COMPANY_A, second)), "count_lease_busy")
                    self.assertEqual(code(self, lambda: submit_first_count(attempt_request(second, 3))), "count_lease_busy")
                    self.assertEqual(refresh_quantity_count_lease(COMPANY_A, different), {"state": "active"})
                with patch(CLOCK, return_value=START + timedelta(minutes=15)):
                    self.assertEqual(refresh_quantity_count_lease(COMPANY_A, second), {"state": "active"})
                    self.assertEqual(frappe.db.count(LEASE, {"baseline": first}), 0)
            self.assertEqual((balance(), frappe.db.count("Stock Ledger Entry")), stock_before)

    def test_stale_baseline_cannot_refresh_even_if_the_lease_expires(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}}):
            put_stock(5)
            with acting_as(SINGLE_RECEIVER), patch(CLOCK, return_value=START):
                baseline = open_quantity_baseline(baseline_request())["baseline_id"]
                refresh_quantity_count_lease(COMPANY_A, baseline)
            put_stock(1)
            with acting_as(SINGLE_RECEIVER), patch(CLOCK, return_value=START + timedelta(minutes=15)):
                self.assertEqual(code(self, lambda: refresh_quantity_count_lease(COMPANY_A, baseline)),
                                 "count_baseline_changed")

    def test_submitted_discrepancy_is_not_released_by_the_lease_clock(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}}):
            put_stock(5)
            with acting_as(SINGLE_RECEIVER), patch(CLOCK, return_value=START):
                baseline = open_quantity_baseline(baseline_request())["baseline_id"]
                refresh_quantity_count_lease(COMPANY_A, baseline)
                first = attempt_request(baseline, 3)
                saved = submit_first_count(first)
            with acting_as(SINGLE_RECEIVER), patch(CLOCK, return_value=START + timedelta(days=1)):
                self.assertEqual(quantity_count_lease_status(COMPANY_A, baseline), {"state": "closed"})
                self.assertEqual(submit_first_count(first), saved)
                self.assertEqual(code(self, lambda: open_quantity_baseline(baseline_request())), "count_discrepancy_pending")
                self.assertEqual(set(submit_recount(attempt_request(baseline, 3))), {"attempt_id"})
