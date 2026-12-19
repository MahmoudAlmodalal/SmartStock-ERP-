"""SS-17 (#53) localization wiring tests: strict rows, fail-closed config."""

import unittest
from datetime import date, datetime, timezone

from smartstock.localization_wiring import (
    LocalizationError, accessibility_preview, actionable_error,
    business_date, contrast_preview, draft_restore, draft_snapshot,
    format_date, format_money, isolate_identifier, language_switch_preview,
    parse_date, parse_money_cents, print_profile_preview,
    responsive_preview, scan_preview, shortcut_registry_preview,
    supported_locales, text_direction,
)

CONFIG = {
    "smartstock_supported_locales": ["ar", "de", "en"],
    "smartstock_print_profiles": {
        "invoice-a4": {"kind": "a4", "width_mm": 210, "locale": "de"},
        "receipt-80": {"kind": "thermal_80", "locale": "ar"},
        "bad-width": {"kind": "thermal_58", "width_mm": 80, "locale": "en"},
    },
    "smartstock_scanner_prefixes": ["SCAN:"],
}


class LocalizationWiringTests(unittest.TestCase):
    def test_locales_fail_closed(self):
        self.assertEqual(supported_locales(CONFIG), ("ar", "de", "en"))
        for bad in ({}, {"smartstock_supported_locales": []},
                    {"smartstock_supported_locales": "de"}, None):
            with self.assertRaises(LocalizationError):
                supported_locales(bad)
        with self.assertRaises(LocalizationError):
            supported_locales({"smartstock_supported_locales": ["fr"]})

    def test_direction_and_identifier_isolation(self):
        self.assertEqual(text_direction("ar"), "rtl")
        self.assertEqual(text_direction("de"), "ltr")
        self.assertEqual(isolate_identifier("SN-123/AB", "ar"),
                         "\u2066SN-123/AB\u2069")
        self.assertEqual(isolate_identifier("SN-123", "de"), "SN-123")
        with self.assertRaises(LocalizationError):
            isolate_identifier("bad serial!", "ar")

    def test_german_money_entry(self):
        self.assertEqual(parse_money_cents("1.234,56", "de"), 123456)
        self.assertEqual(parse_money_cents("0,5", "de"), 50)
        self.assertEqual(parse_money_cents("-12,00", "de"), -1200)
        for bad in ("1,234.56", "1.23,45", "1,234", "12.34", "abc", 12.5):
            with self.assertRaises(LocalizationError):
                parse_money_cents(bad, "de")

    def test_english_and_arabic_money_entry(self):
        self.assertEqual(parse_money_cents("1,234.56", "en"), 123456)
        self.assertEqual(parse_money_cents("١٢٣٤٫٥٦", "ar"), 123456)
        self.assertEqual(parse_money_cents("1٬234٫5", "ar"), 123450)
        with self.assertRaises(LocalizationError):
            parse_money_cents("1.234,56", "en")

    def test_money_formatting_round_trip(self):
        self.assertEqual(format_money(123456, "de"), "1.234,56 €")
        self.assertEqual(format_money(123456, "en"), "€1,234.56")
        self.assertEqual(parse_money_cents(format_money(123456, "de")
                                           .replace(" €", ""), "de"), 123456)
        self.assertIn("١", format_money(100, "ar"))
        with self.assertRaises(LocalizationError):
            format_money(12.5, "de")

    def test_business_date_berlin_dst(self):
        # 23:30 UTC in summer is already next day in Berlin (CEST, UTC+2).
        instant = datetime(2026, 7, 1, 23, 30, tzinfo=timezone.utc)
        self.assertEqual(business_date(instant), date(2026, 7, 2))
        # Winter (CET, UTC+1): 22:30 UTC is 23:30 same day.
        instant = datetime(2026, 1, 1, 22, 30, tzinfo=timezone.utc)
        self.assertEqual(business_date(instant), date(2026, 1, 1))
        with self.assertRaises(LocalizationError):
            business_date(datetime(2026, 1, 1, 12, 0))

    def test_date_format_and_parse(self):
        value = date(2026, 12, 19)
        self.assertEqual(format_date(value, "de"), "19.12.2026")
        self.assertEqual(parse_date("19.12.2026", "de"), value)
        self.assertEqual(parse_date("١٩/١٢/٢٠٢٦", "ar"), value)
        self.assertEqual(parse_date("2026-12-19", "en"), value)
        with self.assertRaises(LocalizationError):
            parse_date("2026-12-19", "de")

    def test_language_switch_preserves_context(self):
        preview = language_switch_preview(CONFIG, {
            "from_locale": "de", "to_locale": "ar", "company_id": "co-1",
            "currency": "EUR", "pending_operation_id": "op-9",
            "legal_context": "invoice", "draft_fields": {"qty": 3}})
        self.assertEqual(preview["direction"], "rtl")
        self.assertEqual(preview["pending_operation_id"], "op-9")
        self.assertEqual(preview["draft_fields"], {"qty": 3})
        with self.assertRaises(LocalizationError):
            language_switch_preview({"smartstock_supported_locales": ["de"]},
                                    {"from_locale": "de", "to_locale": "ar",
                                     "company_id": "co-1", "currency": "EUR"})

    def test_draft_snapshot_restore_and_tamper(self):
        snap = draft_snapshot({"draft_id": "d-1", "locale": "ar",
                               "fields": {"sku": "A-1", "qty": 2}})
        restored = draft_restore(snap)
        self.assertTrue(restored["restored"])
        self.assertEqual(restored["fields"]["qty"], 2)
        tampered = dict(snap, fields={"sku": "A-1", "qty": 99})
        with self.assertRaises(LocalizationError):
            draft_restore(tampered)

    def test_actionable_errors_localized_and_safe(self):
        err = actionable_error("insufficient_stock", "ar")
        self.assertEqual(err["code"], "insufficient_stock")
        self.assertTrue(err["recovery"])
        unknown = actionable_error("db_password_leak", "en")
        self.assertEqual(unknown["code"], "unknown_error")
        self.assertNotIn("password", unknown["message"])

    def test_shortcuts_conflicts_and_reserved(self):
        preview = shortcut_registry_preview([
            {"action": "checkout", "shortcut": "Ctrl+Enter"},
            {"action": "void", "shortcut": "ctrl+shift+v"}])
        self.assertEqual(preview["count"], 2)
        with self.assertRaises(LocalizationError):
            shortcut_registry_preview([
                {"action": "a", "shortcut": "ctrl+k"},
                {"action": "b", "shortcut": "Ctrl+K"}])
        with self.assertRaises(LocalizationError):
            shortcut_registry_preview([{"action": "close",
                                        "shortcut": "ctrl+w"}])

    def test_scanner_input(self):
        self.assertEqual(scan_preview(CONFIG, "SCAN:SKU-123")["code"],
                         "SKU-123")
        self.assertEqual(scan_preview(CONFIG, "SKU-123")["prefix"], None)
        for bad in ("", "ab", "SKU 123", "SKU\x01123"):
            with self.assertRaises(LocalizationError):
                scan_preview(CONFIG, bad)

    def test_print_profiles_fail_closed(self):
        preview = print_profile_preview(CONFIG, "receipt-80")
        self.assertEqual(preview["width_mm"], 80)
        self.assertEqual(preview["direction"], "rtl")
        with self.assertRaises(LocalizationError):
            print_profile_preview(CONFIG, "unknown")
        with self.assertRaises(LocalizationError):
            print_profile_preview(CONFIG, "bad-width")
        with self.assertRaises(LocalizationError):
            print_profile_preview({}, "invoice-a4")

    def test_contrast_wcag(self):
        self.assertEqual(contrast_preview("#000000", "#ffffff")["ratio"],
                         21.0)
        self.assertTrue(contrast_preview("#000000", "#ffffff")["aa_normal"])
        self.assertFalse(contrast_preview("#aaaaaa", "#ffffff")["aa_normal"])
        with self.assertRaises(LocalizationError):
            contrast_preview("black", "#ffffff")

    def test_accessibility_violations_listed(self):
        ok = accessibility_preview([
            {"control_id": "pay", "aria_label": "Pay", "focus_order": 1},
            {"control_id": "void", "aria_label": "Void", "focus_order": 2}])
        self.assertTrue(ok["accessible"])
        bad = accessibility_preview([
            {"control_id": "pay", "focus_order": 1},
            {"control_id": "void", "aria_label": "Void", "focus_order": 1}])
        self.assertFalse(bad["accessible"])
        self.assertEqual(len(bad["violations"]), 2)

    def test_responsive_matrix(self):
        self.assertEqual(responsive_preview(390)["layout"], "phone")
        self.assertTrue(responsive_preview(390)["in_test_matrix"])
        self.assertEqual(responsive_preview(768)["layout"], "tablet")
        self.assertEqual(responsive_preview(1920)["layout"], "desktop")
        self.assertFalse(responsive_preview(500)["in_test_matrix"])
        with self.assertRaises(LocalizationError):
            responsive_preview(319)


if __name__ == "__main__":
    unittest.main()
