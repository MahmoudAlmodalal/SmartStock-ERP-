from collections import Counter
from decimal import Decimal
from types import SimpleNamespace as NS
import json
import unittest
from unittest.mock import Mock, patch

from smartstock.pilot_workload_posting import PLAN_KEY, RECEIPT, TRANSFER, _guard, _native_lines, _seal_plan, _select, _verify


DAY = "2026-12-15"
SITE = "fixture-perf-measure-a.smartstock.localhost"


class TestPilotWorkloadPosting(unittest.TestCase):
    def test_dedicated_scope_requires_both_flags(self):
        _guard(SITE, True, True)
        for site, allow_tests, opt_in in (
            ("fixture-ci-a.smartstock.localhost", True, True), ("retailer.example", True, True),
            (SITE, False, True), (SITE, True, False),
        ):
            with self.assertRaisesRegex(ValueError, "dedicated opted-in"):
                _guard(site, allow_tests, opt_in)

    def test_receipt_and_transfer_lines_expect_exact_native_sides(self):
        receipt = _select(DAY, 0, 100)
        transfer = _select(DAY, 50, 100)
        items = {sku: f"Native{index}" for index, sku in enumerate(receipt.skus)}
        receipt_lines, expected = _native_lines(receipt, items, None, "Fixture A")
        self.assertEqual(sum(expected.values()), 100)
        self.assertEqual(receipt_lines[0], {"item_code": "Native0", "qty": 1, "t_warehouse": "Fixture A",
                                            "basic_rate": 10, "set_basic_rate_manually": 1})
        transfer_lines, transferred = _native_lines(transfer, items, "Fixture A", "Fixture B")
        self.assertEqual(sum(transferred.values()), 200)
        self.assertEqual(transfer_lines[0], {"item_code": "Native0", "qty": 1, "s_warehouse": "Fixture A",
                                             "t_warehouse": "Fixture B"})
        self.assertEqual(transferred["Native0", "Fixture A", Decimal(-1)], 1)
        self.assertEqual(transferred["Native0", "Fixture B", Decimal(1)], 1)
        with self.assertRaisesRegex(ValueError, "distinct synthetic products"):
            _native_lines(receipt, {}, None, "Fixture A")
        with self.assertRaisesRegex(ValueError, "resolved independently"):
            _native_lines(transfer, items, "Fixture A", "Fixture A")

    def test_native_verification_refuses_changed_posting_or_missing_row(self):
        batch = _select(DAY, 0, 1)
        fake = Mock()
        fake.db.get_value.return_value = NS(stock_entry_type=RECEIPT, posting_date=batch.posting_day)
        fake.get_all.return_value = [NS(item_code="Native0", warehouse="Fixture A", actual_qty=1)]
        expected = Counter({("Native0", "Fixture A", Decimal(1)): 1})
        _verify(fake, "ENTRY", "Fixture Company A", batch, RECEIPT, expected)
        fake.get_all.return_value = []
        with self.assertRaisesRegex(ValueError, "native ledger rows"):
            _verify(fake, "ENTRY", "Fixture Company A", batch, RECEIPT, expected)
        with self.assertRaisesRegex(ValueError, "does not match"):
            _verify(fake, "ENTRY", "Fixture Company A", batch, TRANSFER, expected)

    def test_plan_seal_reuses_exact_manifest_and_refuses_width_day_or_site_changes(self):
        db = Mock()
        db.get_value.return_value = None
        db.exists.return_value = False
        fake = NS(local=NS(site=SITE), db=db)
        _seal_plan(fake, "Fixture Company A", DAY, 2)
        key, manifest = db.set_default.call_args.args
        self.assertEqual(key, PLAN_KEY)
        self.assertEqual(json.loads(manifest)["stock_batch_size"], 2)
        self.assertEqual(len(json.loads(manifest)["digest"]), 64)
        db.get_value.return_value = manifest
        db.set_default.reset_mock()
        _seal_plan(fake, "Fixture Company A", DAY, 2)
        for site, day, width in ((SITE, DAY, 1), (SITE, "2026-12-16", 2),
                                 ("fixture-perf-other-a.smartstock.localhost", DAY, 2)):
            fake.local.site = site
            with self.assertRaisesRegex(ValueError, "differs from the pinned manifest"):
                _seal_plan(fake, "Fixture Company A", day, width)
        db.set_default.assert_not_called()

    def test_plan_seal_cannot_adopt_existing_unsealed_stock_or_a_changed_plan(self):
        db = Mock()
        db.get_value.return_value = None
        db.exists.return_value = True
        fake = NS(local=NS(site=SITE), db=db)
        with self.assertRaisesRegex(ValueError, "no pinned plan"):
            _seal_plan(fake, "Fixture Company A", DAY, 100)
        db.set_default.assert_not_called()
        db.exists.return_value = False
        _seal_plan(fake, "Fixture Company A", DAY, 100)
        db.get_value.return_value = db.set_default.call_args.args[1]
        db.set_default.reset_mock()
        with patch("smartstock.pilot_workload_posting.order_rows", return_value=[["changed"]]):
            with self.assertRaisesRegex(ValueError, "differs from the pinned manifest"):
                _seal_plan(fake, "Fixture Company A", DAY, 100)
        db.set_default.assert_not_called()
