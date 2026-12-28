"""Native ERPNext stock report grants and file checks on disposable fixtures."""
from base64 import b64decode
from io import BytesIO
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from openpyxl import load_workbook

from smartstock.access import AccessError
from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A
from smartstock.stock_report import stock_report_document
from smartstock.test_orders import put_stock
from smartstock.test_receiving import signed_in_as


class TestStockDocuments(IntegrationTestCase):
    def test_exports_match_stock_and_revoked_grant_is_rechecked(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, smartstock_export_grant_users=[ADMINISTRATOR]):
            put_stock(6)
            file = stock_report_document(COMPANY_A, "xlsx", "ar")
            book = load_workbook(BytesIO(b64decode(file["file_base64"])))
            self.assertTrue(book.active.sheet_view.rightToLeft)
            line = next(r for r in book.active.values if r[:3] == ("North Receiving", "A-01", "RAM-001"))
            self.assertEqual(line[4:8], (6, 0, 6, 0))
            pdf = stock_report_document(COMPANY_A, "pdf", "de")
            self.assertTrue(b64decode(pdf["file_base64"]).startswith(b"%PDF-"))
            frappe.conf.smartstock_export_grant_users = []
            with self.assertRaises(AccessError):
                stock_report_document(COMPANY_A, "xlsx", "en")
