"""Supervisor-only evidence views for the isolated two-person count rehearsal."""

from unittest.mock import patch
from uuid import uuid4

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.blind_count_attempts import ATTEMPT, submit_final_count, submit_first_count, submit_recount
from smartstock.blind_count_baseline import open_quantity_baseline, recapture_quantity_baseline
from smartstock.blind_count_capture import REHEARSAL_PROFILE
from smartstock.blind_count_review import RESERVATION_CONTEXT_PROFILE, preview_quantity_review
from smartstock.blind_count_workspace import WORKSPACE_PROFILE, review_count
from smartstock.fixture_data import ADMINISTRATOR, BOTH_RECEIVER, COMPANY_A, LOCATION_A1_A01, OWNER, PRODUCT_A, SINGLE_RECEIVER, WAREHOUSE_A1
from smartstock.test_blind_count_attempts import attempt_request
from smartstock.test_blind_count_baseline import baseline_request
from smartstock.test_invitations import acting_as
from smartstock.test_orders import balance, code, put_stock
from smartstock.test_picking import reserved_orders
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
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, {
            REHEARSAL_PROFILE: {COMPANY_A: True}, RESERVATION_CONTEXT_PROFILE: {COMPANY_A: True},
        }):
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
                self.assertEqual(proof["reservation_context"], {"reserved_quantity": 0})
            put_stock(1)
            with acting_as(OWNER):
                self.assertEqual(preview_quantity_review(COMPANY_A, baseline_id), {"state": "baseline_changed"})

    def test_previous_counter_stays_excluded_after_an_uninvolved_supervisor_recaptures(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}}):
            put_stock(6)
            original_qty = int(balance()[0])
            with acting_as(SINGLE_RECEIVER):
                original = open_quantity_baseline(baseline_request())["baseline_id"]
                old_first = submit_first_count(attempt_request(original, original_qty - 1))
            with acting_as(OWNER):
                old_recount = submit_recount(attempt_request(original, original_qty - 1))
            put_stock(2)
            new_qty = int(balance()[0])
            stock_before = (balance(), frappe.db.count("Stock Ledger Entry"))
            request = {"company_id": COMPANY_A, "baseline_id": original,
                       "operation_reference": str(uuid4()), "investigation_reference": "REVIEW-LINEAGE-01"}
            self.assertEqual(code(self, lambda: recapture_quantity_baseline(request)), "permission_denied")
            membership = frappe.db.get_value("SmartStock Company Membership",
                                              {"company": COMPANY_A, "user": ADMINISTRATOR}, "name")
            frappe.get_doc({"doctype": "SmartStock Warehouse Assignment", "membership": membership,
                            "warehouse": WAREHOUSE_A1}).insert(ignore_permissions=True)
            fresh = recapture_quantity_baseline(request)["baseline_id"]
            with acting_as(OWNER):
                self.assertEqual(code(self, lambda: preview_quantity_review(COMPANY_A, fresh)), "permission_denied")
            self.assertEqual(preview_quantity_review(COMPANY_A, fresh), {"state": "first_count_required"})
            with acting_as(SINGLE_RECEIVER):
                observed = new_qty - 1
                first = submit_first_count(attempt_request(fresh, observed))
                recount = submit_recount(attempt_request(fresh, observed))
                self.assertEqual(code(self, lambda: open_quantity_baseline(baseline_request())), "count_discrepancy_pending")
            with acting_as(OWNER):
                self.assertEqual(code(self, lambda: preview_quantity_review(COMPANY_A, fresh)), "permission_denied")
            proof = preview_quantity_review(COMPANY_A, fresh)
            self.assertEqual(proof, {
                "state": "independent_review", "location_id": LOCATION_A1_A01, "product_id": PRODUCT_A,
                "expected_quantity": new_qty,
                "first": {"attempt_id": first["attempt_id"], "counted_by": SINGLE_RECEIVER, "quantity": observed},
                "recount": {"attempt_id": recount["attempt_id"], "counted_by": SINGLE_RECEIVER, "quantity": observed},
            })
            self.assertNotIn(old_first["attempt_id"], str(proof))
            self.assertNotIn(old_recount["attempt_id"], str(proof))
            self.assertEqual((balance(), frappe.db.count("Stock Ledger Entry")), stock_before)

    def test_current_reservations_are_visible_only_to_independent_reviewers_without_writes(self):
        profiles = {profile: {COMPANY_A: True} for profile in (REHEARSAL_PROFILE, WORKSPACE_PROFILE, RESERVATION_CONTEXT_PROFILE)}
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, profiles):
            reserved_orders("COUNT-PROOF-1\ti1\t2026-12-01\tRAM-001\t4")
            before = balance(), frappe.db.count("Stock Ledger Entry"), frappe.db.count("Stock Reservation Entry")
            self.assertEqual(before[0], ("5", "4", "1"))
            with acting_as(SINGLE_RECEIVER):
                baseline_id = open_quantity_baseline(baseline_request())["baseline_id"]
                submit_first_count(attempt_request(baseline_id, 2))
            with acting_as(OWNER):
                self.assertEqual(review_count(COMPANY_A, baseline_id), {"state": "recount_required"})
            with acting_as(BOTH_RECEIVER):
                submit_recount(attempt_request(baseline_id, 2))
                self.assertEqual(code(self, lambda: review_count(COMPANY_A, baseline_id)), "permission_denied")
            with acting_as(OWNER):
                result = review_count(COMPANY_A, baseline_id)
                self.assertEqual(result["reservation_context"], {"reserved_quantity": 4, "shortfall_quantity": 2})
                with patch.dict(frappe.conf, {RESERVATION_CONTEXT_PROFILE: {}}):
                    self.assertNotIn("reservation_context", review_count(COMPANY_A, baseline_id))
            self.assertEqual((balance(), frappe.db.count("Stock Ledger Entry"), frappe.db.count("Stock Reservation Entry")), before)

    def test_final_verified_quantity_controls_the_shortfall_and_its_recorder_cannot_review(self):
        profiles = {profile: {COMPANY_A: True} for profile in (REHEARSAL_PROFILE, WORKSPACE_PROFILE, RESERVATION_CONTEXT_PROFILE)}
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, profiles):
            reserved_orders("COUNT-FINAL-1\ti1\t2026-12-01\tRAM-001\t4")
            before = (balance(), frappe.db.count("Stock Ledger Entry"), frappe.db.count("Stock Reservation Entry"))
            self.assertEqual(before[0], ("5", "4", "1"))
            with acting_as(SINGLE_RECEIVER):
                baseline_id = open_quantity_baseline(baseline_request())["baseline_id"]
                submit_first_count(attempt_request(baseline_id, 1))
            with acting_as(BOTH_RECEIVER):
                submit_recount(attempt_request(baseline_id, 2))
            with acting_as(OWNER):
                before_final = review_count(COMPANY_A, baseline_id)
                self.assertEqual(before_final["reservation_context"], {"reserved_quantity": 4})
                submit_final_count(attempt_request(baseline_id, 3) | {
                    "physically_verified": True, "investigation_reference": "SYNTHETIC-FINAL-03",
                })
                self.assertEqual(code(self, lambda: review_count(COMPANY_A, baseline_id)), "permission_denied")
            membership = frappe.db.get_value("SmartStock Company Membership",
                                              {"company": COMPANY_A, "user": ADMINISTRATOR}, "name")
            frappe.get_doc({"doctype": "SmartStock Warehouse Assignment", "membership": membership,
                            "warehouse": WAREHOUSE_A1}).insert(ignore_permissions=True)
            verified = review_count(COMPANY_A, baseline_id)
            self.assertEqual((verified["state"], verified["final_quantity"]), ("independent_review", 3))
            self.assertEqual(verified["reservation_context"], {"reserved_quantity": 4, "shortfall_quantity": 1})
            self.assertEqual((balance(), frappe.db.count("Stock Ledger Entry"), frappe.db.count("Stock Reservation Entry")), before)
