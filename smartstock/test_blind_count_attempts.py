"""Exercise blind first-count and recount evidence on the synthetic ERPNext site."""

from unittest.mock import patch
from uuid import uuid4

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.blind_count_attempts import ATTEMPT, submit_first_count, submit_recount
from smartstock.blind_count_baseline import open_quantity_baseline
from smartstock.blind_count_capture import REHEARSAL_PROFILE
from smartstock.fixture_data import ADMINISTRATOR, BOTH_RECEIVER, COMPANY_A, OWNER, SINGLE_RECEIVER
from smartstock.test_blind_count_baseline import baseline_request
from smartstock.test_invitations import acting_as
from smartstock.test_orders import balance, code, put_stock
from smartstock.test_receiving import signed_in_as


def attempt_request(baseline_id, quantity):
    return {"company_id": COMPANY_A, "baseline_id": baseline_id, "operation_reference": str(uuid4()), "quantity": quantity}


class TestBlindCountAttempts(IntegrationTestCase):
    def test_same_worker_can_recount_blind_and_exact_retries_write_once(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}}):
            put_stock(5)
            stock_before = (balance(), frappe.db.count("Stock Ledger Entry"))
            with acting_as(SINGLE_RECEIVER):
                baseline_id = open_quantity_baseline(baseline_request())["baseline_id"]
                first_payload = attempt_request(baseline_id, 3)
                self.assertEqual(code(self, lambda: submit_recount(first_payload)), "count_recount_unavailable")
                first = submit_first_count(first_payload)
                self.assertEqual(set(first), {"attempt_id"})
                self.assertEqual(submit_first_count(first_payload), first)
                self.assertEqual(code(self, lambda: submit_first_count(first_payload | {"quantity": 4})), "idempotency_conflict")
                self.assertEqual(code(self, lambda: submit_first_count(attempt_request(baseline_id, 3))), "count_attempt_exists")
                self.assertEqual(code(self, lambda: submit_recount(first_payload)), "idempotency_conflict")
                recount_payload = attempt_request(baseline_id, 3)
                recount = submit_recount(recount_payload)
                self.assertEqual(set(recount), {"attempt_id"})
                self.assertEqual(submit_recount(recount_payload), recount)
            rows = frappe.get_all(ATTEMPT, {"baseline": baseline_id}, ["phase", "review_state", "counted_by"])
            self.assertEqual({row.phase: (row.review_state, row.counted_by) for row in rows},
                             {"first": ("recount_required", SINGLE_RECEIVER), "recount": ("independent_review", SINGLE_RECEIVER)})
            self.assertEqual((balance(), frappe.db.count("Stock Ledger Entry")), stock_before)

    def test_another_counter_may_recount_but_not_replace_the_first_count_or_replay_it(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}}):
            put_stock(5)
            with acting_as(SINGLE_RECEIVER):
                baseline_id = open_quantity_baseline(baseline_request())["baseline_id"]
                first = attempt_request(baseline_id, 3)
            with acting_as(BOTH_RECEIVER):
                self.assertEqual(code(self, lambda: submit_first_count(first)), "permission_denied")
            with acting_as(SINGLE_RECEIVER):
                submit_first_count(first)
            with acting_as(OWNER):
                recount_payload = attempt_request(baseline_id, 4)
                recount = submit_recount(recount_payload)
            with acting_as(BOTH_RECEIVER):
                self.assertEqual(code(self, lambda: submit_recount(recount_payload)), "idempotency_conflict")
            row = frappe.get_doc(ATTEMPT, recount["attempt_id"])
            self.assertEqual((row.review_state, row.counted_by), ("investigation_required", OWNER))

    def test_a_matched_first_count_does_not_accept_a_recount(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}}):
            put_stock(5)
            stock = int(balance()[0])
            with acting_as(SINGLE_RECEIVER):
                baseline_id = open_quantity_baseline(baseline_request())["baseline_id"]
                result = submit_first_count(attempt_request(baseline_id, stock))
                self.assertEqual(code(self, lambda: submit_recount(attempt_request(baseline_id, stock))), "count_recount_unavailable")
            self.assertEqual(frappe.db.get_value(ATTEMPT, result["attempt_id"], "review_state"), "matched")

    def test_a_baseline_change_blocks_new_evidence_but_not_exact_recovery(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}}):
            put_stock(5)
            with acting_as(SINGLE_RECEIVER):
                baseline_id = open_quantity_baseline(baseline_request())["baseline_id"]
                first_payload = attempt_request(baseline_id, 1)
                first = submit_first_count(first_payload)
                unopened = open_quantity_baseline(baseline_request())["baseline_id"]
            put_stock(1)
            with acting_as(SINGLE_RECEIVER):
                self.assertEqual(submit_first_count(first_payload), first)
                self.assertEqual(code(self, lambda: submit_recount(attempt_request(baseline_id, 1))), "count_baseline_changed")
                self.assertEqual(code(self, lambda: submit_first_count(attempt_request(unopened, 1))), "count_baseline_changed")
            self.assertEqual(frappe.db.count(ATTEMPT, {"baseline": baseline_id}), 1)
            self.assertEqual(frappe.db.count(ATTEMPT, {"baseline": unopened}), 0)
