import sys
import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

from smartstock.pilot_width_100_fixture import verify
from smartstock.pilot_workload_driver import _steps

DAY = "2026-12-15"
SITE = "fixture-perf-ci-a.smartstock.localhost"
PREFIX = "smartstock.pilot_width_100_fixture."


class TestNativeWidth100Smoke(unittest.TestCase):
    def test_smoke_offsets_use_the_first_catalog_opening_and_transfer(self):
        steps = _steps(DAY)
        self.assertEqual(steps[0].kwargs, {"start": 0, "count": 100})
        for offset, index in ((50, 0), (100, 50)):
            self.assertEqual(steps[offset].method, "smartstock.pilot_workload_posting.post_batch")
            self.assertEqual(steps[offset].kwargs, {"order_day": DAY, "batch_index": index, "batch_size": 100})

    def test_exact_signature_requires_both_native_vouchers_and_shelf_proof(self):
        db = Mock()
        frappe = Row(local=Row(site=SITE), conf={"allow_tests": 1, "smartstock_perf_fixture": 1}, db=db)
        expected = {"synthetic_stock_vouchers": 2, "synthetic_native_ledger_rows": 300,
                    "ending_shelf_balances_verified": True}
        with (patch.dict(sys.modules, {"frappe": frappe}),
              patch(PREFIX + "_lock_fixture_company", return_value="Fixture Company A"),
              patch(PREFIX + "_seal_plan") as seal,
              patch(PREFIX + "_verify_plan", return_value=expected) as native,
              patch("builtins.print") as output):
            verify(DAY)
            seal.assert_called_with(frappe, "Fixture Company A", DAY, 100, require_existing=True)
            _, _, batches, skus, ending = native.call_args.args
            self.assertEqual(len(skus), ending)
            self.assertEqual([len(b.skus) for b in batches], [100, 100])
            self.assertIsNone(batches[0].source)
            self.assertEqual(batches[1].source, batches[0].destination)
            self.assertIn("300 ledger rows", output.call_args.args[0])
            native.return_value = {**expected, "synthetic_native_ledger_rows": 301}
            with self.assertRaisesRegex(ValueError, "100 opening rows"):
                verify(DAY)
        self.assertEqual(db.rollback.call_count, 2)
        db.commit.assert_not_called()
