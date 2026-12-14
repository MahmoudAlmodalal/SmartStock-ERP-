"""Unresolved rehearsal counts cannot be overwritten by another count."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_to_date, now_datetime

from smartstock.blind_count_attempts import ATTEMPT, submit_first_count, submit_recount
from smartstock.blind_count_baseline import BASELINE, open_quantity_baseline
from smartstock.blind_count_capture import REHEARSAL_PROFILE
from smartstock.fixture_data import ADMINISTRATOR, BOTH_RECEIVER, COMPANY_A, LOCATION_A1_B03, SINGLE_RECEIVER
from smartstock.test_blind_count_attempts import attempt_request
from smartstock.test_blind_count_baseline import baseline_request
from smartstock.test_invitations import acting_as
from smartstock.test_orders import balance, code, put_stock
from smartstock.test_receiving import signed_in_as


class TestBlindCountDiscrepancies(IntegrationTestCase):
    def test_unresolved_discrepancy_prevents_parallel_baselines_and_first_counts_without_expiring(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}}):
            put_stock(5)
            stock_before = (balance(), frappe.db.count("Stock Ledger Entry"))
            with acting_as(BOTH_RECEIVER):
                parallel = open_quantity_baseline(baseline_request())["baseline_id"]
            with acting_as(SINGLE_RECEIVER):
                request = baseline_request()
                baseline_id = open_quantity_baseline(request)["baseline_id"]
                first_payload = attempt_request(baseline_id, 2)
                first = submit_first_count(first_payload)
            old = add_to_date(now_datetime(), days=-1, as_datetime=True)
            frappe.db.set_value(BASELINE, baseline_id, "creation", old, update_modified=False)
            frappe.db.set_value(ATTEMPT, first["attempt_id"], "creation", old, update_modified=False)
            with acting_as(BOTH_RECEIVER):
                self.assertEqual(code(self, lambda: open_quantity_baseline(baseline_request())), "count_discrepancy_pending")
                self.assertEqual(code(self, lambda: submit_first_count(attempt_request(parallel, 4))), "count_discrepancy_pending")
                other = open_quantity_baseline(baseline_request(location_id=LOCATION_A1_B03))
                self.assertEqual(set(other), {"baseline_id"})
            with acting_as(SINGLE_RECEIVER):
                self.assertEqual(open_quantity_baseline(request), {"baseline_id": baseline_id})
                self.assertEqual(submit_first_count(first_payload), first)
                submit_recount(attempt_request(baseline_id, 2))
                self.assertEqual(code(self, lambda: open_quantity_baseline(baseline_request())), "count_discrepancy_pending")
            self.assertEqual(frappe.db.count(ATTEMPT, {"baseline": baseline_id}), 2)
            self.assertEqual(frappe.db.count(ATTEMPT, {"baseline": parallel}), 0)
            self.assertEqual((balance(), frappe.db.count("Stock Ledger Entry")), stock_before)

    def test_matched_count_is_not_an_unresolved_discrepancy(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}}):
            put_stock(5)
            on_hand = int(balance()[0])
            with acting_as(SINGLE_RECEIVER):
                first = open_quantity_baseline(baseline_request())["baseline_id"]
                submit_first_count(attempt_request(first, on_hand))
                later = open_quantity_baseline(baseline_request())["baseline_id"]
                self.assertNotEqual(first, later)
                self.assertEqual(set(submit_first_count(attempt_request(later, on_hand))), {"attempt_id"})
