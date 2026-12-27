"""Quote pricing, fulfillment, and authorization on the fixture ERPNext site."""

from base64 import b64decode
from datetime import timedelta
import json
import os
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.commerce import currency_info
from smartstock.access import AccessError
from smartstock.catalog import create_product, update_product
from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, COMPANY_B, PRODUCT_A, PRODUCT_B, VIEWER
from smartstock.invoice import issue_invoice
from smartstock.orders import PRODUCT, confirm_order
from smartstock.picking import confirm_pick, dispatch_order
from smartstock.quotes import CUSTOMER, QUOTE, convert_quote, create_customer, create_quote, get_price_list, get_quote, list_sales, print_quote, save_price_list
from smartstock.test_orders import code, put_stock
from smartstock.test_invitations import acting_as
from smartstock.test_receiving import signed_in_as


class TestQuotes(IntegrationTestCase):
    def customer(self):
        return create_customer({"company_id": COMPANY_A, "display_name": "Fixture Quote Buyer", "shipping_address": "Markt 1\n10115 Berlin", "destination_country": "de", "buyer_type": "b2c"})

    def test_quote_snapshots_price_and_uses_real_customer_through_invoice(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(8)
            customer = self.customer()
            price_list = save_price_list({"company_id": COMPANY_A, "title": "Spring", "prices": {PRODUCT_A: "15.50"}})
            quote = create_quote({"company_id": COMPANY_A, "currency": currency_info(COMPANY_A)["base_currency"], "customer_id": customer["customer_id"], "valid_until": frappe.utils.nowdate(),
                                  "price_list_id": price_list["price_list_id"], "lines": [{"product_id": PRODUCT_A, "quantity": 2}]})
            self.assertEqual(quote["total"], "31.00")
            frappe.db.set_value(CUSTOMER, customer["customer_id"], "phone", "00972501234567")
            sales = list_sales(COMPANY_A)
            self.assertIn(PRODUCT_A, sales["pricing"])
            self.assertNotIn(PRODUCT_B, sales["pricing"])
            self.assertEqual(next(c["phone"] for c in sales["customers"] if c["customer_id"] == customer["customer_id"]), "00972501234567")
            self.assertIn("31.00", print_quote(COMPANY_A, quote["quote_id"])["html"])
            self.assertTrue(print_quote(COMPANY_A, quote["quote_id"], "pdf")["pdf_base64"].startswith("JVBER"))
            evidence = None
            if os.environ.get("SMARTSTOCK_PILOT_PDF_EVIDENCE") == "1":
                from smartstock.fixtures import _require_browser_fixture

                _require_browser_fixture()
                evidence = Path("/tmp/smartstock-synthetic-pilot-pdfs")
                evidence.mkdir(mode=0o700, exist_ok=True)
            for language, direction, label in (("ar", "rtl", "عرض سعر"), ("en", "ltr", "Quote"), ("de", "ltr", "Angebot")):
                rendered = print_quote(COMPANY_A, quote["quote_id"], locale=language)["html"]
                self.assertIn(f'lang="{language}" dir="{direction}"', rendered)
                self.assertIn(f"<h1>{label}</h1>", rendered)
                for value in (quote["quote_id"], quote["valid_until"], "RAM-001", "15.50", "31.00"):
                    self.assertIn(value, rendered)
                document = print_quote(COMPANY_A, quote["quote_id"], "pdf", locale=language)
                self.assertEqual((document["company_id"], document["quote_id"], document["locale"]),
                                 (COMPANY_A, quote["quote_id"], language))
                self.assertTrue(document["pdf_base64"].startswith("JVBER"))
                if evidence is not None and language in ("ar", "en"):
                    (evidence / f"offer-{language}-quote.pdf").write_bytes(b64decode(document["pdf_base64"], validate=True))
            if evidence is not None:
                # Read back only synthetic quote identity and date; the verifier
                # derives the expected SKU and amounts independently.
                (evidence / "quote-expected.json").write_text(
                    json.dumps({"reference": quote["quote_id"], "expiry": quote["valid_until"]}), encoding="utf-8")
            save_price_list({"company_id": COMPANY_A, "price_list_id": price_list["price_list_id"], "title": "Spring", "expected_revision": price_list["revision"], "prices": {PRODUCT_A: "28"}})
            update_product({"company_id": COMPANY_A, "product_id": PRODUCT_A, "sales_rate": "32"})
            request = {"company_id": COMPANY_A, "quote_id": quote["quote_id"]}
            original = frappe.get_doc(QUOTE, quote["quote_id"])
            frappe.db.set_value(QUOTE, original.name, "creation", frappe.utils.now_datetime() - timedelta(minutes=2))
            for _ in range(100):
                frappe.copy_doc(original).insert(ignore_permissions=True)
            recent = list_sales(COMPANY_A)["quotes"]
            self.assertEqual(len(recent), 100)
            self.assertNotIn(original.name, [row["quote_id"] for row in recent])
            self.assertEqual(get_quote(COMPANY_A, original.name), quote)
            self.assertEqual(get_quote(COMPANY_A, original.name, include_company=True), {**quote, "company_id": COMPANY_A})
            self.assertIn(original.name, print_quote(COMPANY_A, original.name)["html"])
            order = convert_quote(request)
            self.assertEqual(convert_quote(request), order)
            self.assertEqual(get_quote(COMPANY_A, original.name)["order_id"], order["order_id"])
            body = {"company_id": COMPANY_A, "order_id": order["order_id"]}
            booked = confirm_order(body)
            from smartstock.orders import list_orders
            shared = list_orders(COMPANY_A, order_reference=original.name)["orders"][0]
            self.assertEqual(shared["customer_phone"], "00972501234567")
            self.assertEqual(shared["sale"], {"total": "31.00", "currency": quote["currency"]})
            customer_doc = frappe.db.get_value(CUSTOMER, customer["customer_id"], "erp_customer")
            sales_order = frappe.get_doc("Sales Order", booked["sales_order"])
            self.assertEqual((sales_order.customer, sales_order.items[0].rate), (customer_doc, 15.5))
            confirm_pick(body)
            dispatch_order(body)
            invoice = issue_invoice({**body, "operation_reference": "quote-invoice"})
            self.assertEqual(float(invoice["total"]), 31)
            self.assertEqual(frappe.db.get_value("Sales Invoice", invoice["invoice"], "customer"), customer_doc)

    def test_price_list_keeps_the_existing_two_hundred_override_limit(self):
        with signed_in_as(ADMINISTRATOR):
            before = list_sales(COMPANY_A)["price_lists"]
            too_many = {f"10000000-0000-4000-8000-{index:012}": "10.00" for index in range(201)}
            self.assertEqual(code(self, lambda: save_price_list(
                {"company_id": COMPANY_A, "title": "Oversize fixture list", "prices": too_many})), "validation_error")
            self.assertEqual(list_sales(COMPANY_A)["price_lists"], before)

    def test_stale_price_list_is_rejected_and_exact_read_shows_the_newer_price(self):
        with signed_in_as(ADMINISTRATOR):
            base = {"company_id": COMPANY_A, "title": "Concurrent fixture list"}
            initial = save_price_list({**base, "prices": {PRODUCT_A: "15.50"}})
            target = {**base, "price_list_id": initial["price_list_id"]}
            first_editor = get_price_list(COMPANY_A, initial["price_list_id"])
            second_editor = get_price_list(COMPANY_A, initial["price_list_id"])
            first = save_price_list({**target, "expected_revision": first_editor["revision"], "prices": {PRODUCT_A: "17.50"}})
            self.assertNotEqual(first["revision"], initial["revision"])
            stale = {**target, "expected_revision": second_editor["revision"], "prices": {PRODUCT_A: "99.00"}}
            self.assertEqual(code(self, lambda: save_price_list(stale)), "idempotency_conflict")
            self.assertEqual(code(self, lambda: save_price_list({**target, "prices": {PRODUCT_A: "99.00"}})), "idempotency_conflict")
            self.assertEqual(get_price_list(COMPANY_A, initial["price_list_id"]), first)

    def test_archived_price_is_identified_and_requires_explicit_removal(self):
        with signed_in_as(ADMINISTRATOR):
            sku = frappe.db.get_value(PRODUCT, PRODUCT_A, "sku")
            active = create_product({
                "company_id": COMPANY_A, "sku": "QUOTE-ACTIVE", "name": "Active price fixture", "unit_code": "pcs",
            })
            active_id = active["product_id"]
            prices = {PRODUCT_A: "15.50", active_id: "8.00"}
            price_list = save_price_list({"company_id": COMPANY_A, "title": "Fixture archived SKU", "prices": prices})
            self.assertEqual(price_list["archived_product_ids"], [])
            self.assertEqual(price_list["product_skus"][PRODUCT_A], sku)
            customer = self.customer()
            quote = create_quote({
                "company_id": COMPANY_A, "customer_id": customer["customer_id"],
                "valid_until": frappe.utils.getdate().isoformat(), "price_list_id": price_list["price_list_id"],
                "lines": [{"product_id": PRODUCT_A, "quantity": 2}],
            })
            frappe.db.set_value(PRODUCT, PRODUCT_A, "active", 0)
            try:
                form = {"company_id": COMPANY_A, "price_list_id": price_list["price_list_id"], "title": price_list["title"], "expected_revision": price_list["revision"]}
                self.assertEqual(code(self, lambda: save_price_list({**form, "prices": prices})), "validation_error")
                reopened = next(row for row in list_sales(COMPANY_A)["price_lists"] if row["price_list_id"] == price_list["price_list_id"])
                self.assertEqual(reopened["archived_product_ids"], [PRODUCT_A])
                self.assertEqual(reopened["product_skus"][PRODUCT_A], sku)
                self.assertEqual(reopened["prices"], prices)
                updated = save_price_list({**form, "prices": {active_id: "8.00"}})
                self.assertEqual(updated["archived_product_ids"], [])
                self.assertEqual(updated["prices"], {active_id: "8.00"})
                self.assertEqual(get_quote(COMPANY_A, quote["quote_id"]), quote)
            finally:
                frappe.db.set_value(PRODUCT, PRODUCT_A, "active", 1)

    def test_quote_submission_replays_the_original_price_after_expiry(self):
        with signed_in_as(ADMINISTRATOR):
            customer = self.customer()
            today = frappe.utils.getdate()
            update_product({"company_id": COMPANY_A, "product_id": PRODUCT_A, "sales_rate": "15.50"})
            ref = str(uuid4())
            request = {
                "company_id": COMPANY_A, "customer_id": customer["customer_id"], "valid_until": today.isoformat(),
                "operation_ref": ref, "currency": currency_info(COMPANY_A)["base_currency"], "lines": [{"product_id": PRODUCT_A, "quantity": 2}],
            }
            original = create_quote(request)
            self.assertEqual((original["company_id"], original["operation_ref"]), (COMPANY_A, ref))
            self.assertEqual(original["total"], "31.00")
            update_product({"company_id": COMPANY_A, "product_id": PRODUCT_A, "sales_rate": "32.00"})
            self.assertEqual(code(self, lambda: create_quote({
                **request, "lines": [{"product_id": PRODUCT_A, "quantity": 3}],
            })), "idempotency_conflict")
            with patch("smartstock.quotes.frappe.utils.getdate", return_value=today + timedelta(days=1)):
                self.assertEqual(create_quote(request), original)
            self.assertEqual(frappe.db.count(QUOTE, {"company": COMPANY_A, "operation_ref": ref}), 1)
            new_quote = create_quote({**request, "operation_ref": str(uuid4())})
            self.assertNotEqual(new_quote["quote_id"], original["quote_id"])
            self.assertEqual(new_quote["total"], "64.00")

    def test_quote_identifies_submitted_unavailable_product_without_creating_quote(self):
        with signed_in_as(ADMINISTRATOR):
            customer = self.customer()
            before = frappe.db.count(QUOTE, {"company": COMPANY_A})
            product = create_product({"company_id": COMPANY_A, "sku": "QUOTE-ARCHIVE",
                                      "name": "Synthetic archive case", "unit_code": "pcs"})
            update_product({"company_id": COMPANY_A, "product_id": product["product_id"], "active": 0})
            for unavailable_id in (product["product_id"], PRODUCT_B):
                with self.assertRaises(AccessError) as captured:
                    create_quote({"company_id": COMPANY_A, "customer_id": customer["customer_id"],
                                  "valid_until": frappe.utils.getdate().isoformat(),
                                  "lines": [{"product_id": unavailable_id, "quantity": 2}]})
                self.assertEqual(captured.exception.code, "validation_error")
                self.assertEqual(captured.exception.fields,
                                 {"lines": "Use active company products.", "product_id": unavailable_id})
            self.assertEqual(frappe.db.count(QUOTE, {"company": COMPANY_A}), before)

    def test_quote_refuses_cross_company_products_expiry_and_viewer(self):
        with signed_in_as(ADMINISTRATOR):
            customer = self.customer()
            update_product({"company_id": COMPANY_A, "product_id": PRODUCT_A, "sales_rate": "32"})
            site_today = frappe.utils.getdate()
            self.assertEqual(list_sales(COMPANY_A)["business_date"], site_today.isoformat())
            body = {"company_id": COMPANY_A, "customer_id": customer["customer_id"], "valid_until": site_today.isoformat()}
            past = {**body, "valid_until": (site_today - timedelta(days=1)).isoformat(), "lines": [{"product_id": PRODUCT_A, "quantity": 2}]}
            self.assertEqual(code(self, lambda: create_quote(past)), "validation_error")
            self.assertEqual(code(self, lambda: create_quote({**body, "lines": [{"product_id": PRODUCT_B, "quantity": 2}]})), "validation_error")
            quote = create_quote({**body, "lines": [{"product_id": PRODUCT_A, "quantity": 2}]})
            request = {"company_id": COMPANY_A, "quote_id": quote["quote_id"]}
            with acting_as(VIEWER):
                self.assertEqual(code(self, lambda: get_quote(COMPANY_A, quote["quote_id"])), "permission_denied")
                self.assertEqual(code(self, lambda: convert_quote(request)), "permission_denied")
            self.assertEqual(code(self, lambda: list_sales(COMPANY_B)), "permission_denied")
            frappe.get_doc({
                "doctype": "SmartStock Company Membership", "company": COMPANY_B, "user": ADMINISTRATOR,
                "role": "Administrator", "active": 1, "can_receive": 0,
            }).insert(ignore_permissions=True)
            self.assertEqual(list_sales(COMPANY_B)["quotes"], [])
            self.assertEqual(code(self, lambda: get_quote(COMPANY_B, quote["quote_id"])), "quote_not_found")
            frappe.db.set_value(QUOTE, quote["quote_id"], "valid_until", frappe.utils.add_days(frappe.utils.nowdate(), -1))
            self.assertEqual(code(self, lambda: convert_quote(request)), "quote_expired")
