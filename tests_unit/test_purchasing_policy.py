"""SS-03 (#39): purchasing, supplier agreements and invoice matching."""

import unittest

from smartstock.purchasing_policy import (
    InvoiceLine,
    OrderLine,
    PurchasingError,
    ReceiptLine,
    SupplierCreditRegister,
    SupplierQuote,
    allocate_freight,
    amend_price,
    apply_payments,
    close_undelivered,
    compare_quotes,
    delivery_state,
    inventory_values,
    late_freight_adjustment,
    match_invoices,
    price_discrepancy,
    purchase_approval,
)

EUR = 100  # cents per euro, for the mandatory acceptance example


class QuoteAndApprovalTest(unittest.TestCase):
    def test_compare_price_lead_freight_warranty_on_landed_cost(self):
        cheap_slow = SupplierQuote("sup-a", 10000, 10, lead_days=14, freight_cents=5000)
        dear_fast = SupplierQuote("sup-b", 10300, 10, lead_days=3, freight_cents=0,
                                  warranty_months=24)
        ranked = compare_quotes([cheap_slow, dear_fast])
        self.assertEqual(ranked[0].supplier_id, "sup-b")  # 1030.00 landed < 1050.00
        with self.assertRaises(PurchasingError):
            compare_quotes([cheap_slow, SupplierQuote("sup-c", 1, 5, lead_days=1)])

    def test_approval_threshold_and_no_self_approval(self):
        self.assertTrue(purchase_approval(50000, 100000, requester="buyer").allowed)
        self.assertFalse(purchase_approval(150000, 100000, requester="buyer").allowed)
        self.assertFalse(purchase_approval(150000, 100000, requester="buyer",
                                           approver="buyer").allowed)
        self.assertTrue(purchase_approval(150000, 100000, requester="buyer",
                                          approver="manager").allowed)

    def test_zero_tolerance_price_discrepancy(self):
        self.assertTrue(price_discrepancy(10000, 10000, requester="finance").allowed)
        one_cent = price_discrepancy(10000, 10001, requester="finance")
        self.assertTrue(one_cent.approval_required)
        self.assertFalse(one_cent.allowed)


class DeliveryTest(unittest.TestCase):
    def setUp(self):
        self.order = OrderLine("po-1", "gpu-4070", 10, 100 * EUR)

    def test_partial_delivery_outstanding_visible_and_close(self):
        receipts = [ReceiptLine("r-1", "po-1", 6, 100 * EUR)]
        state = delivery_state(self.order, receipts)
        self.assertEqual((state.received_qty, state.outstanding_qty), (6, 4))
        self.assertEqual(state.status, "partially_received")
        closed = close_undelivered(self.order, receipts)
        self.assertEqual((closed.outstanding_qty, closed.status), (0, "closed"))

    def test_amended_price_applies_only_to_outstanding(self):
        receipts = [ReceiptLine("r-1", "po-1", 6, 100 * EUR)]
        valuation = amend_price(self.order, receipts, 110 * EUR)
        self.assertEqual(valuation.received_value_cents, 600 * EUR)  # unchanged
        self.assertEqual(valuation.outstanding_value_cents, 440 * EUR)
        self.assertEqual(valuation.total_cents, 1040 * EUR)


