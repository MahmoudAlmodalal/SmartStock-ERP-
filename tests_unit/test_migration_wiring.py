"""SS-20 (#56) migration wiring: fail-closed config, strict evidence rows."""

import unittest
import uuid
from decimal import Decimal

from smartstock.migration_validation import RELEASE_CRITERIA
from smartstock.migration_wiring import (
    E2E_JOURNEYS,
    MigrationWiringError,
    commercial_acceptance_preview,
    cutover_readiness_preview,
    e2e_suite_preview,
    export_fingerprint,
    opening_reconciliation_preview,
    rehearsal_preview,
    release_gate_preview,
)

CANDIDATE = "64bc0c4"
CONFIG = {
    "smartstock_migration_operators": ["ops-1"],
    "smartstock_migration_rehearsal_sites": ["rehearsal.example"],
    "smartstock_migration_candidate_revision": CANDIDATE,
}
OP, SITE = "ops-1", "rehearsal.example"


def export():
    c1, w1, o1, product, shelf = (str(uuid.uuid4()) for _ in range(5))
    return {
        "users": [{"id": o1, "email": "owner@example.test"}],
        "companies": [{"id": c1, "name": "Synthetic A", "abbr": "SYA"}],
        "memberships": [{"company_id": c1, "user_id": o1,
                         "role": "Owner", "active": True}],
        "products": [{"id": product, "company_id": c1, "sku": "RAM-001",
                      "name": "RAM", "unit": "pcs"}],
        "warehouses": [{"id": w1, "company_id": c1, "name": "Hall 1"}],
        "locations": [{"id": shelf, "company_id": c1,
                       "warehouse_id": w1, "code": "40-10-2"}],
        "opening_stock": [{"company_id": c1, "product_id": product,
                           "location_id": shelf, "quantity": 3,
                           "valuation_rate": "21.25"}],
    }


def opening(quantity=3, rate="21.25", location="l1"):
    return {"company_id": "c1", "product_id": "p1", "location_id": location,
            "quantity": quantity, "valuation_rate": rate}


def evidence_rows(ids, revision=CANDIDATE, status="passed"):
    return [{"id": i, "status": status, "evidence": f"evidence/{i}",
             "candidate_revision": revision} for i in ids]


class AuthorizationTest(unittest.TestCase):
    def test_unconfigured_config_refuses_everyone(self):
        with self.assertRaises(MigrationWiringError):
            rehearsal_preview({}, OP, SITE, export(), outbound_disabled=True)

    def test_unknown_operator_and_non_rehearsal_site_refused(self):
        with self.assertRaises(MigrationWiringError):
            rehearsal_preview(CONFIG, "ops-2", SITE, export(),
                              outbound_disabled=True)
        with self.assertRaises(MigrationWiringError):
            rehearsal_preview(CONFIG, OP, "prod.example", export(),
                              outbound_disabled=True)

    def test_missing_candidate_revision_refused(self):
        config = {k: v for k, v in CONFIG.items()
                  if "candidate" not in k}
        with self.assertRaises(MigrationWiringError):
            rehearsal_preview(config, OP, SITE, export(),
                              outbound_disabled=True)

    def test_outbound_must_be_explicitly_disabled(self):
        with self.assertRaises(MigrationWiringError):
            rehearsal_preview(CONFIG, OP, SITE, export(),
                              outbound_disabled=False)


