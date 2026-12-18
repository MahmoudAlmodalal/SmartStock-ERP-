"""SS-12 wiring: shipment invoice, payment/allocation/advance,
excess disposition, refund approval, aging, collection exceptions,
corrections, profitability and reconciliation previews against
finance_policy."""

import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import finance_wiring as wiring
from smartstock.access import AccessError

COMPANY = "11111111-1111-4111-8111-111111111111"
BASE = {"company_id": COMPANY, "company": "SmartStock Co",
        "currency": "USD"}


def access(capabilities=("manage_orders",)):
    return Row(actor="ops@example.com", company_id=COMPANY,
               capabilities=capabilities)


class WiringCase(unittest.TestCase):
    def run_wiring(self, func, payload, supervisors=None,
                   capabilities=("manage_orders",)):
        config = {}
        if supervisors is not None:
            config["smartstock_finance_supervisors"] = supervisors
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


def invoice_body(**overrides):
    body = dict(BASE, invoice_id="INV-1", shipment_id="SHIP-1",
                order_id="ORD-1", customer_id="CUST-1",
                issued_on="2026-12-10", due_on="2026-12-24",
                lines=[{"sku": "laptop-1", "ordered_quantity": 3,
                        "delivered_quantity": 2,
                        "unit_price_cents": 15000},
                       {"sku": "mouse-1", "ordered_quantity": 1,
                        "delivered_quantity": 0,
                        "unit_price_cents": 2000}])
    body.update(overrides)
    return body


def payment_row(**overrides):
    row = {"payment_id": "PAY-1", "party_id": "CUST-1",
           "party_kind": "customer", "amount_cents": 30000,
           "method": "bank_transfer", "evidence_reference": "TRX-1",
           "received_on": "2026-12-11", "recorded_by": "ops@example.com"}
    row.update(overrides)
    return row


def invoice_row(**overrides):
    row = {"invoice_id": "INV-1", "shipment_id": "SHIP-1",
           "order_id": "ORD-1", "customer_id": "CUST-1",
           "issued_on": "2026-12-10", "due_on": "2026-12-24",
           "lines": [{"sku": "laptop-1", "ordered_quantity": 2,
                      "delivered_quantity": 2,
                      "unit_price_cents": 15000}]}
    row.update(overrides)
    return row


class ShipmentInvoiceTests(WiringCase):
    def test_bills_delivered_only_no_inventory_update(self):
        result = self.run_wiring(wiring.preview_shipment_invoice,
                                 invoice_body())
        self.assertEqual(result["total"], "300.00")
        self.assertEqual(result["outstanding"], "300.00")
        self.assertEqual(result["status"], "open")
        self.assertFalse(result["inventory_updating"])
        self.assertEqual(len(result["lines"]), 1)

    def test_duplicate_shipment_refused(self):
        reason = self.refused(
            wiring.preview_shipment_invoice,
            invoice_body(invoiced_shipment_ids=["SHIP-1"]))
        self.assertEqual(reason, "shipment_already_invoiced")

    def test_float_cents_rejected(self):
        body = invoice_body()
        body["lines"][0]["unit_price_cents"] = 150.0
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(wiring.preview_shipment_invoice, body)
        self.assertEqual(caught.exception.status, 400)

    def test_capability_required(self):
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(wiring.preview_shipment_invoice,
                            invoice_body(), capabilities=())
        self.assertEqual(caught.exception.status, 403)


class PaymentTests(WiringCase):
    def test_idempotent_retry_returns_original(self):
        body = dict(BASE, existing_payments=[
                        payment_row(idempotency_key="KEY-1")],
                    payment=payment_row(payment_id="PAY-2",
                                        idempotency_key="KEY-1"))
        result = self.run_wiring(wiring.preview_payment_registration, body)
        self.assertFalse(result["created"])
        self.assertEqual(result["payment_id"], "PAY-1")

    def test_idempotency_conflict_refused(self):
        body = dict(BASE, existing_payments=[
                        payment_row(idempotency_key="KEY-1")],
                    payment=payment_row(payment_id="PAY-2",
                                        amount_cents=10000,
                                        idempotency_key="KEY-1"))
        self.assertEqual(
            self.refused(wiring.preview_payment_registration, body),
            "idempotency_conflict")

    def test_mandatory_300_200_100_allocation(self):
        # 300.00 payment, 200.00 allocated to the 300.00 invoice,
        # 100.00 preserved unapplied, invoice outstanding 100.00.
        body = dict(BASE, payment=payment_row(),
                    invoices=[invoice_row()],
                    allocations={"INV-1": 20000})
        result = self.run_wiring(wiring.preview_payment_allocation, body)
        self.assertEqual(result["unapplied_amount"], "100.00")
        self.assertEqual(result["invoices"][0]["outstanding"], "100.00")
        self.assertEqual(result["invoices"][0]["status"], "partially_paid")

    def test_allocation_exceeding_outstanding_refused(self):
        body = dict(BASE, payment=payment_row(amount_cents=40000),
                    invoices=[invoice_row()],
                    allocations={"INV-1": 40000})
        self.assertEqual(
            self.refused(wiring.preview_payment_allocation, body),
            "allocation_exceeds_outstanding")


