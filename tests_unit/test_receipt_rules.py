import sys
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import conftest  # noqa: F401  (installs the frappe stub)

from smartstock import receipt_rules as rules
from smartstock.access import AccessError

ID = "a0000000-0000-4000-8000-000000000001"


def payload(**changes):
    base = {
        "company_id": ID,
        "product_id": ID,
        "warehouse_id": ID,
        "location_id": ID,
        "operation_ref": ID,
        "quantity": "10",
        "expected_unit_code": "pcs",
    }
    base.update(changes)
    return base


class ReceiptRules(unittest.TestCase):
    def test_caller_rate_and_unknown_fields_are_rejected(self):
        for field in ("rate", "basic_rate", "valuation_rate", "extra"):
            with self.subTest(field=field), self.assertRaises(AccessError) as e:
                rules.canonical_request(payload(**{field: "1"}))
            self.assertEqual(
                (e.exception.code, e.exception.status), ("validation_error", 400)
            )
            self.assertIn(field, e.exception.fields)

    def test_missing_fields(self):
        for field in rules.RECEIPT_FIELDS:
            data = payload()
            del data[field]
            with self.subTest(field=field), self.assertRaises(AccessError) as e:
                rules.canonical_request(data)
            self.assertEqual(e.exception.fields, {field: "Required."})

    def test_quantity_must_be_exact_positive_whole_pieces(self):
        for bad in (
            "0",
            "-1",
            "1.5",
            "1e3",
            " 5",
            "",
            "abc",
            10,
            10.0,
            None,
            "1000000",
            "0.0",
        ):
            with self.subTest(quantity=bad), self.assertRaises(AccessError):
                rules.parse_quantity(bad, "pcs")
        self.assertEqual(rules.parse_quantity("5", "pcs"), Decimal(5))
        self.assertEqual(rules.parse_quantity("5.0", "pcs"), Decimal(5))
        self.assertEqual(rules.parse_quantity("1.5", "kg"), Decimal("1.5"))

    def test_ids_must_be_uuids(self):
        for field in (
            "company_id",
            "product_id",
            "warehouse_id",
            "location_id",
            "operation_ref",
        ):
            with self.subTest(field=field), self.assertRaises(AccessError) as e:
                rules.canonical_request(payload(**{field: "not-a-uuid"}))
            self.assertIn(field, e.exception.fields)

    def test_canonical_form_and_hash_ignore_spelling_but_not_content(self):
        upper = payload(quantity="10.0", product_id=ID.upper())
        self.assertEqual(
            rules.canonical_request(upper), rules.canonical_request(payload())
        )
        base = rules.request_hash(rules.canonical_request(payload()))
        self.assertEqual(base, rules.request_hash(rules.canonical_request(upper)))
        other = "b0000000-0000-4000-8000-000000000001"
        for change in (
            {"quantity": "11"},
            {"location_id": other},
            {"warehouse_id": other},
            {"product_id": other},
            {"expected_unit_code": "box"},
        ):
            with self.subTest(change=change):
                self.assertNotEqual(
                    base, rules.request_hash(rules.canonical_request(payload(**change)))
                )

    def test_rate_rule(self):
        self.assertEqual(rules.parse_rate("10.00"), Decimal("10.00"))
        for bad in (None, "", 0, "0", -1, "abc", "NaN", "Infinity"):
            with self.subTest(rate=bad):
                self.assertIsNone(rules.parse_rate(bad))

    def test_pagination(self):
        self.assertEqual(rules.page_window(None, None), (1, 25, 0))
        self.assertEqual(rules.page_window("3", "100"), (3, 100, 200))
        for page, size in ((0, 25), (1, 0), (1, 101), ("x", 5), (1, "y")):
            with self.subTest(page=page, size=size), self.assertRaises(AccessError):
                rules.page_window(page, size)

    def test_quantity_formatting(self):
        self.assertEqual(rules.format_quantity(Decimal("10.000")), "10")
        self.assertEqual(rules.format_quantity(Decimal("1.50")), "1.5")
        self.assertEqual(rules.format_quantity(Decimal(100)), "100")


if __name__ == "__main__":
    unittest.main()
