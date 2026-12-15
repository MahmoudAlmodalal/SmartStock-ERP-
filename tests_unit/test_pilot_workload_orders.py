import sys
import unittest
from datetime import date
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

from smartstock.pilot_workload_orders import HEADER, _payload, _verified_counts, _verify_seeded_orders, seed_orders
from smartstock.pilot_workload_plan import order_rows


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

    def test_order_reconcile_checks_exact_references_and_persisted_lines(self):
        day = "2026-12-15"
        plan = order_rows(date.fromisoformat(day))
        parents = [Row(name=f"order-{i}", external_order_id=ref, purchased_at=day, status="imported",
                       recipient_name=None, shipping_address=None) for i, (ref, _, _, _) in enumerate(plan)]
        products = [Row(name=f"product-{i}", sku=sku) for i, (_, _, sku, _) in enumerate(plan)]
        lines = [Row(parent=parents[i].name, seller_sku=sku, quantity=qty, product=products[i].name)
                 for i, (_, _, sku, qty) in enumerate(plan)]

        def check(a=parents, b=products, c=lines):
            fake = Mock()
            fake.get_all.side_effect = [a, b, c]
            _verify_seeded_orders(fake, plan)

        check()
        with self.assertRaisesRegex(ValueError, "references do not exactly match"):
            check(a=[*parents, parents[0]])
        with self.assertRaisesRegex(ValueError, "lines do not exactly match"):
            check(c=[lines[0], *lines[:-1]])
        with self.assertRaisesRegex(ValueError, "lines do not exactly match"):
            check(c=[Row(**{**vars(lines[0]), "product": products[1].name}), *lines[1:]])
        with self.assertRaisesRegex(ValueError, "date, initial state, or recipient fields"):
            check(a=[Row(**{**vars(parents[0]), "status": "confirmed"}), *parents[1:]])

    def test_order_seed_refuses_a_different_or_missing_manifest_before_import(self):
        fake = Mock()
        fake.conf = {"allow_tests": True, "smartstock_perf_fixture": True}
        fake.local.site = "fixture-perf-large-a.smartstock.localhost"
        fake.db.get_value.side_effect = ["Fixture Company A", None]
        native = Mock()
        with patch.dict(sys.modules, {"frappe": fake, "smartstock.orders": Row(import_orders=native)}):
            with self.assertRaisesRegex(ValueError, "manifest is missing"):
                seed_orders("2026-12-15")
        native.assert_not_called()
        fake.db.commit.assert_not_called()
        fake.db.rollback.assert_called_once()
