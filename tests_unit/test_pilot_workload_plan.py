from collections import defaultdict
from datetime import date
import unittest

from smartstock.pilot_workload_plan import OPENING_SHELF, OTHER_SHELF, catalog_skus, order_rows, stock_batches


class TestPilotWorkloadPlan(unittest.TestCase):
    def setUp(self):
        self.day = date(2026, 12, 15)

    def test_batches_have_fifty_thousand_native_row_expectations_and_no_negative_stock(self):
        batches = list(stock_batches(self.day))
        self.assertEqual(len(batches), 275)
        self.assertEqual(len({b.operation_ref for b in batches}), len(batches))
        quantities = defaultdict(int)
        rows = 0
        for batch in batches:
            self.assertLess(batch.posting_day, self.day.isoformat())
            self.assertLessEqual(len(batch.skus), 100)
            for sku in batch.skus:
                if batch.source:
                    quantities[batch.source, sku] -= batch.quantity
                    self.assertGreaterEqual(quantities[batch.source, sku], 0)
                    rows += 1
                quantities[batch.destination, sku] += batch.quantity
                rows += 1
        self.assertEqual(rows, 50_000)
        self.assertEqual(sum(quantities.values()), 5000)
        self.assertEqual(sum(1 for (location, _), q in quantities.items() if location == OPENING_SHELF and q == 1), 2500)
        self.assertEqual(sum(1 for (location, _), q in quantities.items() if location == OTHER_SHELF and q == 1), 2500)

    def test_order_rows_use_unique_known_products_and_no_customer_data(self):
        rows = order_rows(self.day)
        self.assertEqual(len(rows), 100)
        self.assertEqual(len({row[0] for row in rows}), 100)
        self.assertEqual(len({row[2] for row in rows}), 100)
        self.assertLessEqual({row[2] for row in rows}, set(catalog_skus()))
        self.assertTrue(all(len(row) == 4 and row[1] == self.day.isoformat() and row[3] == 1 for row in rows))

    def test_plan_is_repeatable_and_changed_payload_never_reuses_an_id(self):
        first = list(stock_batches(self.day, 100))
        self.assertEqual(first, list(stock_batches(self.day, 100)))
        by_ref = {batch.operation_ref: batch for batch in first}
        for batch in stock_batches(self.day, 90):
            if batch.operation_ref in by_ref:
                self.assertEqual(batch, by_ref[batch.operation_ref])
        with self.assertRaises(ValueError):
            list(stock_batches(self.day, 101))
        with self.assertRaises(ValueError):
            order_rows(None)
