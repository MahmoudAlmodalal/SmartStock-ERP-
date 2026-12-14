from decimal import Decimal
import unittest

from smartstock.supplier_bill_matching import BillMatchError, BillSelection, ReceiptLotLine, match_bill_lines


class TestSupplierBillMatching(unittest.TestCase):
    first = ReceiptLotLine("R-1/ITEM", 6, Decimal("100.00"))
    second = ReceiptLotLine("R-2/ITEM", 4, Decimal("110.00"))

    def test_original_lot_price_is_not_replaced_by_the_price_of_a_later_receipt(self):
        first_bill, = match_bill_lines([self.first], {}, [BillSelection(self.first.receipt_line_id, 6)])
        self.assertEqual(first_bill.amount, Decimal("600.00"))
        later_bill, = match_bill_lines([self.first, self.second], {self.first.receipt_line_id: 6},
                                       [BillSelection(self.second.receipt_line_id, 4)])
        self.assertEqual(later_bill.amount, Decimal("440.00"))
        self.assertEqual(first_bill.amount + later_bill.amount, Decimal("1040.00"))

    def test_partially_billed_receipt_only_offers_its_own_remaining_units(self):
        existing = {self.first.receipt_line_id: 4}
        rows = [self.first, self.second]
        ok, = match_bill_lines(rows, existing, [BillSelection(self.first.receipt_line_id, 2)])
        self.assertEqual(ok.amount, Decimal("200.00"))
        for selections, code in (
            ([BillSelection(self.first.receipt_line_id, 3)], "bill_exceeds_unbilled"),
            ([BillSelection("DIFFERENT-ORDER/ITEM", 1)], "receipt_line_not_found"),
            ([BillSelection(self.first.receipt_line_id, 1)] * 2, "duplicate_bill_line"),
            ([BillSelection(self.first.receipt_line_id, True)], "invalid_bill_quantity"),
            ([], "empty_bill_selection"),
        ):
            with self.subTest(code=code), self.assertRaises(BillMatchError) as denied:
                match_bill_lines(rows, existing, selections)
            self.assertEqual(denied.exception.code, code)

    def test_canonical_output_does_not_depend_on_selection_order(self):
        rows = [self.first, self.second]
        selected = [BillSelection(self.first.receipt_line_id, 1), BillSelection(self.second.receipt_line_id, 2)]
        self.assertEqual(match_bill_lines(rows, {}, selected), match_bill_lines(rows[::-1], {}, selected[::-1]))

    def test_malformed_history_or_rates_are_not_replaced_by_guesses(self):
        selected = [BillSelection(self.first.receipt_line_id, 1)]
        for rows, history, code in (
            ([self.first, self.first], {}, "invalid_receipt_evidence"),
            ([ReceiptLotLine("R-3/ITEM", 1, Decimal("NaN"))], {}, "invalid_receipt_evidence"),
            ([self.first], {self.first.receipt_line_id: 7}, "invalid_billed_history"),
            ([self.first], {"UNKNOWN": 1}, "invalid_billed_history"),
        ):
            with self.subTest(code=code), self.assertRaises(BillMatchError) as denied:
                match_bill_lines(rows, history, selected)
            self.assertEqual(denied.exception.code, code)
