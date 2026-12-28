"""XML preflight and immutable local evidence in SS-14 rehearsals."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from smartstock.fiscal_policy import FiscalError
from smartstock.fiscal_xml import InvoiceArchive

UBL = b"""<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
 xmlns:b="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"
 xmlns:a="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2">
 <b:CustomizationID>urn:cen.eu:en16931:2017#compliant#urn:xeinkauf.de:kosit:xrechnung_3.0</b:CustomizationID>
 <b:ID>INV-123</b:ID><b:DocumentCurrencyCode>EUR</b:DocumentCurrencyCode>
 <a:AccountingSupplierParty><a:Party><a:PartyTaxScheme>
 <b:CompanyID>DE001</b:CompanyID></a:PartyTaxScheme></a:Party></a:AccountingSupplierParty>
 <a:AccountingCustomerParty><a:Party><a:PartyTaxScheme>
 <b:CompanyID>DE002</b:CompanyID></a:PartyTaxScheme></a:Party></a:AccountingCustomerParty>
 <a:TaxTotal><b:TaxAmount currencyID="EUR">19.00</b:TaxAmount></a:TaxTotal>
 <a:LegalMonetaryTotal>
 <b:TaxExclusiveAmount currencyID="EUR">100</b:TaxExclusiveAmount>
 <b:TaxInclusiveAmount currencyID="EUR">119.00</b:TaxInclusiveAmount>
 <b:PayableAmount currencyID="EUR">119.00</b:PayableAmount>
 </a:LegalMonetaryTotal></Invoice>"""


class InvoiceTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "archive.db"
        self.archive = InvoiceArchive(self.path, company_tax_id="DE002")

    def test_ubl_checks_with_original_bytes_retrievable_after_restart(self):
        report = self.archive.inspect(UBL, direction="incoming")
        self.assertTrue(report.valid)
        self.assertEqual("INV-123", report.invoice.invoice_number)
        self.assertEqual(11900, report.invoice.total_cents)
        reopened = InvoiceArchive(self.path, company_tax_id="DE002")
        self.assertEqual((UBL, report), reopened.read(report.invoice.original_payload_hash, "incoming"))
        self.assertEqual(report, reopened.inspect(UBL, direction="incoming"))
        other = InvoiceArchive(self.path, company_tax_id="DE001")
        with self.assertRaisesRegex(FiscalError, "not_found"):
            other.read(report.invoice.original_payload_hash, "incoming")
        with self.assertRaisesRegex(FiscalError, "party_mismatch"):
            other.inspect(UBL, direction="incoming")
        self.assertEqual("outgoing", other.inspect(UBL, direction="outgoing").invoice.direction)

    def test_cii_zugferd_en16931_subset_and_invalid_total_evidence(self):
        report = self.archive.inspect(CII, direction="incoming")
        self.assertEqual(
            ("zugferd", "en16931", True),
            (report.invoice.format, report.invoice.zugferd_profile, report.valid),
        )
        bad = CII.replace(b">19<", b">18<")
        rejected = self.archive.inspect(bad, direction="incoming")
        self.assertFalse(rejected.valid)
        self.assertIn("total_mismatch", rejected.errors)
        self.assertEqual(
            (bad, rejected), self.archive.read(rejected.invoice.original_payload_hash, "incoming")
        )

    def test_unsafe_unsupported_and_ambiguous_payloads_fail_closed(self):
        for xml in (
            b"<!DOCTYPE Invoice>" + UBL,
            b"%PDF",
            CII.replace(b"en16931", b"minimum"),
            UBL.replace(b"EUR", b"USD"),
            UBL.replace(b"119.00", b"119.001"),
            UBL.replace(b"<b:ID>", b"<b:ID>alt</b:ID><b:ID>"),
        ):
            with self.assertRaises(FiscalError):
                self.archive.inspect(xml, direction="incoming")


CII = b"""<r:CrossIndustryInvoice
 xmlns:r="urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100"
 xmlns:a="urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100">
 <r:ExchangedDocumentContext><a:GuidelineSpecifiedDocumentContextParameter>
 <a:ID>urn:cen.eu:en16931:2017</a:ID></a:GuidelineSpecifiedDocumentContextParameter>
 </r:ExchangedDocumentContext><r:ExchangedDocument><a:ID>I-5</a:ID></r:ExchangedDocument>
 <r:SupplyChainTradeTransaction>
 <a:ApplicableHeaderTradeAgreement>
 <a:SellerTradeParty><a:SpecifiedTaxRegistration><a:ID>DE001</a:ID>
 </a:SpecifiedTaxRegistration></a:SellerTradeParty>
 <a:BuyerTradeParty><a:SpecifiedTaxRegistration><a:ID>DE002</a:ID>
 </a:SpecifiedTaxRegistration></a:BuyerTradeParty></a:ApplicableHeaderTradeAgreement>
 <a:ApplicableHeaderTradeSettlement><a:InvoiceCurrencyCode>EUR</a:InvoiceCurrencyCode>
 <a:SpecifiedTradeSettlementHeaderMonetarySummation>
 <a:TaxBasisTotalAmount>100</a:TaxBasisTotalAmount>
 <a:TaxTotalAmount currencyID="EUR">19</a:TaxTotalAmount>
 <a:GrandTotalAmount>119</a:GrandTotalAmount>
 <a:DuePayableAmount>119</a:DuePayableAmount>
 </a:SpecifiedTradeSettlementHeaderMonetarySummation>
 </a:ApplicableHeaderTradeSettlement>
 </r:SupplyChainTradeTransaction></r:CrossIndustryInvoice>"""
