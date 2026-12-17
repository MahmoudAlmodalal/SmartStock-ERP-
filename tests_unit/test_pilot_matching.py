from copy import deepcopy
from datetime import datetime, timedelta, timezone
import unittest

from smartstock.pilot import evaluate, example_with_rounds
from smartstock.pilot_matching import MAX_OBSERVATION_WEEKS, match_registers


def job(ref, timestamp, **fields):
    return {"ref": ref, "started_at": timestamp, "week": 1, "workflow": "stocked",
            "picker_or_team": "Secret team", "shift_type": "day", "workload_band": "normal",
            "subtype": "standard", "planned_lines": 5, **fields}


class TestPilotJobMatching(unittest.TestCase):
    def test_chronological_offset_and_stable_id_beats_input_order_and_duration(self):
        baseline = [job("B1", "2026-06-01T12:00:00Z")]
        pilot = [
            job("P3", "2026-06-15T12:01:00Z", seconds=1),
            job("P2", "2026-06-15T12:00:00Z", seconds=60),
            job("bad-team", "2026-06-15T11:58:00Z", picker_or_team="Someone else"),
            job("bad-shift", "2026-06-15T11:58:00Z", shift_type="night"),
            job("bad-workload", "2026-06-15T11:58:00Z", workload_band="high"),
            job("bad-subtype", "2026-06-15T11:58:00Z", subtype="rush"),
            job("bad-lines", "2026-06-15T11:58:00Z", planned_lines=4),
            job("P1", "2026-06-15T14:00:00+02:00", seconds=None, corrected=2),
            {"ref": "excluded-1", "exclusion": "training"},
        ]
        b, p, report = match_registers(baseline, pilot, 1, 1)
        self.assertEqual([j["ref"] for j in b], ["B1"])
        self.assertEqual([j["ref"] for j in p], ["P1", "P2"])
        self.assertEqual(report["pilot"]["registered"], {"stocked": 8, "build": 0})
        self.assertEqual(report["pilot"]["matched"], {"stocked": 2, "build": 0})
        self.assertEqual(report["pilot"]["excluded"]["training"], 1)
        self.assertNotIn("Secret team", str(report))

    def test_coverage_register_length_is_bounded_before_loading_rows(self):
        _, _, report = match_registers([], [], 1, MAX_OBSERVATION_WEEKS)
        self.assertEqual(report["pilot"]["missing_weeks"]["stocked"][-1], MAX_OBSERVATION_WEEKS)
        for baseline, evaluation in ((MAX_OBSERVATION_WEEKS + 1, 4), (2, MAX_OBSERVATION_WEEKS + 1)):
            with self.subTest(baseline=baseline, evaluation=evaluation):
                with self.assertRaisesRegex(ValueError, "at most 52 observation weeks"):
                    match_registers(None, None, baseline, evaluation)

    def test_unmatched_job_remains_pending_and_records_are_not_reused(self):
        baseline = [job("B1", "2026-06-01T12:00:00Z"), job("B2", "2026-06-01T12:00:00Z")]
        pilot = [job("P1", "2026-06-15T12:00:00Z"), job("P2", "2026-06-15T12:05:00Z"),
                 job("P3", "2026-06-15T12:10:00Z")]
        b, p, report = match_registers(baseline[::-1], pilot, 1, 1)
        self.assertEqual([j["ref"] for j in b], ["B1"])
        self.assertEqual([j["ref"] for j in p], ["P1", "P2"])
        self.assertEqual(report["baseline"]["registered"]["stocked"], 2)
        with self.assertRaisesRegex(ValueError, "Duplicate job"):
            match_registers(baseline, [*pilot, baseline[0]], 1, 1)

    def passing_register(self):
        data = example_with_rounds()
        data["source"] = "observed"
        for row in data["pilot"]["register"]:
            if row["workflow"] == "build":
                row["seconds"] = 588
        return data

    def test_cannot_pack_four_observation_weeks_into_one_local_week(self):
        data = self.passing_register()
        base = datetime(2026, 6, 15, tzinfo=timezone.utc)
        for index, row in enumerate(data["pilot"]["register"]):
            row["started_at"] = (base + timedelta(days=row["week"] - 1, seconds=index)).isoformat()
        with self.assertRaisesRegex(ValueError, "do not fit the declared observation weeks"):
            evaluate(data)

    def test_week_consistency_uses_local_calendar_not_utc_date(self):
        baseline = [
            job("first", "2026-03-25T00:30:00+02:00"),
            job("last", "2026-03-31T23:30:00+03:00"),
            job("next", "2026-04-01T00:30:00+03:00", week=2),
        ]
        _, _, report = match_registers(baseline, [], 2, 1)
        self.assertEqual(report["baseline"]["missing_weeks"]["stocked"], [])
        invalid = [*baseline[:2], {**baseline[2], "started_at": "2026-03-31T23:45:00+03:00"}]
        with self.assertRaisesRegex(ValueError, "do not fit the declared observation weeks"):
            match_registers(invalid, [], 2, 1)

    def test_a_missing_week_in_either_workflow_blocks_commercial_result(self):
        data = self.passing_register()
        self.assertEqual(evaluate(data)["recommendation"], "eligible")
        for key in ("baseline", "pilot"):
            clone = deepcopy(data)
            for row in clone[key]["register"]:
                if row["week"] == 1 and row["workflow"] == "build":
                    row["exclusion"] = "reference"
            result = evaluate(clone)
            self.assertEqual(result["recommendation"], "collect_evidence")
            self.assertIn("matched_job_coverage", result["missing_evidence"])
            self.assertIn(1, result["job_matching"][key]["missing_weeks"]["build"])

    def test_unmatched_jobs_cannot_fill_a_week_in_the_comparison(self):
        data = self.passing_register()
        self.assertEqual(evaluate(data)["recommendation"], "eligible")
        rows = data["pilot"]["register"]
        unmatched = []
        for row in rows:
            if row["week"] == 4:
                unmatched.append({**row, "ref": "unmatched-" + row["ref"], "shift_type": "unmatched shift"})
                row["week"] = 3
                row["started_at"] = (datetime.fromisoformat(row["started_at"]) - timedelta(days=7)).isoformat()
        rows.extend(unmatched)
        result = evaluate(data)
        self.assertEqual(result["pilot"]["orders"], {"stocked": 100, "build": 10, "all": 110})
        self.assertEqual(result["job_matching"]["pilot"]["missing_registered_weeks"], {"stocked": [], "build": []})
        self.assertEqual(result["job_matching"]["pilot"]["missing_weeks"], {"stocked": [4], "build": [4]})
        self.assertIn("matched_job_coverage", result["missing_evidence"])
        self.assertEqual(result["recommendation"], "collect_evidence")
        self.assertNotIn("unmatched shift", str(result))

    def test_extra_week_does_not_replace_earlier_matches_when_group_is_full(self):
        start = datetime(2026, 6, 1, tzinfo=timezone.utc)
        baseline = [job(f"B{n}", (start + timedelta(days=7*(week-1), minutes=n)).isoformat(),
                        workflow="build", week=week) for n, week in enumerate((1, 1, 1, 2, 2))]
        evaluation = [
            job(f"P{week}-{n}", (start + timedelta(days=14+7*(week-1), minutes=n)).isoformat(),
                workflow="build", week=week)
            for week, count in enumerate((4, 3, 3, 2, 3), 1) for n in range(count)
        ]
        _, selected, original = match_registers(baseline, evaluation[:12], 2, 4)
        _, after_extension, extended = match_registers(baseline, evaluation, 2, 5)

        self.assertEqual(original["pilot"]["missing_registered_weeks"]["build"], [])
        self.assertEqual(extended["pilot"]["missing_registered_weeks"]["build"], [])
        self.assertEqual(original["pilot"]["missing_weeks"]["build"], [4])
        self.assertEqual(extended["pilot"]["missing_weeks"]["build"], [4, 5])
        self.assertEqual([row["week"] for row in selected], [1]*4 + [2]*3 + [3]*3)
        self.assertEqual(after_extension, selected)

    def test_missing_timing_does_not_erase_independently_confirmed_errors(self):
        data = self.passing_register()
        build = next(row for row in data["pilot"]["register"] if row["workflow"] == "build")
        build["seconds"] = None
        result = evaluate(data)
        self.assertEqual(result["recommendation"], "collect_evidence")
        self.assertIn("picking_timing", result["missing_evidence"])
        self.assertEqual(result["pilot"]["accuracy_by_workflow"]["build"]["corrected_lines"], 1)
        build["corrected"] = 3
        result = evaluate(data)
        self.assertEqual(result["recommendation"], "reject")
        self.assertIn("picking_accuracy", result["failed_checks"])
        self.assertIn("picking_timing", result["missing_evidence"])

    def test_known_slow_workflow_rejects_even_when_other_workflow_timing_is_pending(self):
        data = self.passing_register()
        for row in data["pilot"]["register"]:
            row["seconds"] = 480 if row["workflow"] == "stocked" else None
        result = evaluate(data)
        self.assertIsNone(result["reduction_percent"]["picking"])
        self.assertEqual(result["reduction_percent"]["picking_by_workflow"], {"stocked": 20, "build": None})
        self.assertIn("picking_timing", result["missing_evidence"])
        self.assertIn("picking_speed", result["failed_checks"])
        self.assertEqual(result["recommendation"], "reject")

    def test_corrective_retest_cannot_include_jobs_from_before_its_cutoff(self):
        data = self.passing_register()
        data["extension_used"] = True
        cutoff = datetime(2026, 7, 13, tzinfo=timezone.utc)
        data["pilot"].update(weeks=6, comparison_weeks=2, comparison_started_at=cutoff.isoformat())
        for index, row in enumerate(data["pilot"]["register"]):
            row["week"] = 1 + (index % 2)
            row["started_at"] = (cutoff + timedelta(weeks=row["week"] - 3, minutes=index)).isoformat()
            if row["workflow"] == "build":
                row["seconds"] = 588
        with self.assertRaisesRegex(ValueError, "after correction started"):
            evaluate(data)
        for index, row in enumerate(data["pilot"]["register"]):
            row["started_at"] = (cutoff + timedelta(weeks=row["week"] - 1, minutes=index)).isoformat()
        self.assertEqual(evaluate(data)["recommendation"], "eligible")
        data["pilot"]["comparison_weeks"] = 4
        with self.assertRaisesRegex(ValueError, "after the initial four"):
            evaluate(data)
