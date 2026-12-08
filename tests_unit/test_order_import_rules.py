import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import conftest  # noqa: F401

from smartstock import order_import_rules as rules

HEADER = "order-id\torder-item-id\tpurchase-date\tsku\tquantity-purchased\tbuyer-name"


class TestParse(unittest.TestCase):
    def test_groups_rows_by_order_and_ignores_extra_columns(self):
        text = "\n".join([HEADER, "111-1\ti1\t2026-12-01T10:00:00Z\tram-001\t2\tIgnored", "111-1\ti2\t2026-12-01T10:00:00Z\tCAB-9\t1\tIgnored", "222-2\ti1\t2026-12-02\tram-001\t1\tx"])
        parsed = rules.parse(text)
        self.assertEqual(parsed.rows, 3)
        self.assertEqual({k: len(v) for k, v in parsed.orders.items()}, {"111-1": 2, "222-2": 1})
        self.assertEqual(parsed.malformed, [])

    def test_comma_files_and_bom_work(self):
        parsed = rules.parse("\ufefforder-id,order-item-id,purchase-date,sku,quantity-purchased\n9,1,2026-12-01,A,3\n")
        self.assertEqual(parsed.orders["9"][0].quantity, 3)

    def test_bad_rows_are_reported_not_dropped(self):
        text = "\n".join([HEADER, "111-1\ti1\t2026-12-01\tA\t0\tx", "\ti1\t2026-12-01\tA\t1\tx", "333\ti1\tyesterday\tA\t1\tx", "444\ti1\t2026-12-01\t\t1\tx", "555\ti1\t2026-12-01\tA\t1.5\tx", "666\ti1"])
        parsed = rules.parse(text)
        self.assertEqual(parsed.orders, {})
        self.assertEqual([m[0] for m in parsed.malformed], [1, 2, 3, 4, 5, 6])

    def test_unreadable_files_are_rejected(self):
        for text in ("", "sku\tquantity\n1\t2"):
            with self.assertRaises(rules.FileError):
                rules.parse(text)

    def test_dedupe_key_separates_every_part(self):
        base = ("c1", "Seller A", "DE", "111-1")
        key = rules.dedupe_key(*base)
        self.assertEqual(key, rules.dedupe_key("c1", "seller a", "DE", "111-1"))
        for other in (("c2", "Seller A", "DE", "111-1"), ("c1", "Seller B", "DE", "111-1"), ("c1", "Seller A", "FR", "111-1"), ("c1", "Seller A", "DE", "111-2")):
            self.assertNotEqual(key, rules.dedupe_key(*other))


if __name__ == "__main__":
    unittest.main()
