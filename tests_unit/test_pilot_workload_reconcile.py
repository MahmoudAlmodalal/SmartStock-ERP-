from datetime import date
from itertools import islice
from types import SimpleNamespace as Row
import unittest

from smartstock.pilot_workload_plan import stock_batches
from smartstock.pilot_workload_posting import REMARK_PREFIX
from smartstock.pilot_workload_reconcile import VOUCHERS, LEDGER_ROWS, _expect_shelf_balances, _match_vouchers


class TestPilotWorkloadReconcile(unittest.TestCase):
    def test_full_width_manifest_requires_exactly_275_vouchers_and_50000_rows(self):
        batches = list(stock_batches(date(2026, 12, 15)))
        self.assertEqual(len(batches), 275)
        self.assertEqual(VOUCHERS, len(batches))
        rows = sum(len(batch.skus) * (2 if batch.source else 1) for batch in batches)
        self.assertEqual(rows, 50_000)
        self.assertEqual(LEDGER_ROWS, rows)

    def test_native_vouchers_reject_equal_count_with_duplicate_or_unexpected_reference(self):
        batches = list(islice(stock_batches(date(2026, 12, 15), 2), 2))
        rows = [Row(name=str(i), remarks=f"{REMARK_PREFIX}{batch.operation_ref}]", docstatus=1)
                for i, batch in enumerate(batches)]
        self.assertEqual(len(_match_vouchers(batches, rows)), 2)
        for nonmatching in (rows[:1], [rows[0], rows[0]], [*rows, rows[0]],
                            [rows[0], Row(name="x", remarks="unexpected", docstatus=1)],
                            [rows[0], Row(name="x", remarks=rows[1].remarks, docstatus=2)]):
            with self.assertRaisesRegex(ValueError, "exactly the submitted vouchers"):
                _match_vouchers(batches, nonmatching)

    def test_equal_total_on_the_wrong_shelf_is_not_evidence(self):
        bins = [Row(item_code="ONE", warehouse="B", actual_qty="1.0"),
                Row(item_code="TWO", warehouse="A", actual_qty=1)]
        _expect_shelf_balances(["ONE", "TWO"], bins, "A", "B", threshold=1)
        with self.assertRaisesRegex(ValueError, "duplicate bins"):
            _expect_shelf_balances(["ONE", "TWO"], bins + [bins[0]], "A", "B", threshold=1)
        bins[1].warehouse = "B"
        with self.assertRaisesRegex(ValueError, "ending shelf balances"):
            _expect_shelf_balances(["ONE", "TWO"], bins, "A", "B", threshold=1)
