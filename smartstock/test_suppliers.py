"""Supplier list tests."""

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, VIEWER
from smartstock.members import AUDIT
from smartstock.suppliers import add_supplier, list_suppliers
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
