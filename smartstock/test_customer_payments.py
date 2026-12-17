from unittest.mock import patch
from uuid import uuid4

import frappe
from frappe.tests import IntegrationTestCase

from smartstock import commerce, direct_sales
from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, PRODUCT_A
from smartstock.invoice import get_invoice, issue_invoice
from smartstock.orders import _as_erpnext, cancel_order, list_orders
from smartstock.picking import confirm_pick, dispatch_order
from smartstock.receivables import daily_receipts, record_customer_payment
from smartstock.test_direct_sales import request
from smartstock.test_orders import code, put_stock
from smartstock.test_receiving import signed_in_as


class TestCustomerPayments(IntegrationTestCase):
    def prepare(self, currency, rate):
        frappe.db.set_single_value(
            "Accounts Settings",
            "allow_multi_currency_invoices_against_single_party_account",
            1,
        )
        frappe.db.set_value("SmartStock Company", COMPANY_A, "commerce_settings", None)
        commerce.save_settings(
            {"company_id": COMPANY_A, "currencies": ["EUR", "ILS", "USD"]}
        )
        frappe.db.delete(
            "Currency Exchange", {"from_currency": currency, "to_currency": "EUR"}
        )
        fx = frappe.get_doc(
            {
                "doctype": "Currency Exchange",
                "date": frappe.utils.nowdate(),
                "from_currency": currency,
                "to_currency": "EUR",
                "exchange_rate": rate,
                "for_selling": 1,
                "for_buying": 1,
            }
        ).insert(ignore_permissions=True)
        company = frappe.db.get_value("SmartStock Company", COMPANY_A, "company")
        config = {}
        for method, kind in [
            ("cash", "Cash"),
            ("check", "Bank"),
            ("bank_transfer", "Bank"),
            ("card_terminal", "Bank"),
        ]:
            parent = frappe.db.get_value(
                "Account",
                {"company": company, "account_type": kind, "is_group": 0},
                "parent_account",
            )
            if not parent:
                parent = frappe.db.get_value(
                    "Account",
                    {"company": company, "root_type": "Asset", "is_group": 1},
                    "name",
                )
            account = frappe.get_doc(
                {
                    "doctype": "Account",
                    "company": company,
                    "parent_account": parent,
                    "account_name": f"Test {method} {currency}",
                    "account_currency": currency,
                    "account_type": kind,
                }
            ).insert(ignore_permissions=True)
            mode = frappe.db.get_value(
                "Mode of Payment", {"type": kind, "enabled": 1}, "name"
            )
            config[method] = {"account": account.name, "mode": mode}
        put_stock(4)
        result = direct_sales.create(
            dict(
                request(),
                customer={
                    "display_name": "Test payment",
                    "phone": "059" + str(uuid4().int)[:7],
                },
                currency=currency,
                lines=[
                    {"product_id": PRODUCT_A, "quantity": 2, "unit_price": "500.00"}
                ],
            )
        )
        frappe.db.set_value("Currency Exchange", fx.name, "exchange_rate", 0.8)
        self.base = {"company_id": COMPANY_A, "order_id": result["order_id"]}
        return patch.dict(
            frappe.conf, smartstock_receivables={COMPANY_A: {currency: config}}
        )

    def check_balance(self, view, paid, due, status):
        self.assertEqual(
            (view["paid_amount"], view["outstanding_amount"], view["payment_status"]),
            (paid, due, status),
        )

    def card(self):
        return next(
            o
            for o in list_orders(COMPANY_A)["orders"]
            if o["order_id"] == self.base["order_id"]
        )

    def lifecycle(self, currency, rate):
        with signed_in_as(ADMINISTRATOR), self.prepare(currency, rate):
            base = self.base
            self.check_balance(self.card(), "0.00", "1000.00", "unpaid")
            cash = dict(
                base,
                amount="250",
                operation_reference=str(uuid4()),
                payment_method="cash",
            )
            deposit = record_customer_payment(cash)
            self.check_balance(deposit, "250.00", "750.00", "partial")
            self.assertEqual(record_customer_payment(cash), deposit)
            self.assertEqual(
                code(self, lambda: record_customer_payment(dict(cash, amount="251"))),
                "idempotency_conflict",
            )
            self.assertEqual(code(self, lambda: cancel_order(base)), "advance_active")
            confirm_pick(base)
            dispatch_order(base)
            invoice = issue_invoice(dict(base, operation_reference="invoice"))
            self.check_balance(invoice, "250.00", "750.00", "partial")
            self.check_balance(self.card(), "250.00", "750.00", "partial")
            bank = dict(
                base,
                amount="300",
                payment_method="bank_transfer",
                reference_number="BANK-1",
                operation_reference=str(uuid4()),
            )
            self.check_balance(
                record_customer_payment(bank), "550.00", "450.00", "partial"
            )
            cheque = dict(
                base,
                amount="450",
                payment_method="check",
                reference_number="CH-2",
                operation_reference=str(uuid4()),
            )
            self.assertEqual(
                code(self, lambda: record_customer_payment(cheque)), "validation_error"
            )
            cheque["reference_date"] = frappe.utils.nowdate()
            for value in ("0", "-1", "450.01", "0.001"):
                self.assertEqual(
                    code(
                        self,
                        lambda value=value: record_customer_payment(
                            dict(cheque, amount=value)
                        ),
                    ),
                    "validation_error",
                )
            settled = record_customer_payment(cheque)
            self.check_balance(settled, "1000.00", "0.00", "paid")
            self.check_balance(get_invoice(**base), "1000.00", "0.00", "paid")
            pe = frappe.get_doc("Payment Entry", settled["payment_entry"])
            self.assertEqual(
                (
                    pe.docstatus,
                    pe.reference_no,
                    pe.received_amount,
                    pe.target_exchange_rate,
                ),
                (1, "CH-2", 450, rate),
            )
            with _as_erpnext():
                pe.cancel()
            self.check_balance(self.card(), "550.00", "450.00", "partial")

    def test_ils(self):
        self.lifecycle("ILS", 0.25)

    def test_usd(self):
        self.lifecycle("USD", 0.9)

    def test_terminal_requires_a_billed_balance_and_distinct_confirmation(self):
        with signed_in_as(ADMINISTRATOR), self.prepare("USD", 0.9):
            payment = dict(
                self.base,
                operation_reference=str(uuid4()),
                amount="249.99",
                payment_method="card_terminal",
                reference_number="T1-TX-0045",
                terminal_confirmed=True,
            )
            self.assertNotIn("terminal_due", self.card())
            self.assertEqual(code(self, lambda: record_customer_payment(payment)), "validation_error")
            confirm_pick(self.base)
            dispatch_order(self.base)
            issue_invoice(dict(self.base, operation_reference="invoice"))
            self.assertEqual(self.card()["terminal_due"], "1000.00")
            for bad in [{"terminal_confirmed": False}, {"reference_number": ""}, {"reference_number": "1111-2222-3333-4444"}]:
                self.assertEqual(
                    code(self, lambda bad=bad: record_customer_payment({**payment, **bad})),
                    "validation_error",
                )
            posted = record_customer_payment(payment)
            self.check_balance(posted, "249.99", "750.01", "partial")
            self.assertEqual(posted["terminal_due"], "750.01")
            self.assertEqual(record_customer_payment(payment), posted)
            entry = frappe.get_doc("Payment Entry", posted["payment_entry"])
            self.assertEqual((entry.docstatus, entry.reference_no), (1, payment["reference_number"]))
            self.assertEqual([row.reference_doctype for row in entry.references], ["Sales Invoice"])
            duplicate = dict(payment, operation_reference=str(uuid4()), reference_number="t1-tx-0045")
            self.assertEqual(code(self, lambda: record_customer_payment(duplicate)), "terminal_duplicate")
            paid = record_customer_payment(dict(
                self.base, operation_reference=str(uuid4()), payment_method="cash", amount="750.01"
            ))
            self.check_balance(paid, "1000.00", "0.00", "paid")
            self.assertNotIn("terminal_due", paid)
            self.assertEqual(record_customer_payment(payment)["payment_entry"], posted["payment_entry"])
            report = daily_receipts(self.base["company_id"], str(entry.posting_date))
            self.assertEqual(report["totals"], [
                {"method": "card_terminal", "currency": "USD", "amount": "249.99", "count": 1, "exceptions": 0},
                {"method": "cash", "currency": "USD", "amount": "750.01", "count": 1, "exceptions": 0},
            ])
            self.assertEqual(code(self, lambda: daily_receipts(self.base["company_id"], "2999-01-01")), "validation_error")
            self.assertEqual(code(self, lambda: daily_receipts(self.base["company_id"], "2026-02-29")), "validation_error")

    def test_terminal_cannot_advance_the_unbilled_order_remainder(self):
        from smartstock.picking import shipment_options

        with signed_in_as(ADMINISTRATOR), self.prepare("ILS", 0.25):
            confirm_pick(self.base)
            item = shipment_options(**self.base)["lines"][0]["item_code"]
            shipment = dispatch_order(dict(
                self.base, operation_reference=str(uuid4()), lines=[{"item_code": item, "quantity": 1}]
            ))
            issue_invoice(dict(self.base, shipment_id=shipment["shipment_id"], operation_reference="first"))
            self.assertEqual(self.card()["terminal_due"], "500.00")
            payment = dict(
                self.base, operation_reference=str(uuid4()), amount="500.01", payment_method="card_terminal",
                reference_number="T2-TX-0046", terminal_confirmed=True,
            )
            self.assertEqual(code(self, lambda: record_customer_payment(payment)), "validation_error")
            paid = record_customer_payment(dict(payment, amount="500"))
            self.check_balance(paid, "500.00", "500.00", "partial")
            self.assertNotIn("terminal_due", paid)

    def test_split_shipment(self):
        from smartstock.picking import print_delivery_note, shipment_options

        with signed_in_as(ADMINISTRATOR), self.prepare("ILS", 0.25):
            base = self.base
            payment = dict(
                base,
                amount="600",
                operation_reference=str(uuid4()),
                payment_method="cash",
            )
            record_customer_payment(payment)
            confirm_pick(base)
            item = shipment_options(**base)["lines"][0]["item_code"]
            first = dispatch_order(
                dict(
                    base,
                    operation_reference=str(uuid4()),
                    lines=[{"item_code": item, "quantity": 1}],
                )
            )
            inv = issue_invoice(
                dict(
                    base, shipment_id=first["shipment_id"], operation_reference="first"
                )
            )
            self.check_balance(inv, "500.00", "0.00", "paid")
            self.check_balance(self.card(), "600.00", "400.00", "partial")
            note = print_delivery_note(
                **base, shipment_id=first["shipment_id"], locale="ar"
            )["html"]
            self.assertIn("المتبقي على كامل الطلب", note)
            self.assertIn("400.00 ILS", note)
            last = dispatch_order(dict(base, operation_reference=str(uuid4())))
            inv = issue_invoice(
                dict(base, shipment_id=last["shipment_id"], operation_reference="last")
            )
            self.check_balance(inv, "100.00", "400.00", "partial")
            self.check_balance(
                record_customer_payment(
                    dict(payment, amount="400", operation_reference=str(uuid4()))
                ),
                "1000.00",
                "0.00",
                "paid",
            )

    def test_permission_and_company_scope(self):
        from smartstock.fixture_data import COMPANY_B, VIEWER
        from smartstock.test_invitations import acting_as

        with acting_as(VIEWER):
            self.assertEqual(code(self, lambda: daily_receipts(COMPANY_A, frappe.utils.nowdate())), "permission_denied")
            self.assertEqual(
                code(self, lambda: record_customer_payment({"company_id": COMPANY_A})),
                "permission_denied",
            )
        with signed_in_as(ADMINISTRATOR):
            self.assertEqual(
                code(self, lambda: record_customer_payment({"company_id": COMPANY_B})),
                "permission_denied",
            )

    def test_foreign_receipt_cents_and_credit(self):
        from erpnext.accounts.doctype.sales_invoice.sales_invoice import (
            make_sales_return,
        )

        with signed_in_as(ADMINISTRATOR), self.prepare("USD", 0.9):
            base = self.base
            deposit = record_customer_payment(
                dict(
                    base,
                    amount="250.01",
                    operation_reference=str(uuid4()),
                    payment_method="cash",
                )
            )
            self.check_balance(deposit, "250.01", "749.99", "partial")
            confirm_pick(base)
            dispatch_order(base)
            invoice = issue_invoice(dict(base, operation_reference="invoice"))
            self.check_balance(invoice, "250.01", "749.99", "partial")
            # An unapplied credit has its own outstanding balance. Exercise an
            # explicit credit against the original invoice in ERPNext.
            with _as_erpnext():
                credit = make_sales_return(invoice["invoice"])
                credit.update_stock = 0
                credit.items[0].qty = -1
                credit.conversion_rate = 0.9
                credit.insert()
                credit.update_outstanding_for_self = 0
                credit.submit()
                self.assertEqual(credit.update_outstanding_for_self, 0)
            self.check_balance(self.card(), "250.01", "249.99", "partial")
            settled = record_customer_payment(
                dict(
                    base,
                    amount="249.99",
                    operation_reference=str(uuid4()),
                    payment_method="cash",
                )
            )
            self.check_balance(settled, "500.00", "0.00", "paid")

    def test_receipt_covers_invoice_and_remaining_advance(self):
        from smartstock.picking import shipment_options

        with signed_in_as(ADMINISTRATOR), self.prepare("USD", 0.9):
            base = self.base
            confirm_pick(base)
            item = shipment_options(**base)["lines"][0]["item_code"]
            first = dispatch_order(
                dict(
                    base,
                    operation_reference=str(uuid4()),
                    lines=[{"item_code": item, "quantity": 1}],
                )
            )
            issue_invoice(
                dict(
                    base, shipment_id=first["shipment_id"], operation_reference="first"
                )
            )
            view = record_customer_payment(
                dict(
                    base,
                    amount="700",
                    operation_reference=str(uuid4()),
                    payment_method="cash",
                )
            )
            self.check_balance(view, "700.00", "300.00", "partial")
            self.check_balance(
                get_invoice(**base, shipment_id=first["shipment_id"]),
                "500.00",
                "0.00",
                "paid",
            )
            last = dispatch_order(dict(base, operation_reference=str(uuid4())))
            inv = issue_invoice(
                dict(base, shipment_id=last["shipment_id"], operation_reference="last")
            )
            self.check_balance(inv, "200.00", "300.00", "partial")
