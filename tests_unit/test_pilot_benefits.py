from fractions import Fraction
import unittest

from smartstock.pilot import evaluate, example_with_rounds, financials
from smartstock.pilot_benefits import derive_benefits


def metrics(stocked_time, build_time, stocked_errors, build_errors):
    return {
        "median_seconds": {"stocked": stocked_time, "build": build_time},
        "accuracy_by_workflow": {
            "stocked": {"errors_per_100": stocked_errors},
            "build": {"errors_per_100": build_errors},
        },
    }


def evidence():
    return {
        "switch_date": "2026-06-15",
        "history": [
            {"month": m, "stocked": {"jobs": j, "confirmed_lines": l}, "build": {"jobs": b, "confirmed_lines": bl}}
            for m, j, l, b, bl in (("2026-03", 0, 0, 0, 0), ("2026-04", 500, 2500, 50, 400),
                                    ("2026-05", 700, 3500, 70, 560))
        ],
        "rates": {"stocked": {"loaded_hourly_cents": 1200, "correction_cost_per_line_cents": 200},
                  "build": {"loaded_hourly_cents": 1200, "correction_cost_per_line_cents": 0}},
    }


class PilotBenefitTests(unittest.TestCase):
    def setUp(self):
        self.base = metrics(400, 600, Fraction(6, 5), Fraction(0))
        self.pilot = metrics(280, 420, Fraction(1), Fraction(0))

    def test_accepted_finance_example_with_quiet_month_in_weighted_history(self):
        benefit = derive_benefits(evidence(), self.base, self.pilot, matched_evidence_ready=True)
        self.assertEqual(benefit["missing_fields"], [])
        self.assertEqual(benefit["by_workflow"]["stocked"], {
            "monthly_jobs": 400, "monthly_confirmed_lines": 2000, "time_value_cents": 16000, "avoided_correction_cents": 800,
        })
        self.assertEqual(benefit["by_workflow"]["build"]["time_value_cents"], 2400)
        self.assertEqual(benefit["monthly_savings_cents"], 19200)
        costs = dict(subscription_cents=4900, extra_seats_cents=1500, onboarding_cents=0, hardware_cents=76800,
                     pilot_fee_cents=6400, credit_cents=6400, other_monthly_cents=0, currency="USD")
        money = financials(costs, derived_benefits=benefit)
        self.assertEqual((money["payback_months"], money["year_one_roi_percent"]), (6, 50))

    def test_empty_or_duplicate_months_and_missing_rates_are_not_estimated(self):
        base = evidence()
        base["history"].pop(0)
        missing = derive_benefits(base, self.base, self.pilot, matched_evidence_ready=True)
        self.assertIsNone(missing["monthly_savings_cents"])
        self.assertIn("benefit_history_coverage", missing["missing_fields"])
        base["history"].append(base["history"][0])
        with self.assertRaisesRegex(ValueError, "Duplicate historical month"):
            derive_benefits(base, self.base, self.pilot, matched_evidence_ready=True)
        base = evidence()
        base["rates"]["build"]["loaded_hourly_cents"] = None
        missing = derive_benefits(base, self.base, self.pilot, matched_evidence_ready=True)
        self.assertIsNone(missing["monthly_savings_cents"])
        self.assertIn("benefit_build_loaded_rate", missing["missing_fields"])

    def test_negative_and_fractional_contributions_are_preserved(self):
        base = evidence()
        base["history"][1]["build"]["jobs"] += 1
        worse = metrics(280, 601, Fraction(3, 2), Fraction(0))
        computed = derive_benefits(base, self.base, worse, matched_evidence_ready=True)
        self.assertEqual(computed["by_workflow"]["build"]["time_value_cents"], Fraction(-121, 9))
        self.assertEqual(computed["by_workflow"]["stocked"]["avoided_correction_cents"], -1200)
        self.assertEqual(computed["monthly_savings_cents"], 14800 - Fraction(121, 9))

    def test_scorecard_does_not_double_count_verified_aggregate_savings(self):
        data = example_with_rounds()
        data["benefit_evidence"] = evidence()
        with self.assertRaisesRegex(ValueError, "not both"):
            evaluate(data)
        del data["costs"]["labor_saved_cents"], data["costs"]["errors_saved_cents"]
        result = evaluate(data)
        self.assertEqual(result["financials"]["monthly_savings_cents"],
                         result["benefit_evidence_result"]["monthly_savings_cents"])
        data["comparable_evidence"] = False
        result = evaluate(data)
        self.assertIsNone(result["financials"]["monthly_savings_cents"])
        self.assertIn("benefit_matched_workload", result["financials"]["missing_fields"])

    def observed_benefit_data(self):
        data = example_with_rounds()
        data["source"] = "observed"
        data["benefit_evidence"] = evidence()
        del data["costs"]["labor_saved_cents"], data["costs"]["errors_saved_cents"]
        return data

    def test_observed_history_cannot_use_a_different_switch_month(self):
        data = self.observed_benefit_data()
        data["operational_cutover"] = {"at": "2026-06-15T00:30:00+03:00", "verified": True}
        benefit = data["benefit_evidence"]
        benefit["switch_date"] = "2026-07-15"
        for row, month in zip(benefit["history"], ("2026-04", "2026-05", "2026-06")):
            row["month"] = month
        result = evaluate(data)
        self.assertIsNone(result["financials"]["monthly_savings_cents"])
        self.assertIn("benefit_cutover_conflict", result["financials"]["missing_fields"])
        self.assertNotIn("2026-07-15", str(result))
        self.assertNotIn(data["operational_cutover"]["at"], str(result))

    def test_observed_cutover_uses_the_warehouse_date_and_allows_a_logging_gap(self):
        data = self.observed_benefit_data()
        self.assertIn("benefit_cutover_unverified", evaluate(data)["financials"]["missing_fields"])
        data["operational_cutover"] = {"at": "2026-06-15T00:30:00+03:00", "verified": False}
        self.assertIsNone(evaluate(data)["financials"]["monthly_savings_cents"])
        data["operational_cutover"]["verified"] = True
        result = evaluate(data)
        self.assertIsNotNone(result["financials"]["monthly_savings_cents"])
        data["operational_cutover"]["at"] = "2026-06-15T08:00:00+03:00"
        self.assertIn("benefit_cutover_conflict", evaluate(data)["financials"]["missing_fields"])

    def test_cutover_precedes_baseline_end_but_does_not_block_reviewed_aggregates(self):
        data = self.observed_benefit_data()
        data["benefit_evidence"]["switch_date"] = "2026-06-05"
        data["operational_cutover"] = {"at": "2026-06-05T08:00:00+03:00", "verified": True}
        self.assertIn("benefit_cutover_conflict", evaluate(data)["financials"]["missing_fields"])
        del data["benefit_evidence"], data["operational_cutover"]
        data["costs"].update(labor_saved_cents=12000, errors_saved_cents=2700)
        self.assertEqual(evaluate(data)["financials"]["monthly_savings_cents"], 14700)

    def test_fresh_corrective_weeks_keep_the_original_benefit_cutover(self):
        from datetime import datetime, timedelta, timezone

        data = self.observed_benefit_data()
        data["operational_cutover"] = {"at": "2026-06-15T00:30:00+03:00", "verified": True}
        data["extension_used"] = True
        cutoff = datetime(2026, 7, 13, tzinfo=timezone.utc)
        data["pilot"].update(weeks=6, comparison_weeks=2, comparison_started_at=cutoff.isoformat())
        for index, row in enumerate(data["pilot"]["register"]):
            row["week"] = 1 + index % 2
            row["started_at"] = (cutoff + timedelta(weeks=row["week"] - 1, minutes=index)).isoformat()
        self.assertIsNotNone(evaluate(data)["financials"]["monthly_savings_cents"])
        data["benefit_evidence"]["switch_date"] = "2026-07-13"
        self.assertIn("benefit_cutover_conflict", evaluate(data)["financials"]["missing_fields"])
