from copy import deepcopy
from decimal import Decimal
import unittest

from smartstock.supplier_bill_matching import (BillMatchError, BillSelection, ReceiptLotLine, match_bill_lines,
                                               require_same_partial_bill_review)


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


class TestReviewedPartialBill(unittest.TestCase):
    def setUp(self):
        self.review = {
            "company_id": "COMPANY-A", "order_id": "ORDER-A", "supplier_id": "NATIVE-SUPPLIER-A", "reference": "INV-A",
            "currency": "EUR", "receipt_subtotal": "120.00", "native_grand_total": "132.00",
            "lines": [{"receipt_line_id": "RECEIPT-1/LINE", "stock_entry": "RECEIPT-1", "quantity": 1, "unit_rate": "60.00"},
                      {"receipt_line_id": "RECEIPT-2/LINE", "stock_entry": "RECEIPT-2", "quantity": 2, "unit_rate": "30.0000"}],
        }

    def test_exact_evidence_is_order_independent_and_ignores_trailing_decimal_zeroes(self):
        later = deepcopy(self.review)
        later["receipt_subtotal"] = "120"
        later["native_grand_total"] = "132.0"
        later["lines"].reverse()
        later["lines"][0]["unit_rate"] = "30"
        require_same_partial_bill_review(self.review, later)

    def test_same_total_cannot_replace_lots_stock_entries_or_individual_rates(self):
        for changes in (
            {"receipt_line_id": "RECEIPT-DIFFERENT/LINE"}, {"stock_entry": "RECEIPT-DIFFERENT"},
            {"quantity": 2, "unit_rate": "30"}, {"unit_rate": "59.9999"},
        ):
            later = deepcopy(self.review)
            later["lines"][0].update(changes)
            with self.subTest(changes=changes), self.assertRaises(BillMatchError) as denied:
                require_same_partial_bill_review(self.review, later)
            self.assertEqual(denied.exception.code, "bill_review_changed")

    def test_currency_order_company_reference_and_native_tax_change_require_fresh_review(self):
        for field, value in (("company_id", "COMPANY-B"), ("order_id", "ORDER-B"), ("reference", "INV-B"),
                             ("supplier_id", "NATIVE-SUPPLIER-B"), ("currency", "ILS"), ("receipt_subtotal", "119.99"), ("native_grand_total", "137.00")):
            with self.subTest(field=field), self.assertRaises(BillMatchError) as denied:
                require_same_partial_bill_review(self.review, {**self.review, field: value})
            self.assertEqual(denied.exception.code, "bill_review_changed")

    def test_missing_unknown_duplicate_or_malformed_review_fails_closed(self):
        changed = [{**self.review, "unchecked": True}, {k: v for k, v in self.review.items() if k != "native_grand_total"},
                   {**self.review, "native_grand_total": "132.001"}, {**self.review, "receipt_subtotal": "NaN"},
                   {**self.review, "lines": [self.review["lines"][0]] * 2}, {**self.review, "lines": []}]
        for mutation in ({"quantity": True}, {"quantity": -1}, {"unit_rate": "0"}, {"unit_rate": "3e1"},
                         {"receipt_line_id": " "}, {"stock_entry": " RECEIPT-1"}):
            changed.append({**self.review, "lines": [{**self.review["lines"][0], **mutation}, self.review["lines"][1]]})
        for review in changed:
            with self.subTest(review=review), self.assertRaises(BillMatchError) as denied:
                require_same_partial_bill_review(review, self.review)
            self.assertEqual(denied.exception.code, "invalid_bill_review")
