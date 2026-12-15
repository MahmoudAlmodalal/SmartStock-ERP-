import unittest

from smartstock.pilot_workload_orders import HEADER, _payload, _verified_counts


class TestPilotWorkloadOrders(unittest.TestCase):
    def test_order_seed_uses_only_synthetic_rows_without_shipping_or_contacts(self):
        payload, count = _payload("2026-12-15")
        rows = payload["file_text"].splitlines()
        self.assertEqual((payload["seller_account"], payload["marketplace"]), ("Synthetic Performance", "DE"))
        self.assertEqual((count, len(rows), rows[0]), (100, 101, HEADER))
        self.assertTrue(all(len(line.split("\t")) == 5 and line.startswith("BENCH-ORDER-") for line in rows[1:]))
        self.assertEqual(len({line.split("\t")[0] for line in rows[1:]}), 100)
        self.assertNotIn("@", payload["file_text"])
        with self.assertRaises(ValueError):
            _payload("2026-02-30")

    def test_preview_or_replay_must_cover_every_order_without_creating_reviews(self):
        preview = {"rows": 100, "orders_new": 40, "orders_duplicate": 60,
                   "lines_new": 40, "orders_review": 0, "problems_total": 0}
        self.assertEqual(_verified_counts(preview, 100), (40, 60))
        replay = {**preview, "orders_new": 0, "orders_duplicate": 100, "lines_new": 0}
        self.assertEqual(_verified_counts(replay, 100), (0, 100))
        for changed in ({"orders_review": 1}, {"orders_duplicate": 59}, {"lines_new": 39}, {"problems_total": 1}):
            with self.assertRaises(ValueError):
                _verified_counts({**preview, **changed}, 100)
