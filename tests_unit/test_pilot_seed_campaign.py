import subprocess
import unittest
from unittest.mock import Mock

from smartstock.pilot_seed_campaign import campaign

SITE = "fixture-perf-ci-a.smartstock.localhost"
DAY = "2026-12-15"


class TestPilotSeedCampaign(unittest.TestCase):
    def test_preview_or_invalid_budget_does_not_spawn_bench(self):
        execute = Mock()
        self.assertEqual(campaign(SITE, DAY, 0, 60, run=execute)["total_steps"], 328)
        for site, limit, offset in ((SITE, 59, 0), (SITE, 2401, 0), (SITE, 600, 328), ("production.example", 60, 0)):
            with self.assertRaises(ValueError):
                campaign(site, DAY, offset, limit, apply=True, run=execute)
        execute.assert_not_called()

    def test_campaign_finishes_only_after_last_verified_operation(self):
        execute = Mock()
        result = campaign(SITE, DAY, 326, 60, apply=True, now=lambda: 0, run=execute)
        self.assertEqual(result, {"mode": "synthetic_seed_completed", "confirmed_steps": 328,
                                  "provisioning_seconds": 0, "performance_measured": False})
        self.assertEqual(execute.call_count, 3)  # Pinned plan, stock reconciliation and snapshot.
        self.assertTrue(all(call.kwargs["timeout"] == 60 for call in execute.call_args_list))
        names = [call.args[0][-3] for call in execute.call_args_list]
        self.assertEqual(names[-2:], ["smartstock.pilot_workload_reconcile.reconcile",
                                      "smartstock.pilot_workload_fixture.require_complete"])

    def test_lost_acknowledgement_does_not_advance_checkpoint(self):
        for failure, mode in ((subprocess.TimeoutExpired("fixture", 60), "budget_exhausted"),
                              (subprocess.CalledProcessError(2, "fixture"), "step_failed")):
            execute = Mock(side_effect=[None, None, failure])
            outcome = campaign(SITE, DAY, 50, 60, apply=True, now=lambda: 0, run=execute)
            self.assertEqual(outcome, {"mode": mode, "safe_retry_offset": 50, "total_steps": 328})
            self.assertEqual(execute.call_count, 3)

    def test_final_count_guard_never_calls_a_missing_fixture_complete(self):
        from unittest.mock import patch
        from smartstock.pilot_workload_fixture import require_complete

        with patch("smartstock.pilot_workload_fixture.snapshot", return_value={"below_minimum": ["warehouses"]}):
            with self.assertRaisesRegex(ValueError, "missing required workload"):
                require_complete(DAY)
        with patch("smartstock.pilot_workload_fixture.snapshot", return_value={"below_minimum": []}):
            self.assertEqual(require_complete(DAY), {"below_minimum": []})

    def test_phase_stop_truncates_a_segment_and_does_not_claim_full_seed(self):
        execute = Mock()
        result = campaign(SITE, DAY, 48, 60, stop_offset=50, apply=True, now=lambda: 0, run=execute)
        self.assertEqual(result["mode"], "synthetic_seed_phase_completed")
        self.assertEqual(result["next_offset"], 50)
        self.assertEqual(result["total_steps"], 328)
        self.assertEqual(execute.call_count, 3)
        methods = [call.args[0][-3] for call in execute.call_args_list]
        self.assertEqual(methods[-2:], ["smartstock.pilot_workload_catalog.seed_catalog"] * 2)
        for stop in (0, 48, 329, False):
            with self.assertRaisesRegex(ValueError, "stop offset"):
                campaign(SITE, DAY, 48, 60, stop_offset=stop)

    def test_visible_ci_phase_boundaries_follow_the_canonical_manifest(self):
        from smartstock.pilot_workload_driver import _steps

        methods = [step.method for step in _steps(DAY)]
        self.assertEqual(methods[:50], ["smartstock.pilot_workload_catalog.seed_catalog"] * 50)
        self.assertEqual(methods[50:325], ["smartstock.pilot_workload_posting.post_batch"] * 275)
        self.assertEqual(methods[325:], ["smartstock.pilot_workload_orders.seed_orders",
                                        "smartstock.pilot_workload_reconcile.reconcile",
                                        "smartstock.pilot_workload_fixture.require_complete"])

    def test_read_smoke_postcheck_rejects_changed_aggregate_even_when_minimum_met(self):
        import sys
        from unittest.mock import patch
        from smartstock.pilot_seed_campaign import verify_after_reads

        fake = Mock()
        expected = {"skus": 5001, "orders_per_day": 100, "historical_movements": 50_000,
                    "warehouses": 2, "companies": 2}
        with (patch.dict(sys.modules, {"frappe": fake}),
              patch("smartstock.pilot_workload_reconcile.reconcile") as reconcile,
              patch("smartstock.pilot_workload_orders._verify_seeded_orders") as verify_orders,
              patch("smartstock.pilot_workload_fixture.require_complete",
                    return_value={"workload_counts": {**expected, "historical_movements": 50_001}})):
            with self.assertRaisesRegex(ValueError, "totals changed"):
                verify_after_reads(DAY)
        reconcile.assert_called_once_with(DAY)
        verify_orders.assert_called_once()
        fake.db.rollback.assert_called_once()
        fake.db.commit.assert_not_called()
