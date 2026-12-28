"""SS-20 (#56): migration validation, opening reconciliation, release gate."""

import copy
import unittest
import uuid
from decimal import Decimal

import conftest  # noqa: F401

from smartstock.migration_validation import (
    RELEASE_CRITERIA,
    evaluate_release_gate,
    opening_ledgers_match,
    opening_company_balances,
    reconcile_company_balances,
    reconcile_opening_stock,
    release_gate_with_migration,
    validate_migration,
)


def u():
    return str(uuid.uuid4())


def export():
    c1, w1, o1 = u(), u(), u()
    product, shelf = u(), u()
    return {
        "users": [{"id": o1, "email": "owner@example.test"}],
        "companies": [{"id": c1, "name": "Synthetic A", "abbr": "SYA"}],
        "memberships": [{"company_id": c1, "user_id": o1, "role": "Owner", "active": True}],
        "products": [{"id": product, "company_id": c1, "sku": "RAM-001",
                      "name": "RAM", "unit": "pcs"}],
        "warehouses": [{"id": w1, "company_id": c1, "name": "Hall 1"}],
        "locations": [{"id": shelf, "company_id": c1, "warehouse_id": w1, "code": "40-10-2"}],
        "opening_stock": [{"company_id": c1, "product_id": product, "location_id": shelf,
                           "quantity": 3, "valuation_rate": "21.25"}],
    }


def opening(company="c1", product="p1", location="l1", quantity=3, rate="21.25"):
    return {"company_id": company, "product_id": product, "location_id": location,
            "quantity": quantity, "valuation_rate": rate}


def all_passed(**overrides):
    evidence = {criterion: {"status": "passed", "evidence": f"evidence/{criterion}"}
                for criterion in RELEASE_CRITERIA}
    evidence.update(overrides)
    return evidence


class OpeningLedgersTest(unittest.TestCase):
    def setUp(self):
        self.expected = {("ram", "A1"): (3, Decimal("21.25")), ("ssd", "B1"): (2, Decimal("7.10"))}
        self.movements = [
            dict(item_code="ram", warehouse="A1", qty_after_transaction=3, stock_value_difference=63.75),
            dict(item_code="ssd", warehouse="B1", qty_after_transaction=2, stock_value_difference=14.2),
        ]
        self.entries = [
            dict(account="Stock A", debit=63.75, credit=0),
            dict(account="Stock B", debit=14.2, credit=0),
            dict(account="Offset", debit=0, credit=77.95),
        ]

    def matched(self):
        return opening_ledgers_match(self.expected, "Offset", self.movements, self.entries,
                                     {"A1": "Stock A", "B1": "Stock B"})

    def test_debit_must_reconcile_to_each_warehouse_account(self):
        self.entries[0]["account"] = "Stock B"
        self.assertFalse(self.matched())

    def test_exact_native_quantity_value_and_account(self):
        self.assertTrue(self.matched())
        self.movements[0]["warehouse"] = "B1"
        self.assertFalse(self.matched())

    def test_repeated_stock_line_cannot_collapse_into_one(self):
        self.movements.append(self.movements[0].copy())
        self.assertFalse(self.matched())

    def test_matching_total_with_wrong_account_or_wrong_item_values_fails(self):
        self.entries[-1]["account"] = "Unapproved"
        self.assertFalse(self.matched())
        self.entries[-1]["account"] = "Offset"
        self.movements[0]["stock_value_difference"] = 63.76
        self.movements[1]["stock_value_difference"] = 14.19
        self.assertFalse(self.matched())

    def test_unbalanced_or_empty_native_rows_fail(self):
        self.entries[1]["debit"] = 14.19
        self.assertFalse(self.matched())
        self.entries.clear()
        self.assertFalse(self.matched())