class AdvanceTests(WiringCase):
    def test_advance_record_and_apply(self):
        body = dict(BASE, advance_id="ADV-1",
                    payment=payment_row(order_id="ORD-1"),
                    invoice=invoice_row(), apply_cents=10000)
        result = self.run_wiring(wiring.preview_advance, body)
        self.assertEqual(result["available"], "200.00")
        self.assertEqual(result["invoice"]["outstanding"], "200.00")
        self.assertEqual(result["source_payment_id"], "PAY-1")

    def test_advance_requires_order_link(self):
        body = dict(BASE, advance_id="ADV-1", payment=payment_row())
        self.assertEqual(self.refused(wiring.preview_advance, body),
                         "advance_requires_order_linked_customer_payment")

    def excess_body(self, **overrides):
        body = dict(BASE, advance={"advance_id": "ADV-1",
                                   "customer_id": "CUST-1",
                                   "order_id": "ORD-1",
                                   "amount_cents": 10000},
                    order_cancelled=True, action="retain_credit",
                    requested_by="ops@example.com",
                    approved_by="fin@example.com",
                    customer_consent=True, consent_reference="CONSENT-1")
        body.update(overrides)
        return body

    def test_excess_retained_with_consent(self):
        result = self.run_wiring(wiring.preview_excess_disposition,
                                 self.excess_body())
        self.assertEqual(result["status"], "retained_credit")
        self.assertEqual(result["remaining_liability"], "0.00")

    def test_excess_retention_without_consent_refused(self):
        self.assertEqual(
            self.refused(wiring.preview_excess_disposition,
                         self.excess_body(customer_consent=False)),
            "retention_requires_customer_consent")


class RefundTests(WiringCase):
    def refund_body(self, **overrides):
        body = dict(BASE, approved_by="fin@example.com",
                    refund={"refund_id": "REF-1", "customer_id": "CUST-1",
                            "amount_cents": 5000,
                            "available_credit_cents": 10000,
                            "original_payment_id": "PAY-1",
                            "evidence_reference": "TRX-1",
                            "requested_by": "ops@example.com"})
        body.update(overrides)
        return body

    def test_configured_supervisor_approves(self):
        result = self.run_wiring(wiring.preview_refund_approval,
                                 self.refund_body(),
                                 supervisors=["fin@example.com"])
        self.assertEqual(result["status"], "approved")

    def test_unconfigured_supervisors_fail_closed(self):
        self.assertEqual(
            self.refused(wiring.preview_refund_approval,
                         self.refund_body()),
            "finance_supervisor_required")

    def test_self_approval_refused(self):
        body = self.refund_body(approved_by="ops@example.com")
        self.assertEqual(
            self.refused(wiring.preview_refund_approval, body,
                         supervisors=["ops@example.com"]),
            "independent_approval_required")


class ReportTests(WiringCase):
    def test_aging_historical_cutoff(self):
        body = dict(BASE, party_kind="customer", as_of="2026-12-31",
                    documents=[{"document_id": "INV-1",
                                "party_id": "CUST-1",
                                "party_kind": "customer",
                                "issued_on": "2026-11-01",
                                "due_on": "2026-11-15",
                                "amount_cents": 30000,
                                "settlements": [
                                    {"settled_on": "2026-12-20",
                                     "amount_cents": 10000},
                                    {"settled_on": "2027-01-05",
                                     "amount_cents": 20000}]}])
        result = self.run_wiring(wiring.preview_aging_report, body)
        # Later (2027) settlement invisible at cutoff: 200.00, 46d overdue.
        self.assertEqual(result["buckets"]["31_60"], "200.00")
        self.assertEqual(result["total_outstanding"], "200.00")
        self.assertEqual(result["overdue_total"], "200.00")

    def test_collection_exceptions_named(self):
        body = dict(BASE, items=[
            {"item_id": "CHK-1", "kind": "check", "amount_cents": 5000,
             "reference": "CHK-9", "status": "rejected"},
            {"item_id": "TRF-1", "kind": "transfer", "amount_cents": 7000,
             "reference": "TRF-9", "status": "unmatched"},
            {"item_id": "TRF-2", "kind": "transfer", "amount_cents": 9000,
             "reference": "TRF-10", "status": "cleared",
             "matched_payment_id": "PAY-1"}])
        result = self.run_wiring(wiring.preview_collection_exceptions, body)
        self.assertEqual(result["exception_total"], "120.00")
        self.assertEqual(len(result["cleared"]), 1)

    def test_corrected_total_as_of(self):
        body = dict(BASE, original_document_id="INV-1",
                    original_amount_cents=30000, as_of="2026-12-31",
                    corrections=[
                        {"correction_id": "COR-1",
                         "original_document_id": "INV-1",
                         "amount_delta_cents": -5000,
                         "reason": "Price fix", "issued_on": "2026-12-20",
                         "recorded_by": "fin@example.com"},
                        {"correction_id": "COR-2",
                         "original_document_id": "INV-1",
                         "amount_delta_cents": -1000,
                         "reason": "Late fix", "issued_on": "2027-01-10",
                         "recorded_by": "fin@example.com"}])
        result = self.run_wiring(wiring.preview_corrected_total, body)
        self.assertEqual(result["corrected_total"], "250.00")

    def test_profitability_after_freight(self):
        body = dict(BASE, revenue_cents=100000, cogs_cents=60000,
                    freight_charges=[{"amount_cents": 5000},
                                     {"charged_on": "2027-01-05",
                                      "amount_cents": 3000}],
                    as_of="2026-12-31")
        result = self.run_wiring(wiring.preview_profitability, body)
        self.assertEqual(result["gross_profit"], "400.00")
        self.assertEqual(result["contribution"], "350.00")
        self.assertEqual(result["contribution_margin_percent"], "35.00")

    def test_reconciliation_exact_difference(self):
        body = dict(BASE, ledger_total_cents=30000,
                    subledger_amounts_cents=[20000, 9999],
                    unmatched_references=["TRX-9"])
        result = self.run_wiring(wiring.preview_reconciliation, body)
        self.assertEqual(result["difference"], "0.01")
        self.assertFalse(result["balanced"])


if __name__ == "__main__":
    unittest.main()
