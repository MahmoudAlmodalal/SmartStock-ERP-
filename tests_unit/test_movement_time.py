from datetime import datetime, timezone
from unittest import TestCase
from zoneinfo import ZoneInfo

import conftest  # noqa: F401

from smartstock.stock_reads import movement_site_timestamp, movement_timestamp


class TestMovementTime(TestCase):
    def test_ledger_time_converts_from_site_clock_to_utc(self):
        zone = ZoneInfo("Europe/Berlin")
        self.assertEqual(movement_timestamp(datetime(2026, 1, 1, 0, 30), zone), "2025-12-31T23:30:00Z")
        self.assertEqual(movement_timestamp(datetime(2026, 7, 1, 0, 30), zone), "2026-06-30T22:30:00Z")
        self.assertEqual(movement_timestamp(datetime(2026, 10, 25, 2, 30, fold=1), zone), "2026-10-25T01:30:00Z")
        absolute = datetime(2026, 6, 1, 12, 30, tzinfo=timezone.utc)
        self.assertEqual(movement_timestamp(absolute, zone), "2026-06-01T12:30:00Z")

    def test_site_posting_clock_keeps_date_and_summer_or_winter_offset(self):
        zone = ZoneInfo("Europe/Berlin")
        self.assertEqual(movement_site_timestamp(datetime(2026, 1, 1, 0, 30), zone), "2026-01-01T00:30:00+01:00")
        self.assertEqual(movement_site_timestamp(datetime(2026, 7, 1, 0, 30), zone), "2026-07-01T00:30:00+02:00")
        self.assertEqual(movement_site_timestamp(datetime(2026, 10, 25, 2, 30, fold=1), zone), "2026-10-25T02:30:00+01:00")