class ValidateMigrationTest(unittest.TestCase):
    def test_clean_export_with_opening_stock_passes(self):
        result = validate_migration(export(), require_opening_stock=True)
        self.assertTrue(result.ok, result.errors)
        self.assertEqual(result.opening_stock_rows, 1)
        self.assertEqual(result.record_counts["companies"], 1)
        self.assertIn("opening_stock", result.checksums)
        self.assertEqual(result.warnings, ())

    def test_empty_export_fails_even_though_preflight_alone_passes(self):
        result = validate_migration({})
        self.assertFalse(result.ok)
        self.assertEqual(result.error_counts, {"no_companies": 1})
        self.assertFalse(validate_migration(None).ok)
        self.assertFalse(validate_migration([]).ok)

    def test_opening_stock_required_only_when_asked(self):
        data = export()
        del data["opening_stock"]
        self.assertTrue(validate_migration(data).ok)
        result = validate_migration(data, require_opening_stock=True)
        self.assertEqual(result.error_counts, {"opening_stock_required": 1})

    def test_unknown_section_warns_without_blocking_and_errors_are_counted(self):
        data = export()
        data["metdata"] = {"source": "synthetic"}  # misspelled metadata
        data["memberships"][0]["active"] = False  # owner_count
        data["products"][0]["sku"] = "  "  # bad_sku
        result = validate_migration(data)
        self.assertFalse(result.ok)
        self.assertEqual(result.error_counts, {"bad_sku": 1, "owner_count": 1})
        self.assertEqual([w["code"] for w in result.warnings], ["unknown_section"])
        self.assertEqual(len(result.errors), 2)  # nothing dropped


class OpeningReconciliationTest(unittest.TestCase):
    def test_exact_readback_matches_with_company_totals(self):
        rows = [opening(), opening(product="p2", location="l2", quantity=2, rate="10.00"),
                opening(company="c2", quantity=1, rate="5.50")]
        result = reconcile_opening_stock(rows, copy.deepcopy(rows))
        self.assertTrue(result.ok, result.discrepancies)
        self.assertEqual(result.matched_rows, 3)
        self.assertEqual(result.company_totals["c1"]["expected_value"], Decimal("83.75"))
        self.assertEqual(result.company_totals["c2"]["observed_quantity"], 1)
        self.assertEqual(result.summary()["discrepancies"], {})

    def test_swapped_shelves_fail_despite_equal_totals(self):
        expected = [opening(location="l1", quantity=3), opening(location="l2", quantity=5)]
        observed = [opening(location="l1", quantity=5), opening(location="l2", quantity=3)]
        result = reconcile_opening_stock(expected, observed)
        self.assertFalse(result.ok)
        self.assertEqual(result.summary()["discrepancies"], {"quantity_mismatch": 2})
        self.assertEqual(result.company_totals["c1"]["expected_value"],
                         result.company_totals["c1"]["observed_value"])

    def test_missing_unexpected_and_valuation_mismatch(self):
        expected = [opening(), opening(product="p2", location="l2")]
        observed = [opening(rate="21.26"), opening(product="p3", location="l3")]
        result = reconcile_opening_stock(expected, observed)
        self.assertFalse(result.ok)
        self.assertEqual(result.summary()["discrepancies"],
                         {"missing": 1, "unexpected": 1, "valuation_mismatch": 1})
        mismatch = next(d for d in result.discrepancies if d.kind == "valuation_mismatch")
        self.assertEqual((mismatch.expected_value, mismatch.observed_value),
                         (Decimal("63.75"), Decimal("63.78")))

    def test_duplicates_and_invalid_rows_never_pass(self):
        rows = [opening(), opening()]
        result = reconcile_opening_stock(rows, [opening()])
        self.assertFalse(result.ok)
        self.assertEqual(result.summary()["discrepancies"], {"duplicate_expected": 1})
        for bad in (opening(quantity=0), opening(quantity=True), opening(quantity=1.5),
                    opening(rate="0"), opening(rate=21.25), opening(rate="NaN"),
                    {**opening(), "location_id": ""}, "row"):
            with self.subTest(bad=bad):
                result = reconcile_opening_stock([opening()], [bad])
                self.assertFalse(result.ok)
                self.assertIn("invalid_observed", result.summary()["discrepancies"])
        self.assertFalse(reconcile_opening_stock(None, []).ok)
        self.assertTrue(reconcile_opening_stock([], []).ok)

    def test_rate_spelling_differences_with_equal_value_match(self):
        result = reconcile_opening_stock([opening(rate="21.25")], [opening(rate="21.250")])
        self.assertTrue(result.ok)


