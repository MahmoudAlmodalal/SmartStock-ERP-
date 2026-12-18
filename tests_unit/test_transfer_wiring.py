"""SS-05 wiring: approver/transit config, reservation preview, alternatives."""

import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import transfer_wiring as wiring
from smartstock.access import AccessError

COMPANY = "11111111-1111-4111-8111-111111111111"


def access(capabilities=("dispatch_orders",)):
    return Row(actor="requester@example.com", company_id=COMPANY,
               capabilities=capabilities)


def body(**overrides):
    payload = {
        "company_id": COMPANY,
        "approver": "manager@example.com",
        "warehouses": [
            {"warehouse_id": "WH-LOCAL"},
            {"warehouse_id": "WH-REMOTE"},
            {"warehouse_id": "WH-DEST"},
            {"warehouse_id": "WH-TRANSIT", "is_transit": True},
        ],
        "stock": [
            {"warehouse_id": "WH-LOCAL", "sku": "SKU-1", "shelf": "A1",
             "quantity": 10},
            {"warehouse_id": "WH-REMOTE", "sku": "SKU-1", "shelf": "B1",
             "quantity": 10},
        ],
        "transfer": {
            "transfer_id": "TR-1", "sku": "SKU-1", "quantity": 4,
            "source_warehouse": "WH-REMOTE",
            "destination_warehouse": "WH-DEST",
            "local_warehouse": "WH-LOCAL",
        },
    }
    payload.update(overrides)
    return payload


class WiringCase(unittest.TestCase):
    def run_wiring(self, payload, approvers=("manager@example.com",),
                   transit="WH-TRANSIT", capabilities=("dispatch_orders",)):
        config = {"smartstock_transfer_approvers": list(approvers),
                  "smartstock_transit_warehouse": transit}
        with (
            patch.object(wiring, "require_company_access",
                         return_value=access(capabilities)),
            patch.object(wiring.frappe, "conf",
                         Mock(get=lambda key: config.get(key)), create=True),
        ):
            return wiring.preview_reservation(payload)


class ConfigParsing(unittest.TestCase):
    def test_approvers_list_dict_and_fail_closed(self):
        self.assertEqual(wiring.parse_approvers(["a@x", "a@x", ""], COMPANY),
                         ("a@x",))
        self.assertEqual(wiring.parse_approvers({COMPANY: ["b@x"]}, COMPANY),
                         ("b@x",))
        self.assertEqual(wiring.parse_approvers({"*": ["c@x"]}, COMPANY),
                         ("c@x",))
        self.assertEqual(wiring.parse_approvers(None, COMPANY), ())
        self.assertEqual(wiring.parse_approvers("manager@example.com", COMPANY),
                         ())

    def test_transit_parsing(self):
        self.assertEqual(wiring.parse_transit_warehouse("WH-T", COMPANY), "WH-T")
        self.assertEqual(
            wiring.parse_transit_warehouse({COMPANY: "WH-T2"}, COMPANY), "WH-T2")
        self.assertIsNone(wiring.parse_transit_warehouse(None, COMPANY))
        self.assertIsNone(wiring.parse_transit_warehouse(42, COMPANY))


class ReservationPreview(WiringCase):
    def test_local_first_reservation_with_picking_list(self):
        result = self.run_wiring(body())
        self.assertTrue(result["reserved"])
        self.assertEqual(result["outcome"]["status"], "reserved")
        self.assertEqual(result["outcome"]["chosen_source"], "WH-LOCAL")
        self.assertEqual(result["outcome"]["reserved_qty"], 4)
        self.assertEqual(result["picking_list"], [
            {"warehouse_id": "WH-LOCAL", "shelf": "A1", "sku": "SKU-1",
             "quantity": 4, "serials": []}])

    def test_digit_string_quantity_accepted_bool_rejected(self):
        payload = body()
        payload["transfer"] = {**payload["transfer"], "quantity": "4"}
        self.assertTrue(self.run_wiring(payload)["reserved"])
        payload["transfer"] = {**payload["transfer"], "quantity": True}
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(payload)
        self.assertEqual(caught.exception.status, 400)

    def test_unconfigured_approvers_fail_closed(self):
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(body(), approvers=())
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(caught.exception.fields["reason"],
                         "approver_not_authorized")

    def test_self_approval_denied(self):
        payload = body(approver="requester@example.com")
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(payload, approvers=("requester@example.com",))
        self.assertEqual(caught.exception.fields["reason"],
                         "self_approval_denied")

    def test_insufficient_stock_returns_alternatives_local_first(self):
        payload = body()
        payload["transfer"] = {**payload["transfer"], "quantity": 25}
        result = self.run_wiring(payload)
        self.assertFalse(result["reserved"])
        self.assertEqual(result["reason"], "insufficient_stock")
        self.assertEqual([a["warehouse_id"] for a in result["alternatives"]],
                         ["WH-LOCAL", "WH-REMOTE"])
        self.assertTrue(result["alternatives"][0]["is_local"])
        self.assertFalse(any(a["covers_quantity"]
                             for a in result["alternatives"]))

    def test_cross_company_warehouse_refused(self):
        payload = body()
        payload["warehouses"][1] = {"warehouse_id": "WH-REMOTE",
                                    "company_id": "other-company"}
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(payload)
        self.assertEqual(caught.exception.fields["reason"],
                         "cross_company_transfer")

    def test_permission_denied_without_capability(self):
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(body(), capabilities=("view_catalog",))
        self.assertEqual(caught.exception.status, 403)

    def test_serialized_stock_reserves_named_serials(self):
        payload = body()
        payload["stock"] = [
            {"warehouse_id": "WH-LOCAL", "sku": "SKU-1", "shelf": "A1",
             "quantity": 2, "serials": ["S1", "S2"]},
        ]
        payload["transfer"] = {**payload["transfer"], "quantity": 2,
                               "serials": ["S1", "S2"]}
        result = self.run_wiring(payload)
        self.assertTrue(result["reserved"])
        self.assertEqual(result["picking_list"][0]["serials"], ["S1", "S2"])

    def test_bad_stock_row_rejected(self):
        payload = body()
        payload["stock"] = [{"warehouse_id": "WH-LOCAL", "sku": "SKU-1",
                             "shelf": "A1", "quantity": 1.5}]
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(payload)
        self.assertEqual(caught.exception.status, 400)


if __name__ == "__main__":
    unittest.main()
