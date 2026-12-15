from copy import deepcopy
from fractions import Fraction
import unittest

from smartstock.pilot import evaluate, example_with_rounds
from smartstock.pilot_counts import compare_count_cycles


def count_scope(label, location, baseline, pilot, rate=3):
    def period(prefix, values):
        refs = [f"{label}-{prefix}{i}" for i in range(len(values))]
        return {"scheduled": refs, "rounds": [
            {"ref": ref, "counts": [{"sku": "A", "location": location, "difference": difference}]}
            for ref, difference in zip(refs, values)
        ]}
    return {
        "scope": label, "fixed_rates": [{"sku": "A", "location": location, "rate_cents": rate}],
        "baseline": period("B", baseline), "pilot": period("P", pilot),
    }


class TestPilotCountCycles(unittest.TestCase):
    def test_average_then_sum_rotating_scopes_without_netting_or_rounding(self):
        scopes = [count_scope("north", "N", [-1, 2], [1, -2, 1, 1]),
                  count_scope("south", "S", [-2], [1, 2], 5)]
        result, coverage = compare_count_cycles(scopes)
        self.assertEqual(result, {"baseline": Fraction(29, 2), "pilot": Fraction(45, 4)})
        self.assertEqual(coverage[0]["pilot"], {"scheduled": 4, "complete": 4})
        self.assertEqual(coverage[1]["baseline"], {"scheduled": 1, "complete": 1})

    def test_missing_round_row_rate_or_verified_difference_is_pending(self):
        for missing in ("round", "row", "rate", "difference"):
            with self.subTest(missing=missing):
                scope = count_scope("north", "N", [2], [1, 1])
                if missing == "round":
                    scope["pilot"]["rounds"].pop()
                elif missing == "row":
                    scope["pilot"]["rounds"][0]["counts"].clear()
                elif missing == "rate":
                    del scope["fixed_rates"][0]["rate_cents"]
                else:
                    scope["pilot"]["rounds"][0]["counts"][0]["difference"] = None
                result, coverage = compare_count_cycles([scope])
                self.assertIsNone(result)
                self.assertLess(coverage[0]["pilot"]["complete"], coverage[0]["pilot"]["scheduled"])

    def test_round_identity_and_frozen_pairs_are_exact(self):
        base = count_scope("north", "N", [1], [1])
        for corrupt in ("round", "pair", "new_shelf", "reused_round", "extra_scope"):
            with self.subTest(corrupt=corrupt):
                scope = deepcopy(base)
                scopes = [scope]
                pilot = scope["pilot"]
                if corrupt == "round":
                    pilot["rounds"].append(deepcopy(pilot["rounds"][0]))
                elif corrupt == "pair":
                    pilot["rounds"][0]["counts"].extend(deepcopy(pilot["rounds"][0]["counts"]))
                elif corrupt == "new_shelf":
                    pilot["rounds"][0]["counts"][0]["location"] = "X"
                elif corrupt == "reused_round":
                    pilot["scheduled"][0] = scope["baseline"]["scheduled"][0]
                    pilot["rounds"][0]["ref"] = pilot["scheduled"][0]
                else:
                    scopes.append(count_scope("different name", "N", [1], [1]))
                with self.assertRaises(ValueError):
                    compare_count_cycles(scopes)

    def test_complete_cycles_gate_observed_purchase_or_extension(self):
        data = example_with_rounds()
        for row in data["pilot"]["register"]:
            row["seconds"] = 430 if row["workflow"] == "stocked" else 570
        data["source"] = "observed"
        del data["count_cycles"]
        self.assertEqual(evaluate(data)["recommendation"], "collect_evidence")
        scope = count_scope("north", "N", [0, 0], [0, 0, 0, 0])
        data["count_cycles"] = [scope]
        self.assertEqual(evaluate(data)["recommendation"], "extend_two_weeks")
        scope["pilot"]["rounds"][0]["counts"][0]["difference"] = -1
        self.assertEqual(evaluate(data)["failed_checks"], ["inventory_accuracy"])
        self.assertEqual(evaluate(data)["recommendation"], "reject")
        scope["pilot"]["rounds"].pop()
        self.assertEqual(evaluate(data)["recommendation"], "collect_evidence")
