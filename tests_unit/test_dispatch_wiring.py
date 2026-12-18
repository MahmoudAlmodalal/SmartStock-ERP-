"""SS-08 wiring: carrier config, pick preview, dispatch/parcel/label preview."""

import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import dispatch_wiring as wiring
from smartstock.access import AccessError

COMPANY = "11111111-1111-4111-8111-111111111111"


def access(capabilities=("dispatch_orders",)):
    return Row(actor="picker@example.com", company_id=COMPANY,
               capabilities=capabilities)


class WiringCase(unittest.TestCase):
    def run_wiring(self, func, payload, carriers=("DHL",),
                   capabilities=("dispatch_orders",)):
        config = {"smartstock_dispatch_carriers": list(carriers)}
        with (
            patch.object(wiring, "require_company_access",
                         return_value=access(capabilities)),
            patch.object(wiring.frappe, "conf",
                         Mock(get=lambda key: config.get(key)), create=True),
        ):
            return func(payload)


def pick_body(**overrides):
    payload = {
        "company_id": COMPANY,
        "order_id": "SO-1",
        "allocations": [{
            "sku": "SKU-1", "quantity": 3, "location": "A1",
            "expected_barcode": "BC-1",
        }],
    }
    payload.update(overrides)
    return payload


def dispatch_body(**overrides):
    payload = {
        "company_id": COMPANY,
        "order": {"ordered": 5, "reserve_quantity": 4, "available": 4,
                  "stage_quantity": 3, "dispatch_quantity": 2,
                  "approved_quantity": 2},
    }
    payload.update(overrides)
    return payload


class ConfigParsing(unittest.TestCase):
    def test_carriers_list_dict_and_fail_closed(self):
        self.assertEqual(wiring.parse_carriers(["DHL", "DHL", ""], COMPANY),
                         ("DHL",))
        self.assertEqual(wiring.parse_carriers({COMPANY: ["Aramex"]}, COMPANY),
                         ("Aramex",))
        self.assertEqual(wiring.parse_carriers({"*": ["SMSA"]}, COMPANY),
                         ("SMSA",))
        self.assertEqual(wiring.parse_carriers(None, COMPANY), ())
        self.assertEqual(wiring.parse_carriers("DHL", COMPANY), ())


class PickPreview(WiringCase):
    def test_tasks_sorted_by_location_and_scan_completes(self):
        result = self.run_wiring(wiring.preview_pick, pick_body(
            allocations=[
                {"sku": "SKU-2", "quantity": 1, "location": "B2",
                 "expected_barcode": "BC-2"},
                {"sku": "SKU-1", "quantity": 3, "location": "A1",
                 "expected_barcode": "BC-1"},
            ],
            scan={"scanned_barcode": "BC-1", "quantity": 3}))
        self.assertEqual([t["location"] for t in result["tasks"]],
                         ["A1", "B2"])
        self.assertEqual(result["tasks"][0]["status"], "completed")
        self.assertEqual(result["tasks"][0]["picked_quantity"], 3)

    def test_wrong_barcode_is_conflict(self):
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(wiring.preview_pick, pick_body(
                scan={"scanned_barcode": "BC-X", "quantity": 1}))
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(caught.exception.fields["reason"], "wrong_barcode")

    def test_missing_units_backorder_and_reassign(self):
        result = self.run_wiring(wiring.preview_pick, pick_body(
            missing={"found_quantity": 1}))
        self.assertEqual(result["missing_report"]["missing_quantity"], 2)
        self.assertEqual(result["missing_report"]["stageable_quantity"], 1)
        result = self.run_wiring(wiring.preview_pick, pick_body(
            reassign_to="other@example.com"))
        self.assertEqual(result["tasks"][0]["assignee"], "other@example.com")

    def test_serial_pick_requires_expected_serials(self):
        result = self.run_wiring(wiring.preview_pick, pick_body(
            allocations=[{"sku": "SKU-9", "quantity": 2, "location": "A1",
                          "expected_barcode": "BC-9",
                          "expected_serials": ["S1", "S2"]}],
            scan={"scanned_barcode": "BC-9", "quantity": 2,
                  "scanned_serials": ["S1", "S2"]}))
        self.assertEqual(result["tasks"][0]["status"], "completed")

    def test_capability_required(self):
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(wiring.preview_pick, pick_body(),
                            capabilities=("manage_orders",))
        self.assertEqual(caught.exception.status, 403)


