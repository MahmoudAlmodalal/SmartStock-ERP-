"""ERPNext rehearsal checks for the private starting stock point."""

from unittest.mock import patch
from uuid import uuid4

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.blind_count_baseline import BASELINE, open_quantity_baseline, quantity_baseline_current
from smartstock.blind_count_capture import REHEARSAL_PROFILE
from smartstock.fixture_data import ADMINISTRATOR, BOTH_RECEIVER, COMPANY_A, LOCATION_A1_A01, LOCATION_A2_A01, PRODUCT_A, SINGLE_RECEIVER
from smartstock.stock_count import count_stock
from smartstock.test_blind_count_capture import serial_product
from smartstock.test_invitations import acting_as
from smartstock.test_orders import balance, code, put_stock
from smartstock.test_receiving import signed_in_as


def baseline_request(**overrides):
    return {
        "company_id": COMPANY_A, "location_id": LOCATION_A1_A01, "product_id": PRODUCT_A,
        "operation_reference": str(uuid4()),
    } | overrides


class TestBlindCountBaseline(IntegrationTestCase):
    def test_opaque_baseline_is_scoped_and_replays_without_posting_any_stock(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}}):
            put_stock(5)
            before = (balance(), frappe.db.count("Stock Ledger Entry"))
            request = baseline_request()
            with acting_as(SINGLE_RECEIVER):
                result = open_quantity_baseline(request)
                self.assertEqual(set(result), {"baseline_id"})
                self.assertEqual(open_quantity_baseline(request), result)
                self.assertTrue(quantity_baseline_current(COMPANY_A, result["baseline_id"]))
                self.assertEqual(code(self, lambda: open_quantity_baseline(request | {"expected_quantity": 1})), "validation_error")
                self.assertEqual(code(self, lambda: open_quantity_baseline(request | {"location_id": LOCATION_A2_A01})), "permission_denied")
            with acting_as(BOTH_RECEIVER):
                self.assertEqual(code(self, lambda: quantity_baseline_current(COMPANY_A, result["baseline_id"])), "permission_denied")
                self.assertEqual(code(self, lambda: open_quantity_baseline(request)), "idempotency_conflict")
            row = frappe.get_doc(BASELINE, result["baseline_id"])
            self.assertEqual(frappe.parse_json(row.snapshot_json)["quantity"], int(before[0][0]))
            self.assertEqual((balance(), frappe.db.count("Stock Ledger Entry")), before)

    def test_unrelated_shelf_changes_do_not_stale_the_baseline_but_equal_net_movement_does(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}}):
            put_stock(5)
            quantity = int(balance()[0])
            request = baseline_request()
            with acting_as(SINGLE_RECEIVER):
                result = open_quantity_baseline(request)
            count_stock({
                "company_id": COMPANY_A, "location_id": LOCATION_A2_A01, "product_id": PRODUCT_A,
                "counted_quantity": 7, "operation_reference": str(uuid4()),
            })
            with acting_as(SINGLE_RECEIVER):
                self.assertTrue(quantity_baseline_current(COMPANY_A, result["baseline_id"]))
            put_stock(1)
            count_stock({
                "company_id": COMPANY_A, "location_id": LOCATION_A1_A01, "product_id": PRODUCT_A,
                "counted_quantity": quantity, "operation_reference": str(uuid4()),
            })
            self.assertEqual(int(balance()[0]), quantity)
            with acting_as(SINGLE_RECEIVER):
                self.assertFalse(quantity_baseline_current(COMPANY_A, result["baseline_id"]))
                self.assertEqual(open_quantity_baseline(request), result)

    def test_tracked_stock_is_not_treated_as_a_quantity_only_baseline(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}}):
            product = serial_product()
            with acting_as(SINGLE_RECEIVER):
                self.assertEqual(code(self, lambda: open_quantity_baseline(baseline_request(product_id=product))),
                                 "validation_error")
