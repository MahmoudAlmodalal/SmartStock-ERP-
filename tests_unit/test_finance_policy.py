"""SS-12 (#48): finance, receivables, payables and reconciliation."""

import unittest
from datetime import date
from decimal import Decimal

from smartstock.finance_policy import (
    Advance,
    AgingDocument,
    AuditEntry,
    BankItem,
    CorrectionDocument,
    FinanceError,
    Payment,
    Refund,
    ShipmentLine,
    aging_report,
    allocate_payment,
    apply_advance,
    approve_refund,
    corrected_total,
    create_invoice_from_shipment,
    dispose_excess,
    excess_after_cancellation,
    identify_collection_exceptions,
    profitability,
    reconcile_ledger,
    record_advance,
    register_payment,
)

D = Decimal
ON = date(2026, 12, 18)


def invoice(**kw):
    kw.setdefault("lines", (ShipmentLine("gpu-4070", 5, 2, "100.00"),))
    return create_invoice_from_shipment(
        invoice_id="INV-1", shipment_id="SHIP-1", order_id="SO-1",
        customer_id="cust-1", company="SmartStock GmbH", currency="eur",
        issued_on=ON, due_on=date(2027, 1, 17), **kw)


def payment(**kw):
    kw.setdefault("amount", "300.00")
    kw.setdefault("order_id", "SO-1")
    return Payment("PAY-1", "cust-1", "customer", "SmartStock GmbH", "EUR",
                   method="bank_transfer", evidence_reference="TRX-1",
                   received_on=ON, recorded_by="cashier-1", **kw)


class ShipmentInvoicingTest(unittest.TestCase):
    def test_bills_delivered_quantity_only(self):
        inv = invoice(lines=(ShipmentLine("A-1", 5, 2, "100.00"),
                             ShipmentLine("B-1", 3, 0, "50.00")))
        self.assertEqual(inv.total, D("200.00"))  # not 5x100 + 3x50
        self.assertEqual([line.sku for line in inv.lines], ["A-1"])
        self.assertFalse(inv.inventory_updating)
        self.assertEqual(inv.status, "open")

    def test_one_invoice_per_shipment_and_no_delivery_no_invoice(self):
        with self.assertRaises(FinanceError):
            invoice(invoiced_shipment_ids=("SHIP-1",))
        with self.assertRaises(FinanceError):
            invoice(lines=(ShipmentLine("A-1", 5, 0, "100.00"),))
        with self.assertRaises(FinanceError):  # delivered > ordered
            ShipmentLine("A-1", 2, 3, "100.00")


class PaymentAllocationTest(unittest.TestCase):
    def test_partial_payment_then_settlement(self):
        inv = invoice()  # 200.00
        result = allocate_payment(payment(amount="120.00", order_id=None),
                                  (inv,), {"INV-1": "120.00"})
        self.assertEqual(result.invoices[0].outstanding, D("80.00"))
        self.assertEqual(result.invoices[0].status, "partially_paid")
        self.assertEqual(result.unapplied_amount, D("0.00"))
        done = allocate_payment(payment(amount="80.00", order_id=None),
                                result.invoices, {"INV-1": "80.00"})
        self.assertEqual(done.invoices[0].status, "settled")

    def test_unapplied_remainder_preserved_and_over_allocation_rejected(self):
        result = allocate_payment(payment(order_id=None), (invoice(),),
                                  {"INV-1": "150.00"})
        self.assertEqual(result.unapplied_amount, D("150.00"))  # kept, not absorbed
        with self.assertRaises(FinanceError):  # more than outstanding
            allocate_payment(payment(order_id=None), (invoice(),),
                             {"INV-1": "200.01"})
        with self.assertRaises(FinanceError):  # more than the payment itself
            allocate_payment(payment(amount="100.00", order_id=None),
                             (invoice(),), {"INV-1": "150.00"})

    def test_company_currency_and_party_boundaries(self):
        other_currency = Payment("P-2", "cust-1", "customer", "SmartStock GmbH",
                                 "USD", "10.00", "cash", "R-1", ON, "cashier-1")
        with self.assertRaises(FinanceError):
            allocate_payment(other_currency, (invoice(),), {"INV-1": "10.00"})
        other_party = Payment("P-3", "cust-9", "customer", "SmartStock GmbH",
                              "EUR", "10.00", "cash", "R-2", ON, "cashier-1")
        with self.assertRaises(FinanceError):
            allocate_payment(other_party, (invoice(),), {"INV-1": "10.00"})

    def test_payment_retry_is_idempotent_conflict_rejected(self):
        first = payment(idempotency_key="key-1")
        again, created = register_payment((first,), payment(idempotency_key="key-1"))
        self.assertFalse(created)
        self.assertIs(again, first)  # retry posts nothing twice
        with self.assertRaises(FinanceError):
            register_payment((first,), payment(amount="301.00",
                                               idempotency_key="key-1"))


