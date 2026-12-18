"""SS-11 wiring: eligibility, quarantine/inspection, credit/refund,
exchange, supplier RMA and duplicate-guard previews against
returns_policy."""

import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import returns_wiring as wiring
from smartstock.access import AccessError

COMPANY = "11111111-1111-4111-8111-111111111111"
POLICY = {"window_days": 14, "restocking_fee_cents": 500,
          "opened_goods_accepted": True}


def access(capabilities=("manage_orders",)):
    return Row(actor="ops@example.com", company_id=COMPANY,
               capabilities=capabilities)


class WiringCase(unittest.TestCase):
    def run_wiring(self, func, payload, policy=None,
                   capabilities=("manage_orders",)):
        config = {}
        if policy is not None:
            config["smartstock_return_policy"] = policy
        with (
            patch.object(wiring, "require_company_access",
                         return_value=access(capabilities)),
            patch.object(wiring.frappe, "conf",
                         Mock(get=lambda key: config.get(key)), create=True),
        ):
            return func(payload)

    def refused(self, func, payload, **kwargs):
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(func, payload, **kwargs)
        self.assertEqual(caught.exception.status, 409)
        return caught.exception.fields["reason"]


def shipment(**overrides):
    row = {"shipment_id": "SHIP-1", "customer_id": "CUST-1",
           "branch_id": "BR-1", "sku": "laptop-1", "quantity": 2,
           "unit_price_cents": 100000, "serials": ["SN-1", "SN-2"],
           "invoice_id": "INV-1", "sold_on": "2026-12-10"}
    row.update(overrides)
    return row


def request(**overrides):
    row = {"return_id": "RET-1", "shipment_id": "SHIP-1", "quantity": 1,
           "serials": ["SN-1"], "branch_id": "BR-1",
           "requested_by": "ops@example.com", "reason": "Changed mind",
           "requested_on": "2026-12-15",
           "received_by": "ops@example.com",
           "inspector": "qc@example.com"}
    row.update(overrides)
    return row


def payload(**overrides):
    body = {"company_id": COMPANY, "shipment": shipment(),
            "request": request()}
    body.update(overrides)
    return body


def case_payload(**overrides):
    body = payload(inspections=[{"key": "SN-1", "condition": "sealed",
                                 "disposition": "restock"}])
    body.update(overrides)
    return body


class EligibilityTests(WiringCase):
    def test_eligibility_ok_with_policy(self):
        result = self.run_wiring(wiring.preview_return_eligibility,
                                 payload(), policy=POLICY)
        self.assertEqual(result["route"], "ordinary_return")
        self.assertEqual(result["remaining_quantity"], 2)
        self.assertTrue(result["policy_configured"])

    def test_unconfigured_policy_fails_closed_but_no_window(self):
        result = self.run_wiring(wiring.preview_return_eligibility,
                                 payload())
        self.assertFalse(result["policy_configured"])
        # Malformed policy is also unconfigured, never invented.
        result = self.run_wiring(wiring.preview_return_eligibility,
                                 payload(), policy={"window_days": 0})
        self.assertFalse(result["policy_configured"])

    def test_window_expired_refused(self):
        body = payload(request=request(requested_on="2026-12-30"))
        reason = self.refused(wiring.preview_return_eligibility, body,
                              policy=POLICY)
        self.assertEqual(reason, "return_window_expired")

    def test_unknown_and_duplicate_serials_refused(self):
        body = payload(request=request(serials=["SN-9"]))
        self.assertIn("serial_not_in_original_shipment",
                      self.refused(wiring.preview_return_eligibility,
                                   body, policy=POLICY))
        body = payload(already_returned={"quantity": 1,
                                         "serials": ["SN-1"]})
        self.assertIn("duplicate_return_serial",
                      self.refused(wiring.preview_return_eligibility,
                                   body, policy=POLICY))

    def test_component_routes_to_repair(self):
        body = payload(shipment=shipment(
            component_of_whole_device=True, independently_billed=False))
        result = self.run_wiring(wiring.preview_return_eligibility,
                                 body, policy=POLICY)
        self.assertEqual(result["route"], "repair_or_warranty")
        self.assertFalse(result["ordinary_return_allowed"])

    def test_capability_required(self):
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(wiring.preview_return_eligibility, payload(),
                            capabilities=())
        self.assertEqual(caught.exception.status, 403)

    def test_strict_row_parsing(self):
        body = payload(shipment=shipment(quantity=True))
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(wiring.preview_return_eligibility, body)
        self.assertEqual(caught.exception.status, 400)


