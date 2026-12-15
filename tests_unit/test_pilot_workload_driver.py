import json
import subprocess
import unittest
from unittest.mock import Mock

from smartstock.pilot_workload_driver import run_segment


SITE = "fixture-perf-large-a.smartstock.localhost"
DAY = "2026-12-15"


class TestPilotWorkloadDriver(unittest.TestCase):
    def test_plan_only_never_touches_the_fixture_and_phases_have_fixed_order(self):
        run = Mock()
        first = run_segment(SITE, DAY, 0, 2, run=run)
        self.assertEqual(first["steps"], ["smartstock.pilot_workload_catalog.seed_catalog"] * 2)
        self.assertEqual(first["total_steps"], 328)
        edge = run_segment(SITE, DAY, 49, 2, run=run)
        self.assertEqual(edge["steps"], ["smartstock.pilot_workload_catalog.seed_catalog",
                                         "smartstock.pilot_workload_posting.post_batch"])
        final = run_segment(SITE, DAY, 324, 10, run=run)
        self.assertEqual(final["steps"], ["smartstock.pilot_workload_posting.post_batch",
                                          "smartstock.pilot_workload_orders.seed_orders",
                                          "smartstock.pilot_workload_reconcile.reconcile",
                                          "smartstock.pilot_workload_fixture.require_complete"])
        self.assertEqual(final["next_offset"], 328)
        run.assert_not_called()

    def test_guard_is_always_first_and_exact_next_batch_is_explicit(self):
        run = Mock()
        result = run_segment(SITE, DAY, 50, 1, apply=True, run=run)
        native = run.call_args_list[1].args[0]
        self.assertIn("smartstock.pilot_workload_driver.check_plan", run.call_args_list[0].args[0])
        self.assertIn(SITE, native)
        self.assertEqual(json.loads(native[-1]), {"order_day": DAY, "batch_index": 0, "batch_size": 100})
        self.assertEqual(result["next_offset"], 51)

    def test_wrong_scope_and_guard_failure_do_not_apply_any_steps(self):
        run = Mock(side_effect=subprocess.CalledProcessError(1, "guard"))
        with self.assertRaises(ValueError):
            run_segment("retailer.example", DAY, 0, 1, apply=True, run=run)
        run.assert_not_called()
        with self.assertRaises(subprocess.CalledProcessError):
            run_segment(SITE, DAY, 0, 1, apply=True, run=run)
        run.assert_called_once()