class AdvanceAndExcessTest(unittest.TestCase):
    def test_mandatory_scenario_300_paid_200_delivered_100_excess(self):
        advance = record_advance(payment(), advance_id="ADV-1")  # paid 300
        self.assertEqual((advance.amount, advance.order_id), (D("300.00"), "SO-1"))
        advance, inv = apply_advance(advance, invoice(), "200.00")  # goods 200
        self.assertEqual(inv.status, "settled")
        excess = excess_after_cancellation(advance, order_cancelled=True)
        self.assertEqual(excess.amount, D("100.00"))
        self.assertEqual(excess.status, "awaiting_finance_disposition")
        refund = dispose_excess(excess, action="refund", requested_by="fin-1",
                                approved_by="fin-supervisor",
                                evidence_reference="REF-TRX-9")
        self.assertEqual(refund.amount, D("100.00"))
        self.assertEqual(refund.remaining_liability, D("0.00"))
        with self.assertRaises(FinanceError):  # no duplicated liability
            dispose_excess(refund.excess, action="retain_credit",
                           requested_by="fin-1", approved_by="fin-supervisor",
                           customer_consent=True, consent_reference="msg-1")

    def test_retention_needs_consent_and_independent_approval(self):
        excess = excess_after_cancellation(
            Advance("ADV-1", "cust-1", "SO-1", "SmartStock GmbH", "EUR", "100.00"),
            order_cancelled=True)
        with self.assertRaises(FinanceError):  # retained without consent
            dispose_excess(excess, action="retain_credit", requested_by="fin-1",
                           approved_by="fin-supervisor")
        with self.assertRaises(FinanceError):  # self-approved refund
            dispose_excess(excess, action="refund", requested_by="fin-1",
                           approved_by="fin-1", evidence_reference="X")
        kept = dispose_excess(excess, action="retain_credit",
                              requested_by="fin-1", approved_by="fin-supervisor",
                              customer_consent=True, consent_reference="msg-7")
        self.assertEqual(kept.excess.status, "retained_credit")

    def test_advance_must_match_order_and_available_amount(self):
        advance = record_advance(payment(), advance_id="ADV-1")
        with self.assertRaises(FinanceError):
            apply_advance(advance, invoice(), "300.01")
        with self.assertRaises(FinanceError):  # advance needs an order link
            record_advance(payment(order_id=None), advance_id="ADV-2")


class RefundApprovalTest(unittest.TestCase):
    def refund(self, **kw):
        kw.setdefault("amount", "100.00")
        return Refund("RF-1", "cust-1", available_credit="100.00",
                      original_payment_id="PAY-1", evidence_reference="TRX-1",
                      requested_by="fin-1", **kw)

    def test_independent_supervisor_approval(self):
        approved = approve_refund(self.refund(), approved_by="fin-supervisor",
                                  approver_role="finance_supervisor")
        self.assertEqual(approved.status, "approved")
        with self.assertRaises(FinanceError):  # requester approving own refund
            approve_refund(self.refund(), approved_by="fin-1",
                           approver_role="finance_supervisor")
        with self.assertRaises(FinanceError):  # not a finance supervisor
            approve_refund(self.refund(), approved_by="cashier-1",
                           approver_role="cashier")

    def test_refund_capped_by_available_credit_and_evidence_required(self):
        with self.assertRaises(FinanceError):
            self.refund(amount="100.01")
        with self.assertRaises(FinanceError):
            Refund("RF-2", "cust-1", "10.00", "10.00", "PAY-1", "",
                   requested_by="fin-1")


