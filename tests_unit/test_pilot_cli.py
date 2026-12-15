import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from smartstock.pilot import MAX_EVIDENCE_BYTES, example, example_with_rounds


ROOT = Path(__file__).resolve().parents[1]


class PilotEvidenceCliTests(unittest.TestCase):
    def run_cli(self, path):
        return subprocess.run([sys.executable, "-m", "smartstock.pilot", str(path)], cwd=ROOT,
                              capture_output=True, text=True, timeout=10)

    def test_accepts_unambiguous_bom_input(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "evidence.json"
            path.write_text(json.dumps(example()), encoding="utf-8-sig")
            result = self.run_cli(path)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["commercial_outcome"], "rehearsal_only")

    def test_ambiguous_or_unreadable_input_does_not_leak_field_names_or_path(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "PRIVATE-EVIDENCE-PATH.json"
            cases = (
                (None, "Could not read the evidence file"),
                (b'{"source":"synthetic","source":"observed"}', "Repeated JSON field"),
                (b'{"checks":{"PRIVATE-KEY":false,"PRIVATE-KEY":true}}', "Repeated JSON field"),
                (b'{"unrecognized":NaN}', "Non-finite JSON value"),
                (b'{"unrecognized":-Infinity}', "Non-finite JSON value"),
                (b'{"unrecognized":1e500}', "Non-finite JSON value"),
                (b'[' * 2000 + b']' * 2000, "Expected a UTF-8 pilot evidence JSON object"),
                (b' ' * (MAX_EVIDENCE_BYTES + 1), "Evidence exceeds 10 MiB"),
            )
            for raw, error in cases:
                with self.subTest(error=error):
                    if raw is not None:
                        path.write_bytes(raw)
                    result = self.run_cli(path)
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(result.stdout, "")
                    self.assertIn(error, result.stderr)
                    self.assertNotIn("PRIVATE-", result.stderr)

    def test_repeated_order_never_dumps_its_reference(self):
        record = example()
        record["pilot"]["orders"][0]["ref"] = "PRIVATE-ORDER-REFERENCE"
        record["pilot"]["orders"][1]["ref"] = "PRIVATE-ORDER-REFERENCE"
        with TemporaryDirectory() as folder:
            path = Path(folder) / "pilot.json"
            path.write_text(json.dumps(record), encoding="utf-8")
            result = self.run_cli(path)
        self.assertEqual(result.returncode, 2)
        self.assertIn("Duplicate order or unknown workflow", result.stderr)
        self.assertNotIn("PRIVATE-", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_read_result_holds_conflicting_cutover_without_echoing_dates_or_labels(self):
        data = example_with_rounds()
        data["source"] = "observed"
        data["operational_cutover"] = {"at": "2026-06-15T00:30:00+03:00", "verified": True}
        data["benefit_evidence"] = {
            "switch_date": "2026-07-15",
            "history": [{"month": month, "stocked": {"jobs": 600, "confirmed_lines": 3000},
                         "build": {"jobs": 60, "confirmed_lines": 480}}
                        for month in ("2026-04", "2026-05", "2026-06")],
            "rates": {kind: {"loaded_hourly_cents": 2400, "correction_cost_per_line_cents": 200}
                      for kind in ("stocked", "build")},
        }
        del data["costs"]["labor_saved_cents"], data["costs"]["errors_saved_cents"]
        for group in (data["baseline"]["register"], data["pilot"]["register"]):
            for row in group:
                row["picker_or_team"] = "PRIVATE-TEST-TEAM"
                if row["workflow"] == "build" and group is data["pilot"]["register"]:
                    row["seconds"] = 588
        with TemporaryDirectory() as folder:
            path = Path(folder) / "PRIVATE-TEST-PILOT.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            failed = self.run_cli(path)
            data["benefit_evidence"]["switch_date"] = "2026-06-15"
            for row, month in zip(data["benefit_evidence"]["history"], ("2026-03", "2026-04", "2026-05")):
                row["month"] = month
            path.write_text(json.dumps(data), encoding="utf-8")
            corrected = self.run_cli(path)
        self.assertEqual(failed.returncode, 0, failed.stderr)
        report = json.loads(failed.stdout)
        self.assertEqual(report["recommendation"], "collect_evidence")
        self.assertIsNone(report["financials"]["monthly_savings_cents"])
        self.assertIn("benefit_cutover_conflict", report["financials"]["missing_fields"])
        self.assertEqual(corrected.returncode, 0, corrected.stderr)
        self.assertIsNotNone(json.loads(corrected.stdout)["financials"]["monthly_savings_cents"])
        for result in (failed, corrected):
            text = result.stdout + result.stderr
            for private in ("2026-07-15", "2026-06-15", "PRIVATE-TEST"):
                self.assertNotIn(private, text)
