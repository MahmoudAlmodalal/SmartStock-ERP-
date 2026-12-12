import io
import json
from pathlib import Path
import unittest

from smartstock.migration_preflight import MAX_BYTES, check_opening_export, main


SAMPLE = Path(__file__).resolve().parents[1] / "docs/pilot/opening-stock-sample.json"


def check(data):
    return check_opening_export(io.BytesIO(json.dumps(data).encode()))


class TestOpeningExport(unittest.TestCase):
    def setUp(self):
        self.sample = json.loads(SAMPLE.read_text())

    def test_synthetic_pilot_example_passes(self):
        report = check(self.sample)
        self.assertTrue(report["compatible"])
        self.assertEqual(report["records"]["opening_stock"], 1)
        self.assertEqual(report["error_groups"], [])
        self.assertEqual(check_opening_export(io.BytesIO(b"\xef\xbb\xbf" + SAMPLE.read_bytes())), report)

    def test_reports_opening_stock_and_base_errors_without_source_values(self):
        row = self.sample["opening_stock"][0]
        self.sample["opening_stock"].append({**row, "quantity": False, "valuation_rate": "98765432.123"})
        self.sample["opening_stock"].append({**row, "location_id": "bad-location-secret"})
        self.sample["products"].append({**self.sample["products"][0], "id": "a5000000-0000-4000-8000-000000000099"})
        report = check(self.sample)
        self.assertFalse(report["compatible"])
        codes = {item["code"] for item in report["error_groups"]}
        self.assertEqual(codes, {"bad_quantity", "bad_valuation_rate", "duplicate_opening_stock", "tenant_mismatch", "duplicate_sku"})
        self.assertEqual(report["opening_stock_row_errors"], [
            {"row": 2, "code": "duplicate_opening_stock", "first_row": 1},
            {"row": 2, "code": "bad_quantity"},
            {"row": 2, "code": "bad_valuation_rate"},
            {"row": 3, "code": "tenant_mismatch"},
        ])
        self.assertEqual(report["opening_stock_row_errors_omitted"], 0)
        visible = json.dumps(report)
        for private in ("98765432.123", "bad-location-secret", "a5000000", "SAMPLE-PART", "owner@example.invalid"):
            self.assertNotIn(private, visible)

    def test_opening_stock_refuses_tracking_metadata_without_echoing_it(self):
        for field in ("serial_numbers", "batches", "private-key"):
            with self.subTest(field=field):
                row = {**self.sample["opening_stock"][0], field: ["private-identity"]}
                report = check({**self.sample, "opening_stock": [row]})
                self.assertFalse(report["compatible"])
                self.assertEqual(report["opening_stock_row_errors"], [{"row": 1, "code": "unsupported_opening_fields"}])
                self.assertNotIn(field, json.dumps(report))
                self.assertNotIn("private-identity", json.dumps(report))

    def test_opening_stock_checks_explicit_product_tracking_without_guessing_from_sku(self):
        product = self.sample["products"][0]
        product["sku"] = "SERIAL-LABEL"
        product["tracking"] = "none"
        self.assertTrue(check(self.sample)["compatible"])
        for mode in ("serial", "batch", "serial_batch", None):
            with self.subTest(mode=mode):
                product["tracking"] = mode
                report = check(self.sample)
                self.assertFalse(report["compatible"])
                self.assertEqual(report["opening_stock_row_errors"], [{"row": 1, "code": "tracked_opening_product"}])
                self.assertNotIn("SERIAL-LABEL", json.dumps(report))

    def test_opening_stock_checker_reports_invalid_membership_assignments_without_ids(self):
        self.sample["memberships"][0]["warehouse_ids"] = ["a5000000-0000-4000-8000-000000000099"]
        report = check(self.sample)
        self.assertEqual(report["error_groups"], [{"entity": "memberships", "code": "unknown_assignment_warehouse", "count": 1}])
        self.assertFalse(report["compatible"])
        self.assertNotIn("a5000000", json.dumps(report))

    def test_reports_malformed_row_in_original_position_and_keeps_later_diagnostics(self):
        row = self.sample["opening_stock"][0]
        self.sample["opening_stock"] = [row, "private row", {**row, "quantity": 0}]
        self.assertEqual(check(self.sample)["opening_stock_row_errors"], [
            {"row": 2, "code": "bad_opening_stock_row"},
            {"row": 3, "code": "duplicate_opening_stock", "first_row": 1},
            {"row": 3, "code": "bad_quantity"},
        ])

    def test_caps_row_details_but_still_counts_all_errors(self):
        row = self.sample["opening_stock"][0]
        self.sample["opening_stock"] = [row] * 102
        report = check(self.sample)
        self.assertEqual(len(report["opening_stock_row_errors"]), 100)
        self.assertEqual(report["opening_stock_row_errors_omitted"], 1)
        self.assertEqual(report["error_groups"], [{"entity": "opening_stock", "code": "duplicate_opening_stock", "count": 101}])

    def test_missing_opening_stock_and_duplicate_json_keys_refuse_the_input(self):
        for payload in (b"{}", b'{"opening_stock":[]}', b'{"secret-name":1,"secret-name":2}', b'{"opening_stock":[NaN]}', b'{"opening_stock":[1e999]}', b"\xff"):
            with self.subTest(payload=payload):
                report = check_opening_export(io.BytesIO(payload))
                self.assertFalse(report["compatible"])
                self.assertNotIn("secret-name", json.dumps(report))

    def test_unsupported_shapes_and_size_fail_closed(self):
        self.sample["locations"][0]["warehouse_id"] = {"secret-nested": []}
        self.assertEqual(check(self.sample), {"compatible": False, "file_error": "The export contains an unsupported field value."})
        self.assertIn("larger than 5 MB", check_opening_export(io.BytesIO(b" " * (MAX_BYTES + 1)))["file_error"])

    def test_cli_supports_file_and_stdin(self):
        report = io.StringIO()
        self.assertEqual(main([str(SAMPLE)], stdout=report), 0)
        self.assertNotIn(SAMPLE.name, report.getvalue())
        report = io.StringIO()
        self.assertEqual(main(["-"], stdin=io.BytesIO(b"{}"), stdout=report), 1)
        self.assertFalse(json.loads(report.getvalue())["compatible"])
