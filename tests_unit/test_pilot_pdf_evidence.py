"""Test the CI parser without requiring the ERPNext stack or Poppler locally."""

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


VERIFIER = runpy.run_path(str(Path(__file__).resolve().parents[1] / "runtime" / "verify-pilot-pdfs"))


class TestPilotPDFEvidence(unittest.TestCase):
    def test_payment_status_and_three_invoice_amounts_are_independent(self):
        matches = VERIFIER["_invoice_amounts_match"]
        summary = "\n10.0  EUR   الصافي\n1.9  EUR   الضريبة\n11.90  EUR   الإجمالي"
        self.assertTrue(matches("المدفوع · \u200b0.00 EURالمتبقي \u200b11.90 EUR" + summary, "assembled"))
        self.assertFalse(matches("Paid 0.00 EUR · Due 10.00 EUR" + summary, "assembled"))
        self.assertFalse(matches("Paid 1.90 EUR · Due 11.90 EUR" + summary, "assembled"))
        self.assertFalse(matches("Paid 0.00 EUR · Due 11.90 EUR" + summary + "\n0 EUR", "assembled"))
        self.assertFalse(matches(summary, "assembled"))

    def test_invoice_amounts_use_eur_and_keep_summary_row_order_in_either_direction(self):
        amounts = VERIFIER["_summary_amounts"]
        expected = VERIFIER["INVOICE_SUMMARIES"]["stocked"]
        self.assertEqual(amounts("Net  EUR 90.00\nVAT  EUR 17.1\nTotal  EUR 107.100"), expected)
        self.assertEqual(amounts("90.0   EUR   الصافي\n17.10   EUR  الضريبة\n107.1   EUR  الإجمالي"), expected)
        self.assertNotEqual(amounts("Net  EUR 90.00\nTotal  EUR 107.10\nVAT  EUR 17.10"), expected)
        self.assertNotEqual(amounts("Net  EUR 90.00\nVAT  EUR 17.10\nTotal  USD 107.10"), expected)
        self.assertNotEqual(amounts("Net EUR\n90.00\nVAT EUR 17.10\nTotal EUR -107.10"), expected)

    def test_invoice_with_right_sku_and_wrong_tax_fails_the_pdf_gate(self):
        verify = VERIFIER["verify"]
        with TemporaryDirectory() as directory:
            path = Path(directory)
            for flow, kinds in VERIFIER["KINDS"].items():
                for language in VERIFIER["LANGUAGES"]:
                    for kind in kinds:
                        (path / f"{flow}-{language}-{kind}.pdf").write_bytes(b"%PDF-1.4\n%%EOF")

            def extract(file, mode):
                flow, language, kind = file.stem.split("-")
                codes = VERIFIER["STOCKED_CODES"] if flow == "stocked" else (
                    VERIFIER["PART_CODES"] if kind == "parts" else ("PC-1",)
                )
                text = " ".join(codes)
                if kind in {"pick", "parts"}:
                    text += " A-01 B-03"
                if kind == "invoice":
                    net, vat, total = VERIFIER["INVOICE_SUMMARIES"][flow]
                    if (flow, language) == ("assembled", "ar"):
                        vat += 1
                    text += f"\nPaid 0.00 EUR · Outstanding {total} EUR\n{net}  EUR\n{vat}  EUR\n{total}  EUR"
                return text

            with patch.dict(verify.__globals__, {"_extract": extract}), redirect_stdout(StringIO()):
                with self.assertRaisesRegex(ValueError, "assembled-ar-invoice.pdf: net, tax and total"):
                    verify(path)