class MandatoryAcceptanceTest(unittest.TestCase):
    """#39 example: 6 @ 100 + 4 @ 110, freight 60, pay 200 on invoice one."""

    def setUp(self):
        self.receipts = [ReceiptLine("r-1", "po-1", 6, 100 * EUR),
                         ReceiptLine("r-2", "po-1", 4, 110 * EUR)]
        self.invoices = [InvoiceLine("inv-1", "r-1", 6, 100 * EUR),
                         InvoiceLine("inv-2", "r-2", 4, 110 * EUR)]

    def test_invoice_matching_freight_valuation_and_payments(self):
        matched = match_invoices(self.receipts, self.invoices, supplier_id="sup-a")
        self.assertEqual(matched.invoice_totals, {"inv-1": 600 * EUR, "inv-2": 440 * EUR})
        allocations = allocate_freight(self.receipts, 60 * EUR, method="quantity")
        values = inventory_values(self.receipts, allocations)
        self.assertEqual(values, {"r-1": 636 * EUR, "r-2": 464 * EUR})
        self.assertEqual(sum(values.values()), 1100 * EUR)
        balances = apply_payments(matched.invoice_totals, [("inv-1", 200 * EUR)])
        self.assertEqual(balances, {"inv-1": 400 * EUR, "inv-2": 440 * EUR})

    def test_late_adjustment_after_dispatching_two_from_first_lot(self):
        allocations = allocate_freight(self.receipts, 60 * EUR, method="quantity")
        adjustment = late_freight_adjustment(allocations["r-1"], total_qty=6,
                                             dispatched_qty=2)
        self.assertEqual(adjustment.dispatched_adjustment_cents, 12 * EUR)
        self.assertEqual(adjustment.inventory_adjustment_cents, 24 * EUR)
        self.assertEqual(adjustment.inventory_adjustment_cents
                         + adjustment.dispatched_adjustment_cents, allocations["r-1"])

    def test_no_unit_billed_twice_and_no_overbilling(self):
        double = self.invoices + [InvoiceLine("inv-3", "r-1", 1, 100 * EUR)]
        with self.assertRaises(PurchasingError):
            match_invoices(self.receipts, double, supplier_id="sup-a")

    def test_duplicate_invoice_reference_and_price_discrepancy_rejected(self):
        with self.assertRaises(PurchasingError):
            match_invoices(self.receipts, self.invoices, supplier_id="sup-a",
                           known_invoice_refs=("inv-1",))
        wrong_price = [InvoiceLine("inv-9", "r-1", 6, 101 * EUR)]
        with self.assertRaises(PurchasingError):
            match_invoices(self.receipts, wrong_price, supplier_id="sup-a")
        with self.assertRaises(PurchasingError):
            match_invoices(self.receipts, [InvoiceLine("inv-9", "nope", 1, 1)],
                           supplier_id="sup-a")

    def test_partial_invoices_per_receipt_line(self):
        partial = [InvoiceLine("inv-1", "r-1", 4, 100 * EUR),
                   InvoiceLine("inv-2", "r-1", 2, 100 * EUR)]
        matched = match_invoices(self.receipts, partial, supplier_id="sup-a")
        self.assertEqual(matched.unbilled_by_receipt_line["r-1"], 0)
        self.assertEqual(matched.unbilled_by_receipt_line["r-2"], 4)

    def test_overpayment_rejected(self):
        with self.assertRaises(PurchasingError):
            apply_payments({"inv-1": 600 * EUR}, [("inv-1", 601 * EUR)])


class FreightAllocationTest(unittest.TestCase):
    def test_value_and_explicit_methods_exact_to_cent(self):
        lines = [ReceiptLine("r-1", "po-1", 1, 333), ReceiptLine("r-2", "po-1", 1, 333),
                 ReceiptLine("r-3", "po-1", 1, 334)]
        by_value = allocate_freight(lines, 100, method="value")
        self.assertEqual(sum(by_value.values()), 100)
        explicit = allocate_freight(lines, 100, method="explicit",
                                    explicit={"r-1": 50, "r-2": 30, "r-3": 20})
        self.assertEqual(explicit["r-1"], 50)
        with self.assertRaises(PurchasingError):
            allocate_freight(lines, 100, method="explicit",
                             explicit={"r-1": 50, "r-2": 30, "r-3": 19})


class CreditReturnTest(unittest.TestCase):
    def test_price_only_credit_then_physical_return_no_duplicate(self):
        register = SupplierCreditRegister()
        line = ReceiptLine("r-1", "po-1", 4, 100 * EUR)
        credit = register.price_only_credit(line, 1, 100 * EUR)
        self.assertEqual((credit.credit_cents, credit.quantity_returned), (100 * EUR, 0))
        returned = register.physical_return(line, 1)
        self.assertEqual(returned.quantity_returned, 1)  # goods move
        self.assertEqual(returned.credit_cents, 0)  # but credit is not duplicated
        self.assertTrue(returned.duplicate_credit_prevented)

    def test_partial_return_credits_only_uncredited_units(self):
        register = SupplierCreditRegister()
        line = ReceiptLine("r-1", "po-1", 4, 100 * EUR)
        register.price_only_credit(line, 1, 100 * EUR)
        returned = register.physical_return(line, 3)
        self.assertEqual(returned.credit_cents, 200 * EUR)
        with self.assertRaises(PurchasingError):
            register.physical_return(line, 2)  # only 4 received, 3 already back


if __name__ == "__main__":
    unittest.main()
