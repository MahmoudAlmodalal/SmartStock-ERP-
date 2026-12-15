import unittest
from fractions import Fraction

from smartstock.pilot import evaluate, example, example_with_rounds


class PilotTests(unittest.TestCase):
    def setUp(self):
        self.data = example()

    def passing_speed(self, data=None):
        data = self.data if data is None else data
        for row in data["pilot"]["orders"]:
            if row["workflow"] == "build":
                row["seconds"] = 588
        return data

    def test_synthetic_stocked_and_pc_orders(self):
        result = evaluate(self.data)
        self.assertEqual(result["pilot"]["orders"], {"stocked": 100, "build": 10, "all": 110})
        self.assertEqual(result["pilot"]["median_seconds"], {"stocked": 420, "build": 660})
        self.assertEqual(result["pilot"]["accuracy_by_workflow"]["stocked"]["errors_per_100"], Fraction(100, 500))
        self.assertEqual(result["pilot"]["accuracy_by_workflow"]["build"]["errors_per_100"], Fraction(100, 80))
        self.assertEqual(result["reduction_percent"]["picking"], Fraction(150, 7))
        self.assertEqual(result["reduction_percent"]["picking_by_workflow"], {"stocked": 30, "build": Fraction(150, 7)})
        self.assertEqual(result["recommendation"], "reject")
        self.assertEqual(result["commercial_outcome"], "rehearsal_only")

    def test_exact_speed_bounds_and_single_extension(self):
        for seconds, initial, retest in (
            (420, "eligible", "eligible"),
            (421, "extend_two_weeks", "reject"),
            (450, "extend_two_weeks", "reject"),
            (451, "reject", "reject"),
        ):
            with self.subTest(seconds=seconds):
                data = self.passing_speed(example())
                for row in data["pilot"]["orders"]:
                    if row["workflow"] == "stocked":
                        row["seconds"] = seconds
                self.assertEqual(evaluate(data)["recommendation"], initial)
                data["extension_used"] = True
                self.assertEqual(evaluate(data)["recommendation"], "collect_evidence")
                data["pilot"]["weeks"] = 6
                self.assertEqual(evaluate(data)["recommendation"], retest)

    def test_missing_evidence_cannot_pass(self):
        for name, value in (("baseline", 1), ("pilot", 3)):
            data = example()
            data[name]["weeks"] = value
            self.assertEqual(evaluate(data)["recommendation"], "collect_evidence")
        for phase, index in (("baseline", None), ("baseline", 0), ("baseline", -1), ("pilot", 0), ("pilot", -1)):
            data = example()
            orders = data[phase]["orders"]
            if index is None:
                orders.clear()
            else:
                orders.pop(index)
            self.assertIn("order_sample", evaluate(data)["missing_evidence"])
        self.data["checks"]["finance_reconciled"] = None
        self.data["comparable_evidence"] = False
        self.assertEqual(evaluate(self.data)["recommendation"], "collect_evidence")

    def test_extension_requires_all_other_gates(self):
        for check in self.data["checks"]:
            data = example()
            for row in data["pilot"]["orders"]:
                row["seconds"] = 450 if row["workflow"] == "stocked" else 613
            data["checks"][check] = False
            self.assertEqual(evaluate(data)["recommendation"], "reject")

    def test_conservative_workflow_improvement_and_known_regression(self):
        for row in self.data["baseline"]["orders"]:
            row["seconds"] = 1000
        for row in self.data["pilot"]["orders"]:
            row["seconds"] = 660 if row["workflow"] == "stocked" else 730
        result = evaluate(self.data)
        self.assertEqual(result["reduction_percent"]["picking_by_workflow"], {"stocked": 34, "build": 27})
        self.assertEqual(result["recommendation"], "extend_two_weeks")
        self.data["counts"] = []
        self.assertEqual(evaluate(self.data)["recommendation"], "collect_evidence")
        first_build = next(row for row in self.data["pilot"]["orders"] if row["workflow"] == "build")
        first_build["corrected"] = 3
        self.data["pilot"]["orders"][0]["corrected"] = 0
        self.data["checks"]["finance_reconciled"] = None
        result = evaluate(self.data)
        def pooled_rate(phase):
            metrics = result[phase]["accuracy_by_workflow"].values()
            return Fraction(sum(row["corrected_lines"] for row in metrics),
                            sum(row["confirmed_lines"] for row in metrics))
        self.assertLess(pooled_rate("pilot"), pooled_rate("baseline"))
        self.assertEqual(result["accuracy_regressions_by_workflow"], ["build"])
        self.assertIn("picking_accuracy", result["failed_checks"])
        self.assertEqual(result["recommendation"], "reject")

    def test_zero_baseline_and_deterioration(self):
        self.passing_speed()
        for phase in ("baseline", "pilot"):
            for row in self.data[phase]["orders"]:
                row["corrected"] = 0
            self.data["counts"][0][phase + "_difference"] = 0
        result = evaluate(self.data)
        self.assertEqual(result["targets_met"], {"errors": None, "variance": None})
        self.assertEqual(result["recommendation"], "eligible")
        self.data["pilot"]["orders"][0]["corrected"] = 1
        self.data["counts"][0]["pilot_difference"] = -1
        result = evaluate(self.data)
        self.assertEqual(result["failed_checks"], ["picking_accuracy", "inventory_accuracy"])
        self.assertEqual(result["recommendation"], "reject")

    def test_target_shortfall_allowed_and_count_signs_do_not_cancel(self):
        self.passing_speed()
        self.data["counts"].append({**self.data["counts"][0], "location": "A2",
                                    "baseline_difference": 1, "pilot_difference": -2})
        self.data["pilot"]["orders"][0]["corrected"] = 2
        result = evaluate(self.data)
        self.assertEqual(result["variance_cents"], {"baseline": 18000, "pilot": 18000})
        self.assertEqual(result["targets_met"], {"errors": False, "variance": False})
        self.assertEqual(result["recommendation"], "eligible")

    def test_seats_credit_and_payback_limit(self):
        self.passing_speed()
        costs = self.data["costs"]
        costs["extra_seats_cents"] = 500
        self.assertIn("monthly_savings", evaluate(self.data)["failed_checks"])
        costs.update(labor_saved_cents=13500, onboarding_cents=14900, hardware_cents=49900)
        result = evaluate(self.data)
        self.assertEqual(result["financials"]["payback_months"], 6)
        self.assertEqual(result["financials"]["year_one_cost_cents"], 129600)
        self.assertEqual(result["financials"]["year_one_roi_percent"], 50)
        self.assertEqual(result["recommendation"], "eligible")
        costs["hardware_cents"] += 1
        self.assertIn("setup_payback", evaluate(self.data)["failed_checks"])
        costs["labor_saved_cents"] = 0
        self.assertIsNone(evaluate(self.data)["financials"]["payback_months"])

    def finance_protocol_example(self):
        data = example_with_rounds()
        data["source"] = "observed"
        for row in data["pilot"]["register"]:
            if row["workflow"] == "build":
                row["seconds"] = 588
        data["costs"].update(subscription_cents=4900, extra_seats_cents=1500, labor_saved_cents=18400,
                             errors_saved_cents=800, onboarding_cents=0, hardware_cents=76800,
                             pilot_fee_cents=6400, credit_cents=6400, other_monthly_cents=0)
        return data

    def test_finance_protocol_counts_remaining_fee_and_incremental_recurring_costs(self):
        for changes, payback, yearly_cost, decision in (
            ({}, Fraction(6), 153600, "eligible"),
            ({"other_monthly_cents": 100}, Fraction(768, 127), 154800, "reject"),
            ({"credit_cents": 6300}, Fraction(769, 128), 153700, "reject"),
        ):
            with self.subTest(changes=changes):
                data = self.finance_protocol_example()
                data["costs"].update(changes)
                checked = evaluate(data)
                money = checked["financials"]
                self.assertEqual(money["monthly_subscription_cents"], 6400)
                self.assertEqual(money["payback_months"], payback)
                self.assertEqual(money["year_one_cost_cents"], yearly_cost)
                self.assertEqual(money["year_one_net_cents"], 230400 - yearly_cost)
                self.assertEqual(money["year_one_roi_percent"], Fraction(100 * (230400 - yearly_cost), yearly_cost))
                self.assertNotIn("monthly_savings", checked["failed_checks"])
                self.assertEqual(checked["recommendation"], decision)

    def test_observed_costs_missing_are_pending_but_known_failures_still_stand(self):
        data = self.finance_protocol_example()
        del data["costs"]["other_monthly_cents"]
        result = evaluate(data)
        self.assertEqual(result["recommendation"], "collect_evidence")
        self.assertIn("financial_evidence", result["missing_evidence"])
        self.assertEqual(result["financials"]["missing_fields"], ["other_monthly_cents"])
        self.assertIsNone(result["financials"]["payback_months"])
        data["costs"]["errors_saved_cents"] = 0
        result = evaluate(data)
        self.assertEqual(result["recommendation"], "reject")
        self.assertEqual(result["failed_checks"], ["monthly_savings"])

    def test_zero_upfront_still_requires_positive_net_and_keeps_signed_savings(self):
        data = self.finance_protocol_example()
        data["costs"].update(hardware_cents=0, other_monthly_cents=12800)
        result = evaluate(data)
        self.assertEqual(result["financials"]["upfront_cost_cents"], 0)
        self.assertIsNone(result["financials"]["payback_months"])
        self.assertEqual(result["failed_checks"], ["setup_payback"])
        data["costs"]["other_monthly_cents"] = 12799
        self.assertEqual(evaluate(data)["financials"]["payback_months"], 0)
        data["costs"]["errors_saved_cents"] = -100
        self.assertEqual(evaluate(data)["financials"]["monthly_savings_cents"], 18300)

    def test_paid_retention_is_distinct_from_pilot_payment(self):
        self.passing_speed()
        owner = self.data["owner"]
        owner.update(decision="purchase", continued_days=30, subscription_paid=True)
        self.assertEqual(evaluate(self.data)["commercial_outcome"], "rehearsal_only")
        self.data["source"] = "observed"
        self.assertEqual(evaluate(self.data)["commercial_outcome"], "pending")
        measured = example_with_rounds()
        for row in measured["pilot"]["register"]:
            if row["workflow"] == "build":
                row["seconds"] = 588
        measured.update(source="observed", owner=owner)
        self.assertEqual(evaluate(measured)["commercial_outcome"], "pending")
        from test_pilot_retention import qualifying_retention

        measured["retention_evidence"] = qualifying_retention()
        self.assertEqual(evaluate(measured)["commercial_outcome"], "retained")
        self.assertEqual(evaluate({**measured, "owner": {"decision": "purchase"}})["commercial_outcome"], "retained")
        del measured["retention_evidence"]
        owner["subscription_paid"] = False
        self.assertEqual(evaluate(measured)["commercial_outcome"], "pending")
        owner.update(subscription_paid=True, continued_days=29)
        self.assertEqual(evaluate(measured)["commercial_outcome"], "pending")
        owner["decision"] = "reject"
        self.assertEqual(evaluate(measured)["commercial_outcome"], "declined")

    def test_invalid_measurements(self):
        for field, value in (("corrected", 6), ("lines", 0), ("seconds", 0), ("seconds", True),
                             ("ref", "stocked-1"), ("workflow", "other")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                data = example()
                data["pilot"]["orders"][0][field] = value
                evaluate(data)
        self.data["counts"].append(self.data["counts"][0])
        with self.assertRaisesRegex(ValueError, "Duplicate SKU"):
            evaluate(self.data)
