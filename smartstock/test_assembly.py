"""Assembly tests. Run on a fixture site: bench run-tests --app smartstock."""

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.assembly import release_build
from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, LOCATION_A1_A01, OWNER, PRODUCT_A, VIEWER
from smartstock.test_orders import balance, code, put_stock
from smartstock.test_receiving import signed_in_as


def make_bom(per_device: int = 2) -> str:
    component = frappe.db.get_value("SmartStock Company Product", PRODUCT_A, "item")
    shelf = frappe.db.get_value("SmartStock Location", LOCATION_A1_A01, "erpnext_warehouse")
    company = frappe.db.get_value("Warehouse", shelf, "company")
    item = frappe.get_doc({"doctype": "Item", "item_code": "SS-DEVICE-1", "item_name": "Assembled device", "item_group": "All Item Groups", "stock_uom": "Nos", "is_stock_item": 1})
    item.flags.ignore_permissions = True
    if not frappe.db.exists("Item", item.item_code):
        item.insert()
    bom = frappe.get_doc({"doctype": "BOM", "item": "SS-DEVICE-1", "quantity": 1, "company": company, "items": [{"item_code": component, "qty": per_device, "rate": 10}]})
    bom.flags.ignore_permissions = True
    bom.insert()
    bom.submit()
    return bom.name


class TestAssembly(IntegrationTestCase):
    def setUp(self):
        frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)

    def test_release_reserves_every_component_and_a_shortage_reserves_nothing(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(5)
            bom = make_bom(2)
            short = release_build({"company_id": COMPANY_A, "bom": bom, "quantity": 3})
            self.assertEqual((short["status"], short["work_order"]), ("awaiting_stock", None))
            self.assertEqual(short["shortages"][0]["missing"], 1)
            self.assertEqual(balance(), ("5", "0", "5"))
            before = frappe.db.count("Work Order")
            done = release_build({"company_id": COMPANY_A, "bom": bom, "quantity": 2})
            self.assertEqual(done["status"], "released")
            self.assertEqual(balance(), ("5", "4", "1"))
            self.assertEqual(frappe.db.count("Work Order"), before + 1)
            self.assertEqual(frappe.db.get_value("Work Order", done["work_order"], "docstatus"), 1)
            # The last component piece cannot be claimed twice.
            late = release_build({"company_id": COMPANY_A, "bom": bom, "quantity": 1})
            self.assertEqual(late["status"], "awaiting_stock")
            self.assertEqual(balance(), ("5", "4", "1"))

    def test_only_an_approved_bom_of_the_company_and_a_valid_quantity(self):
        with signed_in_as(ADMINISTRATOR):
            self.assertEqual(code(self, lambda: release_build({"company_id": COMPANY_A, "bom": "BOM-NOPE", "quantity": 1})), "bom_not_approved")
            bom = make_bom(1)
            for quantity in (0, -1, True, "2", 10**6):
                self.assertEqual(code(self, lambda q=quantity: release_build({"company_id": COMPANY_A, "bom": bom, "quantity": q})), "validation_error")

    def test_other_roles_cannot_release_a_build(self):
        for actor in (OWNER, VIEWER):
            with signed_in_as(actor):
                self.assertEqual(code(self, lambda: release_build({"company_id": COMPANY_A, "bom": "x", "quantity": 1})), "permission_denied")
