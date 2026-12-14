"""Workspace scope and start tests against disposable ERPNext fixtures."""

from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.access import get_context
from smartstock.blind_count_attempts import submit_first_count, submit_recount
from smartstock.blind_count_baseline import BASELINE, open_quantity_baseline, recapture_quantity_baseline
from smartstock.blind_count_capture import REHEARSAL_PROFILE
from smartstock.blind_count_discrepancies import ATTEMPT
from smartstock.blind_count_workspace import WORKSPACE_PROFILE, count_status, find_recount, find_review, preview_scope, recount_status, resume_count, review_count, save_first_count, save_recount, start_count
from smartstock.fixture_data import (
    ADMINISTRATOR, BOTH_RECEIVER, COMPANY_A, COMPANY_B, LOCATION_A1_A01, LOCATION_A1_B03, LOCATION_A2_A01, LOCATION_B_A01, OWNER, PRODUCT_A, PRODUCT_B, SINGLE_RECEIVER, VIEWER,
)
from smartstock.test_blind_count_attempts import attempt_request
from smartstock.test_blind_count_baseline import baseline_request
from smartstock.test_blind_count_capture import serial_product
from smartstock.test_blind_count_lease import CLOCK, START
from smartstock.test_invitations import acting_as
from smartstock.test_orders import balance, code, put_stock
from smartstock.test_receiving import signed_in_as


