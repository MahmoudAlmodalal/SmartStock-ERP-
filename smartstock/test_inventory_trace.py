from uuid import uuid4

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.catalog import create_product
from smartstock.fixture_data import ADMINISTRATOR, BOTH_RECEIVER, COMPANY_A, LOCATION_A1_A01, PRODUCT_B, WAREHOUSE_A1
from smartstock.inventory_trace import trace
from smartstock.invoice import inspect_return, issue_invoice, print_invoice, return_shipment, returnable_items
from smartstock.orders import confirm_order, list_orders
from smartstock.picking import confirm_pick, dispatch_order, get_pick_list
from smartstock.receipts import post_receipt
from smartstock.test_invitations import acting_as
from smartstock.test_orders import code, run
from smartstock.test_receiving import signed_in_as


class TestInventoryTrace(IntegrationTestCase):
    def test_receive_serials_and_batch_and_trace_them_in_the_same_company(self):
        with signed_in_as(ADMINISTRATOR):
            frappe.db.set_single_value("Stock Settings", "enable_serial_and_batch_no_for_item", 1)
            product = create_product({"company_id": COMPANY_A, "sku": "TRACE-001", "name": "Tracked device",
                                      "tracking": "serial_batch", "unit_code": "pcs", "approved_rate": "10.00"})
            self.assertEqual(product["tracking"], "serial_batch")
            request = {
                "company_id": COMPANY_A, "product_id": product["product_id"], "warehouse_id": WAREHOUSE_A1,
                "location_id": LOCATION_A1_A01, "operation_ref": str(uuid4()), "quantity": "2", "expected_unit_code": "pcs",
                "serial_numbers": ["TEST-SERIAL-B", "TEST-SERIAL-A"], "batch_number": "TEST-LOT-1",
            }
            with acting_as(BOTH_RECEIVER):
                self.assertEqual(code(self, lambda: post_receipt({**request, "quantity": "3"})), "validation_error")
                status, received = post_receipt(request)
                self.assertEqual((status, received["serial_numbers"]), (201, ["TEST-SERIAL-A", "TEST-SERIAL-B"]))
                self.assertEqual(post_receipt({**request, "serial_numbers": request["serial_numbers"][::-1]}), (200, received))
                self.assertEqual(code(self, lambda: post_receipt({**request, "operation_ref": str(uuid4())})), "validation_error")
                self.assertEqual(code(self, lambda: trace(COMPANY_A, product["product_id"], "serial", "TEST-SERIAL-A")), "permission_denied")
            serial = trace(COMPANY_A, product["product_id"], "serial", "TEST-SERIAL-A")
            lot = trace(COMPANY_A, product["product_id"], "batch", "TEST-LOT-1")
            self.assertEqual([(r["voucher_type"], r["quantity"]) for r in serial["movements"]], [("Stock Entry", "1")])
            self.assertEqual([r["quantity"] for r in lot["movements"]], ["2"])
            self.assertEqual(code(self, lambda: trace(COMPANY_A, PRODUCT_B, "batch", "TEST-LOT-1")), "validation_error")

            frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)
            frappe.db.set_single_value("Stock Settings", "auto_create_serial_and_batch_bundle_for_outward", 1)
            run("TRACKED-DELIVERY\ti1\t2026-12-01\tTRACE-001\t1")
            (order,) = list_orders(COMPANY_A)["orders"]
            shipment = {"company_id": COMPANY_A, "order_id": order["order_id"]}
            confirm_order(shipment)
            row, = get_pick_list(**shipment)["lines"]
            self.assertTrue(row["requires_serials"])
            collected = {"location_id": row["location_id"], "sku": row["sku"], "quantity": 1}
            self.assertEqual(code(self, lambda: confirm_pick({**shipment, "picked": [
                {**collected, "serial_numbers": ["MISSING-SERIAL"]},
            ]})), "validation_error")
            ready = confirm_pick({**shipment, "picked": [{**collected, "serial_numbers": ["TEST-SERIAL-B"]}]})
            self.assertEqual(ready["lines"][0]["serial_numbers"], ["TEST-SERIAL-B"])
            delivery = dispatch_order(shipment)["delivery_note"]
            native_order = frappe.db.get_value("Delivery Note Item", {"parent": delivery}, "against_sales_order")
            reservation = frappe.db.get_value("Stock Reservation Entry", {"voucher_no": native_order, "docstatus": 1})
            staged = frappe.get_doc("Stock Reservation Entry", reservation)
            self.assertEqual((staged.reservation_based_on, staged.delivered_qty, staged.sb_entries[0].delivered_qty),
                             ("Serial and Batch", 1, 1), staged.as_dict())
            issued = issue_invoice({**shipment, "operation_reference": "tracked-sale"})
            invoice = issued["invoice"]
            self.assertEqual(issued["lines"][0]["batch_numbers"], ["TEST-LOT-1"])
            serial_number, = issued["lines"][0]["serial_numbers"]
            self.assertEqual(serial_number, "TEST-SERIAL-B")
            self.assertIn(serial_number, print_invoice(COMPANY_A, order["order_id"])["html"])
            shipped = [row for row in trace(COMPANY_A, product["product_id"], "batch", "TEST-LOT-1")["movements"]
                       if row["voucher_type"] == "Delivery Note"]
            self.assertEqual([(row["voucher_no"], row["quantity"], row["invoices"]) for row in shipped], [(delivery, "-1", [invoice])])
            self.assertEqual(code(self, lambda: returnable_items(COMPANY_A, order["order_id"])), "order_state")
            return_shipment({**shipment, "operation_reference": "tracked-return"})
            self.assertEqual(frappe.get_doc("Stock Reservation Entry", reservation).sb_entries[0].delivered_qty, 1)
            returned = inspect_return({**shipment, "operation_reference": "tracked-inspection", "disposition": "restock",
                                       "location_id": LOCATION_A1_A01})
            self.assertEqual(returned["credit_total"], "-10.0")
            movements = trace(COMPANY_A, product["product_id"], "serial", serial_number)["movements"]
            self.assertEqual(sum(int(m["quantity"]) for m in movements), 1)
            self.assertEqual(movements[0]["voucher_no"], returned["stock_entry"])
