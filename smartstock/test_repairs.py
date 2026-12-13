from unittest.mock import patch
from uuid import uuid4

import frappe
from frappe.tests import IntegrationTestCase

from smartstock import customer_portal, repairs, test_invoice
from smartstock.catalog import PRODUCT
from smartstock.datev import create_batch
from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, LOCATION_A1_A01, PRODUCT_A, VIEWER
from smartstock.operations_report import summary
from smartstock.orders import _as_erpnext
from smartstock.quotes import create_customer
from smartstock.test_invitations import acting_as
from smartstock.test_orders import balance, code, put_stock
from smartstock.test_picking import reserved_orders
from smartstock.test_receiving import signed_in_as


class TestRepairs(IntegrationTestCase):
    def test_device_custody_parts_labor_and_service_invoice_are_independent(self):
        with signed_in_as(ADMINISTRATOR):
            reserved_orders("REPAIR-BLOCK\ti1\t2026-12-01\tRAM-001\t4")
            customer = create_customer({"company_id": COMPANY_A, "display_name": "Repair customer",
                                        "shipping_address": "Werkstr. 1, Berlin", "destination_country": "DE"})
            request = {"company_id": COMPANY_A, "customer_id": customer["customer_id"], "device": "Portable terminal",
                       "serial_number": "DEVICE-REPAIR-1", "intake_condition": "Will not start", "operation_reference": str(uuid4())}
            initial_stock = balance()
            received = repairs.intake(request)
            self.assertEqual(repairs.intake(request), received)
            self.assertEqual(repairs.list_repairs(COMPANY_A)["repairs"], [received])
            self.assertEqual(code(self, lambda: repairs.intake({**request, "operation_reference": str(uuid4())})), "repair_state")
            self.assertEqual(balance(), initial_stock)
            base = {"company_id": COMPANY_A, "repair_id": received["repair_id"]}
            self.assertEqual(code(self, lambda: repairs.status_update({**base, "status": "returned"})), "repair_state")
            repairs.status_update({**base, "status": "in_repair"})
            part = {**base, "product_id": PRODUCT_A, "location_id": LOCATION_A1_A01, "operation_reference": str(uuid4())}
            self.assertEqual(code(self, lambda: repairs.issue_part({**part, "quantity": 2})), "repair_parts_available")
            issued = repairs.issue_part({**part, "quantity": 1})
            self.assertEqual(repairs.issue_part({**part, "quantity": 1}), issued)
            self.assertEqual(balance(), ("4", "4", "0"))
            labor = {**base, "minutes": 45, "hourly_cost": "60.00", "operation_reference": str(uuid4())}
            labor_entry = repairs.record_labor(labor)
            self.assertEqual(repairs.record_labor(labor), labor_entry)
            self.assertEqual(code(self, lambda: repairs.record_labor({**labor, "minutes": 90})), "idempotency_conflict")
            detail = repairs.repair_detail(**base)
            self.assertEqual((detail["parts_cost"], detail["labor_cost"]), ("10.00", "45.00"))
            self.assertEqual(len(detail["activities"]), 2)
            part_history = next(row for row in detail["activities"] if row["kind"] == "parts")
            self.assertEqual((part_history["sku"], part_history["quantity"], part_history["stock_entry"]),
                             ("RAM-001", 1, issued["stock_entry"]))
            frappe.db.set_value(PRODUCT, PRODUCT_A, "active", 0)
            try:
                self.assertIn(part_history, repairs.repair_detail(**base)["activities"])
            finally:
                frappe.db.set_value(PRODUCT, PRODUCT_A, "active", 1)
            repairs.status_update({**base, "status": "ready", "diagnosis": "Replaced damaged memory."})
            self.assertEqual(repairs.record_labor(labor), labor_entry)
            self.assertEqual(repairs.repair_detail(**base)["labor_cost"], "45.00")

            with _as_erpnext():
                service = frappe.get_doc({"doctype": "Item", "item_code": "SS-REPAIR-SERVICE", "item_name": "Service labor",
                                          "item_group": "All Item Groups", "stock_uom": "Nos",
                                          "is_stock_item": 0, "is_sales_item": 1}).insert()
            with patch.dict(frappe.conf, {"smartstock_repairs": {COMPANY_A: {"service_item": service.name}}}):
                invoice = repairs.issue_invoice({**base, "fee": "80.00"})
                self.assertEqual(float(invoice["total"]), 80)
                self.assertEqual(repairs.issue_invoice({**base, "fee": "80.00"}), invoice)
                self.assertEqual(code(self, lambda: repairs.issue_invoice({**base, "fee": "100"})), "idempotency_conflict")
                self.assertIn("Reparatur", repairs.print_invoice(**base)["html"])
            self.assertEqual(balance(), ("4", "4", "0"))
            profile, period = test_invoice.TestReturn("shipped").datev_fixture([invoice["invoice"]])
            self.assertEqual(float(summary(**period)["sales"][0]["total"]), 80)
            with patch.dict(frappe.conf, {"smartstock_datev": {COMPANY_A: profile}}):
                self.assertGreater(create_batch(period)["row_count"], 0)
            self.assertEqual(repairs.status_update({**base, "status": "returned"})["status"], "returned")
            contact = "repair-contact@example.invalid"
            frappe.get_doc({"doctype": "User", "email": contact, "first_name": "Repair contact", "enabled": 1,
                            "user_type": "Website User", "send_welcome_email": 0}).insert(ignore_permissions=True)
            grant = customer_portal.set_access({"company_id": COMPANY_A, "customer_id": customer["customer_id"],
                                               "user": contact, "active": True})["grant_id"]
            with acting_as(contact):
                self.assertEqual(customer_portal.list_repairs(grant)["repairs"][0]["status"], "returned")
                self.assertIn(invoice["invoice"], customer_portal.repair_invoice(grant, received["repair_id"], format="html")["html"])
            with acting_as(VIEWER):
                self.assertEqual(code(self, lambda: repairs.list_repairs(COMPANY_A)), "permission_denied")
                self.assertEqual(code(self, lambda: customer_portal.repair_invoice(grant, received["repair_id"])), "portal_not_found")

    def test_repair_part_replay_reuses_stock_entry_but_a_new_request_deducts_one_more_unit(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(5)
            start = float(balance()[0])
            customer = create_customer({"company_id": COMPANY_A, "display_name": "Fixture replay repair",
                                        "shipping_address": "Werkstr. 2, Berlin", "destination_country": "DE"})
            ticket = repairs.intake({"company_id": COMPANY_A, "customer_id": customer["customer_id"],
                                     "device": "Fixture replay device", "serial_number": "FIXTURE-REPLAY-REPAIR",
                                     "intake_condition": "Fixture replacement", "operation_reference": str(uuid4())})
            base = {"company_id": COMPANY_A, "repair_id": ticket["repair_id"]}
            repairs.status_update({**base, "status": "in_repair"})
            request = {**base, "product_id": PRODUCT_A, "location_id": LOCATION_A1_A01,
                       "quantity": 1, "operation_reference": str(uuid4())}
            first = repairs.issue_part(request)
            self.assertEqual(repairs.issue_part(request), first)
            self.assertEqual(float(balance()[0]), start - 1)
            second = repairs.issue_part({**request, "operation_reference": str(uuid4())})
            self.assertNotEqual(first["stock_entry"], second["stock_entry"])
            self.assertEqual(float(balance()[0]), start - 2)
            activities = repairs.repair_detail(**base)["activities"]
            self.assertEqual({row["stock_entry"] for row in activities}, {first["stock_entry"], second["stock_entry"]})
            self.assertEqual(len(activities), 2)
