"""SS-13 wiring: shift open/movements/close, barcode entry, customer
identification, suspend/resume, tenders, uncertain investigation,
checkout, receipt reprint, supervisor void/refund and terminal
reconciliation previews against pos_policy."""

import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import pos_wiring as wiring
from smartstock.access import AccessError

COMPANY = "11111111-1111-4111-8111-111111111111"
BASE = {"company_id": COMPANY}


def access(capabilities=("manage_orders",)):
    return Row(actor="cashier@example.com", company_id=COMPANY,
               capabilities=capabilities)


class WiringCase(unittest.TestCase):
    def run_wiring(self, func, payload, supervisors=None,
                   capabilities=("manage_orders",)):
        config = {}
        if supervisors is not None:
            config["smartstock_pos_supervisors"] = supervisors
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


def register_row(**overrides):
    row = {"register_id": "REG-1", "company": "SmartStock Co",
           "branch": "Main", "warehouse": "WH-1",
           "authorized_operators": ["cashier-1", "cashier-2"]}
    row.update(overrides)
    return row


def basket_row(**overrides):
    row = {"basket_id": "B-1", "shift_id": "SH-1", "cashier": "cashier-1",
           "lines": [{"barcode": "4001", "sku": "laptop-1", "quantity": 1,
                      "unit_price_cents": 10000}],
           "tenders": [], "customer_kind": "walk_in", "status": "open",
           "version": 1}
    row.update(overrides)
    return row


def shift_row(**overrides):
    row = {"shift_id": "SH-1", "register_id": "REG-1",
           "cashier": "cashier-1", "opening_float_cents": 20000,
           "status": "open", "movements": []}
    row.update(overrides)
    return row


class ShiftTests(WiringCase):
    def test_open_shift_counted_float(self):
        result = self.run_wiring(wiring.preview_open_shift, dict(
            BASE, register=register_row(), shift_id="SH-1",
            cashier="cashier-1", counted_float_cents=20000))
        self.assertEqual(result["opening_float"], "200.00")
        self.assertEqual(result["status"], "open")

    def test_unauthorized_cashier_refused(self):
        reason = self.refused(wiring.preview_open_shift, dict(
            BASE, register=register_row(), shift_id="SH-1",
            cashier="stranger", counted_float_cents=20000))
        self.assertEqual(reason, "operator_not_authorized")

    def test_cash_movement_and_duplicate(self):
        movement = {"movement_id": "M-1", "kind": "paid_in",
                    "amount_cents": 5000, "reason": "float top-up",
                    "recorded_by": "cashier-1"}
        result = self.run_wiring(wiring.preview_cash_movement, dict(
            BASE, shift=shift_row(), movement=movement))
        self.assertEqual(result["paid_in_total"], "50.00")
        reason = self.refused(wiring.preview_cash_movement, dict(
            BASE, shift=shift_row(movements=[movement]),
            movement=movement))
        self.assertEqual(reason, "duplicate_cash_movement")

    def test_mandatory_close_example_shortage_review(self):
        # float 200 + cash sales 800 + paid-in 50 - refunds 100
        # - paid-out 70 = expected 880; counted 870 -> -10 review.
        shift = shift_row(movements=[
            {"movement_id": "M-1", "kind": "paid_in",
             "amount_cents": 5000, "reason": "top-up",
             "recorded_by": "cashier-1"},
            {"movement_id": "M-2", "kind": "paid_out",
             "amount_cents": 7000, "reason": "bank drop",
             "recorded_by": "cashier-1"}])
        result = self.run_wiring(wiring.preview_close_shift, dict(
            BASE, shift=shift, counted_cash_cents=87000,
            cash_sales_cents=80000, cash_refunds_cents=10000))
        self.assertEqual(result["expected_cash"], "880.00")
        self.assertEqual(result["counted_cash"], "870.00")
        self.assertEqual(result["difference"], "-10.00")
        self.assertEqual(result["status"], "review_required")
        resolved = self.run_wiring(wiring.preview_close_shift, dict(
            BASE, shift=shift, counted_cash_cents=87000,
            cash_sales_cents=80000, cash_refunds_cents=10000,
            resolution_by="manager-1",
            resolution_note="shortage accepted after recount"))
        self.assertEqual(resolved["status"], "resolved")

    def test_float_amounts_never_pass(self):
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(wiring.preview_open_shift, dict(
                BASE, register=register_row(), shift_id="SH-1",
                cashier="cashier-1", counted_float_cents=200.0))
        self.assertEqual(caught.exception.status, 400)


