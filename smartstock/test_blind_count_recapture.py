"""Recover from real fixture stock movement without losing blind-count evidence."""

from unittest.mock import patch
from uuid import uuid4

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.blind_count_attempts import ATTEMPT, submit_first_count, submit_recount
from smartstock.blind_count_baseline import BASELINE, open_quantity_baseline, recapture_quantity_baseline
from smartstock.blind_count_capture import REHEARSAL_PROFILE
from smartstock.blind_count_review import preview_quantity_review
from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, LOCATION_A1_A01, OWNER, PRODUCT_A, SINGLE_RECEIVER
from smartstock.stock_count import count_stock
from smartstock.test_blind_count_attempts import attempt_request
from smartstock.test_blind_count_baseline import baseline_request
from smartstock.test_invitations import acting_as
from smartstock.test_orders import balance, code, put_stock
from smartstock.test_receiving import signed_in_as


class TestBlindCountRecapture(IntegrationTestCase):
    def test_changed_snapshot_allows_one_supervised_blind_recapture_without_clearing_the_case(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}}):
            put_stock(5)
            original_quantity = int(balance()[0])
            with acting_as(SINGLE_RECEIVER):
                baseline_id = open_quantity_baseline(baseline_request())["baseline_id"]
                first_request = attempt_request(baseline_id, original_quantity - 1)
                first = submit_first_count(first_request)
            request = {"company_id": COMPANY_A, "baseline_id": baseline_id, "operation_reference": str(uuid4()),
                       "investigation_reference": "STOCK-MOVED-01"}
            with acting_as(OWNER):
                self.assertEqual(code(self, lambda: recapture_quantity_baseline(request)), "count_recapture_unavailable")
            put_stock(1)
            count_stock({"company_id": COMPANY_A, "location_id": LOCATION_A1_A01, "product_id": PRODUCT_A,
                         "counted_quantity": original_quantity, "operation_reference": str(uuid4())})
            self.assertEqual(int(balance()[0]), original_quantity)
            after_fixture_move = frappe.db.count("Stock Ledger Entry")
            with acting_as(SINGLE_RECEIVER):
                self.assertEqual(code(self, lambda: submit_recount(attempt_request(baseline_id, original_quantity - 1))),
                                 "count_baseline_changed")
                self.assertEqual(code(self, lambda: open_quantity_baseline(baseline_request())), "count_discrepancy_pending")
                self.assertEqual(code(self, lambda: recapture_quantity_baseline(request)), "permission_denied")
            self.assertEqual(code(self, lambda: recapture_quantity_baseline(request)), "permission_denied")
            with acting_as(OWNER):
                fresh = recapture_quantity_baseline(request)
                self.assertEqual(set(fresh), {"baseline_id"})
                self.assertEqual(recapture_quantity_baseline(request), fresh)
                self.assertEqual(code(self, lambda: recapture_quantity_baseline(request | {"investigation_reference": "OTHER"})),
                                 "idempotency_conflict")
                self.assertEqual(code(self, lambda: recapture_quantity_baseline(request | {"operation_reference": str(uuid4())})),
                                 "count_baseline_superseded")
                self.assertEqual(preview_quantity_review(COMPANY_A, baseline_id), {"state": "baseline_changed"})
            fresh_id = fresh["baseline_id"]
            row = frappe.get_doc(BASELINE, fresh_id)
            self.assertEqual((row.investigation_root, row.recaptured_from, row.opened_by, row.recaptured_by),
                             (baseline_id, baseline_id, SINGLE_RECEIVER, OWNER))
            with acting_as(SINGLE_RECEIVER):
                self.assertEqual(submit_first_count(first_request), first)
                self.assertEqual(code(self, lambda: submit_recount(attempt_request(baseline_id, original_quantity - 1))),
                                 "count_baseline_superseded")
                submit_first_count(attempt_request(fresh_id, original_quantity - 1))
                submit_recount(attempt_request(fresh_id, original_quantity - 1))
                self.assertEqual(code(self, lambda: open_quantity_baseline(baseline_request())), "count_discrepancy_pending")
            self.assertEqual(frappe.db.count(ATTEMPT, {"baseline": baseline_id}), 1)
            self.assertEqual(frappe.db.count(ATTEMPT, {"baseline": fresh_id}), 2)
            self.assertEqual(frappe.db.count("Stock Ledger Entry"), after_fixture_move)
