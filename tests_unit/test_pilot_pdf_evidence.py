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
            for name in VERIFIER["_expected_pdfs"]():
                (path / name).write_bytes(b"%PDF-1.4\n%%EOF")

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

            with patch.dict(verify.__globals__, {"_extract": extract, "_verify_address": lambda *_: None}), redirect_stdout(StringIO()):
                with self.assertRaisesRegex(ValueError, "assembled-ar-invoice.pdf: net, tax and total"):
                    verify(path)

    def test_actual_quote_checks_identity_and_amounts_in_either_direction(self):
        verify = VERIFIER["_verify_offer"]
        reference = "abcd1234-abcd-4abc-babc-abcd12345678"
        expiry = "2026-12-21"
        english = f"Quote\n{reference} Valid until {expiry}\nRAM-001 2 15.50 31.00\nTotal excl. tax   EUR   31.00"
        arabic = f"عرض سعر\n{expiry} صالح حتى {reference}\n31.00 15.50 2 RAM-001\n31.00   EUR   الإجمالي"
        verify(english, english, reference, expiry)
        verify(arabic, arabic, reference, expiry)
        for source, replacement, reason in (
            (reference, "aaaa" + reference[4:], "reference"),
            (expiry, "2026-12-22", "expiry"),
            ("RAM-001", "RAM-010", "line"),
            ("RAM-001 2", "RAM-001 3", "line"),
            ("2 15.50 31.00", "2 31.00 15.50", "line"),
            ("EUR   31.00", "USD   31.00", "currency"),
            ("EUR   31.00", "EUR   32.00", "currency"),
        ):
            with self.subTest(reason=reason, replacement=replacement):
                wrong = english.replace(source, replacement)
                with self.assertRaisesRegex(ValueError, reason):
                    verify(wrong, wrong, reference, expiry)
        with self.assertRaisesRegex(ValueError, "reference"):
            verify(english.replace(reference, "a" + reference), english, reference, expiry)

    def test_manifest_holds_only_canonical_synthetic_quote_identity(self):
        load = VERIFIER["_offer_identity"]
        with TemporaryDirectory() as directory:
            path = Path(directory)
            manifest = path / "quote-expected.json"
            manifest.write_text('{"reference":"abcd1234-abcd-4abc-babc-abcd12345678","expiry":"2026-12-21"}')
            self.assertEqual(load(path), ("abcd1234-abcd-4abc-babc-abcd12345678", "2026-12-21"))
            manifest.write_text('{"reference":"abcd1234-abcd-4abc-babc-abcd12345678","expiry":"20261221"}')
            with self.assertRaisesRegex(ValueError, "expiry"):
                load(path)

    def test_address_margin_uses_visual_edges_even_with_mixed_font_boxes(self):
        edges = VERIFIER["_address_edges"]
        base = """<html xmlns="http://www.w3.org/1999/xhtml"><body><page>
          <word xMin="12" yMin="15" xMax="95" yMax="25">PILOT-ARABIC-LINE</word>
          <word xMin="98" yMin="16" xMax="130" yMax="24">شارع</word>
          <word xMin="12" yMin="30" xMax="130" yMax="40">PILOT-LATIN-LINE</word>
          <word xMin="12" yMin="46" xMax="300" yMax="56">not-the-address</word>
        </page></body></html>"""
        self.assertEqual(edges(base, "ar"), (130, 130))
        self.assertEqual(edges(base, "en"), (12, 12))
        split = base.replace('xMin="12" yMin="30" xMax="130"', 'xMin="20" yMin="30" xMax="90"')
        self.assertEqual(edges(split, "ar"), (130, 90))
        self.assertEqual(edges(split, "de"), (12, 20))
        with self.assertRaisesRegex(ValueError, "anchor is missing"):
            edges(base.replace("PILOT-LATIN-LINE", "missing"), "ar")

    def test_quoted_invoice_requires_exact_serial_quantity_rate_and_original_total(self):
        verify = VERIFIER["_verify_quoted_invoice"]
        serial = "DIRECT-QUOTE-PC-001"
        english = "Unpaid · Paid 0.00 EUR · Outstanding 425.50 EUR\nFixture quoted PC\nSerial numbers DIRECT-QUOTE-PC-001  1  425.5  425.50\nTotal  EUR  425.50"
        arabic = "المدفوع 0.00 EURالمتبقي 425.50 EUR\n425.50  425.50  1  DIRECT-QUOTE-PC-001\n425.50  EUR   الإجمالي"
        verify(english, english)
        verify(arabic, arabic)
        for invalid in (english.replace("0.00 EUR", "1.00 EUR"),
                        arabic.replace("425.50 EUR", "420.50 EUR"),
                        english.split("\n", 1)[1]):
            with self.assertRaisesRegex(ValueError, "total"):
                verify(invalid, invalid)
        with self.assertRaisesRegex(ValueError, "serial"):
            verify(english.replace(serial, "DIRECT-QUOTE-PC-010"), english)
        with self.assertRaisesRegex(ValueError, "one unit"):
            verify(english, english.replace("  1  ", "  2  "))
        with self.assertRaisesRegex(ValueError, "total"):
            verify(english, english.replace("Total  EUR  425.50", "Total  EUR  499.00"))
