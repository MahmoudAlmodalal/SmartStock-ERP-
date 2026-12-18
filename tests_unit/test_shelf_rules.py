"""Shelf-first warehouse rules: grouping, search and live totals."""

import unittest

from smartstock.shelf_rules import items_view, shelf_view, summarize

SHELF_A = {
    "location_id": "loc-a",
    "location_code": "40-10-2",
    "label": "North aisle",
    "warehouse_id": "wh-1",
    "warehouse_name": "North Receiving",
    "active": True,
}
SHELF_B = {
    "location_id": "loc-b",
    "location_code": "40-10-3",
    "label": "",
    "warehouse_id": "wh-1",
    "warehouse_name": "North Receiving",
    "active": True,
}
SHELF_EMPTY = {
    "location_id": "loc-c",
    "location_code": "40-10-4",
    "label": "Free shelf",
    "warehouse_id": "wh-1",
    "warehouse_name": "North Receiving",
    "active": False,
}
RAM = {
    "product_id": "prod-ram",
    "sku": "RAM-001",
    "name": "Memory module",
    "unit_code": "pcs",
    "quantity": 5,
    "reserved_quantity": 1,
}
SSD = {
    "product_id": "prod-ssd",
    "sku": "SSD-001",
    "name": "Solid state drive",
    "unit_code": "pcs",
    "quantity": 3,
    "reserved_quantity": 0,
}
ITEMS = {"loc-a": [RAM, SSD], "loc-b": [RAM]}


class TestShelfView(unittest.TestCase):
    def test_items_are_grouped_per_shelf_with_exact_totals(self):
        rows, totals = shelf_view([SHELF_A, SHELF_B], ITEMS)
        first = next(r for r in rows if r["location_id"] == "loc-a")
        self.assertEqual([i["sku"] for i in first["items"]], ["RAM-001", "SSD-001"])
        self.assertEqual(
            first["totals"],
            {"lines": 2, "on_hand": "8", "reserved": "1", "available": "7"},
        )
        self.assertEqual(
            totals, {"lines": 3, "on_hand": "13", "reserved": "2", "available": "11", "shelves": 2}
        )

    def test_a_shelf_code_search_keeps_the_whole_shelf(self):
        rows, _ = shelf_view([SHELF_A, SHELF_B], ITEMS, search="40-10-2")
        self.assertEqual([r["location_code"] for r in rows], ["40-10-2"])
        self.assertEqual(len(rows[0]["items"]), 2)

    def test_a_sku_search_keeps_only_the_matching_items(self):
        rows, totals = shelf_view([SHELF_A, SHELF_B], ITEMS, search="ssd")
        self.assertEqual([r["location_id"] for r in rows], ["loc-a"])
        self.assertEqual([i["sku"] for i in rows[0]["items"]], ["SSD-001"])
        self.assertEqual(totals["on_hand"], "3")

    def test_a_barcode_matches_exactly_without_being_returned_in_stock_rows(self):
        tagged = {"loc-a": [dict(RAM, barcode="00012345"), dict(SSD, barcode="000123456")]}
        rows, totals = shelf_view([SHELF_A], tagged, search=" 00012345 ")
        self.assertEqual([i["sku"] for i in rows[0]["items"]], ["RAM-001"])
        self.assertNotIn("barcode", rows[0]["items"][0])
        self.assertEqual(totals["on_hand"], "5")
        self.assertEqual(shelf_view([SHELF_A], tagged, search="0001234")[0], [])
        self.assertEqual(shelf_view([SHELF_A], tagged, search="12345")[0], [])

    def test_a_product_name_search_matches_too(self):
        rows, _ = shelf_view([SHELF_A, SHELF_B], ITEMS, search="memory")
        self.assertEqual([r["location_id"] for r in rows], ["loc-a", "loc-b"])
        self.assertTrue(all(i["sku"] == "RAM-001" for r in rows for i in r["items"]))

    def test_an_empty_shelf_stays_visible_with_zero_totals(self):
        rows, totals = shelf_view([SHELF_A, SHELF_EMPTY], ITEMS)
        empty = next(r for r in rows if r["location_id"] == "loc-c")
        self.assertEqual(empty["items"], [])
        self.assertEqual(empty["totals"]["on_hand"], "0")
        self.assertFalse(empty["active"])
        self.assertEqual(totals["shelves"], 2)

    def test_no_match_returns_nothing(self):
        rows, totals = shelf_view([SHELF_A, SHELF_B], ITEMS, search="does-not-exist")
        self.assertEqual(rows, [])
        self.assertEqual(totals["shelves"], 0)
        self.assertEqual(totals["on_hand"], "0")

    def test_a_withdrawal_lowers_the_shelf_and_warehouse_totals(self):
        before, total_before = shelf_view([SHELF_A], {"loc-a": [RAM, SSD]})
        withdrawn = dict(RAM, quantity=2)
        after, total_after = shelf_view([SHELF_A], {"loc-a": [withdrawn, SSD]})
        self.assertEqual(before[0]["totals"]["on_hand"], "8")
        self.assertEqual(after[0]["totals"]["on_hand"], "5")
        self.assertEqual(after[0]["totals"]["available"], "4")
        self.assertLess(int(total_after["on_hand"]), int(total_before["on_hand"]))

    def test_items_are_formatted_and_sorted_by_sku(self):
        rows = items_view([SSD, RAM])
        self.assertEqual([i["sku"] for i in rows], ["RAM-001", "SSD-001"])
        self.assertEqual(rows[0]["available_quantity"], "4")

    def test_fractional_quantities_keep_their_precision(self):
        totals = summarize([{"quantity": "2.5", "reserved_quantity": "0.5"}])
        self.assertEqual((totals["on_hand"], totals["reserved"], totals["available"]), ("2.5", "0.5", "2"))


if __name__ == "__main__":
    unittest.main()
