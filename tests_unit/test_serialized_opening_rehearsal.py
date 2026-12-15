from dataclasses import replace
from decimal import Decimal
import unittest

from smartstock.serialized_opening_rehearsal import SerialOpeningRow, compare_serial_opening


class TestSerializedOpening(unittest.TestCase):
    def setUp(self):
        self.a = SerialOpeningRow("company-a", "product-a", "shelf-a", "MOCK-001", "EUR", Decimal("25"))
        self.b = replace(self.a, serial="MOCK-002", unit_value=Decimal("50"))

    def test_row_order_is_not_significant(self):
        self.assertTrue(compare_serial_opening([self.a, self.b], [self.b, self.a])["match"])

    def test_equal_count_and_value_do_not_hide_substituted_serial_or_cross_company_movement(self):
        for change in ({"serial": "MOCK-003"}, {"company_id": "company-b"}):
            with self.subTest(change=change):
                report = compare_serial_opening([self.a], [replace(self.a, **change)])
                self.assertFalse(report["match"])
                self.assertEqual((report["issues"]["missing"], report["issues"]["unexpected"]), (1, 1))
                self.assertNotIn(self.a.serial, repr(report))

    def test_shelf_product_spelling_and_currency_must_match(self):
        for field, change in (
            ("shelf_changed", {"location_id": "shelf-b"}),
            ("product_changed", {"product_id": "product-b"}),
            ("serial_changed", {"serial": self.a.serial.lower()}),
            ("value_or_currency_changed", {"currency": "USD"}),
            ("value_or_currency_changed", {"unit_value": Decimal("30")}),
        ):
            with self.subTest(field=field, change=change):
                report = compare_serial_opening([self.a], [replace(self.a, **change)])
                self.assertFalse(report["match"])
                self.assertEqual(report["issues"][field], 1)

    def test_repeat_even_on_another_shelf_is_not_two_serials(self):
        report = compare_serial_opening([self.a], [self.a, replace(self.a, location_id="shelf-b")])
        self.assertFalse(report["match"])
        self.assertEqual(report["issues"]["duplicate_observed"], 1)
        self.assertFalse(compare_serial_opening([self.a, self.a], [self.a, self.a])["match"])

    def test_equivalent_unicode_is_not_two_units_or_an_exact_match(self):
        first = replace(self.a, serial="MOCK-É")
        second = replace(first, serial="MOCK-E\u0301")
        self.assertEqual(compare_serial_opening([first], [first, second])["issues"]["duplicate_observed"], 1)
        self.assertEqual(compare_serial_opening([first], [second])["issues"]["serial_changed"], 1)

    def test_empty_or_malformed_rows_cannot_pass(self):
        self.assertFalse(compare_serial_opening([], [])["match"])
        for bad in (None, replace(self.a, serial="\tMOCK-001"), replace(self.a, unit_value=Decimal("NaN")),
                    replace(self.a, unit_value=Decimal("0")), replace(self.a, unit_value=Decimal("1.005"))):
            with self.subTest(bad=bad):
                report = compare_serial_opening([self.a], [bad])
                self.assertFalse(report["match"])
                self.assertEqual(report["issues"]["invalid_observed"], 1)
