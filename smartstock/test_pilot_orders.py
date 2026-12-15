"""Exercise the two pilot orders with real ERPNext postings and a synthetic accounting destination."""

from base64 import b64decode
from decimal import Decimal
import os
from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from smartstock import accounting, assembly, assembly_parts, invoice, orders, picking, quotes
from smartstock.catalog import create_product, update_product
from smartstock.fixture_data import (
    ADMINISTRATOR,
    COMPANY_A,
    LOCATION_A1_A01,
    LOCATION_A1_B03,
)
from smartstock.fixtures import _require_browser_fixture
from smartstock.orders import _as_erpnext
from smartstock.test_orders import run_address
from smartstock.test_receiving import signed_in_as


class TestPilotOrders(IntegrationTestCase):
    def setUp(self):
        session = signed_in_as(ADMINISTRATOR)
        session.__enter__()
        self.addCleanup(session.__exit__, None, None, None)
        frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)
        self.shelves = [frappe.db.get_value("SmartStock Location", loc, "erpnext_warehouse")
                        for loc in (LOCATION_A1_A01, LOCATION_A1_B03)]
        self.company = frappe.db.get_value("Warehouse", self.shelves[0], "company")

    def product(self, sku):
        product = create_product({"company_id": COMPANY_A, "sku": sku, "name": f"قطعة {sku}",
                                  "unit_code": "pcs", "approved_rate": "10.00", "sales_rate": "10.00"})
        return frappe.db.get_value("SmartStock Company Product", product["product_id"], "item")

    def receive(self, quantities):
        rows = [{"item_code": self.product(sku), "qty": qty, "t_warehouse": self.shelves[i % 2],
                 "basic_rate": 10, "set_basic_rate_manually": 1}
                for i, (sku, qty) in enumerate(quantities.items())]
        receipt = frappe.get_doc({"doctype": "Stock Entry", "company": self.company,
                                  "stock_entry_type": "Material Receipt", "items": rows})
        receipt.flags.ignore_permissions = True
        receipt.insert()
        receipt.submit()
        return rows

    def order(self, quantities):
        address = "Synthetic buyer\tشارع تجريبي PILOT-ARABIC-LINE\tPILOT-LATIN-LINE\t\tBerlin\t\t10115\tDE"
        run_address(*(f"PILOT-1\ti{i}\t2026-12-01\t{sku}\t{qty}\t{address}" for i, (sku, qty) in enumerate(quantities.items())))
        return {"company_id": COMPANY_A, "order_id": orders.list_orders(COMPANY_A)["orders"][0]["order_id"]}

    def check_prints(self, render, ref, skus):
        moves = frappe.db.count("Stock Ledger Entry")
        for language, direction in (("ar", "rtl"), ("en", "ltr"), ("de", "ltr")):
            page = render(COMPANY_A, ref, locale=language)["html"]
            self.assertIn(f'lang="{language}" dir="{direction}"', page)
            for sku in skus:
                self.assertIn(sku, page)
            pdf = render(COMPANY_A, ref, format="pdf", locale=language)
            document = b64decode(pdf["pdf_base64"])
            self.assertTrue(document.startswith(b"%PDF-"))
            self._keep_synthetic_pdf(render.__name__, language, document)
        self.assertEqual(moves, frappe.db.count("Stock Ledger Entry"))

    def _keep_synthetic_pdf(self, render_name, language, document):
        if os.environ.get("SMARTSTOCK_PILOT_PDF_EVIDENCE") != "1":
            return
        _require_browser_fixture()
        flows = {"test_five_stocked_lines_across_two_shelves": "stocked", "test_nine_components_become_one_pc": "assembled"}
        kinds = {
            "print_pick_list": "pick", "print_delivery_note": "delivery",
            "print_build_pick_list": "parts", "print_invoice": "invoice",
        }
        name = f"{flows[self._testMethodName]}-{language}-{kinds[render_name]}.pdf"
        directory = Path("/tmp/smartstock-synthetic-pilot-pdfs")
        directory.mkdir(mode=0o700, exist_ok=True)
        (directory / name).write_bytes(document)

    def _synthetic_tax_template(self):
        parent = frappe.db.get_value("Account", {"company": self.company, "root_type": "Liability",
                                     "parent_account": ["is", "not set"], "is_group": 1}, "name")
        # Creating accounting master data is a fixture setup step, not a
        # SmartStock operator permission. Return to the fixture actor before invoicing.
        with _as_erpnext():
            tax = frappe.get_doc({"doctype": "Account", "account_name": "Synthetic pilot print tax",
                                  "company": self.company, "parent_account": parent, "account_type": "Tax",
                                  "is_group": 0}).insert()
            return frappe.get_doc({
                "doctype": "Sales Taxes and Charges Template", "title": "Synthetic pilot print only",
                "company": self.company, "is_default": 0,
                "taxes": [{"charge_type": "On Net Total", "account_head": tax.name,
                           "description": "Synthetic tax", "rate": 19}],
            }).insert().name

    def deliver(self, order, quantities):
        picking.dispatch_order(order)
        self.check_prints(picking.print_delivery_note, order["order_id"], quantities)
        billing = {"country": "DE", "buyer_type": "b2c", "name": "Synthetic pilot buyer"}
        profile = {COMPANY_A: {"DE:b2c": {"template": self._synthetic_tax_template()}}}
        moves = frappe.db.count("Stock Ledger Entry")
        with patch.dict(frappe.conf, {"smartstock_sales_billing": profile}):
            bill = invoice.issue_invoice({**order, "operation_reference": "pilot-invoice", "billing": billing})
        quantity = sum(quantities.values())
        self.assertEqual(sum(line["quantity"] for line in bill["lines"]), quantity)
        net = Decimal(quantity) * 10
        tax = net * Decimal("0.19")
        self.assertEqual(bill["currency"], "EUR")
        self.assertEqual(tuple(Decimal(bill[key]) for key in ("net_total", "tax_total", "total")), (net, tax, net + tax))
        self.assertEqual(frappe.db.count("Stock Ledger Entry"), moves)
        self.check_prints(invoice.print_invoice, order["order_id"], quantities)
        key = f"{COMPANY_A}:{bill['invoice']}:default"
        with patch.object(accounting, "commit"), patch.object(accounting, "_destination") as destination:
            destination.return_value.return_value = "PILOT-ACK"
            self.assertEqual(accounting.deliver(key), "confirmed")
            self.assertEqual(accounting.deliver(key), "skipped")
            destination.return_value.assert_called_once()
            self.assertEqual(destination.return_value.call_args.args[1]["total"], bill["total"])

    def test_five_stocked_lines_across_two_shelves(self):
        items = {"MOUSE-LOGI": 2, "KEYBOARD-MECH": 1, "SSD-1TB": 2, "HDMI-1": 3, "MONITOR-27": 1}
        self.receive(items)
        order = self.order(items)
        orders.confirm_order(order)
        self.check_prints(picking.print_pick_list, order["order_id"], items)
        picking.confirm_pick(order)
        self.deliver(order, items)

    def pc_bom(self, missing_gpu=False):
        parts = {"CPU-1": 1, "BOARD-1": 1, "RAM-16": 2, "GPU-1": 1,
                 "SSD-1TB": 1, "PSU-1": 1, "CASE-1": 1, "COOLER-1": 1}
        if missing_gpu:
            parts.pop("GPU-1")
        rows = self.receive(parts)
        if missing_gpu:
            rows.append({"item_code": self.product("GPU-1"), "qty": 1})
        bom = frappe.get_doc({"doctype": "BOM", "item": self.product("PC-1"), "quantity": 1,
                              "company": self.company,
                              "items": [{"item_code": row["item_code"], "qty": row["qty"], "rate": 10} for row in rows]})
        bom.flags.ignore_permissions = True
        bom.insert()
        bom.submit()
        return parts, bom, rows

    def pc_build(self, missing_gpu=False):
        parts, bom, rows = self.pc_bom(missing_gpu)
        return parts, self.order({"PC-1": 1}), bom, rows

    def test_nine_components_become_one_pc(self):
        parts, order, bom, _ = self.pc_build()
        wo = assembly.assemble_order({**order, "bom": bom.name})["work_order"]
        self.check_prints(assembly.print_build_pick_list, wo, parts)
        build = {"company_id": COMPANY_A, "work_order": wo}
        assembly.pick_build({**build, "operation_reference": "pilot-pick"})
        assembly.complete_build({**build, "operation_reference": "pilot-complete"})
        self.deliver(order, {"PC-1": 1})

    def test_manual_pc_quote_keeps_buyer_price_and_one_native_invoice_through_retries(self):
        _, bom, _ = self.pc_bom()
        pc = frappe.db.get_value(orders.PRODUCT, {"company": COMPANY_A, "item": bom.item}, "name")
        buyer = quotes.create_customer({
            "company_id": COMPANY_A, "display_name": "Synthetic PC quote buyer",
            "shipping_address": "Synthetic Fixture Address", "destination_country": "de", "buyer_type": "b2c",
        })
        price = quotes.save_price_list({"company_id": COMPANY_A, "title": "Synthetic PC price", "prices": {pc: "149.90"}})
        quote = quotes.create_quote({
            "company_id": COMPANY_A, "customer_id": buyer["customer_id"], "price_list_id": price["price_list_id"],
            "valid_until": frappe.utils.nowdate(), "lines": [{"product_id": pc, "quantity": 1}],
        })
        self.assertEqual(Decimal(quote["total"]), Decimal("149.90"))
        update_product({"company_id": COMPANY_A, "product_id": pc, "sales_rate": "220.00"})
        conversion = {"company_id": COMPANY_A, "quote_id": quote["quote_id"]}
        converted = quotes.convert_quote(conversion)
        self.assertEqual(quotes.convert_quote(conversion), converted)
        self.assertEqual(frappe.db.count(orders.ORDER, {"company": COMPANY_A, "source_ref": quote["quote_id"]}), 1)
        order = {"company_id": COMPANY_A, "order_id": converted["order_id"]}
        wo = assembly.assemble_order({**order, "bom": bom.name})["work_order"]
        build = {"company_id": COMPANY_A, "work_order": wo}
        assembly.pick_build({**build, "operation_reference": "manual-pc-pick"})
        complete = {**build, "operation_reference": "manual-pc-complete"}
        first = assembly.complete_build(complete)
        ledger = frappe.db.count("Stock Ledger Entry")
        self.assertEqual(assembly.complete_build(complete)["stock_entry"], first["stock_entry"])
        self.assertEqual(frappe.db.count("Stock Ledger Entry"), ledger)

        shipment = picking.dispatch_order(order)
        self.assertIn("Synthetic Fixture Address", picking.print_delivery_note(COMPANY_A, order["order_id"], locale="en")["html"])
        body = {**order, "operation_reference": "manual-pc-invoice"}
        ledger = frappe.db.count("Stock Ledger Entry")
        bill = invoice.issue_invoice(body)
        self.assertEqual(invoice.issue_invoice(body), bill)
        self.assertEqual((bill["currency"], Decimal(bill["total"]), bill["delivery_note"]),
                         ("EUR", Decimal("149.90"), shipment["delivery_note"]))
        customer = frappe.db.get_value(quotes.CUSTOMER, buyer["customer_id"], "erp_customer")
        saved = frappe.get_doc("Sales Invoice", bill["invoice"])
        self.assertEqual((saved.customer, saved.update_stock, saved.docstatus), (customer, 0, 1))
        self.assertEqual(len(saved.items), 1)
        self.assertEqual((saved.items[0].item_code, int(saved.items[0].qty), Decimal(str(saved.items[0].rate))),
                         (bom.item, 1, Decimal("149.90")))
        self.assertEqual(frappe.db.count("Sales Invoice Item", {"delivery_note": shipment["delivery_note"], "docstatus": 1}), 1)
        self.assertEqual(frappe.db.count("Stock Ledger Entry"), ledger)

    def test_reference_pc_waits_for_gpu_and_returns_only_inspected_parts(self):
        _, order, bom, rows = self.pc_build(missing_gpu=True)
        request = {**order, "bom": bom.name}
        before = frappe.db.count("Stock Reservation Entry")
        waiting = assembly.assemble_order(request)
        self.assertIsNone(waiting["work_order"])
        self.assertEqual(waiting["shortages"], [{"item_code": rows[-1]["item_code"], "missing": 1}])
        self.assertEqual(frappe.db.count("Stock Reservation Entry"), before)

        gpu = rows[-1]["item_code"]
        receipt = frappe.get_doc({"doctype": "Stock Entry", "company": self.company,
                                  "stock_entry_type": "Material Receipt",
                                  "items": [{"item_code": gpu, "qty": 2, "t_warehouse": self.shelves[0],
                                             "basic_rate": 10, "set_basic_rate_manually": 1}]})
        receipt.flags.ignore_permissions = True
        receipt.insert()
        receipt.submit()
        build = {"company_id": COMPANY_A, "work_order": assembly.assemble_order(request)["work_order"]}
        assembly.pick_build({**build, "operation_reference": "pick"})
        part = {**build, "item_code": gpu, "serial": ""}
        failed = {**part, "operation_reference": "fail", "reason": "failed test"}
        self.assertEqual(assembly_parts.change_component(failed, assembly_parts.FAILED)["status"], "paused")
        replace = {**part, "operation_reference": "replace"}
        self.assertEqual(assembly_parts.change_component(replace, assembly_parts.REPLACED)["status"], "picked")
        self.assertEqual(assembly.cancel_build(build)["status"], "return_pending")
        self.assertEqual(assembly.confirm_build_return({**build, "inspected": True})["status"], "cancelled")
        for row in rows:
            shelf = row.get("t_warehouse", self.shelves[0])
            self.assertEqual(frappe.db.get_value("Bin", {"warehouse": shelf, "item_code": row["item_code"]},
                                                 "actual_qty"), row["qty"])
