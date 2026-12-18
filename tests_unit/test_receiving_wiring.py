"""SS-04 wiring: receipt rows, put-away preview/confirm, zone config."""

import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import receiving_wiring as wiring
from smartstock.access import AccessError

COMPANY = "11111111-1111-4111-8111-111111111111"
RECEIPT = {
    "receipt_id": "RC-1",
    "line_id": "L1",
    "sku": "SKU-1",
    "expected_qty": 6,
    "actual_qty": 4,
}


def access(capabilities=("receive_stock",)):
    return Row(actor="ops@example.com", company_id=COMPANY, capabilities=capabilities)


class WiringCase(unittest.TestCase):
    def run_wiring(self, fn, body, zones=None, capabilities=("receive_stock",)):
        config = {"smartstock_putaway_zones": zones}
        with (
            patch.object(wiring, "require_company_access", return_value=access(capabilities)),
            patch.object(wiring.frappe, "conf", Mock(get=lambda key: config.get(key)), create=True),
        ):
            return fn({"company_id": COMPANY, **body})


class Receipt(WiringCase):
    def test_shortage_stays_open_and_held(self):
        result = self.run_wiring(wiring.check_receipt, {"receipts": [RECEIPT]})
        line = result["lines"][0]
        self.assertEqual((line["held_qty"], line["shortage_qty"]), (4, 2))
        self.assertEqual(line["available_qty"], 0)
        self.assertFalse(result["creates_purchase_receipt"])
        self.assertFalse(result["creates_supplier_invoice"])

    def test_damaged_goes_to_quarantine(self):
        row = {**RECEIPT, "expected_qty": 4, "damaged_qty": 1}
        line = self.run_wiring(wiring.check_receipt, {"receipts": [row]})["lines"][0]
        self.assertEqual((line["held_qty"], line["quarantine_qty"]), (3, 1))

    def test_unreadable_serials_queued_for_supervisor(self):
        row = {**RECEIPT, "expected_qty": 4, "serial_tracked": True,
               "serials": ["S1", "S2", "S3"], "unreadable_serials": 1}
        result = self.run_wiring(wiring.check_receipt, {"receipts": [row]})
        self.assertEqual(len(result["supervisor_review"]), 1)

    def test_bool_quantity_rejected(self):
        row = {**RECEIPT, "actual_qty": True}
        with self.assertRaises(AccessError) as ctx:
            self.run_wiring(wiring.check_receipt, {"receipts": [row]})
        self.assertEqual(ctx.exception.status, 400)

    def test_missing_capability_denied(self):
        with self.assertRaises(AccessError) as ctx:
            self.run_wiring(wiring.check_receipt, {"receipts": [RECEIPT]},
                            capabilities=("view_stock",))
        self.assertEqual(ctx.exception.status, 403)


class Putaway(WiringCase):
    BODY = {"receipts": [RECEIPT], "receipt_id": "RC-1", "line_id": "L1",
            "allocations": [{"shelf": "A1", "quantity": 2},
                            {"shelf": "A2", "quantity": 2}]}

    def test_preview_multi_shelf(self):
        result = self.run_wiring(wiring.preview_putaway, self.BODY)
        self.assertEqual((result["held_before"], result["held_after"]), (4, 0))
        self.assertTrue(result["destination_can_sell"])

    def test_confirm_moves_held_to_available(self):
        result = self.run_wiring(
            wiring.confirm_putaway, {**self.BODY, "operation_id": "op-1"})
        self.assertEqual((result["held_qty"], result["available_qty"]), (0, 4))
        self.assertFalse(result["replayed"])

    def test_confirm_exceeding_held_conflicts(self):
        body = {**self.BODY, "operation_id": "op-2",
                "allocations": [{"shelf": "A1", "quantity": 5}]}
        with self.assertRaises(AccessError) as ctx:
            self.run_wiring(wiring.confirm_putaway, body)
        self.assertEqual(ctx.exception.status, 409)

    def test_on_hold_blocks_putaway(self):
        body = {**self.BODY, "receipts": [{**RECEIPT, "on_hold": True}]}
        with self.assertRaises(AccessError) as ctx:
            self.run_wiring(wiring.preview_putaway, body)
        self.assertEqual(ctx.exception.status, 409)

    def test_quarantine_zone_needs_config_opt_in(self):
        body = {**self.BODY, "destination_zone": "quarantine"}
        with self.assertRaises(AccessError) as ctx:
            self.run_wiring(wiring.preview_putaway, body)
        self.assertEqual(ctx.exception.status, 409)
        result = self.run_wiring(wiring.preview_putaway, body,
                                 zones={COMPANY: ["saleable", "quarantine"]})
        self.assertFalse(result["destination_can_sell"])

    def test_zone_config_parsing_fails_closed(self):
        self.assertEqual(wiring.parse_putaway_zones(None, COMPANY), ("saleable",))
        self.assertEqual(wiring.parse_putaway_zones({"*": ["bogus"]}, COMPANY),
                         ("saleable",))
        self.assertEqual(
            wiring.parse_putaway_zones({"*": ["incoming_hold", "quarantine"]}, COMPANY),
            ("quarantine",))


if __name__ == "__main__":
    unittest.main()