class DispatchPreview(WiringCase):
    def test_mandatory_5_4_3_2_buckets(self):
        result = self.run_wiring(wiring.preview_dispatch, dispatch_body())
        self.assertEqual(result["state"], {
            "ordered": 5, "reserved": 1, "staged": 1, "dispatched": 2,
            "cancelled": 0, "backordered": 1, "open_quantity": 3})

    def test_dispatch_beyond_approved_is_conflict(self):
        body = dispatch_body()
        body["order"]["approved_quantity"] = 1
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(wiring.preview_dispatch, body)
        self.assertEqual(caught.exception.fields["reason"],
                         "dispatch_exceeds_approved")

    def test_incomplete_bundle_blocks_dispatch(self):
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(wiring.preview_dispatch, dispatch_body(lines=[{
                "sku": "BND-1", "quantity": 1, "kind": "bundle",
                "components_required": 3, "components_picked": 2}]))
        self.assertEqual(caught.exception.fields["reason"],
                         "incomplete_bundle_or_build")

    def test_parcels_labels_and_single_delivery_note(self):
        result = self.run_wiring(wiring.preview_dispatch, dispatch_body(
            shipment_id="SHIP-1", parcel_quantities=[1, 1],
            labels=[
                {"parcel_id": "SHIP-1-P1", "carrier": "DHL",
                 "idempotency_key": "K1", "charge_cents": 500,
                 "tracking_number": "TRK-1"},
                {"parcel_id": "SHIP-1-P2", "carrier": "DHL",
                 "idempotency_key": "K2", "charge_cents": 500},
            ],
            handoff=True))
        self.assertEqual([p["status"] for p in result["parcels"]],
                         ["handed_off", "handed_off"])
        self.assertEqual(result["delivery_note"]["delivery_note_id"],
                         "DN-SHIP-1")
        self.assertEqual(result["delivery_note"]["total_quantity"], 2)

    def test_unconfigured_carrier_fails_closed(self):
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(wiring.preview_dispatch, dispatch_body(
                shipment_id="SHIP-1", parcel_quantities=[2],
                labels=[{"parcel_id": "SHIP-1-P1", "carrier": "FedEx",
                         "idempotency_key": "K1", "charge_cents": 500}]),
                carriers=())
        self.assertEqual(caught.exception.fields["reason"],
                         "carrier_not_configured")

    def test_handoff_requires_purchased_labels(self):
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(wiring.preview_dispatch, dispatch_body(
                shipment_id="SHIP-1", parcel_quantities=[2], handoff=True))
        self.assertEqual(caught.exception.fields["reason"],
                         "label_required_before_handoff")

    def test_cancel_remainder_keeps_physical_return_control(self):
        result = self.run_wiring(wiring.preview_dispatch, dispatch_body(
            cancel_remainder=True))
        self.assertEqual(result["state"]["cancelled"], 3)
        self.assertEqual(result["state"]["dispatched"], 2)
        self.assertEqual(
            result["cancellation"]["physical_return_quantity"], 1)
        self.assertFalse(result["cancellation"]["restock_allowed"])
        result = self.run_wiring(wiring.preview_dispatch, dispatch_body(
            cancel_remainder=True, physical_return_scanned=1))
        self.assertTrue(result["cancellation"]["restock_allowed"])

    def test_strict_quantities_reject_floats_and_bools(self):
        body = dispatch_body()
        body["order"]["ordered"] = 5.0
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(wiring.preview_dispatch, body)
        self.assertEqual(caught.exception.status, 400)


if __name__ == "__main__":
    unittest.main()