class CompanyBalanceTest(unittest.TestCase):
    def test_opening_balances_and_exact_reconciliation(self):
        rows = [opening(), opening(company="c2", quantity=2, rate="10.00")]
        balances = opening_company_balances(rows)
        self.assertEqual(balances, {"c1": Decimal("63.75"), "c2": Decimal("20.00")})
        result = reconcile_company_balances(balances, {"c1": "63.75", "c2": "20.00"})
        self.assertTrue(result.ok)
        self.assertEqual(result.expected_total, Decimal("83.75"))

    def test_moved_value_between_companies_fails_despite_equal_total(self):
        result = reconcile_company_balances(
            {"c1": "63.75", "c2": "20.00"}, {"c1": "20.00", "c2": "63.75"})
        self.assertFalse(result.ok)
        self.assertEqual(result.expected_total, result.observed_total)
        self.assertEqual([d[0] for d in result.discrepancies],
                         ["amount_mismatch", "amount_mismatch"])

    def test_missing_unexpected_sub_cent_and_float_amounts_fail(self):
        result = reconcile_company_balances({"c1": "10.00"}, {"c2": "10.00"})
        self.assertEqual([d[0] for d in result.discrepancies], ["missing", "unexpected"])
        for bad in ("10.001", 10.0, True, "-1.00", "NaN", "1e999"):
            with self.subTest(bad=bad):
                self.assertFalse(reconcile_company_balances({"c1": "10.00"}, {"c1": bad}).ok)
        with self.assertRaises(ValueError):
            opening_company_balances([opening(quantity=0)])


class ReleaseGateTest(unittest.TestCase):
    def test_all_criteria_passed_with_evidence_is_ready(self):
        gate = evaluate_release_gate(all_passed())
        self.assertTrue(gate.ready)
        self.assertEqual(gate.blockers, ())
        self.assertEqual(gate.passed, RELEASE_CRITERIA)

    def test_partial_blocked_failed_and_untested_all_block_in_order(self):
        gate = evaluate_release_gate(all_passed(
            performance={"status": "untested", "evidence": None},
            cashier_fiscal={"status": "blocked", "evidence": "evidence/tse"},
            warehouse_purchasing={"status": "partial", "evidence": "evidence/wh"},
            accounting_tax={"status": "failed", "evidence": "evidence/datev"},
        ))
        self.assertFalse(gate.ready)
        self.assertEqual([b[0] for b in gate.blockers],
                         ["warehouse_purchasing", "cashier_fiscal",
                          "accounting_tax", "performance"])
        self.assertEqual(gate.statuses["cashier_fiscal"], "blocked")

    def test_missing_unknown_and_evidenceless_passes_block(self):
        evidence = all_passed()
        del evidence["commercial_decision"]
        evidence["local_engineering"] = "passed"  # bare claim, no evidence ref
        evidence["security_operations"] = {"status": "passed", "evidence": "  "}
        evidence["fiscal"] = {"status": "passed", "evidence": "evidence/typo"}
        gate = evaluate_release_gate(evidence)
        self.assertFalse(gate.ready)
        reasons = {b[0]: b[2] for b in gate.blockers}
        self.assertEqual(reasons["commercial_decision"], "criterion_missing")
        self.assertEqual(reasons["local_engineering"], "evidence_reference_required")
        self.assertEqual(reasons["security_operations"], "evidence_reference_required")
        self.assertEqual(reasons["fiscal"], "unknown_criterion")
        self.assertFalse(evaluate_release_gate(None).ready)
        self.assertFalse(evaluate_release_gate(
            all_passed(performance={"status": "green", "evidence": "x"})).ready)

    def test_migration_results_override_claimed_passes(self):
        data = export()
        validation = validate_migration(data, require_opening_stock=True)
        opening_result = reconcile_opening_stock(data["opening_stock"], data["opening_stock"])
        balances = reconcile_company_balances(
            opening_company_balances(data["opening_stock"]), {"x": "1.00"})
        # Claimed passes in evidence cannot rescue a failing balance check.
        gate = release_gate_with_migration(all_passed(), validation, opening_result, balances)
        self.assertFalse(gate.ready)
        self.assertEqual(gate.statuses["opening_reconciliation"], "failed")
        self.assertEqual(gate.statuses["migration_validation"], "passed")

        bad_validation = validate_migration({})
        gate = release_gate_with_migration(all_passed(), bad_validation, opening_result)
        self.assertEqual(gate.statuses["migration_validation"], "failed")

        good_balances = reconcile_company_balances(
            opening_company_balances(data["opening_stock"]),
            opening_company_balances(data["opening_stock"]))
        gate = release_gate_with_migration(all_passed(), validation, opening_result, good_balances)
        self.assertTrue(gate.ready, gate.blockers)


if __name__ == "__main__":
    unittest.main()
