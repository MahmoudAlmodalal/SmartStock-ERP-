from uuid import uuid4

import frappe
from frappe.tests import IntegrationTestCase

from smartstock import customer_portal as portal
from smartstock import portal_references, repairs
from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, PRODUCT_A, VIEWER
from smartstock.invoice import inspect_return, issue_invoice, return_shipment
from smartstock.orders import confirm_order, list_orders
from smartstock.picking import confirm_pick, dispatch_order
from smartstock.quotes import convert_quote, create_customer, create_quote, save_price_list
from smartstock.test_invitations import acting_as
from smartstock.test_orders import code, put_stock
from smartstock.test_receiving import signed_in_as

BUYER = "portal-buyer@example.invalid"


class TestCustomerPortal(IntegrationTestCase):
    def test_reference_sequences_are_scoped_by_company_and_order_year(self):
        first, second = str(uuid4()), str(uuid4())
        allocate = portal_references.next_reference
        self.assertEqual(allocate("SmartStock Order", first, "2026-01-01"), "SO-2026-0001")
        self.assertEqual(allocate("SmartStock Order", first, "2026-12-31"), "SO-2026-0002")
        self.assertEqual(allocate("SmartStock Order", second, "2026-12-31"), "SO-2026-0001")
        self.assertEqual(allocate("SmartStock Order", first, "2027-01-01"), "SO-2027-0001")
        self.assertEqual(allocate(repairs.REPAIR, first, "2026-12-31"), "MNT-0001")
        self.assertEqual(allocate(repairs.REPAIR, first, "2027-01-01"), "MNT-0002")

    def test_portal_reference_backfill_and_search(self):
        with signed_in_as(ADMINISTRATOR):
            self.prices = save_price_list({"company_id": COMPANY_A, "title": "Portal references",
                                           "prices": {PRODUCT_A: "17.00"}})["price_list_id"]
            customer, order = self.order_for("Reference buyer")
            doc = frappe.get_doc("SmartStock Order", order)
            self.assertRegex(portal_references.order_reference(doc), r"^SO-\d{4}-\d{4,}$")
            doc.external_order_id = f"SO-{uuid4()}"
            self.assertEqual(portal_references.order_reference(doc), doc.portal_reference)
            doc.external_order_id = "MARKET-42"
            self.assertEqual(portal_references.order_reference(doc), "MARKET-42")
            ticket = repairs.intake({"company_id": COMPANY_A, "customer_id": customer, "device": "Desktop",
                                     "serial_number": "PORTAL-42", "intake_condition": "New",
                                     "operation_reference": str(uuid4())})["repair_id"]
            self.assertRegex(frappe.db.get_value(repairs.REPAIR, ticket, "portal_reference"), r"^MNT-\d{4,}$")
            frappe.db.set_value(repairs.REPAIR, ticket, "portal_reference", None)
            frappe.db.set_value("SmartStock Order", order, "portal_reference", None)
            portal_references.execute()
            reference = frappe.db.get_value("SmartStock Order", order, "portal_reference")
            number = frappe.db.get_value(repairs.REPAIR, ticket, "portal_reference")
            self.assertRegex(reference, r"^SO-\d{4}-\d{4,}$")
            self.assertRegex(number, r"^MNT-\d{4,}$")
            portal_references.execute()
            self.assertEqual(list_orders(COMPANY_A, order_reference=reference)["orders"][0]["order_id"], order)
            self.assertEqual(list_orders(COMPANY_A, search=reference)["orders"][0]["display_code"], reference)
            self.assertEqual(repairs.list_repairs(COMPANY_A, search=number)["repairs"][0]["display_code"], number)
            self.assertEqual(repairs.repair_intake_result(COMPANY_A,
                frappe.db.get_value(repairs.REPAIR, ticket, "operation_reference"))["display_code"], number)
            frappe.get_doc({"doctype": "User", "email": BUYER, "first_name": "Buyer", "enabled": 1,
                            "user_type": "Website User", "send_welcome_email": 0}).insert(ignore_permissions=True)
            account = portal.set_access({"company_id": COMPANY_A, "customer_id": customer,
                                         "user": BUYER, "active": True})["grant_id"]
            with acting_as(BUYER):
                self.assertEqual(portal.list_orders(account, search=reference)["orders"][0]["display_code"], reference)
                self.assertEqual(portal.list_repairs(account, search=number)["repairs"][0]["display_code"], number)

    def order_for(self, name):
        customer = create_customer({"company_id": COMPANY_A, "display_name": name, "shipping_address": "Markt 1, Berlin",
                                    "destination_country": "DE"})["customer_id"]
        quote = create_quote({"company_id": COMPANY_A, "customer_id": customer, "valid_until": frappe.utils.nowdate(),
                              "price_list_id": self.prices, "lines": [{"product_id": PRODUCT_A, "quantity": 1}]})
        order = convert_quote({"company_id": COMPANY_A, "quote_id": quote["quote_id"]})["order_id"]
        return customer, order

    def test_only_the_assigned_customer_can_view_documents_and_request_a_return(self):
        with signed_in_as(ADMINISTRATOR):
            frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)
            put_stock(5)
            self.prices = save_price_list({"company_id": COMPANY_A, "title": "Portal pricing", "prices": {PRODUCT_A: "17.00"}})["price_list_id"]
            customer, order = self.order_for("Portal customer")
            _, other_order = self.order_for("Separate customer")
            frappe.get_doc({"doctype": "User", "email": BUYER, "first_name": "Buyer", "enabled": 1,
                            "user_type": "Website User", "send_welcome_email": 0}).insert(ignore_permissions=True)
            grant = {"company_id": COMPANY_A, "customer_id": customer, "user": BUYER, "active": True}
            account = portal.set_access(grant)["grant_id"]
            body = {"company_id": COMPANY_A, "order_id": order}
            confirm_order(body)
            confirm_pick(body)
            dispatch_order(body)
            issued = issue_invoice({**body, "operation_reference": "portal-sale"})
            with acting_as(BUYER):
                self.assertEqual(portal.accounts()["accounts"][0]["account_id"], account)
                self.assertEqual([row["order_id"] for row in portal.list_orders(account)["orders"]], [order])
                self.assertEqual(portal.list_orders(account, search=other_order)["orders"], [])
                self.assertEqual(portal.list_orders(account, search=order)["orders"][0]["order_id"], order)
                self.assertIn(issued["invoice"], portal.document(account, order, "invoice")["html"])
                self.assertIn("Lieferschein", portal.document(account, order, "delivery_note")["html"])
                self.assertTrue(portal.document(account, order, "invoice", format="pdf")["pdf_base64"].startswith("JVBER"))
                self.assertEqual(code(self, lambda: portal.document(account, other_order, "invoice")), "portal_not_found")
                self.assertEqual(code(self, lambda: portal.warranties(account, other_order)), "portal_not_found")
                request = {"account_id": account, "order_id": order, "reason": "Customer ordered the wrong capacity."}
                opened = portal.request_return(request)
                self.assertEqual(portal.request_return(request), opened)
            with acting_as(VIEWER):
                self.assertEqual(portal.accounts()["accounts"], [])
                self.assertEqual(code(self, lambda: portal.list_orders(account)), "portal_not_found")
            decision = {**body, "request_id": opened["request_id"], "status": "authorized"}
            self.assertEqual(portal.decide_return(decision)["status"], "authorized")
            return_shipment({**body, "operation_reference": "receipt"})
            self.assertEqual(portal.staff_returns(COMPANY_A, order)["returns"][0]["status"], "received")
            inspect_return({**body, "operation_reference": "inspection", "disposition": "scrap"})
            with acting_as(BUYER):
                self.assertEqual(portal.list_orders(account)["orders"][0]["return_requests"][0]["status"], "completed")
            portal.set_access({**grant, "active": False})
            with acting_as(BUYER):
                self.assertEqual(portal.accounts()["accounts"], [])
                self.assertEqual(code(self, lambda: portal.document(account, order, "invoice")), "portal_not_found")
