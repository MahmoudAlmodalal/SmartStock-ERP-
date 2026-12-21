from decimal import Decimal
from unittest import TestCase

from smartstock.return_quantities import ReturnQuantityConflict, remaining_by_item


class TestReturnQuantities(TestCase):
    def test_aggregates_repeated_shipped_items_and_multiple_receipts_exactly(self):
        self.assertEqual(
            remaining_by_item([("A", "1.25"), ("A", ".75"), ("B", 2)],
                              [("A", "-.25"), ("A", "-.75"), ("B", -1)]),
            {"A": Decimal("1"), "B": Decimal("1")},
        )

    def test_exhausted_balances_are_omitted(self):
        self.assertEqual(remaining_by_item([("A", 1)], [("A", -1)]), {})

    def test_excess_in_one_item_is_not_hidden_by_another_items_positive_balance(self):
        with self.assertRaises(ReturnQuantityConflict):
            remaining_by_item([("A", 1), ("B", 4)], [("A", -2)])

    def test_item_not_in_original_delivery_is_rejected(self):
        with self.assertRaises(ReturnQuantityConflict):
            remaining_by_item([("A", 1)], [("B", -1)])

    def test_invalid_signs_nonfinite_quantities_and_empty_delivery_do_not_look_valid(self):
        for shipped, received in [
            ([], []),
            ([("A", -1)], []),
            ([("A", "NaN")], []),
            ([("A", 1)], [("A", 1)]),
            ([("A", 1)], [("A", "Infinity")]),
            ([("A", 1)], [("A", None)]),
        ]:
            with self.subTest(shipped=shipped, received=received), self.assertRaises(ReturnQuantityConflict):
                remaining_by_item(shipped, received)
