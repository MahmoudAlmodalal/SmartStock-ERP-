"""The report is safe to share and follows the same parser as the import path."""

import io
import json
import tempfile
import unittest
from pathlib import Path

from smartstock.order_file_preflight import check_sample, main
from smartstock.order_import_rules import MAX_BYTES


HEADER = b"order-id,order-item-id,purchase-date,sku,quantity-purchased,recipient-name,ship-address-1\n"
FIRST = b"secret-order-1,item-1,2026-12-12,private-sku,1,Private Customer,Private Address\n"
SECOND = b"secret-order-2,item-2,2026-12-12,private-sku,2,Other Customer,Other Address\n"


class TestSellerFilePreflight(unittest.TestCase):
    def test_valid_csv_and_tsv_share_only_counts(self):
        for payload in (HEADER + FIRST + SECOND, (HEADER + FIRST + SECOND).replace(b",", b"\t")):
            result = check_sample(io.BytesIO(payload))
            self.assertEqual(result, {"compatible": True, "rows": 2, "valid_rows": 2,
                                      "parsed_orders": 2, "orders_blocked_by_malformed_rows": 0, "row_errors": []})

    def test_reports_redacted_row_error_and_blocked_order(self):
        broken = FIRST.replace(b"item-1", b"item-3").replace(b",1,", b",0,")
        result = check_sample(io.BytesIO(HEADER + FIRST + broken + SECOND))
        self.assertFalse(result["compatible"])
        self.assertEqual(result["orders_blocked_by_malformed_rows"], 1)
        self.assertEqual(result["row_errors"][0]["data_row"], 2)
        self.assertIn("whole number", result["row_errors"][0]["reason"])
        summary = json.dumps(result)
        for hidden in ("secret-order", "private-sku", "Private Customer", "Private Address"):
            self.assertNotIn(hidden, summary)

    def test_duplicate_item_blocks_one_order_and_report_excludes_raw_values(self):
        result = check_sample(io.BytesIO(HEADER + FIRST + SECOND + FIRST))
        self.assertFalse(result["compatible"])
        self.assertEqual(result["orders_blocked_by_malformed_rows"], 1)
        self.assertEqual(result["row_errors"], [{"data_row": 3, "reason": "This order item ID repeats data row 1."}])
        summary = json.dumps(result)
        for hidden in ("secret-order", "item-1", "private-sku", "Private Customer", "Private Address"):
            self.assertNotIn(hidden, summary)

    def test_short_row_with_known_order_is_blocking_without_exposing_the_id(self):
        result = check_sample(io.BytesIO(HEADER + FIRST + b"secret-order-1,item-3\n" + SECOND))
        self.assertFalse(result["compatible"])
        self.assertEqual(result["orders_blocked_by_malformed_rows"], 1)
        self.assertEqual(result["row_errors"], [{"data_row": 2, "reason": "The row has too few columns."}])
        self.assertNotIn("secret-order", json.dumps(result))

    def test_reports_missing_header_empty_sample_and_invalid_encoding(self):
        self.assertIn("Missing columns", check_sample(io.BytesIO(b"bad-header\n"))["file_error"])
        self.assertIn("at least one sample row", check_sample(io.BytesIO(HEADER))["file_error"])
        self.assertIn("UTF-8", check_sample(io.BytesIO(b"\xff"))["file_error"])
        self.assertIn("larger than", check_sample(io.BytesIO(b"x" * (MAX_BYTES + 1)))["file_error"])

    def test_unclosed_quote_returns_a_file_error_without_identifying_values(self):
        broken = SECOND.replace(b"Other Customer", b'"Other Customer')
        result = check_sample(io.BytesIO(HEADER + FIRST + broken + FIRST))
        self.assertEqual(result, {"compatible": False, "file_error": "The file could not be read as CSV or TSV."})

    def test_ambiguous_column_diagnostics_do_not_reveal_sample_data(self):
        header = HEADER.rstrip(b"\n") + b", SKU \n"
        self.assertEqual(check_sample(io.BytesIO(header + FIRST)), {
            "compatible": False, "file_error": "Duplicate required columns: sku",
        })
        result = check_sample(io.BytesIO(HEADER + FIRST + SECOND.rstrip(b"\n") + b",surplus-private-value\n"))
        self.assertFalse(result["compatible"])
        self.assertEqual(result["orders_blocked_by_malformed_rows"], 1)
        self.assertEqual(result["row_errors"], [{"data_row": 2, "reason": "The row has too many columns."}])
        self.assertNotIn("surplus-private-value", json.dumps(result))

    def test_impossible_purchase_date_holds_its_order_without_exposing_the_date(self):
        broken = FIRST.replace(b"item-1", b"item-3").replace(b"2026-12-12", b"2026-04-31")
        result = check_sample(io.BytesIO(HEADER + FIRST + broken + SECOND))
        self.assertFalse(result["compatible"])
        self.assertEqual(result["orders_blocked_by_malformed_rows"], 1)
        self.assertEqual(result["row_errors"], [{"data_row": 2, "reason": "The purchase date is not a valid ISO date or time."}])
        self.assertNotIn("2026-04-31", json.dumps(result))

    def test_cli_exit_and_output_for_file_and_stdin(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "private-filename.csv"
            file.write_bytes(HEADER + FIRST + SECOND)
            report = io.StringIO()
            self.assertEqual(main([str(file)], stdout=report), 0)
            self.assertNotIn("private-filename", report.getvalue())
            self.assertEqual(main([str(file) + ".missing"], stdout=io.StringIO()), 1)
        report = io.StringIO()
        self.assertEqual(main(["-"], stdin=io.BytesIO(b"bad-header"), stdout=report), 1)
        self.assertFalse(json.loads(report.getvalue())["compatible"])