class AgingTest(unittest.TestCase):
    def docs(self):
        return (
            AgingDocument("INV-A", "cust-1", "customer", date(2026, 11, 1),
                          date(2026, 12, 1), "500.00",
                          settlements=((date(2026, 12, 10), "200.00"),)),
            AgingDocument("INV-B", "cust-2", "customer", date(2026, 12, 15),
                          date(2027, 1, 14), "300.00"),
            AgingDocument("BILL-1", "sup-1", "supplier", date(2026, 9, 1),
                          date(2026, 10, 1), "900.00"),
        )

    def test_customer_aging_buckets(self):
        report = aging_report(self.docs(), party_kind="customer", as_of=ON)
        self.assertEqual(report.buckets["1_30"], D("300.00"))   # 500 - 200 paid
        self.assertEqual(report.buckets["current"], D("300.00"))
        self.assertEqual(report.total_outstanding, D("600.00"))
        self.assertEqual(report.overdue_total, D("300.00"))

    def test_supplier_aging_and_historical_cutoff(self):
        supplier = aging_report(self.docs(), party_kind="supplier", as_of=ON)
        self.assertEqual(supplier.buckets["61_90"], D("900.00"))
        # As of 5 Dec the 10 Dec settlement and 15 Dec invoice do not exist yet.
        historical = aging_report(self.docs(), party_kind="customer",
                                  as_of=date(2026, 12, 5))
        self.assertEqual(historical.total_outstanding, D("500.00"))
        self.assertEqual(historical.buckets["1_30"], D("500.00"))


class ExceptionsCorrectionsProfitTest(unittest.TestCase):
    def test_rejected_checks_and_unmatched_transfers_identified(self):
        items = (
            BankItem("B-1", "check", "250.00", "CHK-1", status="rejected"),
            BankItem("B-2", "transfer", "400.00", "TRF-1", status="unmatched"),
            BankItem("B-3", "transfer", "100.00", "TRF-2", status="cleared",
                     matched_payment_id="PAY-1"),
        )
        exceptions = identify_collection_exceptions(items)
        self.assertEqual([i.item_id for i in exceptions.rejected_checks], ["B-1"])
        self.assertEqual([i.item_id for i in exceptions.unmatched_transfers], ["B-2"])
        self.assertEqual(exceptions.exception_total, D("650.00"))

    def test_correction_document_preserves_historical_total(self):
        correction = CorrectionDocument("COR-1", "INV-1", "-20.00",
                                        "price correction", date(2027, 1, 5),
                                        "accountant-1")
        self.assertEqual(corrected_total("200.00", (correction,),
                                         original_document_id="INV-1",
                                         as_of=ON), D("200.00"))
        self.assertEqual(corrected_total("200.00", (correction,),
                                         original_document_id="INV-1",
                                         as_of=date(2027, 1, 31)), D("180.00"))

    def test_profit_contribution_after_freight_and_zero_revenue(self):
        result = profitability(revenue="1000.00", cogs="600.00",
                               freight_charges=("50.00", (date(2027, 2, 1), "999.00")),
                               as_of=ON)  # delayed charge after cutoff excluded
        self.assertEqual(result.gross_profit, D("400.00"))
        self.assertEqual(result.contribution, D("350.00"))
        self.assertEqual(result.contribution_margin_percent, D("35.00"))
        zero = profitability(revenue="0.00", cogs="0.00",
                             freight_charges=("10.00",))
        self.assertEqual(zero.contribution, D("-10.00"))
        self.assertIsNone(zero.contribution_margin_percent)


class ReconciliationAndMoneyTest(unittest.TestCase):
    def test_exact_ledger_reconciliation(self):
        balanced = reconcile_ledger(ledger_total="600.00",
                                    subledger_amounts=("300.00", "300.00"))
        self.assertTrue(balanced.balanced)
        off = reconcile_ledger(ledger_total="600.01",
                               subledger_amounts=("300.00", "300.00"),
                               unmatched_references=("TRF-9",))
        self.assertFalse(off.balanced)
        self.assertEqual(off.difference, D("0.01"))  # a cent is a difference

    def test_money_is_decimal_and_floats_or_subcents_rejected(self):
        self.assertIsInstance(invoice().total, Decimal)
        for bad in (1.5, True, "10.001", "abc", None, "-5.00"):
            with self.assertRaises(FinanceError):
                payment(amount=bad)

    def test_every_money_movement_is_traceable(self):
        entry = AuditEntry("AE-1", "refund", "RF-1", "100.00", "fin-supervisor",
                           "REF-TRX-9", ON)
        self.assertEqual(entry.evidence_reference, "REF-TRX-9")
        with self.assertRaises(FinanceError):  # no evidence, no traceability
            AuditEntry("AE-2", "payment", "PAY-1", "10.00", "cashier-1", "", ON)


if __name__ == "__main__":
    unittest.main()
