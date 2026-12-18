"""SS-13 (#49): point of sale, checkout and cashier shifts."""

import unittest
from decimal import Decimal

from smartstock.pos_policy import (
    Basket,
    CashMovement,
    CatalogItem,
    PosError,
    Register,
    Tender,
    add_by_barcode,
    apply_tender,
    close_shift,
    complete_checkout,
    identify_customer,
    mark_print_result,
    open_shift,
    reconcile_terminal,
    record_cash_movement,
    refund_sale,
    reprint_receipt,
    require_customer_for,
    resolve_uncertain_tender,
    resume_basket,
    suspend_basket,
    void_basket,
)

D = Decimal
REGISTER = Register("REG-1", "SmartStock GmbH", "Berlin-Mitte", "WH-BERLIN",
                    authorized_operators=("cashier-1", "cashier-2"))
CATALOG = {
    "4001234567890": CatalogItem("4001234567890", "gpu-4070", "499.00"),
    "4001234567891": CatalogItem("4001234567891", "cable-hdmi", "9.50"),
}


def basket_with_items():
    basket = Basket("B-1", "SHIFT-1", "cashier-1")
    basket = add_by_barcode(basket, barcode="4001234567890", catalog=CATALOG)
    return add_by_barcode(basket, barcode="4001234567891", catalog=CATALOG,
                          quantity=2)  # total 518.00


class ShiftTest(unittest.TestCase):
    def test_open_shift_with_counted_float_authorized_only(self):
        shift = open_shift(REGISTER, shift_id="SHIFT-1", cashier="cashier-1",
                           counted_float="200.00")
        self.assertEqual(shift.opening_float, D("200.00"))
        self.assertEqual(shift.status, "open")
        with self.assertRaises(PosError):  # not an authorized operator
            open_shift(REGISTER, shift_id="SHIFT-2", cashier="stranger",
                       counted_float="200.00")

    def test_mandatory_shift_example_shortage_routed_for_review(self):
        shift = open_shift(REGISTER, shift_id="SHIFT-1", cashier="cashier-1",
                           counted_float="200")
        shift = record_cash_movement(shift, CashMovement(
            "M-1", "paid_in", "50", "change delivery", "cashier-1"))
        shift = record_cash_movement(shift, CashMovement(
            "M-2", "paid_out", "70", "supplier cash", "cashier-1"))
        close = close_shift(shift, counted_cash="870", cash_sales="800",
                            cash_refunds="100")
        self.assertEqual(close.expected_cash, D("880.00"))
        self.assertEqual(close.difference, D("-10.00"))
        self.assertEqual(close.status, "review_required")
        resolved = close_shift(shift, counted_cash="870", cash_sales="800",
                               cash_refunds="100", resolution_by="manager-1",
                               resolution_note="shortage under investigation")
        self.assertEqual(resolved.status, "resolved")
        self.assertEqual(resolved.resolution_by, "manager-1")

    def test_balanced_close_and_paid_movements_need_open_shift(self):
        shift = open_shift(REGISTER, shift_id="SHIFT-1", cashier="cashier-1",
                           counted_float="200")
        close = close_shift(shift, counted_cash="1000", cash_sales="800")
        self.assertEqual((close.difference, close.status), (D("0.00"), "balanced"))
        with self.assertRaises(PosError):
            record_cash_movement(close.shift, CashMovement(
                "M-9", "paid_in", "10", "late", "cashier-1"))


