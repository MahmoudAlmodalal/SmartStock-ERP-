import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from smartstock.pilot_performance import (
    BUDGET_MS,
    FIRST_POST_ACTIONS,
    WORKLOAD,
    InvalidCapture,
    assess,
)

COMMIT = "a" * 40
IMAGE = "sha256:" + "b" * 64


def fixture():
    return {
        "commit": COMMIT, "image": IMAGE, "workload": WORKLOAD.copy(),
        "activity_windows": [{"from_us": 0, "to_us": 100_000_000, "actors": [f"{i:032x}" for i in range(10)]}],
        "sessions": [
            {"session_id": f"fixture-{i}", "attempts": [
                {"action": action, "start": "cold" if j < 5 else "warm", "elapsed_us": budget * 1000,
                 "started_us": j * 1000, "ok": True,
                 **({"first_post": True} if action in FIRST_POST_ACTIONS else {})}
                for action, budget in BUDGET_MS.items() for j in range(20)
            ]} for i in range(3)
        ],
    }


class PilotPerformanceTest(unittest.TestCase):
    def test_latency_error_rate_and_successful_throughput_use_the_observed_action_window(self):
        capture = fixture()
        attempts = capture["sessions"][0]["attempts"]
        # Overlapping and out-of-order. A failed attempt ends the observed interval.
        for index, row in enumerate(attempts[:20]):
            row.update(started_us=1_000_000 - index * 10_000, elapsed_us=(index + 1) * 10_000)
        attempts[0].update(ok=False, elapsed_us=810_000)
        result = assess(capture, COMMIT, IMAGE)
        self.assertEqual(result["status"], "targets_missed")
        sample = result["sessions"][0]["barcode"]
        self.assertEqual(sample["p50_us"], 110_000)
        self.assertEqual(sample["p95_us"], 200_000)
        self.assertEqual(sample["p99_us"], 810_000)
        self.assertEqual(sample["error_rate"], 0.05)
        self.assertEqual(sample["window_us"], 1_000_000)
        self.assertEqual(sample["throughput_per_second"], 19)

    def test_no_throughput_estimate_for_missing_start_or_empty_sample(self):
        capture = fixture()
        del capture["sessions"][0]["attempts"][0]["started_us"]
        capture["sessions"][1]["attempts"].clear()
        result = assess(capture, COMMIT, IMAGE)
        self.assertEqual(result["status"], "unverified")
        for summary in result["sessions"][:2]:
            self.assertIsNone(summary["barcode"]["window_us"])
            self.assertIsNone(summary["barcode"]["throughput_per_second"])
        self.assertEqual(result["sessions"][0]["barcode"]["error_rate"], 0)
        for metric in ("p50_us", "p95_us", "p99_us", "error_rate"):
            self.assertIsNone(result["sessions"][1]["barcode"][metric])

    def test_exact_limits_and_nearest_rank(self):
        capture = fixture()
        attempts = capture["sessions"][0]["attempts"]
        attempts[0]["elapsed_us"] += 1
        result = assess(capture, COMMIT, IMAGE)
        self.assertEqual(result["status"], "targets_met")
        self.assertEqual(result["sessions"][0]["barcode"]["p95_us"], 300000)
        attempts[1]["elapsed_us"] += 1
        result = assess(capture, COMMIT, IMAGE)
        self.assertEqual(result["status"], "targets_missed")
        self.assertEqual(result["sessions"][0]["barcode"]["p95_us"], 300001)

    def test_does_not_pool_one_slow_session_or_drop_failed_attempts(self):
        capture = fixture()
        capture["sessions"][1]["attempts"][10]["ok"] = False
        result = assess(capture, COMMIT, IMAGE)
        self.assertEqual(result["status"], "targets_missed")
        self.assertEqual(result["sessions"][1]["barcode"]["failures"], 1)
        self.assertEqual(result["sessions"][1]["barcode"]["attempts"], 20)

    def test_receipt_only_capture_cannot_cover_picking_or_shipping(self):
        capture = fixture()
        for session in capture["sessions"]:
            session["attempts"] = [
                sample for sample in session["attempts"] if sample["action"] not in {"pick_confirm", "shipment_submit"}
            ]
        result = assess(capture, COMMIT, IMAGE)
        self.assertEqual(result["status"], "unverified")
        for summary in result["sessions"]:
            self.assertEqual(summary["receipt_submit"]["attempts"], 20)
            self.assertEqual(summary["pick_confirm"]["attempts"], 0)
            self.assertIsNone(summary["shipment_submit"]["p95_us"])

    def test_shipments_have_their_own_budget_even_with_many_fast_receipts(self):
        capture = fixture()
        for session in capture["sessions"]:
            for sample in session["attempts"]:
                if sample["action"] == "shipment_submit":
                    sample["elapsed_us"] = 4_800_000
                elif sample["action"] in {"receipt_submit", "pick_confirm"}:
                    sample["elapsed_us"] = 400_000
            session["attempts"].extend([
                {"action": "receipt_submit", "start": "warm", "elapsed_us": 400_000, "started_us": 0, "ok": True, "first_post": True}
            ] * 400)
        result = assess(capture, COMMIT, IMAGE)
        self.assertEqual(result["status"], "targets_missed")
        for summary in result["sessions"]:
            self.assertFalse(summary["receipt_submit"]["over_budget"])
            self.assertEqual(summary["shipment_submit"]["p95_us"], 4_800_000)
            self.assertTrue(summary["shipment_submit"]["over_budget"])

    def test_generic_legacy_write_is_counted_but_does_not_qualify(self):
        capture = fixture()
        capture["sessions"][0]["attempts"].append({"action": "write", "start": "warm", "elapsed_us": 400_000, "ok": True})
        result = assess(capture, COMMIT, IMAGE)
        self.assertEqual(result["status"], "unverified")
        self.assertEqual(result["gaps"], ["unclassified_write_attempts"])
        self.assertEqual(result["unclassified_write_attempts"], 1)
        self.assertNotIn("write", result["sessions"][0])

    def test_quiet_capture_is_not_verified_even_when_declared_users_and_fast_samples_match(self):
        capture = fixture()
        capture["activity_windows"][0]["actors"].pop()
        result = assess(capture, COMMIT, IMAGE)
        self.assertEqual(result["status"], "unverified")
        self.assertEqual(result["gaps"], ["unverified_concurrent_load"])
        self.assertEqual(result["attempts_without_load"], 480)
        del capture["activity_windows"]
        self.assertEqual(assess(capture, COMMIT, IMAGE)["status"], "unverified")

    def test_attempt_must_finish_under_load_and_have_a_relative_start(self):
        capture = fixture()
        row = capture["sessions"][0]["attempts"][0]
        row["started_us"] = 99_999_998
        result = assess(capture, COMMIT, IMAGE)
        self.assertEqual(result["attempts_without_load"], 1)
        del row["started_us"]
        self.assertEqual(assess(capture, COMMIT, IMAGE)["attempts_without_load"], 1)

    def test_adjacent_covered_windows_join_but_duplicates_and_overlaps_are_invalid(self):
        capture = fixture()
        window = capture["activity_windows"][0]
        capture["activity_windows"] = [dict(window, to_us=200_000), dict(window, from_us=200_000)]
        self.assertEqual(assess(capture, COMMIT, IMAGE)["status"], "targets_met")
        capture["activity_windows"][1]["from_us"] -= 1
        with self.assertRaises(InvalidCapture):
            assess(capture, COMMIT, IMAGE)
        capture["activity_windows"][1]["from_us"] += 1
        window["actors"][-1] = window["actors"][0]
        with self.assertRaises(InvalidCapture):
            assess(capture, COMMIT, IMAGE)

    def test_fast_replays_and_success_without_posting_evidence_cannot_qualify(self):
        capture = fixture()
        rows = capture["sessions"][0]["attempts"]
        pick = next(row for row in rows if row["action"] == "pick_confirm")
        pick["first_post"] = False
        pick["elapsed_us"] = 1
        shipment = next(row for row in rows if row["action"] == "shipment_submit")
        del shipment["first_post"]
        result = assess(capture, COMMIT, IMAGE)
        self.assertEqual(result["status"], "unverified")
        self.assertIn("unverified_first_post_attempts", result["gaps"])
        self.assertEqual(result["unverified_first_post_attempts"], 2)
        self.assertEqual(result["sessions"][0]["pick_confirm"]["attempts"], 19)

    def test_unverified_failed_write_still_appears_in_diagnostics(self):
        capture = fixture()
        receipt = next(row for row in capture["sessions"][0]["attempts"] if row["action"] == "receipt_submit")
        receipt.update({"first_post": False, "ok": False})
        result = assess(capture, COMMIT, IMAGE)
        self.assertEqual(result["status"], "unverified")
        self.assertEqual(result["sessions"][0]["receipt_submit"]["failures"], 1)
        self.assertEqual(result["sessions"][0]["receipt_submit"]["attempts"], 20)

    def test_wrong_candidate_small_fixture_and_missing_session_cannot_pass(self):
        capture = fixture()
        capture["workload"]["skus"] -= 1
        capture["sessions"].pop()
        self.assertEqual(assess(capture, "d" * 40, IMAGE)["gaps"], [
            "candidate_mismatch", "insufficient_workload", "insufficient_independent_sessions",
        ])

    def test_each_category_needs_enough_attempts_and_both_starts(self):
        capture = fixture()
        attempts = capture["sessions"][2]["attempts"]
        attempts.pop(0)
        for sample in attempts:
            if sample["action"] == "report":
                sample["start"] = "warm"
        self.assertEqual(assess(capture, COMMIT, IMAGE)["status"], "unverified")

    def test_repeated_session_and_boolean_duration_are_invalid(self):
        capture = fixture()
        capture["sessions"][1]["session_id"] = capture["sessions"][0]["session_id"]
        with self.assertRaises(InvalidCapture):
            assess(capture, COMMIT, IMAGE)
        capture = fixture()
        capture["sessions"][0]["attempts"][0]["elapsed_us"] = True
        with self.assertRaises(InvalidCapture):
            assess(capture, COMMIT, IMAGE)

    def test_cli_does_not_repeat_paths_labels_or_repeated_json_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "private-evidence-name.json")
            command = [sys.executable, "-m", "smartstock.pilot_performance", str(path), "--commit", COMMIT, "--image", IMAGE]
            path.write_text(json.dumps(fixture()), encoding="utf-8")
            result = subprocess.run(command, capture_output=True, text=True, check=True)
            self.assertEqual(json.loads(result.stdout)["status"], "targets_met")
            self.assertNotIn("fixture-0", result.stdout)
            self.assertNotIn(str(path), result.stdout)
            path.write_text('{"private-label":1,"private-label":2}', encoding="utf-8")
            failure = subprocess.run(command, capture_output=True, text=True, check=False)
            self.assertEqual(failure.returncode, 2)
            self.assertEqual(json.loads(failure.stdout), {"status": "invalid_capture"})
            self.assertEqual(failure.stderr, "")
            path.write_text(json.dumps(fixture()).replace("300000", "NaN", 1), encoding="utf-8")
            nonfinite = subprocess.run(command, capture_output=True, text=True, check=False)
            self.assertEqual(nonfinite.returncode, 2)
            self.assertEqual(json.loads(nonfinite.stdout), {"status": "invalid_capture"})
