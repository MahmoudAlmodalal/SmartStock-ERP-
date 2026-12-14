"""Synthetic zero-adjustment dispositions never post or release a count hold."""

from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.blind_count_baseline import open_quantity_baseline, recapture_quantity_baseline
from smartstock.blind_count_capture import REHEARSAL_PROFILE
from smartstock.blind_count_disposition import DISPOSITION, DISPOSITION_PROFILE, ZERO_REHEARSAL, record_zero_adjustment
from smartstock.blind_count_workspace import (
    WORKSPACE_PROFILE, find_review, resume_count, review_count, save_first_count, save_recount, start_count,
)
from smartstock.fixture_data import ADMINISTRATOR, BOTH_RECEIVER, COMPANY_A, OWNER, SINGLE_RECEIVER
from smartstock.members import AUDIT
from smartstock.test_blind_count_attempts import attempt_request
from smartstock.test_blind_count_baseline import baseline_request
from smartstock.test_blind_count_lease import CLOCK, START
from smartstock.test_invitations import acting_as
from smartstock.test_orders import balance, code, put_stock
from smartstock.test_receiving import signed_in_as

PROFILES = {key: {COMPANY_A: True} for key in (REHEARSAL_PROFILE, WORKSPACE_PROFILE, DISPOSITION_PROFILE)}


def paired_case(*, offset=0):
    put_stock(5)
    with acting_as(SINGLE_RECEIVER):
        original = start_count(baseline_request())["baseline_id"]
        save_first_count(attempt_request(original, 2))
    put_stock(1)
    observed = int(balance()[0]) + offset
    with acting_as(OWNER):
        replacement = recapture_quantity_baseline({
            "company_id": COMPANY_A, "baseline_id": original, "operation_reference": str(uuid4()),
            "investigation_reference": "ZERO-REHEARSAL-01",
        })["baseline_id"]
    with acting_as(SINGLE_RECEIVER):
        resume_count({"company_id": COMPANY_A, "baseline_id": replacement})
        first = save_first_count(attempt_request(replacement, observed))
    with acting_as(BOTH_RECEIVER):
        recount = save_recount(attempt_request(replacement, observed))
    return original, {
        "company_id": COMPANY_A, "baseline_id": replacement, "operation_reference": str(uuid4()),
        "first_attempt_id": first["attempt_id"], "recount_attempt_id": recount["attempt_id"],
    }


class TestBlindCountDisposition(IntegrationTestCase):
    def test_zero_decision_is_exact_and_preserves_hold_and_ledger(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, PROFILES), patch(CLOCK, return_value=START):
            original, request = paired_case()
            stock_before = (balance(), frappe.db.count("Stock Ledger Entry"), frappe.db.count("Stock Entry"))
            audit_before = frappe.db.count(AUDIT, {"company": COMPANY_A, "action": "blind_count_zero_rehearsed"})
            with acting_as(SINGLE_RECEIVER):
                self.assertEqual(code(self, lambda: record_zero_adjustment(request)), "permission_denied")
            self.assertEqual(code(self, lambda: record_zero_adjustment(request)), "permission_denied")
            with acting_as(OWNER):
                with patch.dict(frappe.conf, {DISPOSITION_PROFILE: {}}):
                    self.assertEqual(code(self, lambda: record_zero_adjustment(request)), "permission_denied")
                self.assertEqual(code(self, lambda: record_zero_adjustment({**request, "first_attempt_id": str(uuid4())})),
                                 "count_disposition_evidence_changed")
                receipt = record_zero_adjustment(request)
                self.assertEqual(set(receipt), {"disposition_id"})
                row = frappe.get_doc(DISPOSITION, receipt["disposition_id"])
                self.assertEqual((row.investigation_root, row.baseline, row.reviewed_by, row.decision),
                                 (original, request["baseline_id"], OWNER, ZERO_REHEARSAL))
                with patch(CLOCK, return_value=START + timedelta(minutes=20)):
                    self.assertEqual(record_zero_adjustment(request), receipt)
                self.assertEqual(code(self, lambda: record_zero_adjustment({**request, "first_attempt_id": str(uuid4())})),
                                 "idempotency_conflict")
                self.assertEqual(code(self, lambda: record_zero_adjustment({**request, "operation_reference": str(uuid4())})),
                                 "count_disposition_exists")
            with acting_as(SINGLE_RECEIVER):
                self.assertEqual(code(self, lambda: open_quantity_baseline(baseline_request())), "count_discrepancy_pending")
            self.assertEqual(frappe.db.count(DISPOSITION, {"investigation_root": original}), 1)
            self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "action": "blind_count_zero_rehearsed"}),
                             audit_before + 1)
            self.assertEqual((balance(), frappe.db.count("Stock Ledger Entry"), frappe.db.count("Stock Entry")), stock_before)

    def test_only_the_exact_current_review_shows_the_zero_decision_status(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, PROFILES), patch(CLOCK, return_value=START):
            original, request = paired_case()
            baseline = request["baseline_id"]
            scope = baseline_request()
            def read():
                return review_count(COMPANY_A, baseline)

            with acting_as(OWNER):
                self.assertNotIn("zero_adjustment_rehearsed", read())
                record_zero_adjustment(request)
                before = (balance(), frappe.db.count("Stock Ledger Entry"), frappe.db.count(DISPOSITION))
                result = read()
                self.assertIs(result["zero_adjustment_rehearsed"], True)
                self.assertEqual(set(result), {
                    "scope", "state", "expected_quantity", "first_quantity",
                    "recount_quantity", "zero_adjustment_rehearsed",
                })
                self.assertEqual(find_review(COMPANY_A, scope["location_id"], scope["product_id"]), result)
                self.assertEqual(review_count(COMPANY_A, original), {"state": "baseline_changed"})
                self.assertEqual((balance(), frappe.db.count("Stock Ledger Entry"), frappe.db.count(DISPOSITION)), before)
                with patch.dict(frappe.conf, {DISPOSITION_PROFILE: {}}):
                    self.assertNotIn("zero_adjustment_rehearsed", read())
            with acting_as(SINGLE_RECEIVER):
                self.assertEqual(code(self, read), "permission_denied")
            put_stock(1)
            with acting_as(OWNER):
                self.assertEqual(read(), {"state": "baseline_changed"})

    def test_nonzero_pair_and_stale_snapshot_do_not_record_a_decision(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, PROFILES), patch(CLOCK, return_value=START):
            original, request = paired_case(offset=-1)
            with acting_as(OWNER):
                self.assertEqual(code(self, lambda: record_zero_adjustment(request)), "count_disposition_nonzero")
            put_stock(1)
            stock_before = (balance(), frappe.db.count("Stock Ledger Entry"))
            with acting_as(OWNER):
                self.assertEqual(code(self, lambda: record_zero_adjustment(request)), "count_disposition_unavailable")
            self.assertEqual(frappe.db.count(DISPOSITION, {"investigation_root": original}), 0)
            self.assertEqual((balance(), frappe.db.count("Stock Ledger Entry")), stock_before)