class BasketEntryTest(unittest.TestCase):
    def test_barcode_entry_merges_and_unknown_rejected(self):
        basket = basket_with_items()
        self.assertEqual(basket.total, D("518.00"))
        basket = add_by_barcode(basket, barcode="4001234567891", catalog=CATALOG)
        self.assertEqual(basket.lines[1].quantity, 3)
        with self.assertRaises(PosError):
            add_by_barcode(basket, barcode="9999999999999", catalog=CATALOG)

    def test_walk_in_vs_identified_customer(self):
        basket = basket_with_items()
        self.assertEqual(basket.customer_kind, "walk_in")  # anonymous retail OK
        for purpose in ("credit", "delivery", "named_billing",
                        "person_linked_service"):
            with self.assertRaises(PosError):
                require_customer_for(basket, purpose)
        identified = identify_customer(basket, customer_id="cust-1")
        self.assertIs(require_customer_for(identified, "credit"), identified)

    def test_suspended_basket_resumes_intact(self):
        suspended = suspend_basket(basket_with_items())
        self.assertEqual(suspended.status, "suspended")
        with self.assertRaises(PosError):  # another cashier cannot take it over
            resume_basket(suspended, operator="cashier-2")
        resumed = resume_basket(suspended, operator="cashier-1")
        self.assertEqual((resumed.status, resumed.total), ("open", D("518.00")))
        with self.assertRaises(PosError):  # empty basket cannot be parked
            suspend_basket(Basket("B-2", "SHIFT-1", "cashier-1"))

    def test_offline_draft_recoverable_but_never_finalized_offline(self):
        draft = suspend_basket(basket_with_items(), offline=True)
        self.assertEqual(draft.status, "offline_draft")
        with self.assertRaises(PosError):
            complete_checkout(draft)
        recovered = resume_basket(draft, operator="cashier-1")  # power restored
        paid = apply_tender(recovered, Tender("T-1", "cash", "518.00"))
        self.assertEqual(complete_checkout(paid).total, D("518.00"))

    def test_concurrent_modification_and_revoked_operator(self):
        basket = basket_with_items()
        with self.assertRaises(PosError):  # stale version = concurrent checkout
            add_by_barcode(basket, barcode="4001234567891", catalog=CATALOG,
                           expected_version=basket.version - 1)
        revoked = Register("REG-1", "SmartStock GmbH", "Berlin-Mitte",
                           "WH-BERLIN", authorized_operators=("cashier-2",))
        with self.assertRaises(PosError):
            add_by_barcode(basket, barcode="4001234567891", catalog=CATALOG,
                           register=revoked)


class TenderTest(unittest.TestCase):
    def test_cash_sale_with_change(self):
        paid = apply_tender(basket_with_items(), Tender("T-1", "cash", "520.00"))
        sale = complete_checkout(paid)
        self.assertEqual(sale.change_due, D("2.00"))
        self.assertEqual(sale.basket.payment_status, "paid")

    def test_mixed_tender_cash_and_card(self):
        basket = apply_tender(basket_with_items(), Tender(
            "T-1", "card", "500.00", terminal_reference="TERM-001"))
        self.assertEqual(basket.amount_due, D("18.00"))
        self.assertEqual(basket.payment_status, "partial")
        basket = apply_tender(basket, Tender("T-2", "cash", "20.00"))
        sale = complete_checkout(basket)
        self.assertEqual((sale.card_tendered, sale.cash_tendered, sale.change_due),
                         (D("500.00"), D("20.00"), D("2.00")))

    def test_insufficient_cash_and_card_overpay_rejected(self):
        basket = apply_tender(basket_with_items(), Tender("T-1", "cash", "100.00"))
        with self.assertRaises(PosError):
            complete_checkout(basket)
        with self.assertRaises(PosError):  # card is exact-or-less, no cash-back
            apply_tender(basket_with_items(), Tender(
                "T-2", "card", "600.00", terminal_reference="TERM-002"))
        with self.assertRaises(PosError):  # card needs a terminal reference
            Tender("T-3", "card", "10.00")

    def test_rejected_payment_leaves_sale_recoverable(self):
        basket = apply_tender(basket_with_items(), Tender(
            "T-1", "card", "518.00", status="rejected",
            terminal_reference="TERM-003"))
        self.assertEqual(basket.status, "open")
        self.assertEqual(basket.confirmed_tender_total, D("0.00"))
        basket = apply_tender(basket, Tender("T-2", "cash", "518.00"))
        self.assertEqual(complete_checkout(basket).total, D("518.00"))

    def test_uncertain_payment_blocks_until_investigated(self):
        basket = apply_tender(basket_with_items(), Tender(
            "T-1", "card", "518.00", status="uncertain",
            terminal_reference="TERM-004"))
        self.assertEqual(basket.payment_status, "uncertain")
        with self.assertRaises(PosError):  # cannot complete or re-tender blind
            complete_checkout(basket)
        with self.assertRaises(PosError):
            apply_tender(basket, Tender("T-2", "cash", "518.00"))
        resolved = resolve_uncertain_tender(
            basket, terminal_reference="TERM-004", outcome="confirmed",
            investigated_by="supervisor-1")
        self.assertEqual(complete_checkout(resolved).card_tendered, D("518.00"))

    def test_duplicate_terminal_reference_rejected(self):
        basket = apply_tender(basket_with_items(), Tender(
            "T-1", "card", "100.00", terminal_reference="TERM-005"))
        with self.assertRaises(PosError):
            apply_tender(basket, Tender("T-2", "card", "100.00",
                                        terminal_reference="TERM-005"))
        with self.assertRaises(PosError):  # duplicate across earlier sales too
            apply_tender(basket_with_items(), Tender(
                "T-3", "card", "100.00", terminal_reference="TERM-005"),
                existing_terminal_references=("TERM-005",))