class BasketTests(WiringCase):
    def test_barcode_entry_merges_and_unknown_refused(self):
        catalog = [{"barcode": "4001", "sku": "laptop-1",
                    "unit_price_cents": 10000}]
        result = self.run_wiring(wiring.preview_add_by_barcode, dict(
            BASE, basket=basket_row(), catalog=catalog, barcode="4001",
            quantity=2, operator="cashier-1", expected_version=1))
        self.assertEqual(result["lines"][0]["quantity"], 3)
        self.assertEqual(result["total"], "300.00")
        reason = self.refused(wiring.preview_add_by_barcode, dict(
            BASE, basket=basket_row(), catalog=catalog, barcode="9999"))
        self.assertEqual(reason, "unknown_barcode")

    def test_revoked_operator_stops_entry(self):
        reason = self.refused(wiring.preview_add_by_barcode, dict(
            BASE, basket=basket_row(),
            catalog=[{"barcode": "4001", "sku": "laptop-1",
                      "unit_price_cents": 10000}],
            barcode="4001",
            register=register_row(authorized_operators=["cashier-2"])))
        self.assertEqual(reason, "operator_not_authorized")

    def test_walk_in_vs_identified_requirement(self):
        reason = self.refused(wiring.preview_customer_requirement, dict(
            BASE, basket=basket_row(), purpose="credit"))
        self.assertEqual(reason, "identified_customer_required")
        result = self.run_wiring(wiring.preview_identify_customer, dict(
            BASE, basket=basket_row(), customer_id="CUST-1",
            purpose="credit"))
        self.assertEqual(result["customer_kind"], "identified")

    def test_suspend_offline_draft_and_resume_owner_only(self):
        suspended = self.run_wiring(wiring.preview_suspend_basket, dict(
            BASE, basket=basket_row(), offline=True))
        self.assertEqual(suspended["status"], "offline_draft")
        reason = self.refused(wiring.preview_complete_checkout, dict(
            BASE, basket=basket_row(status="offline_draft")))
        self.assertEqual(reason, "offline_draft_cannot_be_finalized")
        resumed = self.run_wiring(wiring.preview_resume_basket, dict(
            BASE, basket=basket_row(status="suspended"),
            operator="cashier-1"))
        self.assertEqual(resumed["status"], "open")
        reason = self.refused(wiring.preview_resume_basket, dict(
            BASE, basket=basket_row(status="suspended"),
            operator="cashier-2"))
        self.assertEqual(reason, "basket_owned_by_another_cashier")


class TenderTests(WiringCase):
    def test_mixed_tender_change_from_cash(self):
        card = {"tender_id": "T-1", "method": "card",
                "amount_cents": 6000, "status": "confirmed",
                "terminal_reference": "TERM-1"}
        step = self.run_wiring(wiring.preview_tender, dict(
            BASE, basket=basket_row(), tender=card))
        self.assertEqual(step["amount_due"], "40.00")
        self.assertEqual(step["payment_status"], "partial")
        basket = basket_row(tenders=[card], version=2)
        done = self.run_wiring(wiring.preview_tender, dict(
            BASE, basket=basket,
            tender={"tender_id": "T-2", "method": "cash",
                    "amount_cents": 5000, "status": "confirmed"}))
        self.assertEqual(done["change_due"], "10.00")
        self.assertEqual(done["payment_status"], "paid")

    def test_card_overpay_and_duplicate_reference_refused(self):
        card = {"tender_id": "T-1", "method": "card",
                "amount_cents": 11000, "status": "confirmed",
                "terminal_reference": "TERM-1"}
        reason = self.refused(wiring.preview_tender, dict(
            BASE, basket=basket_row(), tender=card))
        self.assertEqual(reason, "card_tender_exceeds_amount_due")
        card["amount_cents"] = 5000
        reason = self.refused(wiring.preview_tender, dict(
            BASE, basket=basket_row(), tender=card,
            existing_terminal_references=["TERM-1"]))
        self.assertEqual(reason, "duplicate_terminal_reference")

    def test_card_details_never_accepted(self):
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(wiring.preview_tender, dict(
                BASE, basket=basket_row(),
                tender={"tender_id": "T-1", "method": "card",
                        "amount_cents": 5000, "status": "confirmed",
                        "terminal_reference": "TERM-1",
                        "card_number": "4111111111111111"}))
        self.assertEqual(caught.exception.status, 400)

    def test_rejected_recoverable_uncertain_blocks_then_resolves(self):
        rejected = {"tender_id": "T-1", "method": "card",
                    "amount_cents": 10000, "status": "rejected",
                    "terminal_reference": "TERM-1"}
        step = self.run_wiring(wiring.preview_tender, dict(
            BASE, basket=basket_row(), tender=rejected))
        self.assertEqual(step["payment_status"], "rejected")
        self.assertEqual(step["amount_due"], "100.00")
        uncertain = dict(rejected, tender_id="T-2",
                         terminal_reference="TERM-2", status="uncertain")
        basket = basket_row(tenders=[uncertain])
        reason = self.refused(wiring.preview_complete_checkout, dict(
            BASE, basket=basket))
        self.assertEqual(reason,
                         "uncertain_payment_requires_investigation")
        resolved = self.run_wiring(wiring.preview_resolve_uncertain, dict(
            BASE, basket=basket, terminal_reference="TERM-2",
            outcome="confirmed", investigated_by="manager-1"))
        self.assertEqual(resolved["payment_status"], "paid")


