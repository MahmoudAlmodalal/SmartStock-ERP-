import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from smartstock.tracked_opening_report import compare_exports


def manifest(*, serial=True, batch=True):
    scope = dict(company_id="synthetic-company", product_id="synthetic-product", location_id="shelf-1",
                 currency="EUR", unit_value="10.25")
    return {"serial": [dict(scope, serial="PRIVATE-TEST-SERIAL")] if serial else [],
            "batch": [dict(scope, product_id="synthetic-batch-product", batch="PRIVATE-TEST-LOT", expiry="2099-01-31", quantity=3)] if batch else []}


def encode(doc):
    return json.dumps(doc).encode()


class TestTrackedOpeningReport(unittest.TestCase):
    def test_reports_match_for_both_groups_or_a_single_nonempty_group(self):
        for data in (manifest(), manifest(batch=False), manifest(serial=False)):
            with self.subTest(groups=[key for key, value in data.items() if value]):
                report = compare_exports(encode(data), encode(data))
                self.assertTrue(report["match"])
                self.assertEqual(set(report["checks"]), {key for key, value in data.items() if value})

    def test_detects_substitution_and_missing_expiry_without_identifiers(self):
        approved = manifest()
        observed = manifest()
        observed["serial"][0]["serial"] = "PRIVATE-REPLACEMENT"
        observed["batch"][0]["expiry"] = None
        report = compare_exports(encode(approved), encode(observed))
        self.assertFalse(report["match"])
        self.assertEqual(report["checks"]["serial"]["issues"]["missing"], 1)
        self.assertEqual(report["checks"]["batch"]["issues"]["expiry_changed"], 1)
        self.assertNotIn("PRIVATE-", json.dumps(report))

    def test_ambiguous_or_unknown_input_is_refused_not_ignored(self):
        good = encode(manifest())
        malformed = (
            b'{"serial":[],"serial":[],"batch":[]}',
            b'{"serial":[],"batch":[],"combined":[]}',
            b'{"serial":[],"batch":NaN}', b"\xff", b'{}',
            encode({"serial": [], "batch": [dict(manifest()["batch"][0], expiry="2099-02-30")]}),
            encode({"serial": [dict(manifest()["serial"][0], unit_value=10.25)], "batch": []}),
        )
        for bad in malformed:
            self.assertEqual(compare_exports(bad, good), {"match": False, "error": "invalid_expected_export"})
            self.assertEqual(compare_exports(good, bad), {"match": False, "error": "invalid_observed_export"})
        empty = encode(manifest(serial=False, batch=False))
        self.assertEqual(compare_exports(empty, empty), {"match": False, "error": "empty_manifest"})

    def test_refuses_same_product_in_both_tracking_groups_even_if_both_exports_agree(self):
        approved = manifest()
        mixed = manifest()
        mixed["batch"][0]["product_id"] = mixed["serial"][0]["product_id"]
        self.assertEqual(compare_exports(encode(mixed), encode(mixed)),
                         {"match": False, "error": "mixed_tracking_expected_unsupported"})
        self.assertEqual(compare_exports(encode(approved), encode(mixed)),
                         {"match": False, "error": "mixed_tracking_observed_unsupported"})
        mixed["batch"][0]["company_id"] = "other-synthetic-company"
        self.assertTrue(compare_exports(encode(mixed), encode(mixed))["match"])

    def test_linked_mode_requires_explicit_groups_and_compares_serial_to_batch_not_totals(self):
        first = dict(company_id="company", product_id="dual-product", location_id="shelf", currency="EUR",
                     unit_value="10.25", serial="PRIVATE-SERIAL-A", batch="PRIVATE-LOT-A", expiry="2099-01-31")
        second = dict(first, serial="PRIVATE-SERIAL-B", batch="PRIVATE-LOT-B")
        expected = {"serial": [], "batch": [], "combined": [first, second]}
        observed = dict(expected, combined=[dict(first, batch=second["batch"]), dict(second, batch=first["batch"])])
        self.assertEqual(compare_exports(encode(expected), encode(expected))["error"], "invalid_expected_export")
        self.assertTrue(compare_exports(encode(expected), encode(expected), linked=True)["match"])
        report = compare_exports(encode(expected), encode(observed), linked=True)
        self.assertFalse(report["match"])
        self.assertEqual(report["checks"]["combined"]["issues"]["assigned_batch_changed"], 2)
        self.assertNotIn("PRIVATE-", json.dumps(report))

    def test_linked_mode_rejects_overlap_between_any_two_sections_and_requires_both_exports(self):
        approved = manifest()
        approved["combined"] = [dict(approved["serial"][0], batch="PRIVATE-LINKED", expiry=None)]
        self.assertEqual(compare_exports(encode(approved), encode(approved), linked=True)["error"],
                         "mixed_tracking_expected_unsupported")
        approved["serial"] = []
        self.assertEqual(compare_exports(encode(approved), encode(manifest()), linked=True)["error"],
                         "invalid_observed_export")

    def test_cli_reports_errors_without_paths_or_raw_input(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "PRIVATE-INPUT-FILENAME"
            path.write_bytes(encode(manifest()))
            cmd = [sys.executable, "-m", "smartstock.tracked_opening_report", str(path)]
            good = subprocess.run(cmd + [str(path)], capture_output=True, text=True, check=True)
            self.assertTrue(json.loads(good.stdout)["match"])
            missing = subprocess.run(cmd + [str(path.with_name("PRIVATE-MISSING-FILE"))], capture_output=True, text=True)
            self.assertEqual(missing.returncode, 1)
            self.assertEqual(json.loads(missing.stdout)["error"], "export_not_readable")
            self.assertNotIn("PRIVATE-", good.stdout + good.stderr + missing.stdout + missing.stderr)

    def test_cli_linked_documented_sample_and_same_totals_batch_swap(self):
        root = Path(__file__).resolve().parents[1]
        sample = root / "docs/migration/examples/tracked-opening-linked-sample.json"
        ordinary = sample.with_name("tracked-opening-sample.json")
        entrypoint = [sys.executable, "-m", "smartstock.tracked_opening_report"]

        def run(expected, observed, *, linked=True):
            flags = ["--linked"] if linked else []
            result = subprocess.run(entrypoint + flags + [str(expected), str(observed)],
                                    cwd=root, capture_output=True, text=True, timeout=10)
            self.assertEqual(result.stderr, "")
            self.assertNotIn(str(sample), result.stdout)
            self.assertNotIn("PRIVATE-", result.stdout)
            self.assertNotIn("DEMO-LINKED-", result.stdout)
            self.assertNotIn("demo-company", result.stdout)
            return result.returncode, json.loads(result.stdout)

        status, matched = run(sample, sample)
        self.assertEqual(status, 0)
        self.assertTrue(matched["match"])
        self.assertEqual(set(matched["checks"]), {"combined"})
        self.assertEqual(run(sample, sample, linked=False),
                         (1, {"match": False, "error": "invalid_expected_export"}))
        self.assertEqual(run(sample, ordinary),
                         (1, {"match": False, "error": "invalid_observed_export"}))

        with tempfile.TemporaryDirectory() as directory:
            changed = Path(directory) / "PRIVATE-SWAPPED-EXPORT.json"
            observed = json.loads(sample.read_bytes())
            first, second = observed["combined"]
            first["batch"], second["batch"] = second["batch"], first["batch"]
            changed.write_bytes(encode(observed))
            status, report = run(sample, changed)
        self.assertEqual(status, 1)
        self.assertFalse(report["match"])
        self.assertEqual(report["checks"]["combined"]["issues"]["assigned_batch_changed"], 2)