class ControlAndReceiptTest(unittest.TestCase):
    def completed_sale(self):
        paid = apply_tender(basket_with_items(), Tender("T-1", "cash", "518.00"))
        return complete_checkout(paid)

    def test_void_and_refund_need_independent_supervisor(self):
        voided, record = void_basket(
            basket_with_items(), record_id="V-1", reason="customer left",
            requested_by="cashier-1", approved_by="supervisor-1",
            approver_role="supervisor")
        self.assertEqual((voided.status, record.amount), ("voided", D("518.00")))
        with self.assertRaises(PosError):  # cashier approving own void
            void_basket(basket_with_items(), record_id="V-2", reason="x",
                        requested_by="cashier-1", approved_by="cashier-1",
                        approver_role="supervisor")
        refund = refund_sale(self.completed_sale(), record_id="R-1",
                             amount="9.50", reason="damaged cable",
                             requested_by="cashier-1",
                             approved_by="supervisor-1",
                             approver_role="supervisor")
        self.assertEqual(refund.amount, D("9.50"))
        with self.assertRaises(PosError):  # refund beyond the sale
            refund_sale(self.completed_sale(), record_id="R-2", amount="999.00",
                        reason="x", requested_by="cashier-1",
                        approved_by="supervisor-1", approver_role="supervisor")

    def test_printer_failure_and_reprint_do_not_repeat_sale(self):
        sale = mark_print_result(self.completed_sale(), printed=False)
        self.assertEqual(sale.basket.print_status, "print_failed")
        self.assertEqual(sale.basket.status, "completed")   # sale stands
        self.assertEqual(sale.basket.payment_status, "paid")
        self.assertEqual(sale.basket.stock_status, "pending")  # states independent
        reprinted = reprint_receipt(sale)
        self.assertEqual(reprinted.reprint_count, 1)
        self.assertEqual(reprinted.total, sale.total)  # paper only, no new sale
        self.assertEqual(reprinted.basket.print_status, "printed")


class TerminalReconciliationTest(unittest.TestCase):
    def test_terminal_settlement_fees_and_delay_visible(self):
        result = reconcile_terminal(card_sales_total="1000.00",
                                    settled_amount="940.00", fees="10.00",
                                    pending_amount="50.00")
        self.assertTrue(result.balanced)
        self.assertEqual(result.pending_amount, D("50.00"))
        short = reconcile_terminal(card_sales_total="1000.00",
                                   settled_amount="900.00", fees="10.00")
        self.assertFalse(short.balanced)
        self.assertEqual(short.difference, D("-90.00"))

    def test_money_is_decimal_and_floats_rejected(self):
        self.assertIsInstance(basket_with_items().total, Decimal)
        for bad in (1.5, True, "10.001", None):
            with self.assertRaises(PosError):
                Tender("T-x", "cash", bad)


if __name__ == "__main__":
    unittest.main()
