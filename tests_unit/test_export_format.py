import csv
import unittest
from datetime import date
from decimal import Decimal
from io import StringIO

from smartstock.export_format import reconcile, render


class ExportFormatTests(unittest.TestCase):
    def test_bom_arabic_escaping_mapping_and_signed_amounts(self):
        config = {
            "delimiter": ";",
            "columns": [
                {"key": "customer", "title": "العميل", "enabled": True},
                {"key": "account", "title": "الحساب", "enabled": False},
                {"key": "total", "title": "الإجمالي", "enabled": True},
                {"key": "date", "title": "التاريخ", "enabled": True},
            ],
        }
        rows = [
            {"customer": 'علي; "المحل"\nرام الله', "date": date(2025, 12, 31), "total": Decimal("75.25")},
            {"customer": " =1+1", "date": date(2026, 1, 1), "total": Decimal("-75.25")},
        ]
        content = render(rows, config, "csv")
        self.assertTrue(content.startswith(b"\xef\xbb\xbf"))
        records = list(csv.reader(StringIO(content.decode("utf-8-sig")), delimiter=";"))
        self.assertEqual(
            records,
            [
                ["العميل", "الإجمالي", "التاريخ"],
                [rows[0]["customer"], "75.25", "2025-12-31"],
                ["' =1+1", "-75.25", "2026-01-01"],
            ],
        )

    def test_reconciliation_uses_posted_base_amounts_and_separate_currency_totals(self):
        rows = [
            {"currency": "USD", "net": 90, "tax": 10, "total": 100, "base_total": 360, "type": "invoice"},
            {"currency": "ILS", "net": 45, "tax": 5, "total": 50, "base_total": 50, "type": "invoice"},
            {"currency": "USD", "net": -9, "tax": -1, "total": -10, "base_total": -36, "type": "credit"},
        ]
        result = reconcile(rows, "ILS")
        self.assertEqual((result["invoice_count"], result["credit_count"]), (2, 1))
        self.assertEqual(result["base_total"], "374")
        self.assertEqual(
            result["totals"],
            [
                {"currency": "ILS", "net": "45", "tax": "5", "total": "50"},
                {"currency": "USD", "net": "81", "tax": "9", "total": "90"},
            ],
        )
