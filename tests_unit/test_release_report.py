"""SS-00 and SS-20 candidate report. Evidence here is synthetic."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools.release_report import candidate_report

COMMIT = "ab" * 20
IMAGE = "sha256:" + "cd" * 32
ROOT = Path(__file__).resolve().parents[1]


def result(key, **changes):
    return dict({
        "id": key, "candidate_revision": COMMIT, "image_digest": IMAGE,
        "status": "passed", "environment": "ci", "source": "browser_erpnext",
        "evidence": "RUN-617/" + key, "readback": "LEDGER-1/" + key,
    }, **changes)


class ReleaseReport(unittest.TestCase):
    def test_cli_rejects_unpinned_identity_or_ambiguous_json_and_reports_gaps(self):
        command = [sys.executable, "-m", "tools.release_report", "--image", IMAGE, "--commit"]
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory) / "evidence.json"
            evidence.write_text('[{"id":"E2E-001","id":"E2E-009"}]', encoding="utf-8")
            for args in ([COMMIT[:7]], [COMMIT, "--image", "latest"], [COMMIT, "--evidence", str(evidence)]):
                result = subprocess.run(command + args, check=False, cwd=ROOT, capture_output=True, text=True)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(result.stdout, "")
            evidence.write_text("[]", encoding="utf-8")
            result = subprocess.run(command + [COMMIT, "--evidence", str(evidence), "--require-complete"],
                                    check=False, cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertEqual(len(json.loads(result.stdout)["blockers"]), 196)

    def test_without_results_the_full_inventory_is_visible_and_nothing_passes(self):
        report = candidate_report(COMMIT, IMAGE, [])
        scenarios = report["scenarios"]
        self.assertEqual(len(scenarios), 740)
        self.assertEqual(sum(s["priority"] == "P0" for s in scenarios.values()), 130)
        self.assertEqual(len(report["journeys"]), 30)
        self.assertEqual(len(report["specifications"]), 21)
        self.assertEqual(report["journeys"]["E2E-024"]["spec"], "SS-13")
        self.assertEqual(report["journeys"]["E2E-024"]["status"], "untested")
        self.assertEqual(report["criteria"]["cashier_fiscal"]["status"], "blocked")
        self.assertIn("smartstock/test_invitations.py", scenarios["SCN-X0040"]["paths"])
        self.assertIn("accept_invitation", scenarios["SCN-X0040"]["endpoints"])
        self.assertIn("runtime/verify-receiving", scenarios["REC-011-AC3"]["paths"])
        self.assertEqual(scenarios["SCN-X0050"]["surface"], "developer_preview")
        self.assertEqual(scenarios["SCN-X0050"]["status"], "untested")
        self.assertFalse(report["complete"])
        self.assertFalse(report["launch_authorised"])

    def test_preview_sources_are_separate_from_application_and_test_references(self):
        specs = candidate_report(COMMIT, IMAGE, [])["specifications"]
        self.assertIn("smartstock/pos_wiring.py", specs["SS-13"]["preview"])
        self.assertIn("smartstock/pos_register.py", specs["SS-13"]["application"])
        self.assertIn("smartstock/test_subscriptions.py", specs["SS-19"]["application"])
        for spec in specs.values():
            self.assertEqual(spec["status"], "untested")
            self.assertGreaterEqual(len(spec["application"]), 2)
            for path in spec["preview"] + spec["application"]:
                self.assertTrue((ROOT / path).is_file(), path)

    def test_journey_requires_browser_and_independent_readback_on_same_candidate(self):
        report = candidate_report(COMMIT, IMAGE, [result("E2E-010")])
        self.assertEqual(report["journeys"]["E2E-010"]["status"], "passed")
        self.assertEqual(report["journeys"]["E2E-010"]["readback"], "LEDGER-1/E2E-010")
        self.assertFalse(report["complete"])
        for invalid in (
            {"image_digest": "sha256:" + "ef" * 32}, {"candidate_revision": "fe" * 20},
            {"readback": ""}, {"readback": "RUN-617/E2E-010"}, {"evidence": " "},
            {"environment": "production"}, {"source": "mock"}, {"id": "E2E-031"},
            {"status": True},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                candidate_report(COMMIT, IMAGE, [result("E2E-010", **invalid)])
        with self.assertRaises(ValueError):
            candidate_report(COMMIT, IMAGE, [result("E2E-010"), result("E2E-010")])

    def test_provider_acceptance_cannot_come_from_simulated_or_ci_results(self):
        for changes in (
            {"environment": "rehearsal", "source": "preview"},
            {"environment": "ci", "source": "provider_acceptance"},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                candidate_report(COMMIT, IMAGE, [result("cashier_fiscal", **changes)])
        report = candidate_report(COMMIT, IMAGE, [
            result("cashier_fiscal", environment="staging", source="provider_acceptance"),
            result("SS-14", status="partial", source="spec_review"),
            result("E2E-010", status="skipped"),
        ])
        self.assertEqual(report["criteria"]["cashier_fiscal"]["status"], "passed")
        self.assertEqual(report["specifications"]["SS-14"]["status"], "partial")
        self.assertIn("SS-14", report["blockers"])
        self.assertIn("E2E-010", report["blockers"])
        self.assertEqual(report["journeys"]["E2E-010"]["status"], "skipped")
        self.assertNotIn("SCN-X0050", report["blockers"])
        self.assertIn("REC-009-AC3", report["blockers"])

    def test_separate_signoff_records_cannot_reuse_the_same_reference(self):
        with self.assertRaises(ValueError):
            candidate_report(COMMIT, IMAGE, [
                result("approval_engineering", source="engineering_signoff", environment="staging", evidence="R-1"),
                result("approval_financial", source="financial_signoff", environment="staging", evidence="R-1"),
            ])

    def test_review_of_every_p0_row_never_activates_production(self):
        empty = candidate_report(COMMIT, IMAGE, [])
        rows = []
        for group in ("scenarios", "journeys", "specifications", "criteria", "approvals"):
            for key, entry in empty[group].items():
                if entry.get("priority", "P0") == "P0":
                    rows.append(result(key, environment="staging", source=entry["required_source"]))
        report = candidate_report(COMMIT, IMAGE, rows)
        self.assertEqual(len(rows), 130 + 30 + 21 + 11 + 4)
        self.assertEqual(report["blockers"], [])
        self.assertTrue(report["complete"])
        self.assertFalse(report["launch_authorised"])
        incomplete = candidate_report(COMMIT, IMAGE, rows[:-1])
        self.assertFalse(incomplete["complete"])
        self.assertEqual(incomplete["blockers"], ["approval_commercial"])
