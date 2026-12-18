import unittest
from types import SimpleNamespace as Row

from smartstock.assigned_pick_preview import _eligible_site, _project


class TestAssignedPickPreview(unittest.TestCase):
    def test_requires_an_opted_in_disposable_fixture(self):
        site = "fixture-ci-a.smartstock.localhost"
        self.assertTrue(_eligible_site(site, True, True))
        for scope in ((site, True, 0), (site, False, True), ("live.example", True, True),
                      ("fixture-ci-b.smartstock.localhost", True, True)):
            self.assertFalse(_eligible_site(*scope))

    def test_releases_exactly_the_three_safe_line_fields(self):
        native = Row(warehouse="assigned", item_code="native-part", reserved_qty="2.0",
                     voucher_no="private-order", customer_name="not-for-preview")
        locations = {"assigned": Row(warehouse="parent", location_code="A-01", location_id="private-location-id")}
        products = {"native-part": Row(sku="RAM-001", rate="private-rate")}
        self.assertEqual(_project([native], locations, products), [
            {"sku": "RAM-001", "shelf": "A-01", "quantity": 2},
        ])

    def test_mixed_scope_or_invalid_units_rejects_the_whole_preview(self):
        good = Row(warehouse="assigned", item_code="native-part", reserved_qty=1)
        locations = {"assigned": Row(warehouse="parent", location_code="A-01")}
        products = {"native-part": Row(sku="RAM-001")}
        for row in (Row(**{**vars(good), "warehouse": "another-warehouse"}),
                    Row(**{**vars(good), "item_code": "unknown"}),
                    *(Row(**{**vars(good), "reserved_qty": q}) for q in ("NaN", "Infinity", "-1", "0", "1.5"))):
            with self.assertRaises(ValueError):
                _project([good, row], locations, products)

    def test_distinct_shelves_are_supported_only_with_one_parent(self):
        sources = [Row(warehouse=leaf, item_code="native-part", reserved_qty=1)
                   for leaf in ("native-shelf-one", "native-shelf-two")]
        locations = {"native-shelf-one": Row(warehouse="assigned-one", location_code="A-01"),
                     "native-shelf-two": Row(warehouse="assigned-one", location_code="B-03")}
        products = {"native-part": Row(sku="RAM-001")}
        self.assertEqual(_project(sources, locations, products), [
            {"sku": "RAM-001", "shelf": "A-01", "quantity": 1},
            {"sku": "RAM-001", "shelf": "B-03", "quantity": 1},
        ])
        locations["native-shelf-two"] = Row(warehouse="also-assigned", location_code="A-01")
        with self.assertRaisesRegex(ValueError, "one parent warehouse"):
            _project(sources, locations, products)
