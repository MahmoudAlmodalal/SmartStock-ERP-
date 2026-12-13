import unittest
from fractions import Fraction

from smartstock.pilot import evaluate, example


class PilotTests(unittest.TestCase):
    def setUp(self):
        self.data = example()

    def test_synthetic_stocked_and_pc_orders(self):
        result = evaluate(self.data)
        self.assertEqual(result["pilot"]["orders"], {"stocked": 100, "build": 10, "all": 110})
        self.assertEqual(result["pilot"]["median_seconds"], {"stocked": 420, "build": 660, "all": 420})
        self.assertEqual(result["pilot"]["errors_per_100"], Fraction(200, 580))
        self.assertEqual(result["reduction_percent"], {"picking": 30, "errors": 50, "variance": 50})
        self.assertEqual(result["recommendation"], "eligible")
        self.assertEqual(result["commercial_outcome"], "rehearsal_only")

    def test_exact_speed_bounds_and_single_extension(self):
        for seconds, initial, retest in (
            (420, "eligible", "eligible"),
            (421, "extend_two_weeks", "reject"),
            (450, "extend_two_weeks", "reject"),
            (451, "reject", "reject"),
        ):
            with self.subTest(seconds=seconds):
                data = example()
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
        for phase, index in (("baseline", None), ("pilot", 0), ("pilot", -1)):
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
                row["seconds"] = 450
            data["checks"][check] = False
            self.assertEqual(evaluate(data)["recommendation"], "reject")

    def test_zero_baseline_and_deterioration(self):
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
        self.data["counts"].append({**self.data["counts"][0], "location": "A2",
                                    "baseline_difference": 1, "pilot_difference": -2})
        self.data["pilot"]["orders"][0]["corrected"] = 3
        result = evaluate(self.data)
        self.assertEqual(result["variance_cents"], {"baseline": 18000, "pilot": 18000})
        self.assertEqual(result["targets_met"], {"errors": False, "variance": False})
        self.assertEqual(result["recommendation"], "eligible")

    def test_seats_credit_and_payback_limit(self):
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

    def test_paid_retention_is_distinct_from_pilot_payment(self):
        owner = self.data["owner"]
        owner.update(decision="purchase", continued_days=30, subscription_paid=True)
        self.assertEqual(evaluate(self.data)["commercial_outcome"], "rehearsal_only")
        self.data["source"] = "observed"
        self.assertEqual(evaluate(self.data)["commercial_outcome"], "retained")
        owner["subscription_paid"] = False
        self.assertEqual(evaluate(self.data)["commercial_outcome"], "pending")
        owner.update(subscription_paid=True, continued_days=29)
        self.assertEqual(evaluate(self.data)["commercial_outcome"], "pending")
        owner["decision"] = "reject"
        self.assertEqual(evaluate(self.data)["commercial_outcome"], "declined")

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
