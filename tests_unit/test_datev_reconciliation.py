"""DATEV sales export control totals and file integrity, without a running site."""

import base64
import csv
import hashlib
import io
import sys
import unittest
from datetime import date
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock.access import AccessError
from smartstock.datev_format import DatevFormatError, postings, render

# Load the batch service without importing the ERPNext posting stack or
# replacing application modules used by other unit tests.
spec = spec_from_file_location("datev_service", Path(__file__).parents[1] / "smartstock" / "datev.py")
datev = module_from_spec(spec)
with patch.dict(sys.modules, {
    "smartstock.invoice": Row(_finance=None),
    "smartstock.orders": Row(ORDER=None, _invalid=None),
    "smartstock.members": Row(_record_audit=None),
    "smartstock.shipments": Row(financial_rows=None),
    "smartstock.shipment_returns": Row(credit_notes=None),
    "smartstock.repairs": Row(financial_rows=None),
}):
    spec.loader.exec_module(datev)


DAY = date(2026, 12, 17)
ACCOUNTS = {"debtor": "10000", "sales": "8000", "vat": "1776"}
HEADER = [
    "EXTF", "700", "21", "Buchungsstapel", "13", "{timestamp}", "", "SS", "", "",
    "1001", "456", "20260101", "4", "{period_start}", "{period_end}",
    "Test", "", "1", "0", "0", "EUR",
]
COMPACT = [
    "Umsatz (ohne Soll/Haben-Kz)", "Soll/Haben-Kennzeichen", "WKZ Umsatz",
    "Konto", "Gegenkonto (ohne BU-Schlüssel)", "Belegdatum", "Belegfeld 1",
]


def ledger(name="INV-1", sign=1):
    return [
        Row(voucher_no=name, account=account, account_currency="EUR", debit=max(0, sign * amount),
            credit=max(0, -sign * amount))
        for account, amount in (("debtor", 119), ("sales", -100), ("vat", -19))
    ]


def document(name="INV-1", sign=1):
    return Row(name=name, debit_to="debtor", currency="EUR", posting_date=DAY,
               grand_total=119 * sign, base_grand_total=119 * sign, is_return=sign < 0)


class DatevFormatTests(unittest.TestCase):
    def setUp(self):
        self.rows = postings(ledger(), ACCOUNTS, "debtor", "INV-1", DAY)

    def encoded(self, header=HEADER, columns=COMPACT):
        return render(header, columns, self.rows, DAY, DAY, "20261217130535000")

    def test_compact_profile_preserves_datev_positions_and_accounts(self):
        data = self.encoded().decode("cp1252")
        lines = list(csv.reader(io.StringIO(data), delimiter=";"))
        self.assertEqual(lines[1][6:11], ["Konto", COMPACT[4], "BU-Schlüssel", "Belegdatum", "Belegfeld 1"])
        self.assertEqual(lines[2], ["100,00", "H", "EUR", "", "", "", "8000", "10000", "", "1712", "INV-1"])
        self.assertEqual(lines[3][6:8], ["1776", "10000"])
        self.assertEqual(self.encoded(columns=lines[1] + ["Belegfeld 2"]).count(b";\r\n"), 2)

    def test_out_of_position_and_multiline_columns_fail(self):
        for columns in (COMPACT[::-1], COMPACT + ["bad\nfield"], COMPACT[:3] + ["extra"] + COMPACT[3:]):
            with self.subTest(columns=columns), self.assertRaises(DatevFormatError):
                self.encoded(columns=columns)

    def test_wrong_fiscal_year_and_bad_account_width_fail(self):
        for index, value in ((12, "20250101"), (12, "20270201"), (12, "20260431"), (13, "3"), (13, "x")):
            header = HEADER.copy()
            header[index] = value
            with self.subTest(header=header), self.assertRaises(DatevFormatError):
                self.encoded(header=header)
        self.rows[0]["Konto"] = "123456"
        with self.assertRaises(DatevFormatError):
            self.encoded()

    def test_non_calendar_fiscal_period_and_reference_rules(self):
        header = HEADER.copy()
        header[12] = "20260401"
        self.assertIn(b"20260401", self.encoded(header=header))
        with self.assertRaises(DatevFormatError):
            postings(ledger(), ACCOUNTS, "debtor", "INV.1", DAY)

    def test_rejects_invalid_and_numerically_identical_accounts(self):
        for account in ("0", "000", "010000", "1234567890", "١٢٣"):
            with self.subTest(account=account), self.assertRaises(DatevFormatError):
                postings(ledger(), {**ACCOUNTS, "sales": account}, "debtor", "INV-1", DAY)

    def test_invalid_money_never_rounds_or_leaks_a_decimal_exception(self):
        for amount in ("100.001", "NaN", "Infinity", "sNaN", "1e60", None, "10000000000"):
            entries = ledger()
            entries[1].credit = amount
            if amount == "10000000000":
                entries[0].debit = "10000000019"
            with self.subTest(amount=amount), self.assertRaises(DatevFormatError):
                postings(entries, ACCOUNTS, "debtor", "INV-1", DAY)


