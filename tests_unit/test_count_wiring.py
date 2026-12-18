"""SS-06 wiring: reviewer/threshold config, blind count preview, correction."""

import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import count_wiring as wiring
from smartstock.access import AccessError

COMPANY = "11111111-1111-4111-8111-111111111111"


def access(capabilities=("manage_stock_counts",)):
    return Row(actor="counter@example.com", company_id=COMPANY,
               capabilities=capabilities)


def body(**overrides):
    payload = {
        "company_id": COMPANY,
        "scopes": [{
            "warehouse_id": "WH-1", "sku": "SKU-1", "on_hand": 10,
            "unit_value_cents": 500,
            "reservations": [{"reservation_id": "R-1", "quantity": 8}],
        }],
        "count": {"count_id": "C-1", "warehouse_id": "WH-1", "sku": "SKU-1",
                  "physical_qty": 6},
    }
    payload.update(overrides)
    return payload


class WiringCase(unittest.TestCase):
    def run_wiring(self, payload, reviewers=("reviewer@example.com",),
                   threshold=100000, capabilities=("manage_stock_counts",)):
        config = {"smartstock_count_reviewers": list(reviewers),
                  "smartstock_count_financial_threshold_cents": threshold}
        with (
            patch.object(wiring, "require_company_access",
                         return_value=access(capabilities)),
            patch.object(wiring.frappe, "conf",
                         Mock(get=lambda key: config.get(key)), create=True),
        ):
            return wiring.preview_count(payload)


class ConfigParsing(unittest.TestCase):
    def test_reviewers_list_dict_and_fail_closed(self):
        self.assertEqual(wiring.parse_reviewers(["a@x", "a@x", ""], COMPANY),
                         ("a@x",))
        self.assertEqual(wiring.parse_reviewers({COMPANY: ["b@x"]}, COMPANY),
                         ("b@x",))
        self.assertEqual(wiring.parse_reviewers({"*": ["c@x"]}, COMPANY),
                         ("c@x",))
        self.assertEqual(wiring.parse_reviewers(None, COMPANY), ())
        self.assertEqual(wiring.parse_reviewers("reviewer@example.com", COMPANY),
                         ())

    def test_threshold_parsing_fails_closed_to_zero(self):
        self.assertEqual(wiring.parse_threshold_cents(5000, COMPANY), 5000)
        self.assertEqual(
            wiring.parse_threshold_cents({COMPANY: "2500"}, COMPANY), 2500)
        self.assertEqual(wiring.parse_threshold_cents(None, COMPANY), 0)
        self.assertEqual(wiring.parse_threshold_cents(-5, COMPANY), 0)
        self.assertEqual(wiring.parse_threshold_cents(True, COMPANY), 0)


class CountPreview(WiringCase):
    def test_discrepancy_requires_recount_and_view_stays_blind(self):
        result = self.run_wiring(body())
        self.assertEqual(result["outcome"]["status"], "recount_required")
        self.assertTrue(result["outcome"]["discrepancy_hold"])
        self.assertEqual(result["reviewer_view"]["expected_qty"], 10)
        self.assertEqual(result["reviewer_view"]["variance_qty"], -4)
        for hidden in ("expected_qty", "on_hand", "reserved", "variance_qty"):
            self.assertNotIn(hidden, result["counter_view"])

    def test_mandatory_correction_10_8_6_to_6_6_0(self):
        payload = body()
        payload["count"] = {**payload["count"],
                            "recount": {"actor": "recounter@example.com",
                                        "physical_qty": 6},
                            "approve": {"reviewer": "reviewer@example.com",
                                        "release_unsupported_qty": 2}}
        result = self.run_wiring(payload)
        outcome = result["outcome"]
        self.assertEqual(outcome["status"], "corrected")
        self.assertEqual((outcome["on_hand"], outcome["reserved"],
                          outcome["available"]), (6, 6, 0))
        self.assertEqual(outcome["released_qty"], 2)
        self.assertFalse(outcome["discrepancy_hold"])
        self.assertEqual([e["phase"] for e in
                          result["reviewer_view"]["evidence"]],
                         ["original", "recount"])

    def test_exact_count_ready_for_review(self):
        payload = body()
        payload["count"] = {**payload["count"], "physical_qty": "10"}
        result = self.run_wiring(payload)
        self.assertEqual(result["outcome"]["status"], "ready_for_review")
        self.assertFalse(result["outcome"]["discrepancy_hold"])

    def test_bool_physical_qty_rejected(self):
        payload = body()
        payload["count"] = {**payload["count"], "physical_qty": True}
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(payload)
        self.assertEqual(caught.exception.status, 400)

    def test_unconfigured_reviewers_fail_closed(self):
        payload = body()
        payload["count"] = {**payload["count"], "physical_qty": 10,
                            "approve": {"reviewer": "reviewer@example.com"}}
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(payload, reviewers=())
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(caught.exception.fields["reason"],
                         "reviewer_not_authorized")

    def test_self_approval_denied(self):
        payload = body()
        payload["count"] = {**payload["count"], "physical_qty": 10,
                            "approve": {"reviewer": "counter@example.com"}}
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(payload, reviewers=("counter@example.com",))
        self.assertEqual(caught.exception.fields["reason"],
                         "self_approval_denied")

    def test_unconfigured_threshold_requires_finance_role(self):
        payload = body()
        payload["count"] = {**payload["count"],
                            "recount": {"actor": "recounter@example.com",
                                        "physical_qty": 6},
                            "approve": {"reviewer": "reviewer@example.com",
                                        "release_unsupported_qty": 2}}
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(payload, threshold=None)
        self.assertEqual(caught.exception.fields["reason"],
                         "financial_threshold_requires_finance")
        payload["count"]["approve"]["reviewer_role"] = "finance"
        result = self.run_wiring(payload, threshold=None)
        self.assertEqual(result["outcome"]["status"], "corrected")

    def test_permission_denied_without_capability(self):
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(body(), capabilities=("view_stock",))
        self.assertEqual(caught.exception.status, 403)

    def test_serial_discrepancy_missing_and_unexpected(self):
        payload = body(scopes=[{
            "warehouse_id": "WH-1", "sku": "SKU-1", "on_hand": 3,
            "shelf_quantities": {"A1": 3},
            "shelf_serials": {"A1": ["S-A", "S-B", "S-C"]},
        }])
        payload["count"] = {**payload["count"], "physical_qty": 3,
                            "serials": ["S-A", "S-B", "S-D"]}
        result = self.run_wiring(payload)
        self.assertEqual(result["outcome"]["status"], "recount_required")
        self.assertEqual(result["outcome"]["missing_serials"], ["S-C"])
        self.assertEqual(result["outcome"]["unexpected_serials"], ["S-D"])

    def test_bad_scope_row_rejected(self):
        payload = body()
        payload["scopes"] = [{**payload["scopes"][0], "on_hand": 1.5}]
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(payload)
        self.assertEqual(caught.exception.status, 400)


if __name__ == "__main__":
    unittest.main()
