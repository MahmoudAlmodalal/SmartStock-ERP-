"""POS test using an isolated ERPNext order, real tenders and the register journal."""

from unittest.mock import patch
from uuid import uuid4

import frappe
from frappe.tests import IntegrationTestCase

from smartstock import pos_register as pos
from smartstock.access import AccessError
from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, SINGLE_RECEIVER, WAREHOUSE_A1
from smartstock.invoice import get_invoice, issue_invoice
from smartstock.picking import confirm_pick, dispatch_order
from smartstock.test_receiving import signed_in_as


class TestRegister(IntegrationTestCase):
    def test_split_tender_readback_and_shift_close(self):
        from smartstock.test_customer_payments import TestCustomerPayments

        if not frappe.local.site.startswith("fixture-") or not frappe.local.site.endswith(
            ".smartstock.localhost"
        ):
            self.skipTest("POS tests require a disposable fixture site.")
        # Reuse exactly the cash/terminal accounts and rates used for Finance.
        fixture = TestCustomerPayments()
        register = "T-" + uuid4().hex.upper()
        config = {
            COMPANY_A: {
                register: {
                    "warehouse_id": WAREHOUSE_A1,
                    "branch": "Fixture",
                    "currency": "USD",
                    "operators": [ADMINISTRATOR],
                }
            }
        }
        with (
            signed_in_as(ADMINISTRATOR),
            fixture.prepare("USD", 0.9),
            patch.dict(frappe.conf, smartstock_pos_registers=config),
        ):
            confirm_pick(fixture.base)
            dispatch_order(fixture.base)
            issue_invoice(dict(fixture.base, operation_reference="pos-invoice"))
            scope = {"company_id": COMPANY_A, "register_id": register}
            shift = pos.open_shift(dict(scope, opening_float="200", operation_ref=str(uuid4())))
            scope["shift_id"] = shift["shift_id"]
            pos.record_movement(
                dict(scope, operation_ref=str(uuid4()), kind="paid_in", amount="50", reason="Float")
            )
            pos.record_movement(
                dict(scope, operation_ref=str(uuid4()), kind="paid_out", amount="70", reason="Pickup")
            )
            order_id = fixture.base["order_id"]
            self.assertEqual(pos.basket(COMPANY_A, register, order_id)["outstanding_amount"], "1000.00")
            payment = dict(
                scope,
                operation_ref=str(uuid4()),
                order_id=order_id,
                card="200",
                cash="800",
                terminal_reference="TEST-005",
                terminal_confirmed=True,
            )
            sale = pos.complete_checkout(payment)
            self.assertEqual(pos.complete_checkout(payment), sale)
            self.assertEqual(get_invoice(**fixture.base)["outstanding_amount"], "0.00")
            self.assertEqual(len(sale["checkouts"]), 1)
            entries = [
                frappe.get_doc("Payment Entry", name) for name in sale["checkouts"][0]["payment_entries"]
            ]
            self.assertEqual(
                [(entry.docstatus, entry.received_amount) for entry in entries], [(1, 200), (1, 800)]
            )
            close = dict(scope, operation_ref=str(uuid4()), counted_cash="970", counted_card="198")
            frappe.db.savepoint("cancelled_terminal")
            try:
                frappe.db.set_value("Payment Entry", entries[0].name, "docstatus", 2)
                with self.assertRaises(AccessError):
                    pos.close_shift(close)
            finally:
                frappe.db.rollback(save_point="cancelled_terminal")
            closed = pos.close_shift(close)
            self.assertEqual(closed["card_difference"], "-2.00")
            self.assertEqual(closed["expected_cash"], "980.00")
            self.assertEqual(closed["difference"], "-10.00")
            self.assertTrue(closed["review_required"])
            self.assertEqual(pos.result(COMPANY_A, register, payment["operation_ref"]), sale)
            self.assertEqual(frappe.db.count(pos.EVENT, {"register_id": register}), 5)
            config[COMPANY_A][register]["operators"].append(SINGLE_RECEIVER)
            frappe.db.set_value("SmartStock Company Membership",
                                {"user": SINGLE_RECEIVER, "company": COMPANY_A}, "role", "Finance")
            review = dict(company_id=COMPANY_A, register_id=register, close_ref=close["operation_ref"],
                          operation_ref=str(uuid4()), resolution="Cash shortage documented in adjustment FIN-42.")
            with patch.dict(frappe.conf, smartstock_pos_supervisors={COMPANY_A: [ADMINISTRATOR, SINGLE_RECEIVER]}):
                with self.assertRaises(AccessError):
                    pos.resolve_variance(review)
                with patch.object(pos, "_active_actor", return_value={"login": SINGLE_RECEIVER}):
                    pending = pos.pending_variances(COMPANY_A, register)["pending"]
                    self.assertEqual([r["close_ref"] for r in pending], [close["operation_ref"]])
                    decision = pos.resolve_variance(review)
                    self.assertEqual(decision, pos.resolve_variance(review))
                    self.assertEqual(decision["reviewer"], SINGLE_RECEIVER)
                    self.assertEqual(decision["difference"], "-10.00")
                    self.assertEqual(pos.pending_variances(COMPANY_A, register)["pending"], [])
                self.assertEqual(pos.close_shift(close), closed)
                current = pos.current_shift(COMPANY_A, register)
                self.assertTrue(current["reviewed"])
                self.assertFalse(current["review_required"])
            with self.assertRaises(frappe.ValidationError):
                doc = frappe.get_doc(pos.EVENT, f"{COMPANY_A}-{payment['operation_ref']}")
                doc.summary = "{}"
                doc.save(ignore_permissions=True)
            with patch.dict(frappe.conf, smartstock_pos_registers={}), self.assertRaises(AccessError):
                pos.result(COMPANY_A, register, payment["operation_ref"])
