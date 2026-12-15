import unittest
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal

from smartstock.combined_opening_rehearsal import CombinedOpeningRow, compare_combined_opening
from smartstock.serialized_opening_rehearsal import SerialOpeningRow


class TestCombinedOpening(unittest.TestCase):
    def setUp(self):
        self.a = CombinedOpeningRow("company-a", "item", "shelf", "PRIVATE-A", "EUR", Decimal("10"),
                                    "PRIVATE-LOT-A", date(2099, 1, 31))
        self.b = replace(self.a, serial="PRIVATE-B", batch="PRIVATE-LOT-B")

    def test_order_independent_for_exact_linked_rows(self):
        self.assertTrue(compare_combined_opening([self.a, self.b], [self.b, self.a])["match"])

    def test_same_serials_same_lots_same_totals_but_wrong_pairs_do_not_match(self):
        swapped = [replace(self.a, batch=self.b.batch), replace(self.b, batch=self.a.batch)]
        report = compare_combined_opening([self.a, self.b], swapped)
        self.assertFalse(report["match"])
        self.assertEqual(report["issues"]["assigned_batch_changed"], 2)
        self.assertEqual(report["issues"]["missing"], 0)
        self.assertNotIn("PRIVATE-", repr(report))

    def test_deviation_in_expiry_for_shared_lot_is_rejected(self):
        second = replace(self.a, serial="PRIVATE-C", location_id="other-shelf")
        report = compare_combined_opening([self.a, second], [self.a, replace(second, expiry=None)])
        self.assertEqual((report["issues"]["expiry_changed"], report["issues"]["inconsistent_observed_lots"]), (1, 1))
        self.assertFalse(report["match"])

    def test_partial_identity_and_malformed_expiry_cannot_pass(self):
        for row in (replace(self.a, batch=""), replace(self.a, expiry=datetime(2099, 1, 31)),
                    SerialOpeningRow("company-a", "item", "shelf", "PRIVATE-A", "EUR", Decimal("10"))):
            with self.subTest(row_type=type(row).__name__):
                self.assertEqual(compare_combined_opening([self.a], [row])["issues"]["invalid_observed"], 1)
