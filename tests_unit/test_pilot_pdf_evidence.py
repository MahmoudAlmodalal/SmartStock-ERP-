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
                    text += f"\n{net}  EUR\n{vat}  EUR\n{total}  EUR"
                return text

            with patch.dict(verify.__globals__, {"_extract": extract, "_verify_address": lambda *_: None}), redirect_stdout(StringIO()):
                with self.assertRaisesRegex(ValueError, "assembled-ar-invoice.pdf: net, tax and total"):
                    verify(path)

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
