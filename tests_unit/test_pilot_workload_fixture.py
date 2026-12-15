import unittest
from unittest.mock import Mock, call

from smartstock.fixture_data import COMPANY_A, COMPANY_B
from smartstock.pilot_workload_fixture import _snapshot


SITE = "fixture-pilot-a.smartstock.localhost"
DAY = "2026-12-15"


class TestPilotWorkloadFixture(unittest.TestCase):
    def db(self):
        db = Mock()
        db.get_value.side_effect = ["Fixture Company A", "Fixture Company B"]
        db.count.side_effect = [5000, 100, 49999, 1, 2]
        return db

    def test_refuses_live_or_non_test_site_before_reading(self):
        for site, allow in (("retailer.example", True), (SITE, False), ("fixture-pilot-b.smartstock.localhost", True)):
            db = self.db()
            with self.assertRaisesRegex(ValueError, "disposable"):
                _snapshot(site, allow, db, DAY)
            self.assertEqual(db.mock_calls, [])

    def test_checks_candidates_and_day_before_fixture_counts(self):
        db = self.db()
        with self.assertRaisesRegex(ValueError, "ISO order day"):
            _snapshot(SITE, True, db, "2026-02-30")
        self.assertEqual(db.mock_calls, [])
        db.get_value.side_effect = ["Fixture Company A", "Unrelated"]
        with self.assertRaisesRegex(ValueError, "synthetic companies"):
            _snapshot(SITE, True, db, DAY)
        db.count.assert_not_called()

    def test_counts_only_active_primary_scope_and_separates_activity(self):
        db = self.db()
        result = _snapshot(SITE, True, db, DAY)
        self.assertEqual(result, {
            "workload_counts": {"skus": 5000, "orders_per_day": 100, "historical_movements": 49999,
                                "warehouses": 1, "companies": 2},
            "below_minimum": ["historical_movements"],
            "activity": "requires_browser_evidence",
        })
        self.assertEqual(db.count.call_args_list, [
            call("SmartStock Company Product", {"company": COMPANY_A, "active": 1}),
            call("SmartStock Order", {"company": COMPANY_A, "status": ["!=", "cancelled"],
                                     "purchased_at": ["like", DAY + "%"]}),
            call("Stock Ledger Entry", {"company": "Fixture Company A", "is_cancelled": 0,
                                        "posting_date": ["<", DAY]}),
            call("SmartStock Warehouse", {"company": COMPANY_A, "active": 1}),
            call("SmartStock Company", {"name": ["in", [COMPANY_A, COMPANY_B]], "active": 1}),
        ])
