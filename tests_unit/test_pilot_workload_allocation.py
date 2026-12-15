from collections import Counter
from datetime import date
import unittest

from smartstock.pilot_workload_allocation import first_post_allocation
from smartstock.pilot_workload_plan import order_rows


class TestPilotWorkloadAllocation(unittest.TestCase):
    def test_uses_distinct_orders_for_each_first_post_pair_and_cold_warm_mix(self):
        day = date(2026, 12, 15)
        slots, _ = first_post_allocation(day)
        self.assertEqual(len(slots), 60)
        self.assertEqual(len({slot.order_ref for slot in slots}), 60)
        self.assertEqual(Counter(slot.session for slot in slots), {1: 20, 2: 20, 3: 20})
        self.assertEqual(Counter(slot.session for slot in slots if slot.start == "cold"), {1: 4, 2: 4, 3: 4})
        expected = {ref: sku for ref, _, sku, _ in order_rows(day)}
        self.assertTrue(all(slot.order_sku == expected[slot.order_ref] for slot in slots))

    def test_receipt_references_and_stock_pools_are_disjoint_and_stable(self):
        day = date(2026, 12, 15)
        slots, background = first_post_allocation(day)
        self.assertEqual(first_post_allocation(day), (slots, background))
        self.assertEqual(len({slot.receipt_ref for slot in slots}), 60)
        self.assertEqual(len({slot.receipt_sku for slot in slots}), 60)
        self.assertEqual(len(set(background)), 100)
        order_skus = {row[2] for row in order_rows(day)}
        receipt_skus = {slot.receipt_sku for slot in slots}
        self.assertTrue(order_skus.isdisjoint(receipt_skus | set(background)))
        self.assertTrue(receipt_skus.isdisjoint(background))
        another_day, _ = first_post_allocation(date(2026, 12, 16))
        self.assertTrue({s.receipt_ref for s in slots}.isdisjoint({s.receipt_ref for s in another_day}))
