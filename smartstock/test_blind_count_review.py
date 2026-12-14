"""Supervisor-only evidence views for the isolated two-person count rehearsal."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.blind_count_attempts import ATTEMPT, submit_first_count, submit_recount
from smartstock.blind_count_baseline import open_quantity_baseline
from smartstock.blind_count_capture import REHEARSAL_PROFILE
from smartstock.blind_count_review import preview_quantity_review
from smartstock.fixture_data import ADMINISTRATOR, BOTH_RECEIVER, COMPANY_A, LOCATION_A1_A01, OWNER, PRODUCT_A, SINGLE_RECEIVER
from smartstock.test_blind_count_attempts import attempt_request
from smartstock.test_blind_count_baseline import baseline_request
from smartstock.test_invitations import acting_as
from smartstock.test_orders import balance, code, put_stock
from smartstock.test_receiving import signed_in_as


class TestBlindCountReview(IntegrationTestCase):
    def test_owner_sees_quantities_only_after_both_counts_and_never_posts(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}}):
            put_stock(6)
            expected = int(balance()[0])
            ledger_before = frappe.db.count("Stock Ledger Entry")
            with acting_as(SINGLE_RECEIVER):
                baseline_id = open_quantity_baseline(baseline_request())["baseline_id"]
            with acting_as(OWNER):
                self.assertEqual(preview_quantity_review(COMPANY_A, baseline_id), {"state": "first_count_required"})
            with acting_as(SINGLE_RECEIVER):
                first = submit_first_count(attempt_request(baseline_id, expected - 1))
            with acting_as(OWNER):
                self.assertEqual(preview_quantity_review(COMPANY_A, baseline_id), {"state": "recount_required"})
            with acting_as(SINGLE_RECEIVER):
                recount = submit_recount(attempt_request(baseline_id, expected - 1))
            with acting_as(OWNER):
                self.assertEqual(preview_quantity_review(COMPANY_A, baseline_id), {
                    "state": "independent_review", "location_id": LOCATION_A1_A01, "product_id": PRODUCT_A,
                    "expected_quantity": expected,
                    "first": {"attempt_id": first["attempt_id"], "counted_by": SINGLE_RECEIVER, "quantity": expected - 1},
                    "recount": {"attempt_id": recount["attempt_id"], "counted_by": SINGLE_RECEIVER, "quantity": expected - 1},
                })
            # Administrators without a shelf assignment do not inherit access.
            self.assertEqual(code(self, lambda: preview_quantity_review(COMPANY_A, baseline_id)), "permission_denied")
            self.assertEqual((frappe.db.count("Stock Ledger Entry"), int(balance()[0])), (ledger_before, expected))

    def test_owner_who_recounted_cannot_preview_as_the_independent_reviewer(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}}):
            put_stock(6)
            ledger_before = frappe.db.count("Stock Ledger Entry")
            with acting_as(SINGLE_RECEIVER):
                baseline_id = open_quantity_baseline(baseline_request())["baseline_id"]
                submit_first_count(attempt_request(baseline_id, 4))
            with acting_as(OWNER):
                submit_recount(attempt_request(baseline_id, 4))
            for actor in (OWNER, SINGLE_RECEIVER):
                with acting_as(actor):
                    self.assertEqual(code(self, lambda: preview_quantity_review(COMPANY_A, baseline_id)), "permission_denied")
            self.assertEqual(frappe.db.count(ATTEMPT, {"baseline": baseline_id}), 2)
            self.assertEqual(frappe.db.count("Stock Ledger Entry"), ledger_before)

    def test_conflicting_counts_are_flagged_and_later_stock_change_hides_stale_evidence(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}}):
            put_stock(6)
            with acting_as(SINGLE_RECEIVER):
                baseline_id = open_quantity_baseline(baseline_request())["baseline_id"]
                submit_first_count(attempt_request(baseline_id, 4))
            with acting_as(BOTH_RECEIVER):
                submit_recount(attempt_request(baseline_id, 5))
            with acting_as(OWNER):
                proof = preview_quantity_review(COMPANY_A, baseline_id)
                self.assertEqual((proof["state"], proof["first"]["quantity"], proof["recount"]["quantity"]),
                                 ("investigation_required", 4, 5))
            put_stock(1)
            with acting_as(OWNER):
                self.assertEqual(preview_quantity_review(COMPANY_A, baseline_id), {"state": "baseline_changed"})
