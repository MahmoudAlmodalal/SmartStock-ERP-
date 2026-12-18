import unittest

from smartstock.pilot_workload_allocation import first_post_allocation
from smartstock.pilot_write_overlap_fixture import MARKET, SELLER, _payload, _planned_orders
from datetime import date


class TestOverlapFixture(unittest.TestCase):
    def test_control_and_overlap_use_distinct_fresh_orders_without_recipient_data(self):
        day = "2026-12-15"
        plan = _planned_orders(day)
        self.assertEqual([stage for _, _, stage in plan], [False, True, False, True])
        self.assertEqual(len({sku for _, sku, _ in plan}), 4)
        self.assertEqual(len({ref for ref, _, _ in plan}), 4)
        timed, _ = first_post_allocation(date.fromisoformat(day))
        self.assertFalse({ref for ref, _, _ in plan} & {slot.order_ref for slot in timed})
        payload = _payload(day, plan)
        self.assertEqual((payload["seller_account"], payload["marketplace"]), (SELLER, MARKET))
        rows = payload["file_text"].splitlines()
        self.assertEqual(len(rows), 5)
        self.assertTrue(all(len(row.split("\t")) == 5 for row in rows))
        self.assertNotIn("@", payload["file_text"])
