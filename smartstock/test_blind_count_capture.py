"""Native checks for internal rehearsal observations; no stock posting."""

from unittest.mock import patch
from uuid import uuid4

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.blind_count_capture import OBSERVATION, REHEARSAL_PROFILE, record_observation
from smartstock.catalog import create_product
from smartstock.fixture_data import (
    ADMINISTRATOR, BOTH_RECEIVER, COMPANY_A, LOCATION_A1_A01, LOCATION_A2_A01, LOCATION_B_A01,
    PRODUCT_A, PRODUCT_B, SINGLE_RECEIVER, VIEWER,
)
from smartstock.members import AUDIT
from smartstock.test_invitations import acting_as
from smartstock.test_orders import balance, code, put_stock
from smartstock.test_receiving import signed_in_as


def serial_product():
    frappe.db.set_single_value("Stock Settings", "enable_serial_and_batch_no_for_item", 1)
    return create_product({"company_id": COMPANY_A, "sku": "BLIND-CHECK-SERIAL", "name": "Fixture serial product",
                           "unit_code": "pcs", "tracking": "serial"})["product_id"]


def request(**overrides):
    return {
        "company_id": COMPANY_A, "location_id": LOCATION_A1_A01, "product_id": PRODUCT_A,
        "operation_reference": str(uuid4()), "quantity": 9,
    } | overrides


class TestBlindCountCapture(IntegrationTestCase):
    def test_default_and_wrong_profile_do_not_open_internal_capture(self):
        with signed_in_as(SINGLE_RECEIVER):
            for profile in ({}, {COMPANY_A: "true"}, {COMPANY_A: False}):
                with self.subTest(profile=profile), patch.dict(frappe.conf, {REHEARSAL_PROFILE: profile}):
                    self.assertEqual(code(self, lambda: record_observation(request())), "permission_denied")

    def test_blind_replay_never_discloses_expected_quantity_and_creates_no_ledger_entry(self):
        # One real browser session owns the test transaction. Creating another
        # real session rolls back its setup, so vary only the actor for access checks.
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}}):
            put_stock(5)
            payload = request(quantity=0)
            original_stock = balance()
            movements = frappe.db.count("Stock Ledger Entry")
            with acting_as(SINGLE_RECEIVER):
                saved = record_observation(payload)
                self.assertEqual(set(saved), {"observation_id"})
                self.assertEqual(record_observation(payload), saved)
                self.assertEqual(code(self, lambda: record_observation(payload | {"quantity": 1})), "idempotency_conflict")
            doc = frappe.get_doc(OBSERVATION, saved["observation_id"])
            self.assertEqual(frappe.parse_json(doc.observed_json), {"quantity": 0, "serials": None})
            self.assertEqual(doc.observed_by, SINGLE_RECEIVER)
            self.assertEqual(frappe.db.count(OBSERVATION, {"operation_key": doc.operation_key}), 1)
            self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "action": "blind_count_observed", "actor": SINGLE_RECEIVER,
                                                   "after": ["like", f"%{saved['observation_id']}%"]}), 1)
            with acting_as(BOTH_RECEIVER):
                self.assertEqual(code(self, lambda: record_observation(payload)), "idempotency_conflict")
            self.assertEqual((balance(), frappe.db.count("Stock Ledger Entry")), (original_stock, movements))

    def test_assigned_shelf_company_and_tracking_mode_are_required(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}}):
            product = serial_product()
            with acting_as(VIEWER):
                self.assertEqual(code(self, lambda: record_observation(request())), "permission_denied")
            with acting_as(SINGLE_RECEIVER):
                for location in (LOCATION_A2_A01, LOCATION_B_A01):
                    self.assertEqual(code(self, lambda: record_observation(request(location_id=location))), "permission_denied")
                for invalid in (
                    request(product_id=PRODUCT_B), request(estimated_quantity=9), request(serials=[]),
                    request(product_id=product, quantity=1),
                    request(product_id=product, quantity=2, serials=["D", "d"]),
                ):
                    self.assertEqual(code(self, lambda: record_observation(invalid)), "validation_error")

    def test_serial_observation_can_be_replayed_in_different_scan_order_not_with_different_identities(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, {REHEARSAL_PROFILE: {COMPANY_A: True}}):
            product = serial_product()
            moves = frappe.db.count("Stock Ledger Entry")
            payload = request(product_id=product, quantity=2, serials=["FIXTURE-OBSERVED-D", "FIXTURE-OBSERVED-A"])
            with acting_as(SINGLE_RECEIVER):
                saved = record_observation(payload)
                self.assertEqual(record_observation(payload | {"serials": list(reversed(payload["serials"]))}), saved)
                self.assertEqual(code(self, lambda: record_observation(payload | {"serials": ["FIXTURE-OBSERVED-A", "FIXTURE-OBSERVED-C"]})),
                                 "idempotency_conflict")
            self.assertEqual(frappe.db.count("Stock Ledger Entry"), moves)
