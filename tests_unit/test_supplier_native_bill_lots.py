import unittest
from decimal import Decimal
from types import SimpleNamespace as Row

import conftest  # noqa: F401

from smartstock.access import AccessError
from smartstock.payables import _bill_lot_records


class TestNativeBillLots(unittest.TestCase):
    def setUp(self):
        self.access = Row(company_id="smartstock-a", erpnext_company="Native A")
        self.order = Row(name="purchase-order")
        self.items = [Row(name=key, parent="INV-1", item_code="SAME-SKU", qty=2, rate=10) for key in ("I1", "I2")]
        self.bill = Row(name="INV-1", company="Native A", supplier="Native supplier", currency="EUR", docstatus=1, update_stock=0, is_return=0,
                        items=self.items[:])
        self.receipts = [{"qty": Decimal(2), "rate": Decimal(10), "item_code": "SAME-SKU", "stock_entry": stock,
                          "receipt_line_id": line} for stock, line in (("ST1", "L1"), ("ST2", "L2"))]
        self.paired = list(zip(self.items, self.receipts, strict=True))

    def test_same_sku_and_price_keep_the_original_child_references(self):
        # Reordering still must preserve the captured objects; do not match by SKU or list position.
        self.bill.items.reverse()
        rows = _bill_lot_records(self.access, self.order, self.bill, self.paired, "EUR", "Native supplier")
        self.assertEqual([(r["invoice_line_id"], r["receipt_line_id"], r["billed_quantity"]) for r in rows],
                         [("I1", "L1", 2), ("I2", "L2", 2)])

    def test_replacement_or_repriced_native_children_cannot_create_evidence(self):
        for bad_items in ([Row(**vars(self.items[0])), self.items[1]], [self.items[0]], [self.items[1], self.items[1]]):
            self.bill.items = bad_items
            with self.assertRaises(AccessError):
                _bill_lot_records(self.access, self.order, self.bill, self.paired, "EUR", "Native supplier")
        self.bill.items = self.items[:]
        self.items[0].rate = 11
        with self.assertRaises(AccessError) as error:
            _bill_lot_records(self.access, self.order, self.bill, self.paired, "EUR", "Native supplier")
        self.assertEqual(error.exception.code, "invoice_reconciliation_pending")

    def test_wrong_currency_return_draft_or_stock_invoice_cannot_link_lots(self):
        for field, value in (("currency", "USD"), ("docstatus", 0), ("update_stock", 1), ("is_return", 1), ("company", "Native B"), ("supplier", "Other supplier")):
            has_issue = Row(**{**vars(self.bill), field: value})
            with self.subTest(field=field), self.assertRaises(AccessError):
                _bill_lot_records(self.access, self.order, has_issue, self.paired, "EUR", "Native supplier")
