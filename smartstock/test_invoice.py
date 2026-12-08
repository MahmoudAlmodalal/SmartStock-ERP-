"""Invoice tests. Run on a fixture site: bench run-tests --app smartstock."""

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.assembly import assemble_order, complete_build, pick_build
from smartstock.catalog import create_product
from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, OWNER, VIEWER
from smartstock.invoice import get_invoice, issue_invoice
from smartstock.orders import list_orders
from smartstock.picking import confirm_pick, dispatch_order
from smartstock.test_assembly import make_bom
from smartstock.test_orders import balance, code, put_stock, run
from smartstock.test_picking import reserved_orders
from smartstock.test_receiving import signed_in_as


def ledger():
    return frappe.db.count("Stock Ledger Entry")


class TestInvoice(IntegrationTestCase):
    def test_a_stocked_shipment_is_invoiced_once_with_the_dispatched_quantity_and_no_stock_movement(self):
        with signed_in_as(ADMINISTRATOR):
            (order,) = reserved_orders("I-1\ti1\t2026-12-01\tRAM-001\t2")
            confirm_pick({"company_id": COMPANY_A, "order_id": order})
            shipped = dispatch_order({"company_id": COMPANY_A, "order_id": order})
            moves, bal = ledger(), balance()
            first = issue_invoice({"company_id": COMPANY_A, "order_id": order, "operation_reference": "inv-1"})
            self.assertEqual(first["delivery_note"], shipped["delivery_note"])
            self.assertEqual([(l["quantity"], l["rate"]) for l in first["lines"]], [(2, "10.0")])
            self.assertEqual(first["total"], "20.0")
            doc = frappe.get_doc("Sales Invoice", first["invoice"])
            self.assertEqual((doc.docstatus, doc.update_stock, doc.items[0].delivery_note), (1, 0, shipped["delivery_note"]))
            self.assertEqual(ledger(), moves)
            self.assertEqual(balance(), bal)
            self.assertEqual(first["synchronization"], {"status": "pending", "destination": "default", "external_reference": None})
            key = f"{COMPANY_A}:{first['invoice']}:default"
            self.assertEqual(frappe.db.get_value("SmartStock Accounting Transfer", key, "status"), "pending")
            payload = frappe.parse_json(frappe.db.get_value("SmartStock Accounting Transfer", key, "payload"))
            self.assertEqual((payload["invoice"], payload["total"], payload["external_order_id"]), (first["invoice"], "20.0", "I-1"))
            sales = frappe.db.count("Sales Invoice")
            again = issue_invoice({"company_id": COMPANY_A, "order_id": order, "operation_reference": "inv-2"})
            self.assertEqual(again, first)
            self.assertEqual(frappe.db.count("SmartStock Accounting Transfer", {"invoice": first["invoice"]}), 1)
            self.assertEqual(frappe.db.count("Sales Invoice"), sales)
            self.assertEqual(get_invoice(COMPANY_A, order), first)

    def test_only_a_dispatched_order_can_be_invoiced(self):
        with signed_in_as(ADMINISTRATOR):
            (order,) = reserved_orders("I-2\ti1\t2026-12-01\tRAM-001\t1")
            self.assertEqual(code(self, lambda: issue_invoice({"company_id": COMPANY_A, "order_id": order, "operation_reference": "x"})), "order_state")
            self.assertEqual(code(self, lambda: get_invoice(COMPANY_A, order)), "invoice_not_found")
            self.assertEqual(code(self, lambda: issue_invoice({"company_id": COMPANY_A, "order_id": order})), "validation_error")

    def test_other_roles_cannot_invoice(self):
        for actor in (OWNER, VIEWER):
            with signed_in_as(actor):
                self.assertEqual(code(self, lambda: issue_invoice({"company_id": COMPANY_A, "order_id": "x", "operation_reference": "x"})), "permission_denied")
                self.assertEqual(code(self, lambda: get_invoice(COMPANY_A, "x")), "permission_denied")

    def test_an_assembled_device_shipment_is_invoiced_and_a_product_without_rate_is_refused(self):
        with signed_in_as(ADMINISTRATOR):
            frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)
            put_stock(5)
            for sku, rate in (("DEV-RATE", "25.50"), ("DEV-NORATE", None)):
                product = create_product({"company_id": COMPANY_A, "sku": sku, "name": sku, "unit_code": "pcs", **({"approved_rate": rate} if rate else {})})
                device = frappe.db.get_value("SmartStock Company Product", product["product_id"], "item")
                bom = make_bom(2, device)
                run(f"D-{sku}\ti1\t2026-12-01\t{sku}\t1")
                order = next(o["order_id"] for o in list_orders(COMPANY_A)["orders"] if o["external_order_id"] == f"D-{sku}")
                wo = assemble_order({"company_id": COMPANY_A, "order_id": order, "bom": bom})["work_order"]
                pick_build({"company_id": COMPANY_A, "work_order": wo, "operation_reference": "p"})
                complete_build({"company_id": COMPANY_A, "work_order": wo, "operation_reference": "c"})
                dispatch_order({"company_id": COMPANY_A, "order_id": order})
                if rate:
                    invoice = issue_invoice({"company_id": COMPANY_A, "order_id": order, "operation_reference": "i"})
                    self.assertEqual((invoice["lines"][0]["item_code"], invoice["lines"][0]["quantity"], invoice["total"]), (device, 1, "25.5"))
                    note = frappe.get_doc("Delivery Note", invoice["delivery_note"])
                    self.assertEqual(note.items[0].against_sales_order, invoice["sales_order"])
                else:
                    self.assertEqual(code(self, lambda: issue_invoice({"company_id": COMPANY_A, "order_id": order, "operation_reference": "i"})), "invoice_rate_missing")

    def test_a_failed_invoice_leaves_no_pending_transfer(self):
        with signed_in_as(ADMINISTRATOR):
            before = frappe.db.count("SmartStock Accounting Transfer")
            (order,) = reserved_orders("I-3\ti1\t2026-12-01\tRAM-001\t1")
            self.assertEqual(code(self, lambda: issue_invoice({"company_id": COMPANY_A, "order_id": order, "operation_reference": "x"})), "order_state")
            self.assertEqual(frappe.db.count("SmartStock Accounting Transfer"), before)