class RehearsalTest(unittest.TestCase):
    def test_clean_export_preview_with_import_order(self):
        result = rehearsal_preview(CONFIG, OP, SITE, export(),
                                   outbound_disabled=True,
                                   require_opening_stock=True)
        self.assertTrue(result["ok"], result["errors"])
        self.assertEqual(result["import_order"][0], "users")
        self.assertEqual(result["import_order"][-1], "opening_stock")
        self.assertEqual(len(result["fingerprint"]), 64)

    def test_fingerprint_stable_and_sensitive(self):
        data = export()
        self.assertEqual(export_fingerprint(data), export_fingerprint(dict(data)))
        changed = export()
        self.assertNotEqual(export_fingerprint(data),
                            export_fingerprint(changed))

    def test_invalid_export_reported_not_raised(self):
        result = rehearsal_preview(CONFIG, OP, SITE, {},
                                   outbound_disabled=True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_counts"], {"no_companies": 1})


class OpeningPreviewTest(unittest.TestCase):
    def test_exact_readback_and_balances_pass(self):
        result = opening_reconciliation_preview(
            CONFIG, OP, SITE, [opening()], [opening()],
            observed_balances={"c1": "63.75"})
        self.assertTrue(result["ok"])
        self.assertTrue(result["balances_ok"])

    def test_shelf_swap_fails_despite_equal_totals(self):
        result = opening_reconciliation_preview(
            CONFIG, OP, SITE,
            [opening(quantity=3, location="l1"),
             opening(quantity=1, location="l2")],
            [opening(quantity=1, location="l1"),
             opening(quantity=3, location="l2")])
        self.assertFalse(result["ok"])

    def test_balance_mismatch_fails(self):
        result = opening_reconciliation_preview(
            CONFIG, OP, SITE, [opening()], [opening()],
            observed_balances={"c1": "63.74"})
        self.assertFalse(result["ok"])
        self.assertFalse(result["balances_ok"])


class E2eSuiteTest(unittest.TestCase):
    def test_all_thirty_passed_with_evidence_ready(self):
        result = e2e_suite_preview(CONFIG, OP, SITE,
                                   evidence_rows(E2E_JOURNEYS))
        self.assertTrue(result["ready"], result["blockers"])
        self.assertEqual(len(result["passed"]), 30)

    def test_missing_and_wrong_revision_block(self):
        rows = evidence_rows(E2E_JOURNEYS[:-1])
        rows[0]["candidate_revision"] = "deadbee"
        result = e2e_suite_preview(CONFIG, OP, SITE, rows)
        self.assertFalse(result["ready"])
        reasons = {b[2] for b in result["blockers"]}
        self.assertIn("journey_missing", reasons)
        self.assertIn("wrong_candidate_revision", reasons)

    def test_unknown_journey_and_duplicate_rows_block(self):
        rows = evidence_rows(E2E_JOURNEYS) + evidence_rows(["E2E-099"])
        result = e2e_suite_preview(CONFIG, OP, SITE, rows)
        self.assertFalse(result["ready"])
        with self.assertRaises(MigrationWiringError):
            e2e_suite_preview(CONFIG, OP, SITE,
                              evidence_rows(["E2E-001", "E2E-001"]))


class ReleaseGatePreviewTest(unittest.TestCase):
    def _gate(self, rows, data=None, observed=None):
        return release_gate_preview(
            CONFIG, OP, SITE, rows, export() if data is None else data,
            [opening()], [opening()] if observed is None else observed,
            observed_balances={"c1": "63.75"})

    def test_all_criteria_passed_ready_but_never_authorises(self):
        result = self._gate(evidence_rows(RELEASE_CRITERIA))
        self.assertTrue(result["ready"], result["blockers"])
        self.assertFalse(result["authorises_launch"])

    def test_claimed_migration_pass_overridden_by_real_failure(self):
        result = self._gate(evidence_rows(RELEASE_CRITERIA), data={})
        self.assertFalse(result["ready"])
        self.assertEqual(result["statuses"]["migration_validation"], "failed")

    def test_other_candidate_evidence_dropped(self):
        result = self._gate(evidence_rows(RELEASE_CRITERIA,
                                          revision="deadbee"))
        self.assertFalse(result["ready"])


class CommercialTest(unittest.TestCase):
    def _metrics(self, **overrides):
        metrics = {
            "baseline_weeks": 2, "evaluation_weeks": 4,
            "stocked_orders": 120, "builds": 12,
            "baseline_median_pick_seconds": "100",
            "evaluation_median_pick_seconds": "65",
            "baseline_error_rate": "0.02", "evaluation_error_rate": "0.02",
            "baseline_inventory_variance": "0.01",
            "evaluation_inventory_variance": "0.005",
            "monthly_savings_cents": 30000,
            "monthly_subscription_cents": 10000,
        }
        metrics.update(overrides)
        return metrics

    def test_targets_met(self):
        result = commercial_acceptance_preview(CONFIG, OP, SITE,
                                               self._metrics())
        self.assertTrue(result["ready"], result["blockers"])
        self.assertEqual(result["picking_improvement"], Decimal("0.35"))

    def test_short_evaluation_and_worse_errors_block(self):
        result = commercial_acceptance_preview(
            CONFIG, OP, SITE,
            self._metrics(evaluation_weeks=3, evaluation_error_rate="0.03",
                          monthly_savings_cents=29999))
        self.assertFalse(result["ready"])
        self.assertIn("four_evaluation_weeks", result["blockers"])
        self.assertIn("errors_not_worse", result["blockers"])
        self.assertIn("savings_3x_subscription", result["blockers"])

    def test_float_metrics_refused(self):
        with self.assertRaises(MigrationWiringError):
            commercial_acceptance_preview(
                CONFIG, OP, SITE,
                self._metrics(baseline_median_pick_seconds=100.0))


class CutoverTest(unittest.TestCase):
    def _plan(self, **overrides):
        plan = {
            "source_export_approved": True,
            "source_backup_verified": True,
            "rollback_rehearsed": True,
            "outbound_disabled": True,
            "approvals": {"engineering": "eng-1", "operational": "ops-1",
                          "financial": "fin-1", "commercial": "com-1"},
        }
        plan.update(overrides)
        return plan

    def test_ready_plan_never_starts_production(self):
        result = cutover_readiness_preview(CONFIG, OP, SITE, self._plan())
        self.assertTrue(result["ready"], result["blockers"])
        self.assertFalse(result["starts_production_writes"])

    def test_same_approver_twice_blocks(self):
        plan = self._plan()
        plan["approvals"]["commercial"] = "eng-1"
        result = cutover_readiness_preview(CONFIG, OP, SITE, plan)
        self.assertIn("approvals_not_separate", result["blockers"])

    def test_unverified_backup_and_missing_approval_block(self):
        plan = self._plan(source_backup_verified=False)
        del plan["approvals"]["financial"]
        result = cutover_readiness_preview(CONFIG, OP, SITE, plan)
        self.assertIn("source_backup_not_verified", result["blockers"])
        self.assertIn("financial_approval_missing", result["blockers"])


if __name__ == "__main__":
    unittest.main()