class DatevLedgerTests(unittest.TestCase):
    def setUp(self):
        self.site = Mock()
        self.site.utils.getdate.side_effect = lambda value: value
        self.site.get_all.return_value = ledger()
        context = patch.object(datev, "frappe", self.site)
        context.start()
        self.addCleanup(context.stop)

    def rows(self, *docs):
        return datev._posting_rows("German Company", docs, {doc.name for doc in docs}, ACCOUNTS)

    def test_ledgers_are_grouped_by_voucher_and_queried_in_bulk(self):
        self.site.get_all.return_value = ledger("CR-1", -1) + ledger()
        rows = self.rows(document(), document("CR-1", -1))
        self.assertEqual([row["Soll/Haben-Kennzeichen"] for row in rows], ["H", "H", "S", "S"])
        self.assertEqual([row["Belegfeld 1"] for row in rows], ["INV-1", "INV-1", "CR-1", "CR-1"])
        self.site.get_all.assert_called_once()
        self.assertEqual(self.site.get_all.call_args.kwargs["filters"], {
            "voucher_type": "Sales Invoice", "company": "German Company",
            "voucher_no": ["in", ["INV-1", "CR-1"]], "is_cancelled": 0,
        })

    def test_balanced_ledger_must_match_each_document_even_when_batch_nets_to_zero(self):
        self.site.get_all.return_value = ledger() + ledger("CR-1", -1)
        invoice, credit = document(), document("CR-1", -1)
        invoice.grand_total = invoice.base_grand_total = 120
        credit.grand_total = credit.base_grand_total = -120
        with self.assertRaisesRegex(DatevFormatError, "receivable"):
            self.rows(invoice, credit)

    def test_inconsistent_currency_and_credit_direction_are_blocked(self):
        for field, value in (("currency", "USD"), ("base_grand_total", 118), ("is_return", True)):
            doc = document()
            setattr(doc, field, value)
            with self.subTest(field=field), self.assertRaises(DatevFormatError):
                self.rows(doc)

    def test_missing_voucher_and_unapproved_documents_are_blocked(self):
        with self.assertRaises(DatevFormatError):
            self.rows(document(), document("MISSING"))
        with self.assertRaises(DatevFormatError):
            datev._posting_rows("German Company", [document()], set(), ACCOUNTS)


class DatevIntegrityTests(unittest.TestCase):
    def test_corrupt_file_blocks_download_and_acceptance(self):
        expected = hashlib.sha256(b"original").hexdigest()
        for data in (None, "invalid", base64.b64encode(b"changed").decode("ascii")):
            batch = Mock(status="prepared", file_base64=data, file_sha256=expected)
            with (
                self.subTest(data=data),
                patch.object(datev, "_finance"),
                patch.object(datev, "public_uuid"),
                patch.object(datev, "_batch", return_value=batch),
                patch.object(datev, "frappe"),
            ):
                with self.assertRaises(AccessError):
                    datev.download_batch("company", "batch")
                with self.assertRaises(AccessError):
                    datev.decide_batch({"status": "accepted", "reference": "IMPORT-1"})
                batch.save.assert_not_called()

    def test_existing_file_is_delivered_byte_for_byte(self):
        data = b"saved file\r\n"
        batch = Row(name="batch", status="accepted", file_base64=base64.b64encode(data).decode("ascii"),
                    file_sha256=hashlib.sha256(data).hexdigest())
        with patch.object(datev, "_finance"), patch.object(datev, "public_uuid"), patch.object(datev, "_batch", return_value=batch):
            self.assertEqual(datev.download_batch("company", "batch")["file_base64"], batch.file_base64)
