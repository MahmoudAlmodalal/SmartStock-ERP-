"""ERPNext rehearsal of investigated count conflicts, without approval or posting."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.access import MEMBERSHIP
from smartstock.blind_count_attempts import ATTEMPT, submit_final_count, submit_first_count, submit_recount
from smartstock.blind_count_baseline import open_quantity_baseline
from smartstock.blind_count_capture import REHEARSAL_PROFILE
from smartstock.blind_count_review import preview_quantity_review
from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, LOCATION_A1_B03, OWNER, SINGLE_RECEIVER, WAREHOUSE_A1
from smartstock.test_blind_count_attempts import attempt_request
from smartstock.test_blind_count_baseline import baseline_request
from smartstock.test_invitations import acting_as
from smartstock.test_orders import balance, code, put_stock
from smartstock.test_receiving import signed_in_as


def count_pair(first, second, **scope):
    with acting_as(SINGLE_RECEIVER):
        baseline_id = open_quantity_baseline(baseline_request(**scope))["baseline_id"]
        submit_first_count(attempt_request(baseline_id, first))
        submit_recount(attempt_request(baseline_id, second))
        return baseline_id


def final_request(baseline_id):
    return attempt_request(baseline_id, 5) | {"investigation_reference": "INVESTIGATION-05", "physically_verified": True}


class TestBlindCountFinal(IntegrationTestCase):
    def test_final_count_requires_scope_role_attestation_and_conflicting_counts(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}}):
            put_stock(6)
            conflict = count_pair(3, 4)
            agreed = count_pair(3, 3, location_id=LOCATION_A1_B03)
            with acting_as(SINGLE_RECEIVER):
                self.assertEqual(code(self, lambda: submit_final_count(final_request(conflict))), "permission_denied")
            with acting_as(OWNER):
                self.assertEqual(code(self, lambda: submit_final_count(final_request(agreed))), "count_investigation_unavailable")
                for invalid in ({"physically_verified": 1}, {"investigation_reference": "private@example.invalid"}):
                    self.assertEqual(code(self, lambda: submit_final_count(final_request(conflict) | invalid)), "validation_error")
            self.assertEqual(frappe.db.count(ATTEMPT, {"phase": "final"}), 0)

    def test_verified_final_count_preserves_evidence_and_excludes_its_actor_from_review(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}}):
            put_stock(6)
            stock_before = (balance(), frappe.db.count("Stock Ledger Entry"))
            baseline_id = count_pair(3, 4)
            payload = final_request(baseline_id)
            with acting_as(OWNER):
                saved = submit_final_count(payload)
                self.assertEqual(set(saved), {"attempt_id"})
                self.assertEqual(submit_final_count(payload), saved)
                self.assertEqual(code(self, lambda: submit_final_count(payload | {"investigation_reference": "OTHER"})),
                                 "idempotency_conflict")
                self.assertEqual(code(self, lambda: preview_quantity_review(COMPANY_A, baseline_id)), "permission_denied")
            self.assertEqual(frappe.db.count(ATTEMPT, {"baseline": baseline_id}), 3)
            self.assertEqual(code(self, lambda: preview_quantity_review(COMPANY_A, baseline_id)), "permission_denied")
            membership = frappe.db.get_value(MEMBERSHIP, {"company": COMPANY_A, "user": ADMINISTRATOR}, "name")
            frappe.get_doc({"doctype": "SmartStock Warehouse Assignment", "membership": membership,
                            "warehouse": WAREHOUSE_A1}).insert(ignore_permissions=True)
            proof = preview_quantity_review(COMPANY_A, baseline_id)
            self.assertEqual(proof["state"], "independent_review")
            self.assertEqual((proof["first"]["quantity"], proof["recount"]["quantity"]), (3, 4))
            self.assertEqual(proof["final"], {"attempt_id": saved["attempt_id"], "counted_by": OWNER,
                                              "quantity": 5, "investigation_reference": "INVESTIGATION-05"})
            self.assertEqual((balance(), frappe.db.count("Stock Ledger Entry")), stock_before)
