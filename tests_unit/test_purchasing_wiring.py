"""SS-03 wiring: threshold config, quotes, delivery, matching, payments."""

import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import purchasing_wiring as wiring
from smartstock.access import AccessError

COMPANY = "11111111-1111-4111-8111-111111111111"


def access(capabilities=("manage_orders", "manage_invoices")):
    return Row(actor="owner@example.com", company_id=COMPANY, capabilities=capabilities)


class WiringCase(unittest.TestCase):
    def run_wiring(self, fn, body, threshold=100000, capabilities=("manage_orders", "manage_invoices")):
        config = {"smartstock_purchase_approval_threshold_cents": threshold}
        with (
            patch.object(wiring, "require_company_access", return_value=access(capabilities)),
            patch.object(wiring.frappe, "conf", Mock(get=lambda key: config.get(key)), create=True),
        ):
            return fn({"company_id": COMPANY, **body})


class Threshold(WiringCase):
    def test_parsing(self):
        self.assertEqual(wiring.parse_threshold_cents({COMPANY: 5000}, COMPANY), 5000)
        self.assertEqual(wiring.parse_threshold_cents({"*": "7000"}, COMPANY), 7000)
        self.assertEqual(wiring.parse_threshold_cents(9000, COMPANY), 9000)
        self.assertIsNone(wiring.parse_threshold_cents(None, COMPANY))
        self.assertIsNone(wiring.parse_threshold_cents({COMPANY: -1}, COMPANY))
        self.assertIsNone(wiring.parse_threshold_cents({COMPANY: True}, COMPANY))

    def test_within_threshold_allowed(self):
        result = self.run_wiring(wiring.check_purchase_approval, {"total_cents": 50000})
        self.assertEqual(result["allowed"], True)
        self.assertEqual(result["approval_required"], False)
        self.assertEqual(result["reason"], "within_threshold")

    def test_above_threshold_needs_independent_approver(self):
        result = self.run_wiring(wiring.check_purchase_approval, {"total_cents": 150000})
        self.assertEqual((result["allowed"], result["reason"]), (False, "approval_required"))
        result = self.run_wiring(
            wiring.check_purchase_approval,
            {"total_cents": 150000, "approver": "owner@example.com"},
        )
        self.assertEqual(result["reason"], "self_approval_forbidden")
        result = self.run_wiring(
            wiring.check_purchase_approval,
            {"total_cents": 150000, "approver": "finance@example.com"},
        )
        self.assertEqual((result["allowed"], result["reason"]), (True, "approved_independently"))

    def test_unconfigured_threshold_fails_closed(self):
        result = self.run_wiring(
            wiring.check_purchase_approval, {"total_cents": 1}, threshold=None
        )
        self.assertEqual((result["allowed"], result["reason"]), (False, "threshold_not_configured"))
        self.assertIsNone(result["threshold_cents"])


class QuotesAndDelivery(WiringCase):
    def test_landed_cost_wins_over_unit_price(self):
        result = self.run_wiring(wiring.compare_supplier_quotes, {"quotes": [
            {"supplier_id": "cheap-unit", "unit_price_cents": 900, "quantity": 10,
             "lead_days": 3, "freight_cents": 2000},
            {"supplier_id": "landed", "unit_price_cents": 1000, "quantity": 10,
             "lead_days": 5, "freight_cents": 0},
        ]})
        self.assertEqual(result["recommended_supplier_id"], "landed")
        self.assertEqual(result["quotes"][0]["landed_total_cents"], 10000)

    def test_partial_delivery_outstanding_visible(self):
        result = self.run_wiring(wiring.order_delivery_status, {
            "order_lines": [{"line_id": "L1", "sku": "abc-1", "ordered_qty": 10,
                             "unit_price_cents": 100}],
            "receipt_lines": [{"receipt_line_id": "R1", "order_line_id": "L1",
                               "quantity": 6, "unit_price_cents": 100}],
        })
        self.assertEqual(result["lines"][0]["outstanding_qty"], 4)
        self.assertEqual(result["lines"][0]["status"], "partially_received")

    def test_permission_denied_without_capability(self):
        with self.assertRaises(AccessError):
            self.run_wiring(
                wiring.compare_supplier_quotes,
                {"quotes": [{"supplier_id": "s", "unit_price_cents": 1,
                             "quantity": 1, "lead_days": 0}]},
                capabilities=("view_catalog",),
            )


class MatchingAndPayments(WiringCase):
    BODY = {
        "supplier_id": "sup-1",
        "receipt_lines": [
            {"receipt_line_id": "R1", "order_line_id": "L1", "quantity": 6,
             "unit_price_cents": 10000},
            {"receipt_line_id": "R2", "order_line_id": "L1", "quantity": 4,
             "unit_price_cents": 11000},
        ],
        "invoice_lines": [
            {"invoice_ref": "INV-1", "receipt_line_id": "R1", "quantity": 6,
             "unit_price_cents": 10000},
            {"invoice_ref": "INV-2", "receipt_line_id": "R2", "quantity": 4,
             "unit_price_cents": 11000},
        ],
        "freight_cents": 6000,
    }

    def test_mandatory_example_636_464(self):
        result = self.run_wiring(wiring.match_supplier_invoices, dict(self.BODY))
        self.assertEqual(result["invoice_totals_cents"], {"INV-1": 60000, "INV-2": 44000})
        self.assertEqual(result["inventory_values_cents"], {"R1": 63600, "R2": 46400})
        self.assertEqual(result["total_cents"], 104000)

    def test_duplicate_invoice_ref_rejected(self):
        body = dict(self.BODY, known_invoice_refs=["INV-1"])
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(wiring.match_supplier_invoices, body)
        self.assertEqual(caught.exception.status, 409)
        self.assertIn("duplicate_supplier_invoice_reference", str(caught.exception))

    def test_overbilling_rejected(self):
        body = dict(self.BODY)
        body["invoice_lines"] = [dict(self.BODY["invoice_lines"][0], quantity=7)]
        with self.assertRaises(AccessError):
            self.run_wiring(wiring.match_supplier_invoices, body)

    def test_partial_payment_balances_400_440(self):
        result = self.run_wiring(wiring.apply_supplier_payments, {
            "invoice_totals_cents": {"INV-1": 60000, "INV-2": 44000},
            "payments": [{"invoice_ref": "INV-1", "amount_cents": 20000}],
        })
        self.assertEqual(result["balances_cents"], {"INV-1": 40000, "INV-2": 44000})

    def test_bool_amount_never_passes(self):
        with self.assertRaises(AccessError):
            self.run_wiring(wiring.apply_supplier_payments, {
                "invoice_totals_cents": {"INV-1": 60000},
                "payments": [{"invoice_ref": "INV-1", "amount_cents": True}],
            })


if __name__ == "__main__":
    unittest.main()
