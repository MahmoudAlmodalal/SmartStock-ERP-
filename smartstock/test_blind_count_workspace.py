"""Read-only workspace scope tests against disposable ERPNext fixtures."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.blind_count_capture import REHEARSAL_PROFILE
from smartstock.blind_count_workspace import WORKSPACE_PROFILE, preview_scope
from smartstock.fixture_data import (
    ADMINISTRATOR, COMPANY_A, LOCATION_A1_A01, LOCATION_A2_A01, LOCATION_B_A01, PRODUCT_A, PRODUCT_B, SINGLE_RECEIVER, VIEWER,
)
from smartstock.test_blind_count_capture import serial_product
from smartstock.test_invitations import acting_as
from smartstock.test_orders import code, put_stock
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
                    self.assertEqual(set(scope), {"location_id", "warehouse_id", "location_code", "location_label",
                                                 "product_id", "sku", "unit_code"})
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
