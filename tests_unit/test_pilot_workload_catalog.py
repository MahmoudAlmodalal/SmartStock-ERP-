from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock

from smartstock.pilot_workload_catalog import _matches, _payload, _selection


class TestPilotWorkloadCatalog(unittest.TestCase):
    def test_slices_are_bounded_exactly_and_cannot_wrap(self):
        self.assertEqual(_selection(0, 1), ("BENCH-PILOT-00001",))
        self.assertEqual(_selection(4999, 1), ("BENCH-PILOT-05000",))
        for start, count in ((-1, 1), (0, 101), (4999, 2), (True, 1), (0, 0)):
            with self.assertRaises(ValueError):
                _selection(start, count)

    def test_exact_replay_requires_same_printed_code_price_and_native_fixture_item(self):
        payload = _payload("BENCH-PILOT-00003")
        row = NS(active=1, sku=payload["sku"], barcode=payload["barcode"], unit_code="pcs",
                 approved_rate="10.0", sales_rate="10", item="native-fixture-id")
        db = Mock()
        db.exists.return_value = True
        self.assertTrue(_matches(db, row, payload))
        db.exists.assert_called_once_with("Item", {"name": row.item, "item_name": payload["name"],
                                                   "stock_uom": "Nos", "is_stock_item": 1, "disabled": 0,
                                                   "has_serial_no": 0, "has_batch_no": 0})
        row.barcode = "OTHER"
        self.assertFalse(_matches(db, row, payload))
        row.barcode = payload["barcode"]
        db.exists.return_value = False
        self.assertFalse(_matches(db, row, payload))
