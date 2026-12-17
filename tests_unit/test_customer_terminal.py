"""Standalone card acceptance rules. Native posting coverage is in test_customer_payments."""

import sys
import unittest
from contextlib import nullcontext
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch
from uuid import uuid4

import conftest  # noqa: F401

from smartstock import receivables
from smartstock.access import AccessError


class TestCardReceipt(unittest.TestCase):
    def setUp(self):
        self.company = str(uuid4())
        self.order = Row(name="O-1", company=self.company, sales_invoice="INV-1", sales_order="SO-1",
                         external_order_id="External-1", status="partially_dispatched", agreed_currency="EUR")
        self.currency = {"currency": "EUR", "customer": "Buyer", "party_account_currency": "EUR",
                         "conversion_rate": 1, "rounded_total": 0}
        self.so = Row(name="SO-1", grand_total=100, **self.currency)
        self.invoice = Row(name="INV-1", grand_total=45, outstanding_amount=45, **self.currency)
        self.access = Row(company_id=self.company, erpnext_company="HQ", actor="Finance")
        self.site = Mock()
        self.site.conf = {"smartstock_receivables": {
            self.company: {"EUR": {"card_terminal": {"mode": "Terminal", "account": "Clearing"}}}
        }}
        self.site.get_all.return_value = [self.so]
        self.site.get_doc.return_value = self.so
        self.request = {"company_id": self.company, "order_id": self.order.name,
                        "payment_method": "card_terminal", "reference_number": "T1-R123",
                        "operation_reference": str(uuid4()), "amount": "15.00", "terminal_confirmed": True}
        for item in (
            patch.dict(sys.modules, {"smartstock.invoice": Row(_finance=lambda *_: self.access)}),
            patch.object(receivables, "frappe", self.site),
            patch.object(receivables, "_invoices", return_value=[self.invoice]),
            patch.object(receivables, "_payments", return_value={}),
            patch.object(receivables, "_locked_order", return_value=(self.order, self.order.status)),
            patch.object(receivables.shipments, "list_for_orders", return_value=[]),
            patch.object(receivables, "_as_erpnext", nullcontext),
        ):
            item.start()
            self.addCleanup(item.stop)

    def test_terminal_availability_is_limited_by_company_currency_and_billed_balance(self):
        self.order.sales_invoice = None
        part = Row(sales_invoice="INV-1")
        balance = receivables.balance("HQ", self.order, [part])
        self.assertEqual(balance["terminal_due"], "45.00")
        self.assertEqual(balance["outstanding_amount"], "100.00")
        self.assertNotIn("terminal_due", receivables.balance("HQ", self.order, []))
        self.order.company = str(uuid4())
        self.assertNotIn("terminal_due", receivables.balance("HQ", self.order, [part]))

    def test_requires_terminal_confirmation_and_rejects_card_like_details(self):
        for bad in ({"terminal_confirmed": False}, {"terminal_confirmed": 1},
                    {"reference_number": ""}, {"reference_number": "abc 123"},
                    {"reference_number": "1234-5678-9012-3456"}, {"payment_method": "cash"}):
            with self.subTest(bad=bad), self.assertRaises(AccessError) as caught:
                receivables.record_customer_payment({**self.request, **bad})
            self.assertEqual(caught.exception.code, "validation_error")
        self.site.db.get_value.assert_not_called()

    def test_unique_digest_is_company_scoped_and_blocks_reference_reuse(self):
        key = receivables._terminal_key(self.company, "T1-R123", True)
        self.assertEqual(key, receivables._terminal_key(self.company, "t1-r123", True))
        self.assertNotEqual(key, receivables._terminal_key(str(uuid4()), "T1-R123", True))
        self.site.db.get_value.side_effect = [self.company, None, "payment-already-recorded"]
        with self.assertRaises(AccessError) as caught:
            receivables.record_customer_payment(self.request)
        self.assertEqual(caught.exception.code, "terminal_duplicate")
        self.site.db.get_value.assert_called_with(
            receivables.RECORD, {"company": self.company, "terminal_key": key}, "name", for_update=True
        )
        self.site.get_doc.assert_not_called()

    def test_no_deposit_allowed(self):
        self.order.sales_invoice = None
        self.site.db.get_value.side_effect = [self.company, None, None]
        with self.assertRaises(AccessError) as caught:
            receivables.record_customer_payment(self.request)
        self.assertEqual(caught.exception.code, "validation_error")
        self.site.get_doc.assert_not_called()

    def test_partial_payment_and_replay_have_one_posting_and_no_reference_in_audit(self):
        before = {"payment_status": "unpaid", "paid_amount": "0", "terminal_due": "45", "outstanding_amount": "45"}
        after = {"payment_status": "partial", "paid_amount": "15.00", "terminal_due": "30", "outstanding_amount": "30.00"}
        saved = Mock()
        self.site.get_doc.side_effect = [self.so, saved]
        self.site.db.get_value.side_effect = [self.company, None, None]
        with (
            patch.object(receivables, "balance", side_effect=[before, after, after]),
            patch.object(receivables, "_post", return_value="PE-1") as post,
            patch.object(receivables, "_record_audit") as audit,
        ):
            result = receivables.record_customer_payment(self.request)
            self.assertEqual(result, {**after, "payment_entry": "PE-1"})
            record = self.site.get_doc.call_args.args[0]
            self.assertEqual(record["terminal_key"], receivables._terminal_key(self.company, "T1-R123", True))
            self.assertNotIn("T1-R123", str(record))
            self.assertNotIn("T1-R123", str(audit.call_args))
            self.site.db.get_value.side_effect = [self.company, Row(**record)]
            self.assertEqual(receivables.record_customer_payment(self.request), result)
            post.assert_called_once()
            audit.assert_called_once()
            saved.insert.assert_called_once_with(ignore_permissions=True)
