"""SS-02 wiring: config price rules, margin gate, live barcode/import rows."""

import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import catalog_wiring as wiring
from smartstock.access import AccessError

COMPANY = "11111111-1111-4111-8111-111111111111"
PRICE_CONFIG = {
    COMPANY: [
        {"sku": "abc-1", "unit_price_cents": 1000},
        {"sku": "ABC-1", "unit_price_cents": 900, "customer_id": "cust-1"},
        {"sku": "ABC-1", "unit_price_cents": "bad"},
        {"sku": "", "unit_price_cents": 5},
        {"sku": "OLD-1", "unit_price_cents": 500, "valid_to": "2020-01-01"},
        {"sku": "BAD-DATE", "unit_price_cents": 500, "valid_from": "not-a-date"},
    ],
    "*": [{"sku": "XYZ-9", "unit_price_cents": "250", "min_quantity": "10"}],
}


def access(capabilities=("view_catalog", "manage_catalog")):
    return Row(actor="owner@example.com", company_id=COMPANY, capabilities=capabilities)


class ParseConfig(unittest.TestCase):
    def test_company_and_wildcard_rules_malformed_dropped(self):
        rules = wiring.parse_price_rules(PRICE_CONFIG, COMPANY)
        self.assertEqual(
            [(rule.sku, rule.unit_price_cents) for rule in rules],
            [("ABC-1", 1000), ("ABC-1", 900), ("OLD-1", 500), ("XYZ-9", 250)],
        )
        self.assertEqual(rules[-1].min_quantity, 10)

    def test_no_config_means_no_rules(self):
        self.assertEqual(wiring.parse_price_rules(None, COMPANY), ())
        self.assertEqual(wiring.parse_price_rules([], COMPANY), ())

    def test_min_margin_parsing(self):
        self.assertEqual(wiring.parse_min_margin_bps({COMPANY: 1500}, COMPANY), 1500)
        self.assertEqual(wiring.parse_min_margin_bps({"*": "2000"}, COMPANY), 2000)
        self.assertEqual(wiring.parse_min_margin_bps(1000, COMPANY), 1000)
        self.assertIsNone(wiring.parse_min_margin_bps(None, COMPANY))
        self.assertIsNone(wiring.parse_min_margin_bps({COMPANY: 99999}, COMPANY))
        self.assertIsNone(wiring.parse_min_margin_bps({COMPANY: True}, COMPANY))


class ResolvePrice(unittest.TestCase):
    def run_price(self, body, margin_config=1500):
        config = {
            "smartstock_price_rules": PRICE_CONFIG,
            "smartstock_min_margin_bps": margin_config,
        }
        with (
            patch.object(wiring, "require_company_access", return_value=access()),
            patch.object(wiring.frappe, "conf", Mock(get=lambda key: config.get(key)), create=True),
        ):
            return wiring.resolve_catalog_price({"company_id": COMPANY, **body})

    def test_customer_rule_wins_and_total_freezes(self):
        result = self.run_price(
            {"sku": "abc-1", "quantity": 3, "customer_id": "cust-1", "on": "2026-12-18"}
        )
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["unit_price_cents"], 900)
        self.assertEqual(result["frozen_total_cents"], 2700)
        self.assertIsNone(result["margin"])

    def test_expired_rule_does_not_resolve(self):
        result = self.run_price({"sku": "OLD-1", "on": "2026-12-18"})
        self.assertEqual(result["status"], "no_rule")
        self.assertIsNone(result["unit_price_cents"])
        self.assertIsNone(result["frozen_total_cents"])

    def test_margin_below_minimum_requires_approval(self):
        result = self.run_price(
            {"sku": "ABC-1", "on": "2026-12-18", "unit_cost_cents": 950}
        )
        self.assertEqual(result["unit_price_cents"], 1000)
        self.assertFalse(result["margin"]["allowed"])
        self.assertTrue(result["margin"]["approval_required"])
        self.assertEqual(result["margin"]["reason"], "below_minimum_margin")

    def test_margin_without_config_requires_approval(self):
        result = self.run_price(
            {"sku": "ABC-1", "on": "2026-12-18", "unit_cost_cents": 100},
            margin_config=None,
        )
        self.assertTrue(result["margin"]["approval_required"])
        self.assertEqual(result["margin"]["reason"], "min_margin_not_configured")

    def test_invalid_quantity_rejected(self):
        with self.assertRaises(AccessError):
            self.run_price({"sku": "ABC-1", "quantity": "1.5"})


class LiveRows(unittest.TestCase):
    def run_with_rows(self, rows, call):
        db = Mock()
        db.get_all.return_value = rows
        with (
            patch.object(wiring, "require_company_access", return_value=access()),
            patch.object(wiring.frappe, "db", db, create=True),
        ):
            return call()

    def test_barcode_resolves_to_live_product(self):
        rows = [Row(sku="ABC-1", barcode="12345", unit_code="pcs", active=1)]
        result = self.run_with_rows(
            rows,
            lambda: wiring.resolve_barcode({"company_id": COMPANY, "barcode": "12345"}),
        )
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["sku"], "ABC-1")
        self.assertFalse(result["approval_required"])

    def test_unknown_barcode_requires_approval(self):
        result = self.run_with_rows(
            [],
            lambda: wiring.resolve_barcode({"company_id": COMPANY, "barcode": "99999"}),
        )
        self.assertEqual(result["status"], "unknown")
        self.assertTrue(result["approval_required"])

    def test_duplicate_live_barcode_fails_closed(self):
        rows = [
            Row(sku="ABC-1", barcode="12345", unit_code="pcs", active=1),
            Row(sku="XYZ-9", barcode="12345", unit_code="pcs", active=1),
        ]
        with self.assertRaises(AccessError):
            self.run_with_rows(
                rows,
                lambda: wiring.resolve_barcode({"company_id": COMPANY, "barcode": "12345"}),
            )

    def test_import_blocks_existing_sku_and_barcode(self):
        rows = [Row(sku="ABC-1", barcode="12345", unit_code="pcs", active=0)]
        result = self.run_with_rows(
            rows,
            lambda: wiring.validate_catalog_import(
                {
                    "company_id": COMPANY,
                    "rows": [
                        {"sku": "abc-1", "name": "Copy", "barcode": "12345"},
                        {"sku": "NEW-1", "name": "Fresh", "barcode": "67890"},
                    ],
                }
            ),
        )
        self.assertFalse(result["posting_allowed"])
        self.assertIn("duplicate_sku", result["rows"][0]["errors"])
        self.assertIn("duplicate_barcode", result["rows"][0]["errors"])
        self.assertTrue(result["rows"][1]["valid"])

    def test_import_requires_manage_catalog(self):
        with patch.object(
            wiring, "require_company_access", return_value=access(("view_catalog",))
        ):
            with self.assertRaises(AccessError):
                wiring.validate_catalog_import(
                    {"company_id": COMPANY, "rows": [{"sku": "NEW-1", "name": "Fresh"}]}
                )


if __name__ == "__main__":
    unittest.main()
