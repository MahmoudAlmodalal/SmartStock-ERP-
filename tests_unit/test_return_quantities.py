from decimal import Decimal
from unittest import TestCase

from smartstock.return_quantities import (
    ReturnQuantityConflict, remaining_by_delivery_detail, remaining_by_item, require_identity_totals,
)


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

    def test_consistent_serials_and_lots_are_accepted_without_forcing_identifiers_on_untracked_items(self):
        require_identity_totals({"S": 2, "L": 3, "U": 4}, {
            "S": {"kind": "serial", "serial_numbers": {"S1", "S2"}},
            "L": {"kind": "batch", "batches": {"A": 1, "B": Decimal("2")}},
        })

    def test_missing_or_extra_serials_cannot_masquerade_as_the_remaining_shipment(self):
        for serials in ({"S1"}, {"S1", "S2", "S3"}):
            with self.subTest(serials=serials), self.assertRaises(ReturnQuantityConflict):
                require_identity_totals({"S": 2}, {"S": {"kind": "serial", "serial_numbers": serials}})

    def test_fractional_lots_or_incorrect_totals_cannot_be_truncated_on_display(self):
        for batches in ({"A": "1.5", "B": ".5"}, {"A": 3}, {"A": -1, "B": 3}):
            with self.subTest(batches=batches), self.assertRaises(ReturnQuantityConflict):
                require_identity_totals({"L": 2}, {"L": {"kind": "batch", "batches": batches}})

    def test_repeated_skus_keep_original_lines_and_their_remaining_quantities_separate(self):
        delivered = [("L1", "A", 1), ("L2", "A", 3)]
        self.assertEqual(remaining_by_delivery_detail(delivered, [("L2", "A", -1)]),
                         {"L1": Decimal(1), "L2": Decimal(2)})

    def test_same_sku_on_another_line_cannot_absorb_an_excess_return(self):
        with self.assertRaises(ReturnQuantityConflict):
            remaining_by_delivery_detail([("L1", "A", 1), ("L2", "A", 3)], [("L1", "A", -2)])

    def test_missing_wrong_or_mismatched_detail_is_not_treated_as_a_sku_return(self):
        delivered = [("L1", "A", 2), ("L2", "B", 2)]
        for row in [(None, "A", -1), ("OTHER-DELIVERY", "A", -1), ("L2", "A", -1)]:
            with self.subTest(row=row), self.assertRaises(ReturnQuantityConflict):
                remaining_by_delivery_detail(delivered, [row])

    def test_duplicate_initial_detail_is_refused(self):
        with self.assertRaises(ReturnQuantityConflict):
            remaining_by_delivery_detail([("L1", "A", 1), ("L1", "A", 1)], [])
