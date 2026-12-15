"""Independent checks for native posted receipt lines used in supplier billing."""

import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import payables


class TestSupplierBillReceiptValues(unittest.TestCase):
    def setUp(self):
        self.access = SimpleNamespace(company_id="Smartstock-A", erpnext_company="Ledger Co A")
        self.receipts = [{"stock_entry": name, "lines": {"product": 2}} for name in ("LOT-1", "LOT-2")]

    def database(self, rate="12.00", qty=2):
        db = Mock()
        db.get_value.side_effect = lambda table, filters, field, **kw: (
            SimpleNamespace(name=filters["name"], posting_date="2026-12-14") if table == "Stock Entry" else "ITEM-1"
        )
        db.get_values.side_effect = lambda table, filters, field, **kw: [
            SimpleNamespace(name=filters["parent"] + "-LINE", item_code="ITEM-1", qty=qty,
                            basic_rate="10.00" if filters["parent"] == "LOT-1" else rate,
                            t_warehouse="Posted warehouse 1" if filters["parent"] == "LOT-1" else "Posted warehouse 2")
        ]
        return db

    def test_totals_use_posted_prices_and_current_locked_receipt_rows(self):
        db = self.database()
        with patch.object(payables.frappe, "db", db, create=True):
            self.assertEqual(payables.posted_receipt_total(self.access, self.receipts), Decimal("44.00"))
        self.assertTrue(all(call.kwargs["for_update"] for call in db.get_values.call_args_list))
        entries = [call.args[1] for call in db.get_value.call_args_list if call.args[0] == "Stock Entry"]
        self.assertTrue(all(row["company"] == "Ledger Co A" and row["docstatus"] == 1 for row in entries))

    def test_optional_origin_uses_the_native_header_date_and_exact_posted_target(self):
        receipts = [{**row, "location": label, "posting_date": "ignored"} for row, label in zip(self.receipts, ("A", "B"), strict=True)]
        db = self.database()
        with patch.object(payables.frappe, "db", db, create=True):
            rows = payables.posted_receipt_bill_lines(self.access, receipts, for_update=False)
        self.assertEqual([(row["posted_on"], row["location_id"], row["target_warehouse"]) for row in rows],
                         [("2026-12-14", "A", "Posted warehouse 1"), ("2026-12-14", "B", "Posted warehouse 2")])

    def test_duplicates_bad_amounts_wrong_company_or_wrong_delivery_quantity_are_refused(self):
        for db, receipts in (
            (self.database(), [self.receipts[0], self.receipts[0]]),
            (self.database(rate="NaN"), self.receipts),
            (self.database(qty=3), self.receipts),
            (Mock(get_value=Mock(return_value=None)), self.receipts),
        ):
            with patch.object(payables.frappe, "db", db, create=True), self.assertRaises(payables.AccessError) as error:
                payables.posted_receipt_total(self.access, receipts)
            self.assertEqual(error.exception.code, "payables_configuration")
