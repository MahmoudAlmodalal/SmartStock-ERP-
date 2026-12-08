"""Supplier list tests."""

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, VIEWER
from smartstock.members import AUDIT
from smartstock.fixture_data import PRODUCT_A
from smartstock.suppliers import add_supplier, create_supplier_order, list_supplier_orders, list_suppliers
from smartstock.test_invitations import acting_as
from smartstock.test_orders import code
from smartstock.test_receiving import signed_in_as


class TestSuppliers(IntegrationTestCase):
    def setUp(self):
        session = signed_in_as(ADMINISTRATOR)
        session.__enter__()
        self.addCleanup(session.__exit__, None, None, None)

    def test_adding_and_listing_suppliers_with_an_audit_entry(self):
        added = add_supplier({"company_id": COMPANY_A, "name": "Acme Parts", "email": "sales@acme.example"})
        self.assertEqual(added["name"], "Acme Parts")
        self.assertEqual([s["name"] for s in list_suppliers(COMPANY_A)["suppliers"]], ["Acme Parts"])
        self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "action": "supplier_added"}), 1)
        with acting_as(VIEWER):
            self.assertEqual(len(list_suppliers(COMPANY_A)["suppliers"]), 1)

    def test_duplicates_and_bad_values_are_rejected(self):
        add_supplier({"company_id": COMPANY_A, "name": "Acme Parts"})
        self.assertEqual(code(self, lambda: add_supplier({"company_id": COMPANY_A, "name": "Acme Parts"})), "validation_error")
        self.assertEqual(code(self, lambda: add_supplier({"company_id": COMPANY_A, "name": ""})), "validation_error")
        self.assertEqual(code(self, lambda: add_supplier({"company_id": COMPANY_A, "name": "x", "email": "nope"})), "validation_error")

    def test_other_roles_cannot_add(self):
        with acting_as(VIEWER):
            self.assertEqual(code(self, lambda: add_supplier({"company_id": COMPANY_A, "name": "Acme Parts"})), "permission_denied")
        self.assertEqual(list_suppliers(COMPANY_A)["suppliers"], [])


class TestSupplierOrders(IntegrationTestCase):
    def setUp(self):
        session = signed_in_as(ADMINISTRATOR)
        session.__enter__()
        self.addCleanup(session.__exit__, None, None, None)
        self.supplier = add_supplier({"company_id": COMPANY_A, "name": "Acme Parts"})["supplier_id"]

    def test_creating_and_listing_a_draft_with_an_audit_entry(self):
        order = create_supplier_order({"company_id": COMPANY_A, "supplier_id": self.supplier, "product_id": PRODUCT_A, "quantity": 40})
        self.assertEqual((order["status"], order["quantity"], order["supplier"]), ("draft", 40, "Acme Parts"))
        self.assertEqual(len(list_supplier_orders(COMPANY_A)["orders"]), 1)
        self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "action": "supplier_order_created"}), 1)
        with acting_as(VIEWER):
            self.assertEqual(len(list_supplier_orders(COMPANY_A)["orders"]), 1)

    def test_bad_supplier_product_and_quantity_are_rejected(self):
        import uuid

        self.assertEqual(code(self, lambda: create_supplier_order({"company_id": COMPANY_A, "supplier_id": str(uuid.uuid4()), "product_id": PRODUCT_A, "quantity": 1})), "validation_error")
        self.assertEqual(code(self, lambda: create_supplier_order({"company_id": COMPANY_A, "supplier_id": self.supplier, "product_id": str(uuid.uuid4()), "quantity": 1})), "validation_error")
        for bad in (0, -5, "40", 1000001):
            self.assertEqual(code(self, lambda b=bad: create_supplier_order({"company_id": COMPANY_A, "supplier_id": self.supplier, "product_id": PRODUCT_A, "quantity": b})), "validation_error")

    def test_other_roles_cannot_create(self):
        with acting_as(VIEWER):
            self.assertEqual(code(self, lambda: create_supplier_order({"company_id": COMPANY_A, "supplier_id": self.supplier, "product_id": PRODUCT_A, "quantity": 1})), "permission_denied")
        self.assertEqual(list_supplier_orders(COMPANY_A)["orders"], [])
