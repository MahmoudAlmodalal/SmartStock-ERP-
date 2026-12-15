from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
import unittest

from smartstock.batch_opening_rehearsal import BatchOpeningRow, compare_batch_opening


class TestBatchOpeningRehearsal(unittest.TestCase):
    def setUp(self):
        self.a = BatchOpeningRow("tenant-a", "product-a", "shelf-a", "SAMPLE-LOT-1",
                                 date(2027, 1, 31), 2, "EUR", Decimal("10"))
        self.b = replace(self.a, location_id="shelf-b", quantity=3)

    def test_same_lot_can_span_shelves_with_matching_expiry(self):
        self.assertTrue(compare_batch_opening([self.a, self.b], [self.b, self.a])["match"])

    def test_same_totals_do_not_hide_a_shift_between_shelves(self):
        changed = [replace(self.a, quantity=3), replace(self.b, quantity=2)]
        out = compare_batch_opening([self.a, self.b], changed)
        self.assertFalse(out["match"])
        self.assertEqual(out["issues"]["quantity_changed"], 2)
        self.assertNotIn(self.a.batch, repr(out))

    def test_wrong_or_missing_expiry_cannot_pass_and_a_lot_cannot_disagree_across_shelves(self):
        out = compare_batch_opening([self.a, self.b], [self.a, replace(self.b, expiry=None)])
        self.assertEqual((out["issues"]["expiry_changed"], out["issues"]["inconsistent_observed_lots"]), (1, 1))
        self.assertFalse(out["match"])

    def test_duplicate_and_case_alias_rejected_without_adding_quantity(self):
        out = compare_batch_opening([self.a], [self.a, replace(self.a, batch=self.a.batch.lower())])
        self.assertEqual(out["issues"]["duplicate_observed"], 1)
        self.assertFalse(out["match"])
        out = compare_batch_opening([self.a], [replace(self.a, batch=self.a.batch.lower())])
        self.assertEqual(out["issues"]["batch_spelling_changed"], 1)

    def test_wrong_company_product_or_lot_does_not_match(self):
        for bad in ({"company_id": "tenant-b"}, {"product_id": "product-b"}, {"batch": "SAMPLE-LOT-2"}):
            with self.subTest(bad=bad):
                out = compare_batch_opening([self.a], [replace(self.a, **bad)])
                self.assertEqual((out["issues"]["missing_allocations"], out["issues"]["unexpected_allocations"]), (1, 1))
                self.assertFalse(out["match"])

    def test_value_and_input_validation(self):
        for bad in ({"quantity": True}, {"quantity": 0}, {"expiry": datetime(2027, 1, 1)},
                    {"unit_value": Decimal("NaN")}, {"currency": "euro"}):
            with self.subTest(bad=bad):
                self.assertEqual(compare_batch_opening([self.a], [replace(self.a, **bad)])["issues"]["invalid_observed"], 1)
        self.assertFalse(compare_batch_opening([], [])["match"])
        out = compare_batch_opening([self.a], [replace(self.a, unit_value=Decimal("11"))])
        self.assertEqual(out["issues"]["value_or_currency_changed"], 1)