class TestBlindCountWorkspace(IntegrationTestCase):
    def test_workspace_requires_separate_opt_in_and_never_reads_stock(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}, WORKSPACE_PROFILE: {}}):
            put_stock(5)
            with acting_as(SINGLE_RECEIVER):
                self.assertEqual(code(self, lambda: preview_scope(COMPANY_A, LOCATION_A1_A01, PRODUCT_A)), "permission_denied")
                get = frappe.db.get_value

                def reject_stock_read(doctype, *args, **kwargs):
                    assert doctype not in {"Bin", "Stock Ledger Entry", "Serial No"}
                    return get(doctype, *args, **kwargs)

                with patch.dict(frappe.conf, {WORKSPACE_PROFILE: {COMPANY_A: True}}), patch.object(frappe.db, "get_value", reject_stock_read):
                    scope = preview_scope(COMPANY_A, LOCATION_A1_A01, PRODUCT_A)
                    self.assertEqual(set(scope), {"location_id", "warehouse_id", "warehouse_name", "location_code", "location_label",
                                                 "product_id", "sku", "unit_code"})
                    self.assertTrue(scope["warehouse_name"])
                    self.assertEqual((scope["location_id"], scope["product_id"], scope["sku"], scope["unit_code"]),
                                     (LOCATION_A1_A01, PRODUCT_A, "RAM-001", "pcs"))

    def test_rejects_unassigned_or_foreign_shelves_foreign_products_and_serial_stock(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(
            frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}, WORKSPACE_PROFILE: {COMPANY_A: True}},
        ):
            tracked = serial_product()
            with acting_as(SINGLE_RECEIVER):
                for location in (LOCATION_A2_A01, LOCATION_B_A01):
                    self.assertEqual(code(self, lambda: preview_scope(COMPANY_A, location, PRODUCT_A)), "permission_denied")
                for product in (PRODUCT_B, tracked):
                    self.assertEqual(code(self, lambda: preview_scope(COMPANY_A, LOCATION_A1_A01, product)), "validation_error")
            with acting_as(VIEWER):
                self.assertEqual(code(self, lambda: preview_scope(COMPANY_A, LOCATION_A1_A01, PRODUCT_A)), "permission_denied")

    def test_start_is_blind_and_exact_retries_do_not_extend_or_reopen(self):
        profiles = {REHEARSAL_PROFILE: {COMPANY_A: True}, WORKSPACE_PROFILE: {COMPANY_A: True}}
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, profiles):
            put_stock(5)
            stock_before = (balance(), frappe.db.count("Stock Ledger Entry"))
            request = baseline_request()
            with acting_as(SINGLE_RECEIVER), patch(CLOCK, return_value=START):
                opened = start_count(request)
                self.assertEqual(set(opened), {"baseline_id", "state"})
                self.assertEqual(opened["state"], "active")
            with acting_as(BOTH_RECEIVER), patch(CLOCK, return_value=START):
                self.assertEqual(code(self, lambda: start_count(request)), "idempotency_conflict")
            with acting_as(SINGLE_RECEIVER):
                changed_scope = {**request, "location_id": LOCATION_A1_B03}
                self.assertEqual(code(self, lambda: start_count(changed_scope)), "idempotency_conflict")
                for elapsed, state in ((600, "idle_warning"), (900, "expired")):
                    with patch(CLOCK, return_value=START + timedelta(seconds=elapsed)):
                        self.assertEqual(start_count(request), {**opened, "state": state})
                with patch(CLOCK, return_value=START + timedelta(seconds=899)):
                    submit_first_count(attempt_request(opened["baseline_id"], 3))
                    self.assertEqual(start_count(request), {**opened, "state": "closed"})
                self.assertEqual(frappe.db.count(BASELINE, {"name": opened["baseline_id"]}), 1)
            self.assertEqual((balance(), frappe.db.count("Stock Ledger Entry")), stock_before)

    def test_start_denies_disabled_workspace_before_writing_a_baseline(self):
        profiles = {REHEARSAL_PROFILE: {COMPANY_A: True}, WORKSPACE_PROFILE: {}}
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, profiles):
            before = frappe.db.count(BASELINE, {"company": COMPANY_A})
            with acting_as(SINGLE_RECEIVER):
                self.assertEqual(code(self, lambda: start_count(baseline_request())), "permission_denied")
            self.assertEqual(frappe.db.count(BASELINE, {"company": COMPANY_A}), before)

    def test_save_requires_a_lease_then_exact_retry_survives_closure_without_a_movement(self):
        profiles = {REHEARSAL_PROFILE: {COMPANY_A: True}, WORKSPACE_PROFILE: {COMPANY_A: True}}
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, profiles):
            put_stock(5)
            stock_before = (balance(), frappe.db.count("Stock Ledger Entry"))
            with acting_as(SINGLE_RECEIVER), patch(CLOCK, return_value=START):
                baseline = open_quantity_baseline(baseline_request())["baseline_id"]
                resume = {"company_id": COMPANY_A, "baseline_id": baseline}
                save = attempt_request(baseline, 3)
                self.assertEqual(code(self, lambda: save_first_count(save)), "count_lease_required")
                self.assertEqual(resume_count(resume), {"state": "active"})
            with acting_as(BOTH_RECEIVER):
                self.assertEqual(code(self, lambda: resume_count(resume)), "permission_denied")
                self.assertEqual(code(self, lambda: save_first_count(save)), "permission_denied")
            with acting_as(SINGLE_RECEIVER), patch(CLOCK, return_value=START + timedelta(minutes=15)):
                self.assertEqual(code(self, lambda: save_first_count(save)), "count_lease_expired")
                self.assertEqual(frappe.db.count(ATTEMPT, {"baseline": baseline}), 0)
                self.assertEqual(resume_count(resume), {"state": "active"})
                recorded = save_first_count(save)
                self.assertEqual(set(recorded), {"attempt_id"})
            with acting_as(SINGLE_RECEIVER), patch(CLOCK, return_value=START + timedelta(days=1)):
                self.assertEqual(save_first_count(save), recorded)
                self.assertEqual(code(self, lambda: save_first_count({**save, "quantity": 4})), "idempotency_conflict")
                self.assertEqual(code(self, lambda: resume_count(resume)), "count_lease_closed")
            self.assertEqual(frappe.db.count(ATTEMPT, {"baseline": baseline}), 1)
            self.assertEqual((balance(), frappe.db.count("Stock Ledger Entry")), stock_before)

    def test_resume_and_save_reject_a_stale_private_baseline(self):
        profiles = {REHEARSAL_PROFILE: {COMPANY_A: True}, WORKSPACE_PROFILE: {COMPANY_A: True}}
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, profiles):
            put_stock(5)
            with acting_as(SINGLE_RECEIVER), patch(CLOCK, return_value=START):
                baseline = start_count(baseline_request())["baseline_id"]
            put_stock(1)
            before = (balance(), frappe.db.count("Stock Ledger Entry"))
            with acting_as(SINGLE_RECEIVER), patch(CLOCK, return_value=START + timedelta(minutes=15)):
                self.assertEqual(code(self, lambda: resume_count({"company_id": COMPANY_A, "baseline_id": baseline})),
                                 "count_baseline_changed")
                self.assertEqual(code(self, lambda: save_first_count(attempt_request(baseline, 3))), "count_baseline_changed")
            self.assertEqual(frappe.db.count(ATTEMPT, {"baseline": baseline}), 0)
            self.assertEqual((balance(), frappe.db.count("Stock Ledger Entry")), before)

    def test_status_distinguishes_idle_expired_and_changed_without_renewing(self):
        profiles = {REHEARSAL_PROFILE: {COMPANY_A: True}, WORKSPACE_PROFILE: {COMPANY_A: True}}
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, profiles):
            put_stock(5)
            with acting_as(SINGLE_RECEIVER), patch(CLOCK, return_value=START):
                baseline = start_count(baseline_request())["baseline_id"]
                self.assertEqual(count_status(COMPANY_A, baseline), {"state": "active"})
            with acting_as(BOTH_RECEIVER):
                self.assertEqual(code(self, lambda: count_status(COMPANY_A, baseline)), "permission_denied")
            with acting_as(SINGLE_RECEIVER):
                for elapsed, state in ((660, "idle_warning"), (899, "idle_warning"), (900, "expired")):
                    with patch(CLOCK, return_value=START + timedelta(seconds=elapsed)):
                        self.assertEqual(count_status(COMPANY_A, baseline), {"state": state})
            put_stock(1)
            with acting_as(SINGLE_RECEIVER), patch(CLOCK, return_value=START + timedelta(minutes=16)):
                self.assertEqual(count_status(COMPANY_A, baseline), {"state": "changed"})
                with patch.dict(frappe.conf, {WORKSPACE_PROFILE: {}}):
                    self.assertEqual(code(self, lambda: count_status(COMPANY_A, baseline)), "permission_denied")

    def test_closed_status_does_not_recheck_stock_after_successful_submission(self):
        profiles = {REHEARSAL_PROFILE: {COMPANY_A: True}, WORKSPACE_PROFILE: {COMPANY_A: True}}
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, profiles):
            put_stock(5)
            with acting_as(SINGLE_RECEIVER), patch(CLOCK, return_value=START):
                baseline = start_count(baseline_request())["baseline_id"]
                save_first_count(attempt_request(baseline, 5))
                with patch("smartstock.blind_count_workspace.quantity_baseline_current",
                           side_effect=AssertionError("Closed counts should not re-read stock")):
                    self.assertEqual(count_status(COMPANY_A, baseline), {"state": "closed"})

    def test_selected_company_context_exposes_opt_in_only_to_counter_roles(self):
        profiles = {REHEARSAL_PROFILE: {COMPANY_A: True}, WORKSPACE_PROFILE: {COMPANY_A: True}}
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, profiles):
            with acting_as(SINGLE_RECEIVER):
                self.assertNotIn("blind_count_workspace", get_context(None))
                self.assertTrue(get_context(COMPANY_A)["blind_count_workspace"])
                with patch.dict(frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: False}}):
                    self.assertFalse(get_context(COMPANY_A)["blind_count_workspace"])
            with acting_as(VIEWER):
                self.assertFalse(get_context(COMPANY_A)["blind_count_workspace"])

    def test_recount_readiness_is_blind_for_the_same_or_another_assigned_counter(self):
        profiles = {REHEARSAL_PROFILE: {COMPANY_A: True}, WORKSPACE_PROFILE: {COMPANY_A: True}}
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, profiles), patch(CLOCK, return_value=START):
            put_stock(5)
            stock_before = (balance(), frappe.db.count("Stock Ledger Entry"))
            with acting_as(SINGLE_RECEIVER):
                baseline = start_count(baseline_request())["baseline_id"]
                self.assertEqual(recount_status(COMPANY_A, baseline), {"state": "not_required"})
                save_first_count(attempt_request(baseline, 3))
                expected = {"state": "required", "scope": preview_scope(COMPANY_A, LOCATION_A1_A01, PRODUCT_A)}
                self.assertEqual(recount_status(COMPANY_A, baseline), expected)
            with acting_as(BOTH_RECEIVER):
                self.assertEqual(recount_status(COMPANY_A, baseline), expected)
                self.assertEqual(frappe.db.count(ATTEMPT, {"baseline": baseline}), 1)
                submit_recount(attempt_request(baseline, 4))
                self.assertEqual(recount_status(COMPANY_A, baseline), {"state": "recorded"})
                self.assertEqual(frappe.db.count(ATTEMPT, {"baseline": baseline}), 2)
            self.assertEqual((balance(), frappe.db.count("Stock Ledger Entry")), stock_before)

    def test_recount_readiness_checks_scope_flags_and_superseded_baselines(self):
        profiles = {REHEARSAL_PROFILE: {COMPANY_A: True}, WORKSPACE_PROFILE: {COMPANY_A: True}}
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, profiles), patch(CLOCK, return_value=START):
            put_stock(5)
            with acting_as(BOTH_RECEIVER):
                unassigned = start_count(baseline_request(location_id=LOCATION_A2_A01))["baseline_id"]
                save_first_count(attempt_request(unassigned, 1))
                matched = start_count(baseline_request(location_id=LOCATION_A1_B03))["baseline_id"]
                save_first_count(attempt_request(matched, 0))
                self.assertEqual(recount_status(COMPANY_A, matched), {"state": "not_required"})
            with acting_as(SINGLE_RECEIVER):
                self.assertEqual(code(self, lambda: recount_status(COMPANY_A, unassigned)), "permission_denied")
                baseline = start_count(baseline_request())["baseline_id"]
                save_first_count(attempt_request(baseline, 3))
                with patch.dict(frappe.conf, {WORKSPACE_PROFILE: {}}):
                    self.assertEqual(code(self, lambda: recount_status(COMPANY_A, baseline)), "permission_denied")
            with acting_as(VIEWER):
                self.assertEqual(code(self, lambda: recount_status(COMPANY_A, baseline)), "permission_denied")
            put_stock(1)
            with acting_as(OWNER):
                self.assertEqual(recount_status(COMPANY_A, baseline), {"state": "changed"})
                linked = recapture_quantity_baseline({
                    "company_id": COMPANY_A, "baseline_id": baseline,
                    "operation_reference": str(uuid4()), "investigation_reference": "REHEARSAL-VERIFY-01",
                })
                self.assertEqual(recount_status(COMPANY_A, baseline), {"state": "superseded"})
                self.assertEqual(recount_status(COMPANY_A, linked["baseline_id"]), {"state": "not_required"})

    def test_workspace_recount_exact_retry_records_one_observation_without_releasing_the_case(self):
        profiles = {REHEARSAL_PROFILE: {COMPANY_A: True}, WORKSPACE_PROFILE: {COMPANY_A: True}}
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, profiles), patch(CLOCK, return_value=START):
            put_stock(5)
            stock_before = (balance(), frappe.db.count("Stock Ledger Entry"))
            with acting_as(SINGLE_RECEIVER):
                baseline = start_count(baseline_request())["baseline_id"]
                save_first_count(attempt_request(baseline, 3))
                payload = attempt_request(baseline, 3)
            with acting_as(BOTH_RECEIVER):
                with patch.dict(frappe.conf, {WORKSPACE_PROFILE: {}}):
                    self.assertEqual(code(self, lambda: save_recount(payload)), "permission_denied")
                self.assertEqual(code(self, lambda: save_recount({**payload, "previous_quantity": 3})), "validation_error")
                saved = save_recount(payload)
                self.assertEqual(set(saved), {"attempt_id"})
                self.assertEqual(recount_status(COMPANY_A, baseline), {"state": "recorded"})
                self.assertEqual(save_recount(payload), saved)
                self.assertEqual(code(self, lambda: save_recount({**payload, "quantity": 4})), "idempotency_conflict")
                self.assertEqual(code(self, lambda: save_recount(attempt_request(baseline, 3))), "count_attempt_exists")
                self.assertEqual(code(self, lambda: start_count(baseline_request())), "count_discrepancy_pending")
            with acting_as(SINGLE_RECEIVER):
                self.assertEqual(code(self, lambda: save_recount(payload)), "idempotency_conflict")
            self.assertEqual(frappe.db.count(ATTEMPT, {"baseline": baseline, "phase": "recount"}), 1)
            self.assertEqual((balance(), frappe.db.count("Stock Ledger Entry")), stock_before)

    def test_workspace_recount_rejects_unassigned_matching_and_stale_evidence(self):
        profiles = {REHEARSAL_PROFILE: {COMPANY_A: True}, WORKSPACE_PROFILE: {COMPANY_A: True}}
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, profiles), patch(CLOCK, return_value=START):
            put_stock(5)
            with acting_as(BOTH_RECEIVER):
                unassigned = start_count(baseline_request(location_id=LOCATION_A2_A01))["baseline_id"]
                save_first_count(attempt_request(unassigned, 1))
                matching = start_count(baseline_request(location_id=LOCATION_A1_B03))["baseline_id"]
                save_first_count(attempt_request(matching, 0))
                self.assertEqual(code(self, lambda: save_recount(attempt_request(matching, 0))), "count_recount_unavailable")
            with acting_as(SINGLE_RECEIVER):
                self.assertEqual(code(self, lambda: save_recount(attempt_request(unassigned, 1))), "permission_denied")
                stale = start_count(baseline_request())["baseline_id"]
                save_first_count(attempt_request(stale, 3))
            put_stock(1)
            before = (balance(), frappe.db.count("Stock Ledger Entry"))
            with acting_as(BOTH_RECEIVER):
                self.assertEqual(code(self, lambda: save_recount(attempt_request(stale, 4))), "count_baseline_changed")
            self.assertEqual(frappe.db.count(ATTEMPT, {"baseline": stale, "phase": "recount"}), 0)
            self.assertEqual((balance(), frappe.db.count("Stock Ledger Entry")), before)

    def test_find_recount_is_exact_to_the_assigned_shelf_and_supports_handoff(self):
        profiles = {REHEARSAL_PROFILE: {COMPANY_A: True}, WORKSPACE_PROFILE: {COMPANY_A: True}}
        primary = (COMPANY_A, LOCATION_A1_A01, PRODUCT_A)
        same_code = (COMPANY_A, LOCATION_A2_A01, PRODUCT_A)
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, profiles), patch(CLOCK, return_value=START):
            put_stock(5)
            before = (balance(), frappe.db.count("Stock Ledger Entry"))
            with acting_as(SINGLE_RECEIVER):
                first = start_count(baseline_request())["baseline_id"]
                self.assertEqual(find_recount(*primary), {"state": "not_required"})
                save_first_count(attempt_request(first, 3))
                self.assertEqual(code(self, lambda: find_recount(*same_code)), "permission_denied")
            with acting_as(BOTH_RECEIVER):
                self.assertEqual(find_recount(*same_code), {"state": "not_required"})
                expected = {"state": "required", "baseline_id": first, "scope": preview_scope(*primary)}
                self.assertEqual(find_recount(*primary), expected)
                with patch.dict(frappe.conf, {WORKSPACE_PROFILE: {}}):
                    self.assertEqual(code(self, lambda: find_recount(*primary)), "permission_denied")
                save_recount(attempt_request(first, 3))
                self.assertEqual(find_recount(*primary), {"state": "recorded"})
                self.assertEqual(code(self, lambda: start_count(baseline_request())), "count_discrepancy_pending")
            with acting_as(VIEWER):
                self.assertEqual(code(self, lambda: find_recount(*primary)), "permission_denied")
            self.assertEqual((balance(), frappe.db.count("Stock Ledger Entry")), before)

    def test_find_recount_never_returns_stale_or_superseded_evidence(self):
        profiles = {REHEARSAL_PROFILE: {COMPANY_A: True}, WORKSPACE_PROFILE: {COMPANY_A: True}}
        scope = (COMPANY_A, LOCATION_A1_A01, PRODUCT_A)
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, profiles), patch(CLOCK, return_value=START):
            put_stock(5)
            with acting_as(SINGLE_RECEIVER):
                original = start_count(baseline_request())["baseline_id"]
                save_first_count(attempt_request(original, 3))
            put_stock(1)
            before = (balance(), frappe.db.count("Stock Ledger Entry"))
            with acting_as(OWNER):
                self.assertEqual(find_recount(*scope), {"state": "changed"})
                fresh = recapture_quantity_baseline({
                    "company_id": COMPANY_A, "baseline_id": original,
                    "operation_reference": str(uuid4()), "investigation_reference": "REHEARSAL-HANDOFF-01",
                })["baseline_id"]
                self.assertEqual(find_recount(*scope), {"state": "superseded"})
            with acting_as(SINGLE_RECEIVER):
                resume_count({"company_id": COMPANY_A, "baseline_id": fresh})
                save_first_count(attempt_request(fresh, 4))
            with acting_as(BOTH_RECEIVER):
                expected = {"state": "required", "baseline_id": fresh, "scope": preview_scope(*scope)}
                self.assertEqual(find_recount(*scope), expected)
            self.assertEqual((balance(), frappe.db.count("Stock Ledger Entry")), before)

    def test_workspace_review_limits_paired_evidence_to_independent_assigned_supervisor(self):
        profiles = {REHEARSAL_PROFILE: {COMPANY_A: True}, WORKSPACE_PROFILE: {COMPANY_A: True}}
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, profiles), patch(CLOCK, return_value=START):
            put_stock(5)
            stock_before = (balance(), frappe.db.count("Stock Ledger Entry"))
            expected = int(balance()[0])
            with acting_as(SINGLE_RECEIVER):
                first = start_count(baseline_request())["baseline_id"]
                save_first_count(attempt_request(first, expected - 1))
            with acting_as(OWNER):
                self.assertEqual(review_count(COMPANY_A, first), {"state": "recount_required"})
            with acting_as(BOTH_RECEIVER):
                save_recount(attempt_request(first, expected - 1))
                self.assertEqual(code(self, lambda: review_count(COMPANY_A, first)), "permission_denied")
            self.assertEqual(code(self, lambda: review_count(COMPANY_A, first)), "permission_denied")
            with acting_as(OWNER):
                with patch.dict(frappe.conf, {WORKSPACE_PROFILE: {}}):
                    self.assertEqual(code(self, lambda: review_count(COMPANY_A, first)), "permission_denied")
                self.assertEqual(code(self, lambda: review_count(COMPANY_B, first)), "permission_denied")
                self.assertEqual(review_count(COMPANY_A, first), {
                    "state": "independent_review", "scope": preview_scope(COMPANY_A, LOCATION_A1_A01, PRODUCT_A),
                    "expected_quantity": expected, "first_quantity": expected - 1, "recount_quantity": expected - 1,
                })
            self.assertEqual((balance(), frappe.db.count("Stock Ledger Entry")), stock_before)

    def test_workspace_review_denies_the_supervisor_who_recounted_and_hides_stale_evidence(self):
        profiles = {REHEARSAL_PROFILE: {COMPANY_A: True}, WORKSPACE_PROFILE: {COMPANY_A: True}}
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, profiles), patch(CLOCK, return_value=START):
            put_stock(5)
            expected = int(balance()[0])
            with acting_as(SINGLE_RECEIVER):
                first = start_count(baseline_request())["baseline_id"]
                save_first_count(attempt_request(first, expected - 1))
            with acting_as(OWNER):
                save_recount(attempt_request(first, expected - 2))
                self.assertEqual(code(self, lambda: review_count(COMPANY_A, first)), "permission_denied")
            # A separate synthetic Supervisor is granted only this test warehouse.
            membership = frappe.db.get_value("SmartStock Company Membership",
                                              {"company": COMPANY_A, "user": ADMINISTRATOR}, "name")
            warehouse = frappe.db.get_value("SmartStock Location", LOCATION_A1_A01, "warehouse")
            frappe.get_doc({"doctype": "SmartStock Warehouse Assignment", "membership": membership,
                            "warehouse": warehouse}).insert(ignore_permissions=True)
            proof = review_count(COMPANY_A, first)
            self.assertEqual(proof["state"], "investigation_required")
            self.assertEqual(proof["scope"]["warehouse_id"], warehouse)
            self.assertEqual(set(proof), {"state", "scope", "expected_quantity", "first_quantity", "recount_quantity"})
            put_stock(1)
            self.assertEqual(review_count(COMPANY_A, first), {"state": "baseline_changed"})

    def test_review_lookup_checks_role_assignment_and_only_returns_paired_current_scope(self):
        profiles = {REHEARSAL_PROFILE: {COMPANY_A: True}, WORKSPACE_PROFILE: {COMPANY_A: True}}
        scope = (COMPANY_A, LOCATION_A1_A01, PRODUCT_A)
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, profiles), patch(CLOCK, return_value=START):
            put_stock(5)
            expected = int(balance()[0])
            before = (balance(), frappe.db.count("Stock Ledger Entry"))
            with acting_as(OWNER):
                self.assertTrue(get_context(COMPANY_A)["blind_count_review"])
                self.assertEqual(find_review(*scope), {"state": "not_found"})
                self.assertEqual(code(self, lambda: find_review(COMPANY_A, LOCATION_A2_A01, PRODUCT_A)), "permission_denied")
            with acting_as(SINGLE_RECEIVER):
                self.assertFalse(get_context(COMPANY_A)["blind_count_review"])
                baseline = start_count(baseline_request())["baseline_id"]
                save_first_count(attempt_request(baseline, expected - 1))
                self.assertEqual(code(self, lambda: find_review(*scope)), "permission_denied")
            with acting_as(OWNER):
                self.assertEqual(find_review(*scope), {"state": "recount_required"})
                with patch.dict(frappe.conf, {WORKSPACE_PROFILE: {}}):
                    self.assertFalse(get_context(COMPANY_A)["blind_count_review"])
                    self.assertEqual(code(self, lambda: find_review(*scope)), "permission_denied")
            with acting_as(BOTH_RECEIVER):
                save_recount(attempt_request(baseline, expected - 1))
            with acting_as(OWNER):
                self.assertEqual(find_review(*scope), review_count(COMPANY_A, baseline))
                self.assertEqual(find_review(*scope)["recount_quantity"], expected - 1)
            self.assertEqual(code(self, lambda: find_review(*scope)), "permission_denied")
            self.assertEqual((balance(), frappe.db.count("Stock Ledger Entry")), before)

    def test_matching_fresh_recapture_keeps_the_original_case_open_until_independent_review(self):
        profiles = {REHEARSAL_PROFILE: {COMPANY_A: True}, WORKSPACE_PROFILE: {COMPANY_A: True}}
        scope = (COMPANY_A, LOCATION_A1_A01, PRODUCT_A)
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, profiles), patch(CLOCK, return_value=START):
            put_stock(5)
            with acting_as(SINGLE_RECEIVER):
                original = start_count(baseline_request())["baseline_id"]
                save_first_count(attempt_request(original, 3))
            put_stock(1)
            expected = int(balance()[0])
            before = (balance(), frappe.db.count("Stock Ledger Entry"))
            with acting_as(OWNER):
                self.assertEqual(find_review(*scope), {"state": "baseline_changed"})
                recaptured = recapture_quantity_baseline({
                    "company_id": COMPANY_A, "baseline_id": original,
                    "operation_reference": str(uuid4()), "investigation_reference": "LOOKUP-RECAPTURE-01",
                })["baseline_id"]
                self.assertEqual(find_review(*scope), {"state": "first_count_required"})
            with acting_as(SINGLE_RECEIVER):
                resume_count({"company_id": COMPANY_A, "baseline_id": recaptured})
                first = save_first_count(attempt_request(recaptured, expected))
                self.assertEqual(frappe.db.get_value(ATTEMPT, first["attempt_id"], "review_state"), "recount_required")
                self.assertEqual(code(self, lambda: start_count(baseline_request())), "count_discrepancy_pending")
            with acting_as(OWNER):
                self.assertEqual(find_review(*scope), {"state": "recount_required"})
                self.assertEqual(review_count(COMPANY_A, original), {"state": "baseline_changed"})
            with acting_as(BOTH_RECEIVER):
                self.assertEqual(find_recount(*scope)["baseline_id"], recaptured)
                payload = attempt_request(recaptured, expected)
                saved = save_recount(payload)
                self.assertEqual(save_recount(payload), saved)
                self.assertEqual(code(self, lambda: start_count(baseline_request())), "count_discrepancy_pending")
            with acting_as(OWNER):
                proof = find_review(*scope)
                self.assertEqual(proof["state"], "independent_review")
                self.assertEqual((proof["expected_quantity"], proof["first_quantity"], proof["recount_quantity"]),
                                 (expected, expected, expected))
            self.assertEqual((balance(), frappe.db.count("Stock Ledger Entry")), before)

    def test_historical_matched_recapture_can_be_recounted_without_rewriting_first_evidence(self):
        profiles = {REHEARSAL_PROFILE: {COMPANY_A: True}, WORKSPACE_PROFILE: {COMPANY_A: True}}
        scope = (COMPANY_A, LOCATION_A1_A01, PRODUCT_A)
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, profiles), patch(CLOCK, return_value=START):
            put_stock(5)
            with acting_as(SINGLE_RECEIVER):
                original = start_count(baseline_request())["baseline_id"]
                save_first_count(attempt_request(original, 4))
            put_stock(1)
            expected = int(balance()[0])
            with acting_as(OWNER):
                recaptured = recapture_quantity_baseline({
                    "company_id": COMPANY_A, "baseline_id": original, "operation_reference": str(uuid4()),
                    "investigation_reference": "LEGACY-MATCHED-RECAPTURE",
                })["baseline_id"]
            with acting_as(SINGLE_RECEIVER):
                resume_count({"company_id": COMPANY_A, "baseline_id": recaptured})
                with patch("smartstock.blind_count_attempts.review_state", return_value="matched"):
                    prior = save_first_count(attempt_request(recaptured, expected))
            with acting_as(BOTH_RECEIVER):
                self.assertEqual(find_recount(*scope)["baseline_id"], recaptured)
                self.assertEqual(recount_status(COMPANY_A, recaptured)["state"], "required")
                save_recount(attempt_request(recaptured, expected))
            self.assertEqual(frappe.db.get_value(ATTEMPT, prior["attempt_id"], "review_state"), "matched")
            with acting_as(OWNER):
                self.assertEqual(find_review(*scope)["state"], "independent_review")
