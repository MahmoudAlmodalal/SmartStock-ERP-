import unittest
from dataclasses import replace
from decimal import Decimal

from smartstock.supplier_bill_matching import BillMatchError, BillSelection, ReceiptLotLine
from smartstock.supplier_bill_reconciliation import (
    InvoiceLotLink, PostedLotEvidence, SubmittedInvoiceLine, match_after_reconciliation, verified_billed_quantities,
)


class TestSupplierBillReconciliation(unittest.TestCase):
    def setUp(self):
        self.lots = [PostedLotEvidence(ReceiptLotLine("lot-1", 6, Decimal(100)), "RAM"),
                     PostedLotEvidence(ReceiptLotLine("lot-2", 4, Decimal(110)), "RAM")]
        self.first = SubmittedInvoiceLine("purchase-1", "invoice-item-1", "RAM", 6, Decimal(100))
        self.link = InvoiceLotLink(self.first.invoice_id, self.first.invoice_line_id, "lot-1")

    def test_first_submitted_invoice_reserves_only_its_exact_lot(self):
        current = verified_billed_quantities(self.lots, [self.first], [self.link], verified_invoice_coverage=True)
        self.assertEqual(current, {"lot-1": 6})
        second = match_after_reconciliation(self.lots, [self.first], [self.link], [BillSelection("lot-2", 4)],
                                            verified_invoice_coverage=True)
        self.assertEqual((self.first.qty * self.first.rate, second[0].amount), (Decimal(600), Decimal(440)))
        with self.assertRaises(BillMatchError) as error:
            match_after_reconciliation(self.lots, [self.first], [self.link], [BillSelection("lot-1", 1)],
                                       verified_invoice_coverage=True)
        self.assertEqual(error.exception.code, "bill_exceeds_unbilled")

    def test_unknown_invoice_coverage_or_missing_legacy_links_cannot_mean_unbilled(self):
        for rows, links, complete in (([], [], False), ([self.first], [], True), ([], [self.link], True)):
            with self.subTest(rows=rows, links=links, complete=complete), self.assertRaises(BillMatchError) as error:
                verified_billed_quantities(self.lots, rows, links, verified_invoice_coverage=complete)
            self.assertEqual(error.exception.code, "invoice_reconciliation_pending")
        self.assertEqual(verified_billed_quantities(self.lots, [], [], verified_invoice_coverage=True), {})

    def test_duplicate_or_mismatched_rows_and_existing_overbilling_block_the_next_bill(self):
        for rows, links in (([self.first, self.first], [self.link]), ([self.first], [self.link, self.link]),
                            ([self.first], [replace(self.link, receipt_line_id="lot-2")]),
                            ([replace(self.first, item_code="OTHER")], [self.link]),
                            ([replace(self.first, qty=7)], [self.link])):
            with self.subTest(rows=rows, links=links), self.assertRaises(BillMatchError) as error:
                verified_billed_quantities(self.lots, rows, links, verified_invoice_coverage=True)
            self.assertEqual(error.exception.code, "invoice_reconciliation_pending")

    def test_multiple_active_invoices_account_for_their_units_on_the_same_lot(self):
        lines = [replace(self.first, qty=2), replace(self.first, invoice_id="purchase-2", invoice_line_id="invoice-item-2", qty=3)]
        links = [InvoiceLotLink(line.invoice_id, line.invoice_line_id, "lot-1") for line in lines]
        self.assertEqual(verified_billed_quantities(self.lots, lines, links, verified_invoice_coverage=True), {"lot-1": 5})
        matched = match_after_reconciliation(self.lots, lines, links, [BillSelection("lot-1", 1)], verified_invoice_coverage=True)
        self.assertEqual(matched[0].amount, Decimal(100))
