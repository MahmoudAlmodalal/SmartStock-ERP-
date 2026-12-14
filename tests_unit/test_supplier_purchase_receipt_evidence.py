import unittest
from decimal import Decimal
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import supplier_purchase_receipt_evidence as evidence


class TestProspectiveNativeSupplierReceiptEvidence(unittest.TestCase):
    def setUp(self):
        self.access = Row(company_id="smartstock-a", erpnext_company="Native A")
        self.header = Row(supplier="vendor", currency="EUR", docstatus=1, is_return=0, conversion_rate=1)
        self.item = Row(has_serial_no=0, has_batch_no=0)
        self.row = Row(name="receipt-line", item_code="ITEM-A", warehouse="A-01", qty=2, received_qty=2, stock_qty=2, rejected_qty=0,
                       conversion_factor=1, base_net_rate="10.0000")
        self.db = Mock()
        self.expected = [evidence.ExpectedReceiptLine("product-a", 2, Decimal("10.00"))]
        self.db.get_value.side_effect = lambda kind, *_, **__: {
            "Company": "EUR", "Purchase Receipt": self.header, "SmartStock Company Product": "ITEM-A", "Item": self.item,
        }[kind]
        self.db.exists.return_value = True
        self.db.get_values.return_value = [self.row]
        shim = patch.object(evidence.frappe, "db", self.db, create=True)
        shim.start()
        self.addCleanup(shim.stop)
        self.movement = Row(voucher_detail_no="receipt-line", company="Native A", warehouse="A-01", item_code="ITEM-A",
                            actual_qty=2)
        ledger = patch.object(evidence.frappe, "get_all", return_value=[self.movement], create=True)
        self.ledger = ledger.start()
        self.addCleanup(ledger.stop)

    def read(self):
        return evidence.verified_native_receipt_lines(self.access, "receipt-1", "vendor", "A-01", self.expected)

    def test_the_result_names_the_original_child_and_not_a_new_stock_movement(self):
        self.assertEqual(self.read(), (evidence.NativeReceiptLine("receipt-1", "receipt-line", "product-a", 2, Decimal(10)),))
        self.assertEqual(self.db.get_value.call_args_list[1].args[1], {"name": "receipt-1", "company": "Native A"})
        self.db.set_value.assert_not_called()
        self.db.commit.assert_not_called()

    def test_wrong_shelf_converted_units_rejections_or_changed_rate_do_not_qualify(self):
        for key, value in (("warehouse", "wrong shelf"), ("stock_qty", 1), ("rejected_qty", 1), ("conversion_factor", 2),
                           ("base_net_rate", "10.01"), ("name", "")):
            self.db.get_values.return_value = [Row(**{**vars(self.row), key: value})]
            with self.subTest(key=key), self.assertRaises(evidence.AccessError) as refused:
                self.read()
            self.assertEqual(refused.exception.code, "native_receipt_evidence_unverified")

    def test_received_total_must_match_even_when_no_rejections_are_recorded(self):
        for total in (3, 1, None, "NaN"):
            with self.subTest(total=total):
                self.db.get_values.return_value = [Row(**{**vars(self.row), "received_qty": total})]
                with self.assertRaises(evidence.AccessError) as refused:
                    self.read()
                self.assertEqual(refused.exception.code, "native_receipt_evidence_unverified")
        self.db.set_value.assert_not_called()
        self.db.commit.assert_not_called()

    def test_submitted_document_cannot_substitute_for_exact_active_ledger_movement(self):
        self.read()
        self.ledger.assert_called_once_with(
            "Stock Ledger Entry", {"voucher_type": "Purchase Receipt", "voucher_no": "receipt-1", "is_cancelled": 0},
            ["voucher_detail_no", "company", "warehouse", "item_code", "actual_qty"],
        )
        for altered in ([], [self.movement, self.movement]):
            with self.subTest(ledger=altered):
                self.ledger.return_value = altered
                with self.assertRaises(evidence.AccessError):
                    self.read()
        for key, value in (("voucher_detail_no", "other-child"), ("company", "Native B"), ("warehouse", "B-03"),
                           ("item_code", "OTHER"), ("actual_qty", -2), ("actual_qty", 1), ("actual_qty", "NaN")):
            self.ledger.return_value = [Row(**{**vars(self.movement), key: value})]
            with self.subTest(key=key, value=value):
                with self.assertRaises(evidence.AccessError) as refused:
                    self.read()
                self.assertEqual(refused.exception.code, "native_receipt_evidence_unverified")

    def test_partial_native_line_coverage_cannot_substitute_for_exact_items(self):
        for source in ([], [self.row, self.row]):
            self.db.get_values.return_value = source
            with self.assertRaises(evidence.AccessError):
                self.read()
        self.db.get_values.return_value = [self.row]
        self.item.has_serial_no = 1
        with self.assertRaises(evidence.AccessError):
            self.read()