class CaseTests(WiringCase):
    def test_quarantine_then_restock(self):
        result = self.run_wiring(wiring.preview_return_case,
                                 case_payload(), policy=POLICY)
        self.assertEqual(result["stage"], "inspected")
        self.assertFalse(
            result["quarantined_items"][0]["available_for_sale"])
        self.assertTrue(
            result["inspected_items"][0]["available_for_sale"])
        self.assertEqual(result["disposition_summary"]["restock"], 1)

    def test_defective_never_restocks_and_scrap_needs_supervisor(self):
        body = case_payload(inspections=[{
            "key": "SN-1", "condition": "defective",
            "disposition": "restock"}])
        self.assertEqual(
            self.refused(wiring.preview_return_case, body, policy=POLICY),
            "defective_item_must_not_restock")
        body = case_payload(inspections=[{
            "key": "SN-1", "condition": "damaged", "disposition": "scrap"}])
        self.assertEqual(
            self.refused(wiring.preview_return_case, body, policy=POLICY),
            "scrap_supervisor_approval_required")

    def test_cross_branch_needs_independent_verifier(self):
        body = case_payload(request=request(branch_id="BR-2"))
        self.assertEqual(
            self.refused(wiring.preview_return_case, body, policy=POLICY),
            "cross_branch_verification_required")
        body = case_payload(request=request(
            branch_id="BR-2", cross_branch_verifier="lead@example.com"))
        result = self.run_wiring(wiring.preview_return_case, body,
                                 policy=POLICY)
        self.assertEqual(result["stage"], "inspected")

    def test_credit_then_refund_exact(self):
        body = case_payload(
            credit={"actor_role": "finance"},
            refund={"amount_cents": 100000, "paid_cents": 100000})
        result = self.run_wiring(wiring.preview_return_case, body,
                                 policy=POLICY)
        self.assertEqual(result["stage"], "refunded")
        self.assertEqual(result["credit_note"]["original_invoice_id"],
                         "INV-1")
        self.assertEqual(result["refund"]["net_refund_cents"], 99500)

    def test_refund_without_policy_refused(self):
        body = case_payload(
            credit={"actor_role": "finance"},
            refund={"amount_cents": 100000, "paid_cents": 100000})
        self.assertEqual(self.refused(wiring.preview_return_case, body),
                         "refund_policy_not_configured")

    def test_credit_role_and_closed_period_correction(self):
        body = case_payload(credit={"actor_role": "ops"})
        self.assertEqual(
            self.refused(wiring.preview_return_case, body, policy=POLICY),
            "credit_note_finance_role_required")
        body = case_payload(shipment=shipment(period_closed=True),
                            credit={"actor_role": "finance"})
        self.assertEqual(
            self.refused(wiring.preview_return_case, body, policy=POLICY),
            "linked_correction_period_required")
        body = case_payload(
            shipment=shipment(period_closed=True),
            credit={"actor_role": "finance",
                    "correction_period": "2026-12"})
        result = self.run_wiring(wiring.preview_return_case, body,
                                 policy=POLICY)
        self.assertEqual(result["credit_note"]["correction_of"], "INV-1")
        self.assertTrue(
            result["credit_note"]["original_document_preserved"])

    def test_exchange_difference_settled_exact(self):
        body = case_payload(exchange={
            "new_sale_id": "SALE-2", "replacement_sku": "laptop-2",
            "replacement_price_cents": 120000})
        result = self.run_wiring(wiring.preview_return_case, body,
                                 policy=POLICY)
        self.assertEqual(result["stage"], "exchanged")
        self.assertEqual(result["exchange"]["settlement"], "customer_pays")
        self.assertEqual(result["exchange"]["amount_cents"], 20000)

    def test_supplier_rma_after_inspection(self):
        body = case_payload(
            inspections=[{"key": "SN-1", "condition": "defective",
                          "disposition": "supplier_rma",
                          "supplier_id": "SUP-1"}],
            supplier_rma={"rma_id": "RMA-1", "supplier_id": "SUP-1",
                          "reason": "Dead on arrival"})
        result = self.run_wiring(wiring.preview_return_case, body,
                                 policy=POLICY)
        self.assertEqual(result["supplier_rma"]["serials"], ["SN-1"])
        self.assertEqual(
            result["inspected_items"][0]["status"],
            "awaiting_supplier_rma")


class GuardTests(WiringCase):
    def test_duplicate_guard_across_requests(self):
        body = {"company_id": COMPANY, "shipment": shipment(),
                "requests": [request(), request(return_id="RET-2")]}
        reason = self.refused(wiring.preview_duplicate_guard, body,
                              policy=POLICY)
        self.assertIn("duplicate_return_serial", reason)

    def test_duplicate_guard_remaining(self):
        body = {"company_id": COMPANY, "shipment": shipment(),
                "already_returned": {"quantity": 1, "serials": ["SN-2"]},
                "requests": [request()]}
        result = self.run_wiring(wiring.preview_duplicate_guard, body,
                                 policy=POLICY)
        self.assertEqual(result["returned_quantity"], 2)
        self.assertEqual(result["remaining_quantity"], 0)

    def test_original_document_immutable(self):
        body = payload(shipment=shipment(exported=True))
        self.assertEqual(
            self.refused(wiring.preview_original_document_edit, body),
            "original_document_preserved_use_linked_correction")


if __name__ == "__main__":
    unittest.main()
