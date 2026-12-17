from base64 import b64decode
from io import BytesIO
from unittest.mock import patch
from uuid import uuid4

import frappe
from frappe.tests import IntegrationTestCase
from openpyxl import load_workbook

from smartstock import commerce, direct_sales, exports
from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, PRODUCT_A, PRODUCT_B
from smartstock.invoice import issue_invoice
from smartstock.orders import confirm_order
from smartstock.picking import confirm_pick, dispatch_order
from smartstock.test_orders import code, put_stock
from smartstock.test_receiving import signed_in_as


def request():
    return dict(
        company_id=COMPANY_A,
        operation_reference=str(uuid4()),
        source="whatsapp",
        customer={"display_name": "متجر القدس", "phone": "0599 123456"},
        currency="EUR",
        lines=[dict(product_id=PRODUCT_A, quantity=2, unit_price="12.50", discount_percent=10)],
    )


class TestDirectSales(IntegrationTestCase):
    def test_customer_preserves_international_phone_and_matches_existing_digits(self):
        from smartstock.orders import _manager

        # Roll back the customer before a later login commits its session.
        with signed_in_as(ADMINISTRATOR):
            access = _manager(COMPANY_A)
            config = commerce.settings(access)
            digits = f"{uuid4().int % 100_000_000:08d}"
            arabic = digits.translate(str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩"))
            payload = {"customer": {"display_name": "Phone fixture", "phone": f"٠٠٤٩ (٣٠) {arabic}"}}
            customer = direct_sales._customer(access, payload, config)
            self.assertEqual(customer.phone, f"+4930{digits}")
            payload["customer"]["phone"] = f"4930{digits}"
            self.assertEqual(code(self, lambda: direct_sales._customer(access, payload, config)), "validation_error")

    def test_missing_exchange_rate_and_permissions(self):
        from smartstock.fixture_data import VIEWER
        from smartstock.test_invitations import acting_as

        with acting_as(VIEWER):
            self.assertEqual(code(self, lambda: direct_sales.create(request())), "permission_denied")
            self.assertEqual(code(self, lambda: exports.list_batches(COMPANY_A)), "permission_denied")
        with signed_in_as(ADMINISTRATOR):
            frappe.db.set_single_value(
                "Accounts Settings", "allow_multi_currency_invoices_against_single_party_account", 1
            )
            commerce.save_settings(dict(company_id=COMPANY_A, currencies=["EUR", "ILS"]))
            self.assertEqual(
                code(self, lambda: direct_sales.create(dict(request(), currency="ILS"))),
                "exchange_rate_missing",
            )
            self.assertFalse(direct_sales.customers(COMPANY_A, "0599123456")["customers"])

    def test_shortage_replay_and_company_isolation(self):
        with signed_in_as(ADMINISTRATOR):
            body = request()
            self.assertEqual(
                code(
                    self,
                    lambda: direct_sales.create(
                        {**body, "lines": [dict(body["lines"][0], product_id=PRODUCT_B)]}
                    ),
                ),
                "validation_error",
            )
            body["lines"][0]["quantity"] = 999999
            result = direct_sales.create(body)
            self.assertEqual(result["status"], "shortage")
            self.assertRegex(result["display_code"], r"^SO-\d{4}-\d{4,}$")
            replay = direct_sales.create(body)
            self.assertEqual(replay["order_id"], result["order_id"])
            self.assertEqual(replay["display_code"], result["display_code"])
            self.assertEqual(
                code(self, lambda: direct_sales.create(dict(body, notes="changed"))), "idempotency_conflict"
            )
            self.assertEqual(len(direct_sales.customers(COMPANY_A, "0599123")["customers"]), 1)

    def test_discount_shipment_and_manual_export(self):
        with signed_in_as(ADMINISTRATOR):
            commerce.save_settings(dict(company_id=COMPANY_A, provider="generic"))
            put_stock(4)
            self.assertTrue(direct_sales.products(COMPANY_A, "EUR", "RAM-001")["products"][0]["shelves"])
            body = request()
            result = direct_sales.create(body)
            self.assertEqual(result["status"], "confirmed")
            self.assertEqual(direct_sales.create(body)["sales_order"], result["sales_order"])
            base = dict(company_id=COMPANY_A, order_id=result["order_id"])
            confirm_pick(base)
            dispatch_order(base)
            from smartstock.api.v1 import _enqueue_invoice_transfer
            with patch("smartstock.accounting.enqueue_after_commit") as enqueue:
                invoice = _enqueue_invoice_transfer(issue_invoice(dict(base, operation_reference="invoice")))
                enqueue.assert_not_called()
            self.assertEqual(float(invoice["total"]), 22.5)
            self.assertEqual(invoice["base_currency"], "EUR")
            today = frappe.utils.nowdate()
            period = dict(
                company_id=COMPANY_A,
                provider="generic",
                period_start=f"{int(today[:4]) - 1}-12-31",
                period_end=today,
            )
            info = exports.prepare(period)
            self.assertEqual(info["invoice_count"], 1)
            self.assertEqual(float(info["base_total"]), 22.5)
            batch = exports.prepare(period, save=True)
            saved = exports.download(COMPANY_A, batch["batch_id"])
            self.assertEqual(exports.download(COMPANY_A, batch["batch_id"]), saved)
            self.assertEqual(exports.list_batches(COMPANY_A)["batches"][0]["summary"], info)
            self.assertIn("متجر القدس", b64decode(saved["file_base64"]).decode("utf-8-sig"))
            overlap = dict(period, period_start=today, file_format="xlsx")
            self.assertEqual(exports.prepare(overlap)["skipped"], [invoice["invoice"]])
            self.assertEqual(code(self, lambda: exports.prepare(overlap, save=True)), "accounting_review")
            for status in ("rejected", "voided"):
                exports.decide(
                    dict(company_id=COMPANY_A, batch_id=batch["batch_id"], status=status, reference="test")
                )
            second = exports.prepare(dict(period, file_format="xlsx"), save=True)
            data = b64decode(exports.download(COMPANY_A, second["batch_id"])["file_base64"])
            self.assertEqual(load_workbook(BytesIO(data)).active["F2"].value, 22.5)

    def test_mixed_accounts_need_an_explicit_posted_choice(self):
        doc = frappe._dict(name="SI-1")
        items = [
            {"income_account": "Sales A", "cost_center": "West"},
            {"income_account": "Sales B", "cost_center": "East"},
        ]
        with (
            patch.object(frappe, "get_all", return_value=items),
            patch.object(frappe.db, "get_value", return_value="4001"),
        ):
            row, issues = {}, []
            exports._dimensions(doc, row, {"SI-1": {"account": "Not posted"}}, issues)
            self.assertEqual({issue["field"] for issue in issues}, {"account", "cost_center"})
            issues.clear()
            exports._dimensions(doc, row, {"SI-1": {"account": "Sales A", "cost_center": "West"}}, issues)
            self.assertFalse(issues)
            self.assertEqual(row, {"account": "4001", "cost_center": "West"})

    def test_ils_inclusive_invoice_and_credit(self):
        from smartstock.invoice import return_shipment, inspect_return
        from smartstock.fixture_data import LOCATION_A1_A01
        from smartstock.orders import _as_erpnext

        with signed_in_as(ADMINISTRATOR):
            company = frappe.db.get_value("SmartStock Company", COMPANY_A, "company")
            with _as_erpnext():
                frappe.db.set_single_value(
                    "Accounts Settings", "allow_multi_currency_invoices_against_single_party_account", 1
                )
                tax = frappe.db.get_value(
                    "Account", {"company": company, "account_type": "Tax", "is_group": 0}
                )
                template = frappe.get_doc(
                    dict(
                        doctype="Sales Taxes and Charges Template",
                        company=company,
                        title="Inclusive fixture",
                        taxes=[
                            dict(
                                charge_type="On Net Total",
                                account_head=tax,
                                description="Fixture tax",
                                rate=10,
                                included_in_print_rate=1,
                            )
                        ],
                    )
                ).insert()
                frappe.get_doc(
                    dict(
                        doctype="Currency Exchange",
                        date=frappe.utils.nowdate(),
                        from_currency="ILS",
                        to_currency="EUR",
                        exchange_rate=0.25,
                        for_selling=1,
                        for_buying=1,
                    )
                ).insert()
            commerce.save_settings(
                dict(
                    company_id=COMPANY_A,
                    provider="generic",
                    country="PS",
                    tax_template=template.name,
                    currencies=["EUR", "ILS"],
                    sales_currency="ILS",
                )
            )
            put_stock(3)
            body = dict(request(), currency="ILS")
            body["lines"][0].update(unit_price="11.00", discount_percent=0)
            result = direct_sales.create(body)
            base = dict(company_id=COMPANY_A, order_id=result["order_id"])
            confirm_pick(base)
            dispatch_order(base)
            invoice = issue_invoice(dict(base, operation_reference="invoice"))
            self.assertEqual(float(invoice["tax_total"]), 2)
            self.assertEqual(float(invoice["total"]), 22)
            self.assertEqual(float(invoice["base_total"]), 5.5)
            return_shipment(dict(base, operation_reference="credit"))
            inspect_return(
                dict(base, operation_reference="credit", disposition="restock", location_id=LOCATION_A1_A01)
            )
            today = frappe.utils.nowdate()
            preview = exports.prepare(
                dict(company_id=COMPANY_A, provider="generic", period_start=today, period_end=today)
            )
            self.assertEqual(preview["credit_count"], 1)
            self.assertEqual(float(preview["base_total"]), 0)

    def test_usd_purchase_cost_is_locked_for_receipt_and_bill(self):
        from smartstock.fixture_data import LOCATION_A1_A01
        from smartstock import suppliers

        with signed_in_as(ADMINISTRATOR):
            frappe.db.set_single_value(
                "Accounts Settings", "allow_multi_currency_invoices_against_single_party_account", 1
            )
            commerce.save_settings(
                dict(company_id=COMPANY_A, currencies=["EUR", "USD"], purchase_currency="USD")
            )
            fx = frappe.get_doc(
                dict(
                    doctype="Currency Exchange",
                    date=frappe.utils.nowdate(),
                    from_currency="USD",
                    to_currency="EUR",
                    exchange_rate=0.9,
                    for_selling=1,
                    for_buying=1,
                )
            ).insert(ignore_permissions=True)
            supplier = suppliers.add_supplier({"company_id": COMPANY_A, "name": "USD Supplier"})
            order = suppliers.create_supplier_order(
                dict(
                    company_id=COMPANY_A,
                    supplier_id=supplier["supplier_id"],
                    currency="USD",
                    lines=[dict(product_id=PRODUCT_A, quantity=2, unit_cost="11.00")],
                )
            )
            frappe.db.set_value("Currency Exchange", fx.name, "exchange_rate", 0.8)
            base = dict(company_id=COMPANY_A, order_id=order["order_id"])
            received = suppliers.receive_supplier_order(dict(base, location_id=LOCATION_A1_A01))
            entry = frappe.get_doc("Stock Entry", received["stock_entry"])
            self.assertEqual(entry.items[0].basic_rate, 9.9)
            billed = suppliers.record_supplier_invoice(dict(base, reference="B-USD", amount="22"))
            self.assertEqual(float(billed["invoice_amount"]), 22)
            self.assertEqual(
                float(suppliers.list_supplier_orders(COMPANY_A)["orders"][0]["base_total"]), 19.8
            )

    def test_foreign_currency_locked_during_shortage(self):
        with signed_in_as(ADMINISTRATOR):
            frappe.db.set_single_value(
                "Accounts Settings", "allow_multi_currency_invoices_against_single_party_account", 1
            )
            commerce.save_settings(dict(company_id=COMPANY_A, currencies=["EUR", "USD", "ILS"]))
            fx = frappe.get_doc(
                dict(
                    doctype="Currency Exchange",
                    date=frappe.utils.nowdate(),
                    from_currency="USD",
                    to_currency="EUR",
                    exchange_rate=0.9,
                    for_selling=1,
                    for_buying=1,
                )
            ).insert(ignore_permissions=True)
            result = direct_sales.create(dict(request(), currency="USD"))
            frappe.db.set_value("Currency Exchange", fx.name, "exchange_rate", 0.8)
            put_stock(4)
            base = dict(company_id=COMPANY_A, order_id=result["order_id"])
            if result["status"] == "shortage":
                confirm_order(base)
            confirm_pick(base)
            dispatch_order(base)
            invoice = issue_invoice(dict(base, operation_reference="invoice"))
            self.assertEqual(invoice["currency"], "USD")
            self.assertEqual(float(invoice["base_total"]), 20.25)