class CheckoutTests(WiringCase):
    def paid_basket(self, **overrides):
        return basket_row(tenders=[
            {"tender_id": "T-1", "method": "cash", "amount_cents": 12000,
             "status": "confirmed"}], **overrides)

    def test_complete_and_receipt_reprint_without_resale(self):
        sale = self.run_wiring(wiring.preview_complete_checkout, dict(
            BASE, basket=self.paid_basket()))
        self.assertEqual(sale["total"], "100.00")
        self.assertEqual(sale["change_due"], "20.00")
        self.assertEqual(sale["basket"]["status"], "completed")
        completed = self.paid_basket(status="completed",
                                     payment_status="paid")
        failed = self.run_wiring(wiring.preview_receipt, dict(
            BASE, basket=completed, action="mark_print", printed=False))
        self.assertEqual(failed["basket"]["print_status"], "print_failed")
        self.assertEqual(failed["total"], "100.00")
        reprinted = self.run_wiring(wiring.preview_receipt, dict(
            BASE, basket=completed, action="reprint", reprint_count=0))
        self.assertEqual(reprinted["reprint_count"], 1)
        self.assertEqual(reprinted["cash_tendered"], "120.00")

    def test_insufficient_tender_refused(self):
        reason = self.refused(wiring.preview_complete_checkout, dict(
            BASE, basket=basket_row()))
        self.assertEqual(reason, "insufficient_tender")

    def test_void_refund_need_configured_supervisor(self):
        payload = dict(BASE, basket=basket_row(), record_id="V-1",
                       reason="wrong item", requested_by="cashier-1",
                       approved_by="manager-1")
        reason = self.refused(wiring.preview_void, payload)
        self.assertEqual(reason, "pos_supervisor_not_configured")
        result = self.run_wiring(wiring.preview_void, payload,
                                 supervisors=["manager-1"])
        self.assertEqual(result["basket"]["status"], "voided")
        self.assertEqual(result["record"]["approved_by"], "manager-1")
        completed = self.paid_basket(status="completed")
        refund = self.run_wiring(wiring.preview_refund, dict(
            BASE, basket=completed, record_id="R-1", amount_cents=3000,
            reason="damaged", requested_by="cashier-1",
            approved_by="manager-1"), supervisors={COMPANY: ["manager-1"]})
        self.assertEqual(refund["kind"], "refund")
        self.assertEqual(refund["amount"], "30.00")
        reason = self.refused(wiring.preview_refund, dict(
            BASE, basket=completed, record_id="R-2", amount_cents=3000,
            reason="damaged", requested_by="cashier-1",
            approved_by="cashier-1"), supervisors=["cashier-1"])
        self.assertEqual(reason, "independent_supervisor_required")

    def test_terminal_reconciliation_separate_from_cash(self):
        result = self.run_wiring(
            wiring.preview_terminal_reconciliation, dict(
                BASE, card_sales_total_cents=50000,
                settled_amount_cents=46000, fees_cents=1000,
                pending_amount_cents=3000))
        self.assertTrue(result["balanced"])
        self.assertEqual(result["pending_amount"], "30.00")
        short = self.run_wiring(
            wiring.preview_terminal_reconciliation, dict(
                BASE, card_sales_total_cents=50000,
                settled_amount_cents=46000))
        self.assertFalse(short["balanced"])
        self.assertEqual(short["difference"], "-40.00")

    def test_capability_required(self):
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(wiring.preview_close_shift, dict(
                BASE, shift=shift_row(), counted_cash_cents=20000,
                cash_sales_cents=0), capabilities=())
        self.assertEqual(caught.exception.status, 403)
