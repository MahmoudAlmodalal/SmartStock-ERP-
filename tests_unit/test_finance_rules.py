import csv
import io
import unittest
from datetime import date
from types import SimpleNamespace

from smartstock.billing_rules import BillingReview, resolve_billing
from smartstock.datev_format import DatevFormatError, postings, render


class BillingRulesTests(unittest.TestCase):
    def test_domestic_consumer_and_cross_border_oss_use_distinct_approved_templates(self):
        consumer = {"country": "de", "buyer_type": "b2c", "name": "Customer"}
        profile = {"DE:b2c": {"template": "Domestic"}, "FR:b2c": {"template": "OSS France", "oss": True}}
        self.assertEqual(resolve_billing(consumer, profile)["template"], "Domestic")
        self.assertTrue(resolve_billing({**consumer, "country": "FR"}, profile)["oss"])
        with self.assertRaises(BillingReview):
            resolve_billing({**consumer, "country": "IT"}, profile)

    def test_cross_border_business_needs_vat_verification_evidence(self):
        profile = {"FR:b2b": {"template": "EU business"}}
        customer = {"country": "FR", "buyer_type": "b2b", "name": "Test GmbH", "vat_id": "fr 123456789"}
        with self.assertRaises(BillingReview):
            resolve_billing(customer, profile)
        resolved = resolve_billing({**customer, "verification_reference": "TEST-1"}, profile)
        self.assertEqual((resolved["vat_id"], resolved["template"]), ("FR123456789", "EU business"))


class DatevFormatTests(unittest.TestCase):
    def setUp(self):
        self.fields = ["Umsatz (ohne Soll/Haben-Kz)", "Soll/Haben-Kennzeichen", "WKZ Umsatz", "Kurs",
                       "Basisumsatz", "WKZ Basisumsatz", "Konto", "Gegenkonto (ohne BU-Schlüssel)",
                       "BU-Schlüssel", "Belegdatum", "Belegfeld 1"]
        self.header = ["EXTF", "700", "21", "Buchungsstapel", "13", "{timestamp}", "", "SS", "",
                       "", "1001", "456", "20260101", "4", "{period_start}", "{period_end}",
                       "Testbuchungen", "", "1", "", "0", "EUR"]
        self.posting_date = date(2026, 12, 9)
        self.accounts = {"debtors": "10000", "revenue": "8000", "tax": "1776"}

    @staticmethod
    def entry(account, debit, credit):
        return SimpleNamespace(account=account, account_currency="EUR", debit=debit, credit=credit)

    def test_gross_receivable_is_balanced_by_explicit_revenue_and_tax_rows(self):
        rows = postings([self.entry("debtors", 119, 0), self.entry("revenue", 0, 100), self.entry("tax", 0, 19)],
                        self.accounts, "debtors", "INV-001", self.posting_date)
        encoded = render(self.header, self.fields, rows, self.posting_date, self.posting_date, "20261209101000000")
        raw = encoded.decode("cp1252")
        self.assertTrue(raw.startswith('"EXTF";700;21;"Buchungsstapel";13;20261209101000000;'))
        lines = list(csv.reader(io.StringIO(raw), delimiter=";"))
        self.assertEqual(lines[0][14:16], ["20261209", "20261209"])
        self.assertEqual([row[:2] for row in lines[2:]], [["100,00", "H"], ["19,00", "H"]])
        self.assertEqual([row[6:11] for row in lines[2:]], [["8000", "10000", "", "0912", "INV-001"], ["1776", "10000", "", "0912", "INV-001"]])

    def test_credit_reverses_posting_and_missing_account_fails(self):
        entries = [self.entry("debtors", 0, 119), self.entry("revenue", 100, 0), self.entry("tax", 19, 0)]
        self.assertEqual([row["Soll/Haben-Kennzeichen"] for row in postings(entries, self.accounts, "debtors", "CR-1", self.posting_date)], ["S", "S"])
        with self.assertRaisesRegex(DatevFormatError, "Missing DATEV account mapping"):
            postings(entries, {"debtors": "10000"}, "debtors", "CR-1", self.posting_date)
        with self.assertRaisesRegex(DatevFormatError, "balanced receivable"):
            postings(entries[:-1], self.accounts, "debtors", "CR-1", self.posting_date)
