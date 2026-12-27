"""Invoice tests. Run on a fixture site: bench run-tests --app smartstock."""

from unittest.mock import patch
from uuid import uuid4
import base64
import csv
import hashlib
import io
from decimal import Decimal
import os
from pathlib import Path

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.assembly import assemble_order, complete_build, pick_build
from smartstock.accounting import DeliveryRejected, DeliveryUnknown, deliver, enqueue_after_commit, retry_transfer, scan
from smartstock.catalog import create_product, update_product
from smartstock.datev import create_batch, decide_batch, download_batch, list_batches
from smartstock.members import AUDIT
from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, COMPANY_B, LOCATION_A1_A01, OWNER, VIEWER
from smartstock.invoice import QUARANTINE, get_invoice, inspect_return, issue_invoice, print_invoice, return_history, return_shipment, returnable_items, transfer_state
from smartstock.operations_report import summary
from smartstock.orders import cancel_order
from smartstock.orders import list_orders
from smartstock.picking import confirm_pick, dispatch_order, dispatch_result, print_delivery_note, shipment_options
from smartstock.quotes import CUSTOMER, convert_quote, create_customer, create_quote
from smartstock.stock_report import stock_report
from smartstock.test_assembly import make_bom
from smartstock.test_orders import balance, code, put_stock, run
from smartstock.test_picking import reserved_orders
from smartstock.test_invitations import acting_as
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
            page = print_invoice(COMPANY_A, order)["html"]
            for text in ("Rechnung", first["invoice"], "20.0", "<td>2</td>"):
                self.assertIn(text, page)
            self.assertEqual(ledger(), moves)
            self.assertEqual(print_invoice(COMPANY_A, order, "pdf")["document"], "invoice")

    def test_internal_order_cost_scope_reads_only_the_selected_disposable_delivery(self):
        import re

        from smartstock.operations_report import ORDER_COST_SCOPE_REHEARSAL_PROFILE, _stocked_dispatch_cost_scope
        from smartstock.restore_fixture import FIXTURE_SITE

        if not frappe.in_test or not re.fullmatch(FIXTURE_SITE, frappe.local.site):
            self.skipTest("Order-cost scope evidence requires the disposable SmartStock fixture.")
        with signed_in_as(ADMINISTRATOR):
            seed = uuid4().hex[:10]
            (order,) = reserved_orders(f"SYNTH-COST-SCOPE-{seed}\ti1\t2026-12-01\tRAM-001\t2")
            params = {"company_id": COMPANY_A, "order_id": order}
            self.assertEqual(code(self, lambda: _stocked_dispatch_cost_scope(COMPANY_A, order)),
                             "order_cost_rehearsal_unavailable")
            with patch.dict(frappe.conf, {ORDER_COST_SCOPE_REHEARSAL_PROFILE: {COMPANY_A: True}}):
                self.assertEqual(code(self, lambda: _stocked_dispatch_cost_scope(COMPANY_A, order)),
                                 "order_cost_scope_unverified")
                self.assertEqual(code(self, lambda: _stocked_dispatch_cost_scope(COMPANY_A, str(uuid4()))),
                                 "order_not_found")
                confirm_pick(params)
                delivery = dispatch_order(params)["delivery_note"]
                count = ledger()
                before = _stocked_dispatch_cost_scope(COMPANY_A, order)
                self.assertEqual((before["company_id"], before["native_company"], before["order_id"],
                                  before["currency"], before["delivery_note"]),
                                 (COMPANY_A, "Fixture Company A", order, "EUR", delivery))
                native = frappe.get_doc("Delivery Note", delivery)
                self.assertEqual([(row["detail"], row["item"], row["warehouse"], Decimal(row["quantity"]))
                                  for row in before["source_rows"]],
                                 [(row.name, row.item_code, row.warehouse, Decimal(str(row.stock_qty))) for row in native.items])
                with acting_as(VIEWER):
                    self.assertEqual(code(self, lambda: _stocked_dispatch_cost_scope(COMPANY_A, order)),
                                     "permission_denied")
                original_get_all = frappe.get_all

                def wrong_link(doctype, *args, **kwargs):
                    rows = original_get_all(doctype, *args, **kwargs)
                    if doctype == "Delivery Note Item" and rows:
                        rows[0].against_sales_order = "other-fixture-order"
                    return rows

                with patch.object(frappe, "get_all", side_effect=wrong_link):
                    self.assertEqual(code(self, lambda: _stocked_dispatch_cost_scope(COMPANY_A, order)),
                                     "order_cost_scope_unverified")
                def short_delivery(doctype, *args, **kwargs):
                    rows = original_get_all(doctype, *args, **kwargs)
                    if doctype == "Delivery Note Item" and rows:
                        rows[0].stock_qty = 1
                    return rows

                with patch.object(frappe, "get_all", side_effect=short_delivery):
                    self.assertEqual(code(self, lambda: _stocked_dispatch_cost_scope(COMPANY_A, order)),
                                     "order_cost_scope_unverified")
                original_exists = frappe.db.exists

                def competing_delivery(doctype, filters=None, *args, **kwargs):
                    if (doctype == "Delivery Note Item" and isinstance(filters, dict)
                            and filters.get("against_sales_order") == native.items[0].against_sales_order):
                        return "another-submitted-delivery-line"
                    return original_exists(doctype, filters, *args, **kwargs)

                with patch.object(frappe.db, "exists", side_effect=competing_delivery):
                    self.assertEqual(code(self, lambda: _stocked_dispatch_cost_scope(COMPANY_A, order)),
                                     "order_cost_scope_unverified")
                self.assertEqual(_stocked_dispatch_cost_scope(COMPANY_A, order), before)
                self.assertEqual(ledger(), count)
        print("PASS internal order cost scope verifies one posted delivery without reading cost or changing stock", flush=True)

    def test_internal_order_stock_read_uses_posted_delivery_detail_without_writing(self):
        import re

        from smartstock.operations_report import ORDER_COST_SCOPE_REHEARSAL_PROFILE, _stocked_dispatch_stock_value
        from smartstock.restore_fixture import FIXTURE_SITE

        if not frappe.in_test or not re.fullmatch(FIXTURE_SITE, frappe.local.site):
            self.skipTest("Order stock evidence requires the disposable SmartStock fixture.")
        with signed_in_as(ADMINISTRATOR):
            seed = uuid4().hex[:10]
            (order,) = reserved_orders(f"SYNTH-STOCK-VALUE-{seed}\ti1\t2026-12-01\tRAM-001\t2")
            params = {"company_id": COMPANY_A, "order_id": order}
            confirm_pick(params)
            delivery = dispatch_order(params)["delivery_note"]
            native = frappe.get_doc("Delivery Note", delivery)
            before = tuple(frappe.db.count(kind) for kind in ("Delivery Note", "Stock Ledger Entry", "GL Entry"))
            self.assertEqual(code(self, lambda: _stocked_dispatch_stock_value(COMPANY_A, order)),
                             "order_cost_rehearsal_unavailable")
            with patch.dict(frappe.conf, {ORDER_COST_SCOPE_REHEARSAL_PROFILE: {COMPANY_A: True}}):
                result = _stocked_dispatch_stock_value(COMPANY_A, order)
                self.assertEqual((result["company_id"], result["order_id"], result["delivery_note"], result["currency"]),
                                 (COMPANY_A, order, delivery, "EUR"))
                self.assertEqual((Decimal(result["stock_value_difference"]), result["missing_details"]),
                                 (Decimal("-20"), ()))
                with acting_as(VIEWER):
                    self.assertEqual(code(self, lambda: _stocked_dispatch_stock_value(COMPANY_A, order)), "permission_denied")

                read = frappe.get_all

                def omit_movement(doctype, *args, **kwargs):
                    if doctype == "Stock Ledger Entry":
                        self.assertEqual(args[0], {"company": native.company, "voucher_type": "Delivery Note",
                                                   "voucher_no": delivery, "is_cancelled": 0})
                        return []
                    return read(doctype, *args, **kwargs)

                with patch.object(frappe, "get_all", side_effect=omit_movement):
                    no_amount = _stocked_dispatch_stock_value(COMPANY_A, order)
                self.assertIsNone(no_amount["stock_value_difference"])
                self.assertEqual(no_amount["missing_details"], (native.items[0].name,))

                exists = frappe.db.exists

                def pending_revaluation(doctype, filters=None, *args, **kwargs):
                    if doctype == "Repost Item Valuation":
                        self.assertEqual(filters["company"], native.company)
                        return "internal-synthetic-unfinished-valuation"
                    return exists(doctype, filters, *args, **kwargs)

                with patch.object(frappe.db, "exists", side_effect=pending_revaluation):
                    self.assertEqual(code(self, lambda: _stocked_dispatch_stock_value(COMPANY_A, order)),
                                     "order_stock_value_unverified")
            self.assertEqual(tuple(frappe.db.count(kind) for kind in ("Delivery Note", "Stock Ledger Entry", "GL Entry")),
                             before)
        print("PASS internal stock value reads exact posted minus 20 for two units without write or GL inference", flush=True)

    def test_internal_dispatch_cogs_compares_posted_stock_and_gl_without_writing(self):
        import re

        from erpnext.selling.doctype.sales_order import sales_order
        from smartstock.operations_report import ORDER_COST_SCOPE_REHEARSAL_PROFILE, _stocked_dispatch_cogs
        from smartstock.restore_fixture import FIXTURE_SITE

        if not frappe.in_test or not re.fullmatch(FIXTURE_SITE, frappe.local.site):
            self.skipTest("Order COGS verification requires the disposable SmartStock fixture.")
        with signed_in_as(ADMINISTRATOR):
            seed = uuid4().hex[:10]
            (order,) = reserved_orders(f"SYNTH-COST-GL-{seed}\ti1\t2026-12-01\tRAM-001\t2")
            params = {"company_id": COMPANY_A, "order_id": order}
            company = frappe.db.get_value("SmartStock Company", COMPANY_A, "company")
            expense = frappe.db.get_value("Account", {"company": company, "account_type": "Cost of Goods Sold",
                                                      "account_currency": "EUR", "disabled": 0, "is_group": 0}, "name")
            self.assertTrue(expense)
            real_make = sales_order.make_delivery_note

            def fixture_expense(*args, **kwargs):
                draft = real_make(*args, **kwargs)
                for row in draft.items:
                    row.expense_account = expense
                return draft

            confirm_pick(params)
            with patch.object(sales_order, "make_delivery_note", side_effect=fixture_expense):
                voucher = dispatch_order(params)["delivery_note"]
            kinds = ("Delivery Note", "Stock Ledger Entry", "GL Entry")
            before = tuple(frappe.db.count(kind) for kind in kinds)
            with patch.dict(frappe.conf, {ORDER_COST_SCOPE_REHEARSAL_PROFILE: {COMPANY_A: True}}):
                verified = _stocked_dispatch_cogs(COMPANY_A, order)
                self.assertEqual((verified["company_id"], verified["delivery_note"], verified["currency"]),
                                 (COMPANY_A, voucher, "EUR"))
                self.assertEqual((Decimal(verified["shipped_cogs"]), verified["returned_cogs"], verified["missing_vouchers"]),
                                 (Decimal("20"), "0", ()))
                with acting_as(VIEWER):
                    self.assertEqual(code(self, lambda: _stocked_dispatch_cogs(COMPANY_A, order)), "permission_denied")

                query = frappe.get_all

                def change_ledger(omit):
                    def filtered(doctype, *args, **kwargs):
                        records = query(doctype, *args, **kwargs)
                        if doctype != "GL Entry":
                            return records
                        self.assertEqual(args[0], {"company": company, "voucher_type": "Delivery Note",
                                                   "voucher_no": voucher, "is_cancelled": 0})
                        self.assertTrue(any(row.account == expense for row in records))
                        if omit:
                            return [row for row in records if row.account != expense]
                        for row in records:
                            if row.account == expense:
                                row.debit = Decimal(str(row.debit)) + 1
                        return records
                    return filtered

                with patch.object(frappe, "get_all", side_effect=change_ledger(omit=True)):
                    unknown = _stocked_dispatch_cogs(COMPANY_A, order)
                    self.assertIsNone(unknown["shipped_cogs"])
                    self.assertEqual(unknown["missing_vouchers"], (voucher,))
                with patch.object(frappe, "get_all", side_effect=change_ledger(omit=False)):
                    self.assertEqual(code(self, lambda: _stocked_dispatch_cogs(COMPANY_A, order)), "order_cogs_unverified")
            self.assertEqual(tuple(frappe.db.count(kind) for kind in kinds), before)
        print("PASS internal dispatch reconciles exactly 20 COGS against both posted ledgers without writing", flush=True)

    def test_internal_split_scope_proves_both_posted_deliveries_without_reading_cost(self):
        import re

        from smartstock.operations_report import ORDER_COST_SCOPE_REHEARSAL_PROFILE, _stocked_split_dispatch_scope
        from smartstock.restore_fixture import FIXTURE_SITE
        from smartstock.shipments import SHIPMENT

        if not frappe.in_test or not re.fullmatch(FIXTURE_SITE, frappe.local.site):
            self.skipTest("Split dispatch scope verification requires the disposable SmartStock fixture.")
        with signed_in_as(ADMINISTRATOR):
            seed = uuid4().hex[:10]
            (order,) = reserved_orders(f"SYNTH-SPLIT-SOURCE-{seed}\ti1\t2026-12-01\tRAM-001\t3")
            params = {"company_id": COMPANY_A, "order_id": order}
            confirm_pick(params)
            (line,) = shipment_options(COMPANY_A, order)["lines"]
            with patch.dict(frappe.conf, {ORDER_COST_SCOPE_REHEARSAL_PROFILE: {COMPANY_A: True}}):
                first = dispatch_order({**params, "operation_reference": str(uuid4()),
                                        "lines": [{"item_code": line["item_code"], "quantity": 2}]})
                self.assertEqual(code(self, lambda: _stocked_split_dispatch_scope(COMPANY_A, order)),
                                 "split_cost_scope_unverified")
                second = dispatch_order({**params, "operation_reference": str(uuid4())})
                self.assertEqual(second["status"], "dispatched")
                before = tuple(frappe.db.count(kind) for kind in ("Delivery Note", "Stock Ledger Entry", "GL Entry"))
                real = frappe.get_all

                def forbid_money(doctype, *args, **kwargs):
                    self.assertNotIn(doctype, {"Stock Ledger Entry", "GL Entry", "Account"})
                    return real(doctype, *args, **kwargs)

                with patch.object(frappe, "get_all", side_effect=forbid_money):
                    matched = _stocked_split_dispatch_scope(COMPANY_A, order)
                    with acting_as(VIEWER):
                        self.assertEqual(code(self, lambda: _stocked_split_dispatch_scope(COMPANY_A, order)),
                                         "permission_denied")
                self.assertEqual((matched["company_id"], matched["order_id"], matched["currency"]), (COMPANY_A, order, "EUR"))
                quantities = {voucher: sum(Decimal(item["quantity"]) for item in items)
                              for voucher, items in matched["deliveries"].items()}
                self.assertEqual(quantities, {first["delivery_note"]: Decimal("2"), second["delivery_note"]: Decimal("1")})

                def missing_shipment(doctype, *args, **kwargs):
                    rows = real(doctype, *args, **kwargs)
                    return rows[:1] if doctype == SHIPMENT else rows

                with patch.object(frappe, "get_all", side_effect=missing_shipment):
                    self.assertEqual(code(self, lambda: _stocked_split_dispatch_scope(COMPANY_A, order)),
                                     "split_cost_scope_unverified")
                self.assertEqual(tuple(frappe.db.count(kind) for kind in ("Delivery Note", "Stock Ledger Entry", "GL Entry")),
                                 before)
        print("PASS internal split scope reconciles both posted deliveries and all three units without reading cost", flush=True)

    def test_internal_split_cogs_reconciles_each_voucher_and_refuses_partial_amount(self):
        import re

        from erpnext.selling.doctype.sales_order import sales_order
        from smartstock.operations_report import ORDER_COST_SCOPE_REHEARSAL_PROFILE, _stocked_split_dispatch_cogs
        from smartstock.restore_fixture import FIXTURE_SITE

        if not frappe.in_test or not re.fullmatch(FIXTURE_SITE, frappe.local.site):
            self.skipTest("Split dispatch COGS verification requires the disposable SmartStock fixture.")
        with signed_in_as(ADMINISTRATOR):
            seed = uuid4().hex[:10]
            (order,) = reserved_orders(f"SYNTH-SPLIT-COST-{seed}\ti1\t2026-12-01\tRAM-001\t3")
            params = {"company_id": COMPANY_A, "order_id": order}
            company = frappe.db.get_value("SmartStock Company", COMPANY_A, "company")
            expense = frappe.db.get_value("Account", {"company": company, "account_type": "Cost of Goods Sold",
                                                      "account_currency": "EUR", "disabled": 0, "is_group": 0}, "name")
            self.assertTrue(expense)
            real_make = sales_order.make_delivery_note

            def fixture_expense(*args, **kwargs):
                draft = real_make(*args, **kwargs)
                for row in draft.items:
                    row.expense_account = expense
                return draft

            confirm_pick(params)
            (line,) = shipment_options(COMPANY_A, order)["lines"]
            with patch.object(sales_order, "make_delivery_note", side_effect=fixture_expense):
                first = dispatch_order({**params, "operation_reference": str(uuid4()),
                                        "lines": [{"item_code": line["item_code"], "quantity": 2}]})["delivery_note"]
                second = dispatch_order({**params, "operation_reference": str(uuid4())})["delivery_note"]
            kinds = ("Delivery Note", "Stock Ledger Entry", "GL Entry")
            before = tuple(frappe.db.count(kind) for kind in kinds)
            with patch.dict(frappe.conf, {ORDER_COST_SCOPE_REHEARSAL_PROFILE: {COMPANY_A: True}}):
                exact = _stocked_split_dispatch_cogs(COMPANY_A, order)
                self.assertEqual((exact["company_id"], exact["order_id"], exact["currency"]), (COMPANY_A, order, "EUR"))
                self.assertEqual((Decimal(exact["shipped_cogs"]), exact["returned_cogs"], exact["missing_vouchers"]),
                                 (Decimal("30"), "0", ()))
                self.assertEqual({key: Decimal(value) for key, value in exact["shipped_cogs_by_delivery"].items()},
                                 {first: Decimal("20"), second: Decimal("10")})
                original_get_all = frappe.get_all

                def omit_second_gl(doctype, *args, **kwargs):
                    if doctype == "GL Entry" and args[0].get("voucher_no") == second:
                        self.assertEqual(args[0]["company"], company)
                        return []
                    return original_get_all(doctype, *args, **kwargs)

                with patch.object(frappe, "get_all", side_effect=omit_second_gl):
                    incomplete = _stocked_split_dispatch_cogs(COMPANY_A, order)
                    self.assertIsNone(incomplete["shipped_cogs"])
                    self.assertIsNone(incomplete["returned_cogs"])
                    self.assertEqual((incomplete["missing_vouchers"], incomplete["shipped_cogs_by_delivery"]), ((second,), {}))
            self.assertEqual(tuple(frappe.db.count(kind) for kind in kinds), before)
        print("PASS split native COGS reconciles 20 and 10, never publishing a partial total when one GL is missing", flush=True)

    def test_internal_restock_scope_requires_the_exact_inspected_return_and_posted_transfer(self):
        import re

        from smartstock.operations_report import ORDER_COST_SCOPE_REHEARSAL_PROFILE, _restocked_installment_provenance
        from smartstock.restore_fixture import FIXTURE_SITE

        if not frappe.in_test or not re.fullmatch(FIXTURE_SITE, frappe.local.site):
            self.skipTest("Accepted return evidence requires the disposable SmartStock fixture.")
        with signed_in_as(ADMINISTRATOR):
            seed = uuid4().hex[:10]
            (order,) = reserved_orders(f"SYNTH-RESTOCK-SOURCE-{seed}\ti1\t2026-12-01\tRAM-001\t3")
            params = {"company_id": COMPANY_A, "order_id": order}
            confirm_pick(params)
            (line,) = shipment_options(COMPANY_A, order)["lines"]
            first = dispatch_order({**params, "operation_reference": str(uuid4()),
                                    "lines": [{"item_code": line["item_code"], "quantity": 2}]})
            dispatch_order({**params, "operation_reference": str(uuid4())})
            shipment = {**params, "shipment_id": first["shipment_id"]}
            issue_invoice({**shipment, "operation_reference": "restock-source-invoice"})
            raw = return_shipment({**shipment, "operation_reference": "restock-source-return",
                                   "lines": [{"item_code": line["item_code"], "quantity": 1}]})
            def read():
                return _restocked_installment_provenance(COMPANY_A, order, raw["return_id"])

            with patch.dict(frappe.conf, {ORDER_COST_SCOPE_REHEARSAL_PROFILE: {COMPANY_A: True}}):
                self.assertEqual(code(self, read), "return_cost_scope_unverified")
                done = inspect_return({**shipment, "return_id": raw["return_id"], "operation_reference": "restock-source-inspect",
                                       "disposition": "restock", "location_id": LOCATION_A1_A01})
                stock_entry = frappe.db.get_value("SmartStock Shipment Return", raw["return_id"], "stock_entry")
                self.assertTrue(stock_entry and done["credit_note"])
                kinds = ("Delivery Note", "Stock Entry", "Stock Ledger Entry", "GL Entry")
                before = tuple(frappe.db.count(kind) for kind in kinds)
                real = frappe.get_all
                def check_fields(doctype, *args, **kwargs):
                    self.assertNotEqual(doctype, "GL Entry")
                    if doctype == "Stock Ledger Entry":
                        self.assertNotIn("stock_value_difference", args[1])
                    return real(doctype, *args, **kwargs)

                with patch.object(frappe, "get_all", side_effect=check_fields):
                    selected = read()
                self.assertEqual(selected, {"company_id": COMPANY_A, "order_id": order, "currency": "EUR",
                                            "return_id": raw["return_id"], "restock_entry": stock_entry,
                                            "return_to_original": {raw["delivery_return"]: first["delivery_note"]}})
                with acting_as(VIEWER):
                    self.assertEqual(code(self, read), "permission_denied")

                def omit_restock(doctype, *args, **kwargs):
                    if doctype == "Stock Ledger Entry" and args[0]["voucher_no"] == stock_entry:
                        return []
                    return real(doctype, *args, **kwargs)

                with patch.object(frappe, "get_all", side_effect=omit_restock):
                    self.assertEqual(code(self, read), "return_cost_scope_unverified")
                self.assertEqual(tuple(frappe.db.count(kind) for kind in kinds), before)
        print("PASS internal return verifies approved restock and exact posted return movements without reading value", flush=True)

    def test_internal_returned_cogs_matches_exact_native_return_not_restock_transfer_or_credit(self):
        import re

        from erpnext.selling.doctype.sales_order import sales_order
        from smartstock.operations_report import ORDER_COST_SCOPE_REHEARSAL_PROFILE, _restocked_installment_cogs, _stocked_split_net_cogs
        from smartstock.restore_fixture import FIXTURE_SITE

        if not frappe.in_test or not re.fullmatch(FIXTURE_SITE, frappe.local.site):
            self.skipTest("Returned cost verification requires the disposable SmartStock fixture.")
        with signed_in_as(ADMINISTRATOR):
            seed = uuid4().hex[:10]
            (order,) = reserved_orders(f"SYNTH-RETURN-COST-{seed}\ti1\t2026-12-01\tRAM-001\t3")
            params = {"company_id": COMPANY_A, "order_id": order}
            company = frappe.db.get_value("SmartStock Company", COMPANY_A, "company")
            expense = frappe.db.get_value("Account", {"company": company, "account_type": "Cost of Goods Sold",
                                                      "account_currency": "EUR", "disabled": 0, "is_group": 0}, "name")
            self.assertTrue(expense)
            make = sales_order.make_delivery_note

            def fixture_expense(*args, **kwargs):
                draft = make(*args, **kwargs)
                for row in draft.items:
                    row.expense_account = expense
                return draft

            confirm_pick(params)
            (line,) = shipment_options(COMPANY_A, order)["lines"]
            with patch.object(sales_order, "make_delivery_note", side_effect=fixture_expense):
                posted = dispatch_order({**params, "operation_reference": str(uuid4()),
                                         "lines": [{"item_code": line["item_code"], "quantity": 2}]})
                dispatch_order({**params, "operation_reference": str(uuid4())})
            shipment = {**params, "shipment_id": posted["shipment_id"]}
            issue_invoice({**shipment, "operation_reference": "return-cost-invoice"})
            raw = return_shipment({**shipment, "operation_reference": "return-cost-receive",
                                   "lines": [{"item_code": line["item_code"], "quantity": 1}]})
            inspect_return({**shipment, "return_id": raw["return_id"], "operation_reference": "return-cost-restock",
                            "disposition": "restock", "location_id": LOCATION_A1_A01})
            kinds = ("Delivery Note", "Stock Entry", "Stock Ledger Entry", "GL Entry", "Sales Invoice")
            before = tuple(frappe.db.count(kind) for kind in kinds)
            real = frappe.get_all

            def read():
                return _restocked_installment_cogs(COMPANY_A, order, raw["return_id"])

            def validate_query(kind, *args, **kwargs):
                if kind == "GL Entry":
                    self.assertEqual(args[0], {"company": company, "voucher_type": "Delivery Note",
                                               "voucher_no": raw["delivery_return"], "is_cancelled": 0})
                return real(kind, *args, **kwargs)

            with patch.dict(frappe.conf, {ORDER_COST_SCOPE_REHEARSAL_PROFILE: {COMPANY_A: True}}):
                with patch.object(frappe, "get_all", side_effect=validate_query):
                    exact = read()
                    self.assertEqual((exact["delivery_return"], Decimal(exact["returned_cogs"]), exact["missing_vouchers"]),
                                     (raw["delivery_return"], Decimal("10"), ()))
                together = _stocked_split_net_cogs(COMPANY_A, order, raw["return_id"])
                self.assertEqual((Decimal(together["shipped_cogs"]), Decimal(together["returned_cogs"]),
                                  Decimal(together["net_cogs"]), together["missing_vouchers"]),
                                 (Decimal("30"), Decimal("10"), Decimal("20"), ()))

                def omit_return_gl(kind, *args, **kwargs):
                    if kind == "GL Entry" and args[0]["voucher_no"] == raw["delivery_return"]:
                        return []
                    return real(kind, *args, **kwargs)

                with patch.object(frappe, "get_all", side_effect=omit_return_gl):
                    incomplete = _stocked_split_net_cogs(COMPANY_A, order, raw["return_id"])
                    self.assertEqual((incomplete["shipped_cogs"], incomplete["returned_cogs"], incomplete["net_cogs"],
                                      incomplete["missing_vouchers"]), (None, None, None, (raw["delivery_return"],)))
                def omit_gl(kind, *args, **kwargs):
                    return [] if kind == "GL Entry" else real(kind, *args, **kwargs)
                with patch.object(frappe, "get_all", side_effect=omit_gl):
                    unknown = read()
                    self.assertIsNone(unknown["returned_cogs"])
                    self.assertEqual(unknown["missing_vouchers"], (raw["delivery_return"],))
            self.assertEqual(tuple(frappe.db.count(kind) for kind in kinds), before)
        print("PASS native accepted return reverses 10 COGS from its own posted ledgers, not its restock or price credit", flush=True)
        print("PASS native split order nets 30 outbound and 10 returned to 20, withholding all totals when return GL is missing", flush=True)

    def test_internal_buyer_invoice_scope_matches_exact_split_quantities_and_nonstock_credit(self):
        import re

        from smartstock.operations_report import ORDER_COST_SCOPE_REHEARSAL_PROFILE, _split_buyer_invoice_scope
        from smartstock.restore_fixture import FIXTURE_SITE

        if not frappe.in_test or not re.fullmatch(FIXTURE_SITE, frappe.local.site):
            self.skipTest("Buyer invoice provenance requires the disposable SmartStock fixture.")
        with signed_in_as(ADMINISTRATOR):
            seed = uuid4().hex[:10]
            (order,) = reserved_orders(f"SYNTH-BUYER-INVOICE-SOURCE-{seed}\ti1\t2026-12-01\tRAM-001\t3")
            params = {"company_id": COMPANY_A, "order_id": order}
            confirm_pick(params)
            (line,) = shipment_options(COMPANY_A, order)["lines"]
            first = dispatch_order({**params, "operation_reference": str(uuid4()),
                                    "lines": [{"item_code": line["item_code"], "quantity": 2}]})
            second = dispatch_order({**params, "operation_reference": str(uuid4())})
            first_args = {**params, "shipment_id": first["shipment_id"]}
            first_bill = issue_invoice({**first_args, "operation_reference": "buyer-scope-invoice-a"})["invoice"]
            second_bill = issue_invoice({**params, "shipment_id": second["shipment_id"],
                                         "operation_reference": "buyer-scope-invoice-b"})["invoice"]
            received = return_shipment({**first_args, "operation_reference": "buyer-scope-return",
                                        "lines": [{"item_code": line["item_code"], "quantity": 1}]})
            inspection = inspect_return({**first_args, "return_id": received["return_id"], "operation_reference": "buyer-scope-approve",
                                         "disposition": "restock", "location_id": LOCATION_A1_A01})
            credit = inspection["credit_note"]
            kinds = ("Sales Invoice", "Delivery Note", "Stock Ledger Entry", "GL Entry")
            before = tuple(frappe.db.count(kind) for kind in kinds)
            real = frappe.get_all

            def prohibit_money(kind, *args, **kwargs):
                self.assertNotEqual(kind, "GL Entry")
                if kind == "Sales Invoice Item":
                    self.assertTrue({"amount", "net_amount", "rate", "base_net_amount"}.isdisjoint(args[1]))
                return real(kind, *args, **kwargs)

            def read():
                return _split_buyer_invoice_scope(COMPANY_A, order, received["return_id"])

            with patch.dict(frappe.conf, {ORDER_COST_SCOPE_REHEARSAL_PROFILE: {COMPANY_A: True}}):
                with patch.object(frappe, "get_all", side_effect=prohibit_money):
                    scope = read()
                    self.assertEqual(scope["invoice_by_delivery"],
                                     {first["delivery_note"]: first_bill, second["delivery_note"]: second_bill})
                    self.assertEqual(scope["original_by_credit"], {credit: first_bill})
                    with acting_as(VIEWER):
                        self.assertEqual(code(self, read), "permission_denied")

                def mislinked_credit(kind, *args, **kwargs):
                    rows = real(kind, *args, **kwargs)
                    if kind == "Sales Invoice Item" and args[0]["parent"] == credit and rows:
                        rows[0].sales_invoice_item = "not-a-line-from-this-invoice"
                    return rows

                with patch.object(frappe, "get_all", side_effect=mislinked_credit):
                    self.assertEqual(code(self, read), "buyer_invoice_scope_unverified")
            self.assertEqual(tuple(frappe.db.count(kind) for kind in kinds), before)
        print("PASS buyer scope matches both posted invoices and the linked non-stock credit without reading money", flush=True)

    def test_internal_buyer_scope_matches_one_approved_retained_freight_line_per_invoice(self):
        import re

        from erpnext.accounts.doctype.purchase_invoice.purchase_invoice import make_debit_note
        from erpnext.accounts.doctype.sales_invoice.sales_invoice import SalesInvoice
        from erpnext.selling.doctype.sales_order import sales_order
        from smartstock.operations_report import (
            ORDER_COST_SCOPE_REHEARSAL_PROFILE, ORDER_PROFITABILITY_REHEARSAL_PROFILE,
            _order_profitability_rehearsal_snapshot, _split_buyer_invoice_scope,
            _split_buyer_posted_revenue, _split_order_contribution, _split_order_gross_profit,
        )
        from smartstock.orders import _as_erpnext
        from smartstock.restore_fixture import FIXTURE_SITE

        if not frappe.in_test or not re.fullmatch(FIXTURE_SITE, frappe.local.site):
            self.skipTest("Buyer freight provenance requires the disposable SmartStock fixture.")
        with signed_in_as(ADMINISTRATOR):
            seed = uuid4().hex[:10]
            (order,) = reserved_orders(f"SYNTH-BUYER-FREIGHT-SCOPE-{seed}\ti1\t2026-12-01\tRAM-001\t3")
            params = {"company_id": COMPANY_A, "order_id": order}
            company = frappe.db.get_value("SmartStock Company", COMPANY_A, "company")
            center = frappe.db.get_value("Company", company, "cost_center")
            income = frappe.db.get_value("Company", company, "default_income_account")
            income_root = frappe.db.get_value("Account", {"company": company, "root_type": "Income", "is_group": 1,
                                                           "parent_account": ["is", "not set"]}, "name")
            tax_root = frappe.db.get_value("Account", {"company": company, "root_type": "Liability", "is_group": 1,
                                                        "parent_account": ["is", "not set"]}, "name")
            expense = frappe.db.get_value("Account", {"company": company, "account_type": "Cost of Goods Sold",
                                                      "account_currency": "EUR", "disabled": 0, "is_group": 0}, "name")
            self.assertTrue(center and income and income_root and tax_root and expense)
            mapper = sales_order.make_delivery_note

            def fixture_expense(*args, **kwargs):
                draft = mapper(*args, **kwargs)
                for row in draft.items:
                    row.expense_account = expense
                return draft

            confirm_pick(params)
            (line,) = shipment_options(COMPANY_A, order)["lines"]
            with patch.object(sales_order, "make_delivery_note", side_effect=fixture_expense):
                first = dispatch_order({**params, "operation_reference": str(uuid4()),
                                        "lines": [{"item_code": line["item_code"], "quantity": 2}]})
                second = dispatch_order({**params, "operation_reference": str(uuid4())})
            sale = {**params, "shipment_id": first["shipment_id"]}
            group, unit = frappe.db.get_value("Item", line["item_code"], ["item_group", "stock_uom"])
            with _as_erpnext():
                tax_account = frappe.get_doc({"doctype": "Account", "company": company,
                    "account_name": f"Synthetic tax on goods and freight {seed}", "parent_account": tax_root,
                    "is_group": 0, "account_type": "Tax", "account_currency": "EUR"}).insert(ignore_permissions=True).name
                freight_account = frappe.get_doc({"doctype": "Account", "company": company,
                    "account_name": f"Synthetic buyer freight income {seed}", "parent_account": income_root,
                    "is_group": 0, "account_currency": "EUR"}).insert(ignore_permissions=True).name
                freight_item = frappe.get_doc({"doctype": "Item", "item_code": f"SYNTH-SPLIT-FREIGHT-{seed}",
                    "item_name": "Synthetic buyer freight", "item_group": group, "stock_uom": unit,
                    "is_stock_item": 0, "is_sales_item": 1, "has_serial_no": 0, "has_batch_no": 0,
                }).insert(ignore_permissions=True).name

            insert = SalesInvoice.insert
            def add_freight(doc, *args, **kwargs):
                self.assertTrue(not doc.is_return and not doc.update_stock and doc.company == company)
                doc.append("items", {"item_code": freight_item, "qty": 1, "rate": 10, "income_account": freight_account,
                                     "cost_center": center, "uom": unit, "stock_uom": unit, "conversion_factor": 1})
                doc.set("taxes", [{"charge_type": "On Net Total", "account_head": tax_account, "rate": 10,
                                   "description": "Synthetic tax on approved freight and goods", "cost_center": center}])
                return insert(doc, *args, **kwargs)

            stock_before = ledger()
            with patch.object(SalesInvoice, "insert", new=add_freight):
                bills = [issue_invoice({**params, "shipment_id": shipment["shipment_id"], "operation_reference": ref})["invoice"]
                         for shipment, ref in ((first, "freight-proof-a"), (second, "freight-proof-b"))]
            self.assertEqual(ledger(), stock_before)
            returned = return_shipment({**sale, "operation_reference": "freight-proof-return",
                                        "lines": [{"item_code": line["item_code"], "quantity": 1}]})
            approved = inspect_return({**sale, "return_id": returned["return_id"], "operation_reference": "freight-proof-restock",
                                       "disposition": "restock", "location_id": LOCATION_A1_A01})
            credit = approved["credit_note"]
            expected = {}
            for voucher in bills:
                [row] = [r for r in frappe.get_doc("Sales Invoice", voucher).items if r.item_code == freight_item]
                self.assertEqual(row.income_account, freight_account)
                expected[voucher] = row.name
            self.assertNotIn(freight_item, {r.item_code for r in frappe.get_doc("Sales Invoice", credit).items})
            kinds = ("Sales Invoice", "Delivery Note", "Stock Ledger Entry", "GL Entry")
            before = tuple(frappe.db.count(kind) for kind in kinds)
            real = frappe.get_all

            def no_money(kind, *args, **kwargs):
                self.assertNotEqual(kind, "GL Entry")
                if kind == "Sales Invoice Item":
                    self.assertTrue({"rate", "amount", "net_amount"}.isdisjoint(args[1]))
                return real(kind, *args, **kwargs)

            def read(mapping=(freight_item, freight_account)):
                return _split_buyer_invoice_scope(COMPANY_A, order, returned["return_id"], approved_freight=mapping)

            with patch.dict(frappe.conf, {ORDER_COST_SCOPE_REHEARSAL_PROFILE: {COMPANY_A: True}}):
                with patch.object(frappe, "get_all", side_effect=no_money):
                    scope = read()
                    self.assertEqual((scope["freight_by_invoice"], scope["original_by_credit"]), (expected, {credit: bills[0]}))
                    self.assertEqual(code(self, lambda: read(None)), "buyer_invoice_scope_unverified")
                    self.assertEqual(code(self, lambda: read((freight_item, income))), "buyer_invoice_scope_unverified")
                    self.assertEqual(code(self, lambda: read((line["item_code"], freight_account))), "buyer_invoice_scope_unverified")

                def tied_to_delivery(kind, *args, **kwargs):
                    rows = real(kind, *args, **kwargs)
                    if kind == "Sales Invoice Item" and args[0]["parent"] == bills[0]:
                        return [frappe._dict({**row, "delivery_note": first["delivery_note"]})
                                if row.item_code == freight_item else row for row in rows]
                    return rows

                with patch.object(frappe, "get_all", side_effect=tied_to_delivery):
                    self.assertEqual(code(self, read), "buyer_invoice_scope_unverified")
                def posted():
                    return _split_buyer_posted_revenue(COMPANY_A, order, returned["return_id"],
                                                       approved_freight=(freight_item, freight_account))

                verified = posted()
                self.assertEqual(tuple(Decimal(verified[key]) for key in ("net_goods", "net_billed_freight",
                                                                          "net_revenue", "sales_tax")),
                                 (Decimal("20"), Decimal("20"), Decimal("40"), Decimal("4")))
                self.assertEqual(verified["missing_vouchers"], ())

                def gross():
                    return _split_order_gross_profit(COMPANY_A, order, returned["return_id"],
                                                     approved_freight=(freight_item, freight_account))

                margin = gross()
                self.assertEqual(tuple(Decimal(margin[key]) for key in ("net_revenue", "net_cogs", "gross_profit",
                                                                        "gross_profit_pct")),
                                 (Decimal("40"), Decimal("20"), Decimal("20"), Decimal("50")))
                self.assertIsNone(margin["contribution_after_freight"])
                with acting_as(VIEWER):
                    self.assertEqual(code(self, gross), "permission_denied")

                def missing_return_cost(kind, *args, **kwargs):
                    if kind == "GL Entry" and args[0]["voucher_no"] == returned["delivery_return"]:
                        return []
                    return real(kind, *args, **kwargs)

                with patch.object(frappe, "get_all", side_effect=missing_return_cost):
                    missing_costs = gross()
                    self.assertEqual((missing_costs["gross_profit"], missing_costs["gross_profit_pct"],
                                      missing_costs["missing_cogs_vouchers"]), (None, None, (returned["delivery_return"],)))

                [goods_income] = {row.income_account for row in frappe.get_doc("Sales Invoice", bills[0]).items
                                  if row.item_code != freight_item}

                def wrong_classification(kind, *args, **kwargs):
                    rows = real(kind, *args, **kwargs)
                    if kind == "GL Entry" and args[0]["voucher_no"] == bills[0]:
                        # Preserve total credited income while assigning freight to goods.
                        return [frappe._dict({**row, "account": goods_income}) if row.account == freight_account else row
                                for row in rows]
                    return rows

                with patch.object(frappe, "get_all", side_effect=wrong_classification):
                    missing = posted()
                    self.assertIsNone(missing["net_revenue"])
                    self.assertEqual(missing["missing_vouchers"], (bills[0],))
                    missing_revenue = gross()
                    self.assertEqual((missing_revenue["gross_profit"], missing_revenue["gross_profit_pct"],
                                      missing_revenue["missing_revenue_vouchers"]), (None, None, (bills[0],)))
            self.assertEqual(tuple(frappe.db.count(kind) for kind in kinds), before)

            expense_root = frappe.db.get_value("Account", {"company": company, "root_type": "Expense", "is_group": 1,
                                                           "parent_account": ["is", "not set"]}, "name")
            payable = frappe.db.get_value("Company", company, "default_payable_account")
            supplier_group = frappe.db.get_value("Supplier Group", {"is_group": 0}, "name")
            self.assertTrue(expense_root and payable and supplier_group)
            today = frappe.utils.today()
            before_carrier_stock = ledger()
            with _as_erpnext():
                carrier_expense = frappe.get_doc({"doctype": "Account", "company": company, "parent_account": expense_root,
                    "account_name": f"Fixture split carrier expense {seed}", "is_group": 0, "account_currency": "EUR",
                }).insert(ignore_permissions=True).name
                carrier = frappe.get_doc({"doctype": "Supplier", "supplier_name": f"Fixture split carrier {seed}",
                    "supplier_group": supplier_group, "supplier_type": "Company",
                }).insert(ignore_permissions=True).name
                carrier_item = frappe.get_doc({"doctype": "Item", "item_code": f"SYNTH-SPLIT-CARRIER-{seed}",
                    "item_group": group, "stock_uom": unit, "is_stock_item": 0, "is_sales_item": 0, "is_purchase_item": 1,
                    "has_serial_no": 0, "has_batch_no": 0,
                }).insert(ignore_permissions=True).name

                def carrier_bill(label, amount):
                    bill = frappe.get_doc({"doctype": "Purchase Invoice", "company": company, "supplier": carrier,
                        "currency": "EUR", "conversion_rate": 1, "update_stock": 0, "credit_to": payable,
                        "posting_date": today, "bill_date": today, "due_date": today, "bill_no": f"FIXTURE-{seed}-{label}",
                        "items": [{"item_code": carrier_item, "qty": 1, "rate": amount, "expense_account": carrier_expense,
                                   "cost_center": center}],
                    })
                    bill.flags.ignore_permissions = True
                    bill.insert()
                    bill.submit()
                    return bill

                carrier_a, carrier_b, carrier_r = (carrier_bill(label, amount) for label, amount in
                                                    (("out-a", 8), ("out-b", 6), ("return", 2)))
                debit = make_debit_note(carrier_r.name)
                debit.update({"posting_date": today, "bill_date": today, "bill_no": f"FIXTURE-{seed}-credit",
                              "update_stock": 0, "update_outstanding_for_self": 1, "ignore_pricing_rule": 1})
                debit.flags.ignore_permissions = True
                debit.insert()
                debit.submit()
            self.assertEqual(ledger(), before_carrier_stock)
            claims = {movement: (bill.name, bill.items[0].name, carrier) for movement, bill in
                      ((first["delivery_note"], carrier_a), (second["delivery_note"], carrier_b),
                       (returned["delivery_return"], carrier_r))}
            linked = {carrier_r.name: [(debit.name, debit.items[0].name)]}
            kinds = (*kinds, "Purchase Invoice")
            counts = tuple(frappe.db.count(kind) for kind in kinds)

            def contribution():
                return _split_order_contribution(COMPANY_A, order, returned["return_id"],
                    approved_freight=(freight_item, freight_account),
                    approved_carrier=(carrier, carrier_item, carrier_expense, payable),
                    bills_by_movement=claims, credits_by_original=linked)

            def missing_expense(kind, *args, **kwargs):
                rows = real(kind, *args, **kwargs)
                if kind == "GL Entry" and args[0]["voucher_no"] == debit.name:
                    return [row for row in rows if row.account != carrier_expense]
                return rows

            with patch.dict(frappe.conf, {ORDER_COST_SCOPE_REHEARSAL_PROFILE: {COMPANY_A: True}}):
                result = contribution()
                self.assertEqual(tuple(Decimal(result[key]) for key in ("gross_profit", "net_carrier_cost",
                                                                         "contribution_after_freight", "contribution_pct")),
                                 (Decimal("20"), Decimal("14"), Decimal("6"), Decimal("15")))
                with patch.object(frappe, "get_all", side_effect=missing_expense):
                    result = contribution()
                    self.assertEqual(Decimal(result["gross_profit"]), Decimal("20"))
                    self.assertEqual((result["net_carrier_cost"], result["contribution_after_freight"],
                                      result["missing_carrier_vouchers"]), (None, None, (debit.name,)))
            config = {"order_id": order, "return_id": returned["return_id"], "buyer_freight": [freight_item, freight_account],
                      "carrier": [carrier, carrier_item, carrier_expense, payable],
                      "bills": {movement: list(claim) for movement, claim in claims.items()},
                      "credits": {voucher: [list(credit_line) for credit_line in lines] for voucher, lines in linked.items()}}
            def snapshot(chosen=order):
                return _order_profitability_rehearsal_snapshot(COMPANY_A, chosen)

            from smartstock.access import get_context
            from smartstock.operations_report import _profitability_rehearsal_order_id

            self.assertNotIn("profitability_rehearsal_order_id", get_context(COMPANY_A))
            with patch.dict(frappe.conf, {ORDER_COST_SCOPE_REHEARSAL_PROFILE: {COMPANY_A: True},
                                         ORDER_PROFITABILITY_REHEARSAL_PROFILE: {COMPANY_A: config}}):
                from smartstock.api.v1 import order_profitability_rehearsal

                self.assertEqual(get_context(COMPANY_A)["profitability_rehearsal_order_id"], order)
                self.assertIsNone(_profitability_rehearsal_order_id(COMPANY_B, frappe.local.site))
                self.assertNotIn("profitability_rehearsal_order_id", get_context(None))
                with acting_as(VIEWER):
                    self.assertNotIn("profitability_rehearsal_order_id", get_context(COMPANY_A))
                with patch.dict(config, {"return_id": "not-a-public-reference"}):
                    self.assertNotIn("profitability_rehearsal_order_id", get_context(COMPANY_A))
                with patch.object(frappe.local, "site", "production.smartstock.localhost"):
                    self.assertNotIn("profitability_rehearsal_order_id", get_context(COMPANY_A))

                read = snapshot()
                self.assertEqual(order_profitability_rehearsal(COMPANY_A, order), read)
                self.assertTrue(read["rehearsal_only"])
                self.assertEqual(set(read), {"company_id", "order_id", "currency", "net_revenue", "net_cogs",
                                             "gross_profit", "gross_profit_pct", "net_carrier_cost",
                                             "contribution_after_freight", "contribution_pct",
                                             "missing_sources", "rehearsal_only"})
                self.assertEqual(Decimal(read["contribution_after_freight"]), Decimal("6"))
                self.assertEqual(read["missing_sources"], ())
                block = "profitability_rehearsal_unavailable"
                self.assertEqual(code(self, lambda: snapshot(str(uuid4()))), block)
                with acting_as(VIEWER):
                    self.assertEqual(code(self, snapshot), "permission_denied")
                with patch.object(frappe, "get_all", side_effect=missing_expense):
                    read = snapshot()
                    self.assertEqual(read["missing_sources"], ("carrier",))
                    self.assertEqual(Decimal(read["gross_profit"]), Decimal("20"))
                    self.assertIsNone(read["contribution_after_freight"])
                with patch.object(frappe.local, "site", "production.smartstock.localhost"):
                    self.assertEqual(code(self, snapshot), "order_cost_rehearsal_unavailable")
            self.assertEqual(tuple(frappe.db.count(kind) for kind in kinds), counts)
        print("PASS read-only profitability snapshot exposes no native voucher or account identifiers", flush=True)
        print("PASS authenticated profitability rehearsal route returns exactly the scoped read-only projection", flush=True)
        print("PASS only authorized disposable company context advertises the approved profitability order", flush=True)
        print("PASS verified same-order contribution is 6 at 15 percent; missing carrier-credit GL withholds contribution", flush=True)
        print("PASS buyer scope matches explicitly mapped retained freight without reading money", flush=True)
        print("PASS posted buyer revenue includes 20 retained freight and excludes 4 tax; misclassified freight withholds totals", flush=True)
        print("PASS exact split gross profit 20 at 50 percent; missing cost or revenue withholds profit", flush=True)

    def test_internal_native_buyer_revenue_reconciles_goods_tax_and_receivable_separately(self):
        import re

        from erpnext.stock.doctype.delivery_note import delivery_note
        from smartstock.operations_report import ORDER_COST_SCOPE_REHEARSAL_PROFILE, _split_buyer_posted_revenue
        from smartstock.restore_fixture import FIXTURE_SITE
        from smartstock.orders import _as_erpnext

        if not frappe.in_test or not re.fullmatch(FIXTURE_SITE, frappe.local.site):
            self.skipTest("Buyer revenue verification requires the disposable SmartStock fixture.")
        with signed_in_as(ADMINISTRATOR):
            seed = uuid4().hex[:10]
            (order,) = reserved_orders(f"SYNTH-BUYER-GL-{seed}\ti1\t2026-12-01\tRAM-001\t3")
            params = {"company_id": COMPANY_A, "order_id": order}
            company = frappe.db.get_value("SmartStock Company", COMPANY_A, "company")
            center = frappe.db.get_value("Company", company, "cost_center")
            income = frappe.db.get_value("Account", {"company": company, "root_type": "Income", "is_group": 0,
                                                      "account_currency": "EUR", "disabled": 0}, "name")
            liability = frappe.db.get_value("Account", {"company": company, "root_type": "Liability",
                                                         "parent_account": ["is", "not set"], "is_group": 1}, "name")
            self.assertTrue(income and liability and center)
            with _as_erpnext():
                tax = frappe.get_doc({"doctype": "Account", "account_name": f"Synthetic buyer revenue tax {seed}",
                                      "company": company, "parent_account": liability, "account_type": "Tax",
                                      "is_group": 0}).insert(ignore_permissions=True).name

            mapper = delivery_note.make_sales_invoice

            def synthetic_tax(*args, **kwargs):
                invoice = mapper(*args, **kwargs)
                for item in invoice.items:
                    item.income_account = income
                invoice.set("taxes", [{"charge_type": "On Net Total", "account_head": tax, "rate": 10,
                                       "description": "Synthetic native invoice tax", "cost_center": center}])
                return invoice

            confirm_pick(params)
            (line,) = shipment_options(COMPANY_A, order)["lines"]
            first = dispatch_order({**params, "operation_reference": str(uuid4()),
                                    "lines": [{"item_code": line["item_code"], "quantity": 2}]})
            second = dispatch_order({**params, "operation_reference": str(uuid4())})
            sale = {**params, "shipment_id": first["shipment_id"]}
            with patch.object(delivery_note, "make_sales_invoice", side_effect=synthetic_tax):
                first_invoice = issue_invoice({**sale, "operation_reference": "buyer-gl-a"})["invoice"]
                second_invoice = issue_invoice({**params, "shipment_id": second["shipment_id"],
                                                "operation_reference": "buyer-gl-b"})["invoice"]
            returned = return_shipment({**sale, "operation_reference": "buyer-gl-return",
                                        "lines": [{"item_code": line["item_code"], "quantity": 1}]})
            done = inspect_return({**sale, "return_id": returned["return_id"], "operation_reference": "buyer-gl-restock",
                                   "disposition": "restock", "location_id": LOCATION_A1_A01})
            credit = done["credit_note"]
            kinds = ("Sales Invoice", "Payment Entry", "Stock Ledger Entry", "GL Entry")
            before = tuple(frappe.db.count(kind) for kind in kinds)
            real = frappe.get_all
            def read():
                return _split_buyer_posted_revenue(COMPANY_A, order, returned["return_id"])
            def observe_gl(kind, *args, **kwargs):
                if kind == "GL Entry":
                    self.assertEqual((args[0]["company"], args[0]["voucher_type"], args[0]["is_cancelled"]),
                                     (company, "Sales Invoice", 0))
                    self.assertIn(args[0]["voucher_no"], {first_invoice, second_invoice, credit})
                return real(kind, *args, **kwargs)

            with patch.dict(frappe.conf, {ORDER_COST_SCOPE_REHEARSAL_PROFILE: {COMPANY_A: True}}):
                with patch.object(frappe, "get_all", side_effect=observe_gl):
                    result = read()
                    self.assertEqual((Decimal(result["net_revenue"]), Decimal(result["sales_tax"]),
                                      Decimal(result["net_billed_freight"]), result["missing_vouchers"]),
                                     (Decimal("20"), Decimal("2"), Decimal("0"), ()))

                def omit_credit_gl(kind, *args, **kwargs):
                    if kind == "GL Entry" and args[0]["voucher_no"] == credit:
                        return []
                    return real(kind, *args, **kwargs)

                with patch.object(frappe, "get_all", side_effect=omit_credit_gl):
                    missing = read()
                    self.assertIsNone(missing["net_revenue"])
                    self.assertEqual(missing["missing_vouchers"], (credit,))
            self.assertEqual(tuple(frappe.db.count(kind) for kind in kinds), before)
        print("PASS native goods-only revenue nets 20 excluding 2 sales tax; missing credit GL withholds totals", flush=True)

    def test_native_split_delivery_and_physical_return_prove_cost_before_margin_display(self):
        """Reconcile fixture split-order cost and sales, leaving carrier costs provisional."""
        import re
        from datetime import timedelta

        from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_return
        from smartstock.orders import _as_erpnext
        from smartstock.profitability import order_profitability
        from smartstock.restore_fixture import FIXTURE_SITE

        if not frappe.in_test or not re.fullmatch(FIXTURE_SITE, frappe.local.site):
            self.skipTest("Split cost rehearsal requires a disposable fixture site.")

        def money(value):
            return Decimal(str(value)).quantize(Decimal("0.01"))

        clock = frappe.utils.now_datetime().replace(microsecond=0) - timedelta(minutes=4)

        def stamp(offset):
            when = clock + timedelta(minutes=offset)
            return {"posting_date": when.date(), "posting_time": when.time().isoformat(), "set_posting_time": 1}

        def submit(values):
            doc = frappe.get_doc(values)
            doc.flags.ignore_permissions = True
            doc.insert()
            doc.submit()
            self.assertEqual(doc.docstatus, 1)
            return doc

        with signed_in_as(ADMINISTRATOR):
            company = frappe.db.get_value("SmartStock Company", COMPANY_A, "company")
            self.assertEqual(company, "Fixture Company A")
            currency, center = frappe.db.get_value("Company", company, ["default_currency", "cost_center"])
            self.assertEqual(currency, "EUR")
            cogs_account = frappe.db.get_value("Account", {"company": company, "account_type": "Cost of Goods Sold",
                                                          "is_group": 0}, "name")
            warehouse = frappe.db.get_value("SmartStock Location", LOCATION_A1_A01, "erpnext_warehouse")
            seed = uuid4().hex[:10]
            product = create_product({"company_id": COMPANY_A, "sku": f"SYNTH-COGS-{seed}", "approved_rate": "100",
                                      "name": "Synthetic split margin item", "unit_code": "pcs"})["product_id"]
            item = frappe.db.get_value("SmartStock Company Product", {"name": product, "company": COMPANY_A}, "item")
            unit = frappe.db.get_value("Item", item, "stock_uom")
            customer_id = create_customer({"company_id": COMPANY_A, "display_name": f"Synthetic margins {seed}",
                                           "shipping_address": "Fixture address", "destination_country": "DE"})["customer_id"]
            customer = frappe.db.get_value(CUSTOMER, customer_id, "erp_customer")
            self.assertTrue(center and cogs_account and warehouse and item and unit and customer)
            with _as_erpnext():
                receipt = submit({"doctype": "Stock Entry", "stock_entry_type": "Material Receipt",
                                  "company": company, "to_warehouse": warehouse, "posting_date": stamp(0)["posting_date"],
                                  "posting_time": stamp(0)["posting_time"], "set_posting_time": 1,
                                  "items": [{"item_code": item, "qty": 3, "basic_rate": 60,
                                             "set_basic_rate_manually": 1, "t_warehouse": warehouse}]})

                def ship(quantity, offset):
                    return submit({"doctype": "Delivery Note", "company": company, "customer": customer,
                                   "currency": currency, "conversion_rate": 1, **stamp(offset),
                                   "items": [{"item_code": item, "qty": quantity, "rate": 100, "warehouse": warehouse,
                                              "uom": unit, "stock_uom": unit, "conversion_factor": 1,
                                              "expense_account": cogs_account, "cost_center": center}]})

                first, second = ship(2, 1), ship(1, 2)
                returned = make_sales_return(first.name)
                self.assertEqual((returned.return_against, len(returned.items)), (first.name, 1))
                self.assertEqual(returned.items[0].dn_detail, first.items[0].name)
                returned.items[0].qty = -1
                returned.update(stamp(3))
                returned.flags.ignore_permissions = True
                returned.insert()
                returned.submit()
                self.assertEqual((returned.docstatus, returned.customer), (1, customer))
                self.assertEqual(frappe.db.get_value("Bin", {"item_code": item, "warehouse": warehouse}, "actual_qty"), 1)

                def movement(doctype, name, qty, value):
                    rows = frappe.get_all("Stock Ledger Entry", filters={"company": company, "item_code": item,
                        "warehouse": warehouse, "voucher_type": doctype, "voucher_no": name, "is_cancelled": 0},
                        fields=["actual_qty", "stock_value_difference"])
                    self.assertEqual([(row.actual_qty, money(row.stock_value_difference)) for row in rows],
                                     [(qty, money(value))])
                    return money(rows[0].stock_value_difference)

                def expense(note):
                    postings = frappe.get_all("GL Entry", filters={"company": company, "voucher_type": "Delivery Note",
                        "voucher_no": note.name, "account": cogs_account, "is_cancelled": 0}, fields=["debit", "credit"])
                    self.assertTrue(postings)
                    return sum((money(row.debit) - money(row.credit) for row in postings), Decimal("0.00"))

                movement("Stock Entry", receipt.name, 3, 180)
                sent_value = -(movement("Delivery Note", first.name, -2, -120) + movement("Delivery Note", second.name, -1, -60))
                returned_value = movement("Delivery Note", returned.name, 1, 60)
                self.assertEqual([expense(doc) for doc in (first, second, returned)],
                                 [money(120), money(60), money(-60)])
                from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return as invoice_return

                tax_parent = frappe.db.get_value("Account", {"company": company, "root_type": "Liability",
                    "parent_account": ["is", "not set"], "is_group": 1}, "name")
                income = frappe.db.get_value("Company", company, "default_income_account")
                self.assertTrue(tax_parent and income)
                tax_account = frappe.get_doc({"doctype": "Account", "account_name": f"Synthetic order tax {seed}",
                    "company": company, "parent_account": tax_parent, "account_type": "Tax", "is_group": 0
                }).insert(ignore_permissions=True).name
                freight_item = frappe.get_doc({"doctype": "Item", "item_code": f"SYNTH-BILLED-FREIGHT-{seed}",
                    "item_name": "Synthetic billed freight", "item_group": frappe.db.get_value("Item", item, "item_group"),
                    "stock_uom": unit, "is_stock_item": 0, "is_sales_item": 1,
                }).insert(ignore_permissions=True).name
                taxes = [{"charge_type": "On Net Total", "account_head": tax_account, "rate": 10,
                          "description": "Synthetic demonstration tax", "cost_center": center}]
                stock_before_invoice = ledger()

                def bill(shipment):
                    sold = shipment.items[0]
                    return submit({"doctype": "Sales Invoice", "company": company, "customer": customer,
                                   "currency": currency, "conversion_rate": 1, "update_stock": 0,
                                   **stamp(4), "due_date": stamp(4)["posting_date"], "taxes": taxes,
                                   "items": [{"item_code": item, "qty": sold.qty, "rate": sold.rate,
                                              "delivery_note": shipment.name, "dn_detail": sold.name,
                                              "income_account": income, "cost_center": center, "warehouse": warehouse},
                                             {"item_code": freight_item, "qty": 1, "rate": 10,
                                              "income_account": income, "cost_center": center}]})

                a_bill, b_bill = bill(first), bill(second)
                self.assertEqual([(doc.items[0].delivery_note, doc.items[0].dn_detail, doc.items[0].qty, doc.update_stock)
                                  for doc in (a_bill, b_bill)],
                                 [(first.name, first.items[0].name, 2, 0), (second.name, second.items[0].name, 1, 0)])
                self.assertEqual([tuple(map(money, (doc.net_total, doc.total_taxes_and_charges, doc.grand_total)))
                                  for doc in (a_bill, b_bill)], [(money(210), money(21), money(231)),
                                                               (money(110), money(11), money(121))])
                credit = invoice_return(a_bill.name)
                goods = [line for line in credit.items if line.item_code == item]
                self.assertEqual(len(goods), 1)
                self.assertEqual(goods[0].sales_invoice_item, a_bill.items[0].name)
                credit.set("items", goods)
                credit.items[0].qty = returned.items[0].qty
                credit.update({**stamp(4), "update_stock": 0})
                credit.flags.ignore_permissions = True
                credit.insert()
                credit.submit()
                self.assertEqual((credit.return_against, credit.update_stock, credit.docstatus), (a_bill.name, 0, 1))
                self.assertEqual(tuple(map(money, (credit.net_total, credit.total_taxes_and_charges, credit.grand_total))),
                                 (money(-100), money(-10), money(-110)))
                self.assertEqual(ledger(), stock_before_invoice)

                def posted(doc, account):
                    gl = frappe.get_all("GL Entry", filters={"company": company, "account": account,
                        "voucher_type": "Sales Invoice", "voucher_no": doc.name, "is_cancelled": 0},
                        fields=["credit", "debit"])
                    self.assertTrue(gl)
                    return sum((money(line.credit) - money(line.debit) for line in gl), Decimal("0.00"))

                self.assertEqual([posted(doc, income) for doc in (a_bill, b_bill, credit)],
                                 [money(210), money(110), money(-100)])
                self.assertEqual([posted(doc, tax_account) for doc in (a_bill, b_bill, credit)],
                                 [money(21), money(11), money(-10)])
                self.assertEqual([expense(doc) for doc in (first, second, returned)],
                                 [money(120), money(60), money(-60)])
                goods_total = sum(money(doc.items[0].net_amount) for doc in (a_bill, b_bill))
                freight_billed = sum(money(doc.items[1].net_amount) for doc in (a_bill, b_bill))
                issued = -money(credit.net_total)
            calculation = order_profitability(
                currency, billed_goods=str(goods_total), billed_freight=str(freight_billed), issued_credits=str(issued),
                shipped_cogs=str(sent_value), returned_cogs=str(returned_value),
            )
            self.assertEqual(calculation["net_revenue"], money(220))
            self.assertEqual((calculation["net_cogs"], calculation["gross_profit"]), (money(120), money(100)))
            self.assertTrue(calculation["provisional"])
            self.assertIsNone(calculation["contribution_after_freight"])

            with _as_erpnext():
                # These are the carrier's submitted invoices in this isolated
                # example, not quoted label prices or the freight billed to the buyer.
                expense_parent = frappe.db.get_value("Account", {"company": company, "root_type": "Expense",
                    "parent_account": ["is", "not set"], "is_group": 1}, "name")
                payable = frappe.db.get_value("Company", company, "default_payable_account")
                self.assertTrue(expense_parent and payable)
                carrier_account = frappe.get_doc({"doctype": "Account", "company": company,
                    "account_name": f"Synthetic carrier cost {seed}", "parent_account": expense_parent,
                    "is_group": 0}).insert(ignore_permissions=True).name
                carrier = frappe.get_doc({"doctype": "Supplier", "supplier_name": f"Synthetic carrier {seed}",
                    "supplier_type": "Company",
                    "supplier_group": frappe.db.get_value("Supplier Group", {"is_group": 0}, "name"),
                }).insert(ignore_permissions=True).name
                service = frappe.get_doc({"doctype": "Item", "item_code": f"SYNTH-CARRIER-COST-{seed}",
                    "item_name": "Synthetic outbound and return carrier service",
                    "item_group": frappe.db.get_value("Item", item, "item_group"), "stock_uom": unit,
                    "is_stock_item": 0, "is_sales_item": 0, "is_purchase_item": 1,
                }).insert(ignore_permissions=True).name
                stock_after_returns = ledger()

                def carrier_bill(sequence, shipment_ref, total):
                    reference = f"SYNTH-CARRIER-{seed}-{sequence}"
                    # The fixture records explicit evidence linking a charge
                    # to a delivery; production carrier mapping is not inferred.
                    note = f"Synthetic carrier cost for exact Delivery Note {shipment_ref}"
                    native = submit({"doctype": "Purchase Invoice", "company": company, "supplier": carrier,
                        "currency": currency, **stamp(4), "credit_to": payable, "update_stock": 0,
                        "bill_no": reference, "bill_date": stamp(4)["posting_date"], "remarks": note,
                        "items": [{"item_code": service, "qty": 1, "rate": total, "expense_account": carrier_account,
                                   "cost_center": center}],
                    })
                    self.assertEqual((native.bill_no, native.remarks, native.update_stock,
                                      money(native.net_total), money(native.grand_total)),
                                     (reference, note, 0, money(total), money(total)))
                    return native

                claims = [(movement_doc.name, carrier_bill(sequence, movement_doc.name, total).name)
                          for sequence, movement_doc, total in (("OUT-A", first, 8), ("OUT-B", second, 6), ("RETURN", returned, 2))]
                self.assertEqual(len({voucher for _, voucher in claims}), 3)
                self.assertEqual([related for related, _ in claims], [first.name, second.name, returned.name])

                def exact_carrier_cost(voucher):
                    rows = frappe.get_all("GL Entry", filters={"company": company, "account": carrier_account,
                        "voucher_type": "Purchase Invoice", "voucher_no": voucher, "is_cancelled": 0},
                        fields=["debit", "credit", "account_currency"])
                    self.assertTrue(rows)
                    self.assertEqual({row.account_currency for row in rows}, {currency})
                    return sum((money(row.debit) - money(row.credit) for row in rows), money(0))

                outbound_a, outbound_b, return_cost = [exact_carrier_cost(voucher) for _, voucher in claims]
                self.assertEqual((outbound_a, outbound_b, return_cost), (money(8), money(6), money(2)))
                self.assertFalse(frappe.db.exists("Purchase Invoice", {"company": company, "supplier": carrier,
                    "return_against": ["in", [voucher for _, voucher in claims]], "is_return": 1, "docstatus": 1}))
                self.assertEqual(ledger(), stock_after_returns)
                self.assertEqual([expense(doc) for doc in (first, second, returned)],
                                 [money(120), money(60), money(-60)])

            complete = order_profitability(
                currency, billed_goods=str(goods_total), billed_freight=str(freight_billed), issued_credits=str(issued),
                shipped_cogs=str(sent_value), returned_cogs=str(returned_value), outbound_carrier=str(outbound_a + outbound_b),
                return_carrier=str(return_cost), carrier_credits="0.00",
            )
            self.assertFalse(complete["provisional"])
            self.assertEqual((complete["net_carrier_cost"], complete["gross_profit_pct"], complete["contribution_after_freight"],
                              complete["contribution_pct"]), (money(16), money("45.45"), money(84), money("38.18")))
            from erpnext.accounts.doctype.purchase_invoice.purchase_invoice import make_debit_note

            with _as_erpnext():
                def carrier_credit(invoice_name, rate, label):
                    original = frappe.get_doc("Purchase Invoice", invoice_name)
                    debit = make_debit_note(original.name)
                    debit.update({"posting_date": stamp(4)["posting_date"], "bill_date": stamp(4)["posting_date"],
                                  "bill_no": f"SYNTH-CARRIER-CREDIT-{seed}-{label}", "update_stock": 0,
                                  "update_outstanding_for_self": 1, "ignore_pricing_rule": 1})
                    self.assertEqual((debit.return_against, len(debit.items)), (original.name, 1))
                    self.assertEqual(debit.items[0].purchase_invoice_item, original.items[0].name)
                    debit.items[0].rate = debit.items[0].price_list_rate = rate
                    debit.flags.ignore_permissions = True
                    debit.insert()
                    debit.submit()
                    self.assertEqual((debit.company, debit.supplier, debit.currency, debit.docstatus,
                                      debit.is_return, debit.update_stock, money(debit.net_total), money(debit.grand_total)),
                                     (company, carrier, currency, 1, 1, 0, -money(rate), -money(rate)))
                    self.assertEqual(exact_carrier_cost(debit.name), -money(rate))
                    payable_rows = frappe.get_all("GL Entry", {"company": company, "account": payable, "party_type": "Supplier", "party": carrier,
                        "voucher_type": "Purchase Invoice", "voucher_no": debit.name, "is_cancelled": 0},
                        ["debit", "credit", "account_currency"])
                    self.assertTrue(payable_rows)
                    self.assertEqual({row.account_currency for row in payable_rows}, {currency})
                    self.assertEqual(sum((money(row.debit) - money(row.credit) for row in payable_rows), money(0)), money(rate))
                    return debit

                returns_billed = claims[2][1]
                offset = carrier_credit(returns_billed, 2, "RETURN")
                other = carrier_bill("UNRELATED", "OTHER-SYNTHETIC-DISPATCH", 7)
                outside_offset = carrier_credit(other.name, 1, "UNRELATED")
                by_original = {invoice: movement for movement, invoice in claims}
                offsets = frappe.get_all("Purchase Invoice", {"company": company, "supplier": carrier, "currency": currency,
                    "return_against": ["in", sorted(by_original)], "is_return": 1, "update_stock": 0, "docstatus": 1},
                    ["name", "return_against"])
                self.assertEqual([(line.name, line.return_against, by_original[line.return_against]) for line in offsets],
                                 [(offset.name, returns_billed, returned.name)])
                self.assertNotIn(outside_offset.name, [line.name for line in offsets])
                self.assertEqual([exact_carrier_cost(invoice) for _, invoice in claims], [money(8), money(6), money(2)])
                carrier_offset = -sum((exact_carrier_cost(line.name) for line in offsets), money(0))
                self.assertEqual(carrier_offset, money(2))

                from smartstock.profitability import PostedCarrierChargeEvidence, match_order_carrier_cost

                counts = tuple(frappe.db.count(kind) for kind in ("Purchase Invoice", "GL Entry", "Stock Ledger Entry"))
                checked_bills, entries = {}, []

                def posted_carrier(voucher, movement):
                    doc = frappe.get_doc("Purchase Invoice", voucher)
                    self.assertEqual((doc.company, doc.supplier, doc.currency, doc.docstatus, doc.update_stock),
                                     (company, carrier, currency, 1, 0))
                    [line] = doc.items
                    self.assertEqual((line.item_code, line.expense_account), (service, carrier_account))
                    self.assertFalse(doc.taxes)
                    payable_rows = frappe.get_all("GL Entry", {"company": company, "account": payable,
                        "party_type": "Supplier", "party": carrier, "voucher_type": "Purchase Invoice",
                        "voucher_no": voucher, "is_cancelled": 0}, ["debit", "credit", "account_currency"])
                    self.assertTrue(payable_rows)
                    self.assertEqual({row.account_currency for row in payable_rows}, {currency})
                    liability = sum((money(row.credit) - money(row.debit) for row in payable_rows), money(0))
                    return PostedCarrierChargeEvidence(company, f"SYNTH-NATIVE-{seed}", currency, movement,
                        voucher, line.name, carrier, doc.return_against or None, line.purchase_invoice_item or None,
                        str(money(line.net_amount)), str(exact_carrier_cost(voucher)), str(liability))

                for movement, voucher in claims:
                    row = posted_carrier(voucher, movement)
                    checked_bills[movement] = (row.voucher, row.line, row.supplier)
                    entries.append(row)
                credit_evidence = posted_carrier(offset.name, returned.name)
                options = {"shipments": (first.name, second.name), "original_by_return": {returned.name: first.name},
                           "bills_by_movement": checked_bills,
                           "credits_by_original": {returns_billed: [(offset.name, credit_evidence.line)]}}

                def match(rows):
                    return match_order_carrier_cost(company, f"SYNTH-NATIVE-{seed}", currency, **options, entries=rows)

                matched = match([*entries, credit_evidence])
                self.assertEqual((matched["outbound_carrier"], matched["return_carrier"], matched["carrier_credits"],
                                  matched["net_carrier_cost"], matched["missing_vouchers"]),
                                 ("14.00", "2.00", "2.00", "14.00", ()))
                missing = match(entries)
                self.assertEqual((missing["net_carrier_cost"], missing["missing_vouchers"]), (None, (offset.name,)))
                unrelated = posted_carrier(outside_offset.name, returned.name)
                with self.assertRaises(ValueError):
                    match([*entries, credit_evidence, unrelated])
                self.assertEqual(tuple(frappe.db.count(kind) for kind in ("Purchase Invoice", "GL Entry", "Stock Ledger Entry")),
                                 counts)
                print("PASS exact carrier expense and payable match approved native bill lines and only their linked credit",
                      flush=True)
                self.assertEqual(ledger(), stock_after_returns)
                self.assertEqual([expense(doc) for doc in (first, second, returned)],
                                 [money(120), money(60), money(-60)])
                self.assertEqual([posted(doc, income) for doc in (a_bill, b_bill, credit)],
                                 [money(210), money(110), money(-100)])
            after_carrier_credit = order_profitability(
                currency, billed_goods=str(goods_total), billed_freight=str(freight_billed), issued_credits=str(issued),
                shipped_cogs=str(sent_value), returned_cogs=str(returned_value), outbound_carrier=str(outbound_a + outbound_b),
                return_carrier=str(return_cost), carrier_credits=str(carrier_offset),
            )
            self.assertFalse(after_carrier_credit["provisional"])
            self.assertEqual((after_carrier_credit["net_revenue"], after_carrier_credit["net_cogs"],
                              after_carrier_credit["net_carrier_cost"], after_carrier_credit["contribution_after_freight"],
                              after_carrier_credit["contribution_pct"]),
                             (money(220), money(120), money(14), money(86), money("39.09")))
        print("PASS split delivery and linked physical return reconcile 180 shipped and 60 returned across Stock Ledger and COGS",
              flush=True)
        print("PASS split invoices and linked credit reconcile net revenue 220 and tax 22 without changing stock or cost",
              flush=True)
        print("PASS three posted carrier costs total 16 and exact fixture contribution is 84 after freight",
              flush=True)
        print("PASS exact linked carrier debit note lowers freight to 14 and raises fixture contribution to 86; unrelated credit excluded",
              flush=True)

    def test_native_receivables_cutoff_survives_next_day_customer_payment(self):
        """Read-back proof for #20; native settlement only, no external accounting transfer."""
        import re

        from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
        from erpnext.accounts.report.accounts_receivable.accounts_receivable import execute
        from frappe.utils import add_days, nowdate

        from smartstock.access import require_company_access
        from smartstock.orders import _as_erpnext
        from smartstock.restore_fixture import FIXTURE_SITE

        if not re.fullmatch(FIXTURE_SITE, frappe.local.site):
            self.skipTest("Disposable SmartStock A fixture required")

        def money(value):
            return Decimal(str(value)).quantize(Decimal("0.01"))

        day_two = nowdate()
        day_one = add_days(day_two, -1)
        with signed_in_as(ADMINISTRATOR):
            access = require_company_access(COMPANY_A)
            company = access.erpnext_company
            seed = uuid4().hex[:12]
            customer_id = create_customer({
                "company_id": COMPANY_A, "display_name": f"Synthetic aging {seed}",
                "shipping_address": "Fixture address", "destination_country": "DE",
            })["customer_id"]
            customer = frappe.db.get_value(CUSTOMER, customer_id, "erp_customer")
            item = frappe.db.get_value("SmartStock Company Product", {"company": COMPANY_A, "sku": "RAM-001"}, "item")
            currency, cash = frappe.db.get_value("Company", company, ["default_currency", "default_cash_account"])
            self.assertTrue(customer and item and cash)
            before_stock = ledger()

            def invoice(total):
                # Exact acceptance totals; isolate the settlement test from tax/freight configuration.
                doc = frappe.get_doc({
                    "doctype": "Sales Invoice", "company": company, "customer": customer,
                    "currency": currency, "posting_date": day_one, "set_posting_time": 1,
                    "due_date": day_one, "update_stock": 0,
                    "items": [{"item_code": item, "qty": 1, "rate": total}],
                })
                doc.flags.ignore_permissions = True
                doc.insert()
                doc.submit()
                self.assertEqual((doc.docstatus, doc.update_stock, money(doc.grand_total)), (1, 0, money(total)))
                return doc.name

            def pay(reference, posting_date, allocations):
                first, amount = allocations[0]
                entry = get_payment_entry("Sales Invoice", first, bank_account=cash, party_amount=amount)
                total = sum(a for _, a in allocations)
                entry.update({"posting_date": posting_date, "reference_date": posting_date,
                              "reference_no": reference, "paid_amount": total, "received_amount": total})
                self.assertEqual(len(entry.references), 1)
                self.assertEqual((entry.references[0].reference_name, money(entry.references[0].allocated_amount)),
                                 (first, money(amount)))
                for name, amount in allocations[1:]:
                    bill = frappe.get_doc("Sales Invoice", name)
                    entry.append("references", {"reference_doctype": "Sales Invoice", "reference_name": name,
                                                "total_amount": bill.grand_total, "outstanding_amount": bill.outstanding_amount,
                                                "allocated_amount": amount})
                entry.flags.ignore_permissions = True
                entry.insert()
                entry.submit()
                self.assertEqual([(row.reference_name, money(row.allocated_amount)) for row in entry.references],
                                 [(name, money(amount)) for name, amount in allocations])
                return entry.name

            def current_invoice_amounts(names):
                return [money(frappe.db.get_value("Sales Invoice", name, "outstanding_amount")) for name in names]

            def report_rows(cutoff):
                _, rows, *_ = execute({"company": company, "party_type": "Customer", "party": [customer],
                                        "report_date": cutoff, "ageing_based_on": "Due Date", "age_as_on": "Report Date",
                                        "show_future_payments": 0, "in_party_currency": 1})
                return rows

            def report(cutoff):
                relevant = [row for row in report_rows(cutoff) if row.get("voucher_type") == "Sales Invoice"
                            and row.get("voucher_no") in (a, b)]
                self.assertTrue(all(row.party == customer and row.account_currency == currency for row in relevant))
                self.assertEqual(len(relevant), len({row.voucher_no for row in relevant}))
                return {row.voucher_no: (money(row.invoiced), money(row.paid), money(row.outstanding)) for row in relevant}

            with _as_erpnext():
                a, b = invoice(231), invoice(121)
                payment_a = pay(f"SYNTH-AGING-{seed}-1", day_one, [(a, 150)])
                self.assertEqual(current_invoice_amounts([a, b]), [money(81), money(121)])
                expected = {a: (money(231), money(150), money(81)), b: (money(121), money(0), money(121))}
                self.assertEqual(report(day_one), expected)

                advance = get_payment_entry("Sales Invoice", a, bank_account=cash, party_amount=25, reference_date=day_two)
                advance.set("references", [])
                advance.update({"posting_date": day_two, "reference_date": day_two,
                                "reference_no": f"SYNTH-AGING-{seed}-ADV", "paid_amount": 25, "received_amount": 25})
                advance.flags.ignore_permissions = True
                advance.insert()
                advance.submit()
                self.assertEqual((advance.payment_type, money(advance.unallocated_amount), len(advance.references)),
                                 ("Receive", money(25), 0))
                self.assertEqual(current_invoice_amounts([a, b]), [money(81), money(121)])
                self.assertEqual(report(day_two), expected)

                def unapplied(cutoff):
                    return [(row.voucher_no, row.party, row.account_currency, money(row.outstanding))
                            for row in report_rows(cutoff) if row.get("voucher_type") == "Payment Entry"
                            and row.get("voucher_no") == advance.name]

                expected_advance = [(advance.name, customer, currency, money(-25))]
                self.assertEqual(unapplied(day_one), [])
                self.assertEqual(unapplied(day_two), expected_advance)
                payment_b = pay(f"SYNTH-AGING-{seed}-2", day_two, [(a, 81), (b, 121)])
                self.assertEqual(current_invoice_amounts([a, b]), [money(0), money(0)])
                self.assertEqual(report(day_two), {})
                self.assertEqual(report(day_one), expected)
                self.assertEqual(unapplied(day_one), [])
                self.assertEqual(unapplied(day_two), expected_advance)
                advance_entries = frappe.get_all("Payment Ledger Entry", filters={
                    "company": company, "party": customer, "party_type": "Customer", "account_type": "Receivable",
                    "voucher_type": "Payment Entry", "voucher_no": advance.name, "delinked": 0,
                }, fields=["against_voucher_type", "against_voucher_no", "posting_date",
                           "account_currency", "amount_in_account_currency"])
                self.assertEqual(
                    [(row.against_voucher_type, row.against_voucher_no, str(row.posting_date), row.account_currency,
                      money(row.amount_in_account_currency)) for row in advance_entries],
                    [("Payment Entry", advance.name, str(day_two), currency, money(-25))],
                )
                entries = frappe.get_all("Payment Ledger Entry", filters={
                    "company": company, "party": customer, "party_type": "Customer", "account_type": "Receivable",
                    "voucher_type": "Payment Entry", "voucher_no": ["in", [payment_a, payment_b]],
                    "against_voucher_type": "Sales Invoice", "delinked": 0,
                }, fields=["voucher_no", "against_voucher_no", "posting_date", "account_currency", "amount_in_account_currency"])
                self.assertCountEqual(
                    [(row.voucher_no, row.against_voucher_no, str(row.posting_date), row.account_currency,
                      money(row.amount_in_account_currency)) for row in entries],
                    [(payment_a, a, str(day_one), currency, money(-150)), (payment_b, a, str(day_two), currency, money(-81)),
                     (payment_b, b, str(day_two), currency, money(-121))],
                )
            from smartstock.operations_report import _customer_receivables_preview

            historical = _customer_receivables_preview(COMPANY_A, customer_id, str(day_one))
            current = _customer_receivables_preview(COMPANY_A, customer_id, str(day_two))
            self.assertEqual(historical["company_id"], COMPANY_A)
            self.assertEqual(historical["as_of"], str(day_one))
            self.assertEqual(historical["unallocated_receipts"], [])
            self.assertEqual({
                row["voucher"]: (row["currency"], row["due_date"], money(row["billed"]),
                                 money(row["allocated_payments"]), money(row["outstanding"]))
                for row in historical["invoices"]
            }, {a: (currency, str(day_one), money(231), money(150), money(81)),
                b: (currency, str(day_one), money(121), money(0), money(121))})
            self.assertEqual(current["invoices"], [])
            self.assertEqual(historical["unallocated_credit_notes"], [])
            self.assertEqual(current["unallocated_credit_notes"], [])
            self.assertEqual([(row["voucher"], row["currency"], money(row["unused"])) for row in current["unallocated_receipts"]],
                             [(advance.name, currency, money(25))])

            from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return

            with _as_erpnext():
                credit = make_sales_return(a)
                credit.update({"posting_date": day_two, "set_posting_time": 1, "update_stock": 0,
                               "update_outstanding_for_self": 1, "ignore_pricing_rule": 1})
                self.assertEqual(len(credit.items), 1)
                credit.items[0].rate = 110
                credit.items[0].price_list_rate = 110
                credit.flags.ignore_permissions = True
                credit.insert()
                credit.submit()
                self.assertEqual((credit.docstatus, credit.return_against, money(credit.grand_total)), (1, a, money(-110)))
                self.assertEqual(current_invoice_amounts([a, b]), [money(0), money(0)])

            with_credit = _customer_receivables_preview(COMPANY_A, customer_id, str(day_two))
            self.assertEqual(_customer_receivables_preview(COMPANY_A, customer_id, str(day_one)), historical)
            self.assertEqual(with_credit["invoices"], [])
            self.assertEqual(with_credit["unallocated_receipts"], current["unallocated_receipts"])
            self.assertEqual([(row["voucher"], row["invoice"], row["currency"], money(row["unused"]))
                              for row in with_credit["unallocated_credit_notes"]],
                             [(credit.name, a, currency, money(110))])
            print("PASS internal receivables preview: 110 unused credit remains distinct from the 25 unallocated receipt",
                  flush=True)
            with _as_erpnext():
                self.assertEqual(money(frappe.db.get_value("Sales Invoice", credit.name, "outstanding_amount")), money(-110))
                refund = get_payment_entry("Sales Invoice", credit.name, bank_account=cash, reference_date=day_two)
                refund.update({"posting_date": day_two, "reference_no": f"SYNTH-AGING-{seed}-REFUND"})
                self.assertEqual((refund.payment_type, refund.paid_from, refund.party, money(refund.paid_amount)),
                                 ("Pay", cash, customer, money(110)))
                self.assertEqual([(row.reference_doctype, row.reference_name, money(row.allocated_amount))
                                  for row in refund.references], [("Sales Invoice", credit.name, money(-110))])
                refund.flags.ignore_permissions = True
                refund.insert()
                refund.submit()
                self.assertEqual(money(frappe.db.get_value("Sales Invoice", credit.name, "outstanding_amount")), money(0))
                self.assertEqual(current_invoice_amounts([a, b]), [money(0), money(0)])
                refund_entry = frappe.get_all("Payment Ledger Entry", filters={
                    "company": company, "party": customer, "party_type": "Customer", "account_type": "Receivable",
                    "voucher_type": "Payment Entry", "voucher_no": refund.name, "against_voucher_type": "Sales Invoice",
                    "delinked": 0,
                }, fields=["against_voucher_no", "posting_date", "account_currency", "amount_in_account_currency"])
                self.assertEqual(
                    [(row.against_voucher_no, str(row.posting_date), row.account_currency,
                      money(row.amount_in_account_currency)) for row in refund_entry],
                    [(credit.name, str(day_two), currency, money(110))],
                )
                settlement_total = sum(money(frappe.db.get_value("Payment Entry", name, "paid_amount"))
                                       for name in (payment_a, payment_b))
                self.assertEqual((settlement_total, settlement_total - money(refund.paid_amount)),
                                 (money(352), money(242)))

                payments_before = frappe.db.count("Payment Entry", {"company": company, "party": customer})
                frappe.db.savepoint("recheck_consumed_customer_credit")
                try:
                    with self.assertRaises(frappe.ValidationError):
                        repeat = get_payment_entry("Sales Invoice", credit.name, bank_account=cash, party_amount=-110,
                                                   payment_type="Pay", reference_date=day_two)
                        repeat.update({"posting_date": day_two, "reference_no": f"SYNTH-AGING-{seed}-SECOND-REFUND"})
                        repeat.flags.ignore_permissions = True
                        repeat.insert()
                        repeat.submit()
                    self.assertEqual(frappe.db.count("Payment Entry", {"company": company, "party": customer}),
                                     payments_before)
                finally:
                    frappe.db.rollback(save_point="recheck_consumed_customer_credit")

            after_refund = _customer_receivables_preview(COMPANY_A, customer_id, str(day_two))
            self.assertEqual(after_refund, current)
            self.assertEqual(_customer_receivables_preview(COMPANY_A, customer_id, str(day_one)), historical)
            print("PASS native customer refund: one linked 110 offset, 242 net applied receipts, advance and old cutoff intact",
                  flush=True)
            from smartstock.access import get_context
            from smartstock.api.v1 import customer_receivables_rehearsal, customer_receivables_rehearsal_options
            from smartstock.operations_report import RECEIVABLES_REHEARSAL_PROFILE, _receivables_rehearsal_enabled

            def guarded_read():
                return _customer_receivables_preview(COMPANY_A, customer_id, str(day_one), rehearsal_only=True)

            with patch("erpnext.accounts.report.accounts_receivable.accounts_receivable.execute") as ledger_read:
                for off in (None, [COMPANY_A], {COMPANY_A: "true"}, {COMPANY_B: True}):
                    with patch.dict(frappe.conf, {RECEIVABLES_REHEARSAL_PROFILE: off}):
                        self.assertEqual(code(self, guarded_read), "receivables_rehearsal_unavailable")
                        self.assertNotIn("receivables_rehearsal", get_context(COMPANY_A))
                ledger_read.assert_not_called()
            with patch.dict(frappe.conf, {RECEIVABLES_REHEARSAL_PROFILE: {COMPANY_A: True}}):
                self.assertFalse(_receivables_rehearsal_enabled(COMPANY_A, "erp.production.example"))
                self.assertFalse(_receivables_rehearsal_enabled(COMPANY_B, frappe.local.site))
                self.assertIs(get_context(COMPANY_A)["receivables_rehearsal"], True)
                with acting_as(VIEWER):
                    self.assertNotIn("receivables_rehearsal", get_context(COMPANY_A))
                choices = customer_receivables_rehearsal_options(COMPANY_A, "Synthetic aging " + seed)
                self.assertEqual(choices, {"company_id": COMPANY_A, "search": "Synthetic aging " + seed,
                                          "business_date": str(day_two), "has_more": False,
                                          "customers": [{"customer_id": customer_id, "display_name": "Synthetic aging " + seed}]})
                self.assertEqual(customer_receivables_rehearsal(COMPANY_A, customer_id, str(day_one)), historical)
                self.assertEqual(customer_receivables_rehearsal(COMPANY_A, customer_id, str(day_two)), after_refund)
                with acting_as(VIEWER), patch("erpnext.accounts.report.accounts_receivable.accounts_receivable.execute") as ledger_read:
                    self.assertEqual(code(self, guarded_read), "permission_denied")
                    ledger_read.assert_not_called()
            print("PASS rehearsal customer name search returns only the scoped identifier and display label", flush=True)
            print("PASS customer receivables rehearsal is disabled by default and reads only an explicitly enabled fixture",
                  flush=True)
            second_membership = frappe.db.exists("SmartStock Company Membership", {"company": COMPANY_B, "user": ADMINISTRATOR})
            if second_membership:
                frappe.db.set_value("SmartStock Company Membership", second_membership, {"role": "Administrator", "active": 1})
            else:
                frappe.get_doc({"doctype": "SmartStock Company Membership", "company": COMPANY_B, "user": ADMINISTRATOR,
                                "role": "Administrator", "active": 1, "can_receive": 0}).insert(ignore_permissions=True)
            with patch("erpnext.accounts.report.accounts_receivable.accounts_receivable.execute") as ledger_read:
                self.assertEqual(code(self, lambda: _customer_receivables_preview(COMPANY_B, customer_id, str(day_one))),
                                 "customer_not_found")
                self.assertEqual(code(self, lambda: _customer_receivables_preview(COMPANY_A, str(uuid4()), str(day_one))),
                                 "customer_not_found")
                self.assertEqual(code(self, lambda: _customer_receivables_preview(
                    COMPANY_A, customer_id, str(add_days(day_two, 1)))), "validation_error")
                with acting_as(VIEWER):
                    self.assertEqual(code(self, lambda: _customer_receivables_preview(COMPANY_A, customer_id, str(day_one))),
                                     "permission_denied")
                ledger_read.assert_not_called()
            self.assertEqual(ledger(), before_stock)
            print("PASS internal receivables preview: authorized dated invoices and separate receipts, warehouse viewer denied",
                  flush=True)
            print("PASS native dated customer receivables: 81 and 121 stay outstanding at day-one cutoff after later settlement",
                  flush=True)
            print("PASS native customer advance: unapplied 25 is a separate day-two entry without reducing either invoice",
                  flush=True)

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
                product = create_product({"company_id": COMPANY_A, "sku": sku, "name": sku, "unit_code": "pcs", **({"approved_rate": "10.00", "sales_rate": rate} if rate else {})})
                device = frappe.db.get_value("SmartStock Company Product", product["product_id"], "item")
                bom = make_bom(2, device)
                run(f"D-{sku}\ti1\t2026-12-01\t{sku}\t1")
                order = next(o["order_id"] for o in list_orders(COMPANY_A)["orders"] if o["external_order_id"] == f"D-{sku}")
                wo = assemble_order({"company_id": COMPANY_A, "order_id": order, "bom": bom})["work_order"]
                pick_build({"company_id": COMPANY_A, "work_order": wo, "operation_reference": "p"})
                complete_build({"company_id": COMPANY_A, "work_order": wo, "operation_reference": "c"})
                sent = dispatch_order({"company_id": COMPANY_A, "order_id": order})
                if rate:
                    moves = ledger()
                    sales = frappe.db.count("Sales Invoice")
                    invoice = issue_invoice({"company_id": COMPANY_A, "order_id": order, "operation_reference": "i"})
                    self.assertEqual((invoice["lines"][0]["item_code"], invoice["lines"][0]["quantity"], invoice["total"]), (device, 1, "25.5"))
                    self.assertEqual(invoice["delivery_note"], sent["delivery_note"])
                    doc = frappe.get_doc("Sales Invoice", invoice["invoice"])
                    self.assertEqual((doc.update_stock, doc.items[0].delivery_note), (0, sent["delivery_note"]))
                    note = frappe.get_doc("Delivery Note", sent["delivery_note"])
                    self.assertEqual(note.items[0].against_sales_order, invoice["sales_order"])
                    self.assertEqual(issue_invoice({"company_id": COMPANY_A, "order_id": order, "operation_reference": "i-again"}), invoice)
                    self.assertEqual(frappe.db.count("Sales Invoice"), sales + 1)
                    self.assertEqual(ledger(), moves)
                else:
                    self.assertEqual(code(self, lambda: issue_invoice({"company_id": COMPANY_A, "order_id": order, "operation_reference": "i"})), "invoice_rate_missing")

    def test_a_failed_invoice_leaves_no_pending_transfer(self):
        with signed_in_as(ADMINISTRATOR):
            before = frappe.db.count("SmartStock Accounting Transfer")
            (order,) = reserved_orders("I-3\ti1\t2026-12-01\tRAM-001\t1")
            self.assertEqual(code(self, lambda: issue_invoice({"company_id": COMPANY_A, "order_id": order, "operation_reference": "x"})), "order_state")
            self.assertEqual(frappe.db.count("SmartStock Accounting Transfer"), before)

    def test_a_direct_quote_keeps_the_agreed_price_and_exact_built_serial_through_invoice(self):
        """One synthetic made-to-order sale; no outbound delivery, transfer, or payment."""
        with signed_in_as(ADMINISTRATOR):
            frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)
            frappe.db.set_single_value("Stock Settings", "enable_serial_and_batch_no_for_item", 1)
            frappe.db.set_value("SmartStock Company", COMPANY_A, "notify_dispatch", 0)
            put_stock(5)
            product = create_product({"company_id": COMPANY_A, "sku": "QUOTE-BUILD-PC", "name": "Fixture quoted PC",
                                      "unit_code": "pcs", "tracking": "serial", "sales_rate": "425.50"})
            product_id = product["product_id"]
            device = frappe.db.get_value("SmartStock Company Product", product_id, "item")
            bom = make_bom(2, device)
            customer = create_customer({"company_id": COMPANY_A, "display_name": "Synthetic PC build buyer",
                                        "shipping_address": "Fixture delivery lane 10\n10115 Berlin",
                                        "destination_country": "DE", "buyer_type": "b2c"})
            native_customer = frappe.db.get_value(CUSTOMER, customer["customer_id"], "erp_customer")
            quote = create_quote({"company_id": COMPANY_A, "customer_id": customer["customer_id"],
                                  "valid_until": frappe.utils.nowdate(),
                                  "lines": [{"product_id": product_id, "quantity": 1}]})
            self.assertEqual(quote["total"], "425.50")
            update_product({"company_id": COMPANY_A, "product_id": product_id, "sales_rate": "499.00"})
            frappe.db.set_value(CUSTOMER, customer["customer_id"], "shipping_address", "Different fixture address")
            quoted = {"company_id": COMPANY_A, "quote_id": quote["quote_id"]}
            converted = convert_quote(quoted)
            self.assertEqual(convert_quote(quoted)["order_id"], converted["order_id"])
            order = {"company_id": COMPANY_A, "order_id": converted["order_id"]}
            started = assemble_order(order)
            work_order = started["work_order"]
            self.assertEqual(started["status"], "assembling")
            self.assertEqual(frappe.db.get_value("Work Order", work_order, "bom_no"), bom)
            self.assertEqual(assemble_order(order)["work_order"], work_order)
            build = {"company_id": COMPANY_A, "work_order": work_order}
            pick_build({**build, "operation_reference": "direct-build-pick"})
            serial = "DIRECT-QUOTE-PC-001"
            completion = {**build, "operation_reference": "direct-build-finish", "device_serial": serial}
            made = complete_build(completion)
            self.assertEqual(made["device_serial"], serial)
            self.assertEqual(complete_build(completion)["stock_entry"], made["stock_entry"])

            delivery = dispatch_order(order)
            self.assertEqual(dispatch_order(order)["delivery_note"], delivery["delivery_note"])
            note = frappe.get_doc("Delivery Note", delivery["delivery_note"])
            self.assertEqual((note.customer, note.docstatus, len(note.items)), (native_customer, 1, 1))
            self.assertIn("Fixture delivery lane 10", note.shipping_address)
            self.assertNotIn("Different fixture address", note.shipping_address)
            so = frappe.get_doc("Sales Order", note.items[0].against_sales_order)
            self.assertEqual((so.customer, so.po_no), (native_customer, quote["quote_id"]))
            self.assertEqual(Decimal(str(so.items[0].rate)), Decimal("425.50"))
            self.assertEqual(int(frappe.db.get_value("Work Order", work_order, "produced_qty")), 1)
            self.assertFalse(frappe.db.get_value("Serial No", serial, "warehouse"))
            self.assertEqual(balance(), ("3", "0", "3"))

            moves, payments, invoices = ledger(), frappe.db.count("Payment Entry"), frappe.db.count("Sales Invoice")
            request = {**order, "operation_reference": "direct-build-invoice"}
            result = issue_invoice(request)
            self.assertEqual(issue_invoice(request), result)
            self.assertEqual(result["delivery_note"], note.name)
            self.assertEqual((result["currency"], Decimal(result["total"])), (quote["currency"], Decimal("425.50")))
            self.assertEqual(len(result["lines"]), 1)
            line = result["lines"][0]
            self.assertEqual((line["item_code"], line["quantity"], line["serial_numbers"]), (device, 1, [serial]))
            native_invoice = frappe.get_doc("Sales Invoice", result["invoice"])
            self.assertEqual((native_invoice.customer, native_invoice.update_stock, native_invoice.docstatus),
                             (native_customer, 0, 1))
            self.assertEqual(native_invoice.items[0].delivery_note, note.name)
            self.assertEqual(Decimal(line["rate"]), Decimal("425.50"))
            self.assertEqual(Decimal(line["amount"]), Decimal("425.50"))
            for locale, direction, serial_label in (("ar", "rtl", "الأرقام التسلسلية"), ("en", "ltr", "Serial numbers")):
                html = print_invoice(COMPANY_A, order["order_id"], locale=locale)["html"]
                self.assertIn(f'lang="{locale}" dir="{direction}"', html)
                self.assertIn(serial_label, html)
                self.assertIn(f"\u202a{serial}\u202c" if locale == "ar" else serial, html)
                self.assertIn(f'<td>1</td><td>{line["rate"]}</td><td>{line["amount"]}</td>', html)
                self.assertNotRegex(html, r"<td>499(?:\.0+)?</td>")
                document = base64.b64decode(print_invoice(COMPANY_A, order["order_id"], "pdf", locale=locale)["pdf_base64"])
                self.assertTrue(document.startswith(b"%PDF-"))
                if os.environ.get("SMARTSTOCK_PILOT_PDF_EVIDENCE") == "1":
                    from smartstock.fixtures import _require_browser_fixture

                    _require_browser_fixture()
                    directory = Path("/tmp/smartstock-synthetic-pilot-pdfs")
                    directory.mkdir(mode=0o700, exist_ok=True)
                    (directory / f"quoted-{locale}-invoice.pdf").write_bytes(document)
            self.assertEqual(frappe.db.count("Sales Invoice"), invoices + 1)
            self.assertEqual(frappe.db.count("Payment Entry"), payments)
            self.assertEqual(ledger(), moves)
            self.assertEqual(result["synchronization"]["status"], "pending")


class TestReturn(IntegrationTestCase):
    def shipped(self, ref, quantity=2, invoiced=True):
        (order,) = reserved_orders(f"{ref}\ti1\t2026-12-01\tRAM-001\t{quantity}")
        confirm_pick({"company_id": COMPANY_A, "order_id": order})
        dispatch_order({"company_id": COMPANY_A, "order_id": order})
        if invoiced:
            return order, issue_invoice({"company_id": COMPANY_A, "order_id": order, "operation_reference": "i"})
        return order, None

    def datev_fixture(self, documents):
        accounts = frappe.get_all("GL Entry", {"voucher_no": ["in", documents], "voucher_type": "Sales Invoice"}, pluck="account")
        posting_date = str(frappe.db.get_value("Sales Invoice", documents[0], "posting_date"))
        profile = {
            "header": ["EXTF", "700", "21", "Buchungsstapel", "13", "{timestamp}", "", "SS", "", "",
                       "1001", "456", posting_date[:4] + "0101", "4", "{period_start}", "{period_end}",
                       "Fixture", "", "1", "0", "0", "EUR"],
            "columns": ["Umsatz (ohne Soll/Haben-Kz)", "Soll/Haben-Kennzeichen", "WKZ Umsatz", "Kurs",
                        "Basis-Umsatz", "WKZ Basis-Umsatz", "Konto", "Gegenkonto (ohne BU-Schlüssel)",
                        "BU-Schlüssel", "Belegdatum", "Belegfeld 1"],
            "accounts": {account: str(10000 + index) for index, account in enumerate(sorted(set(accounts)))},
            "explicit_tax_postings_approved": True,
            "approved_legacy_documents": documents,
        }
        period = {"company_id": COMPANY_A, "period_start": posting_date, "period_end": posting_date}
        return profile, period

    def test_a_return_gives_a_credit_note_and_a_delivery_return_linked_to_the_originals(self):
        with signed_in_as(ADMINISTRATOR):
            order, invoice = self.shipped("T-1")
            moves = ledger()
            request = {"company_id": COMPANY_A, "order_id": order, "operation_reference": "r-1"}
            received = return_shipment(request)
            self.assertEqual((received["status"], received["credit_note"]), ("return_inspection", None))
            self.assertEqual(return_shipment(request), received)
            back = frappe.get_doc("Delivery Note", received["delivery_return"])
            self.assertEqual((back.docstatus, back.is_return, back.return_against), (1, 1, invoice["delivery_note"]))
            warehouse = back.items[0].warehouse
            self.assertTrue(warehouse.startswith(QUARANTINE))
            quarantine_bin = {"warehouse": warehouse, "item_code": back.items[0].item_code}
            self.assertEqual(frappe.db.get_value("Bin", quarantine_bin, "actual_qty"), 2)
            self.assertEqual(stock_report(COMPANY_A)["total_unavailable"], "2")
            self.assertEqual(ledger(), moves + 1)
            self.assertEqual(code(self, lambda: cancel_order({"company_id": COMPANY_A, "order_id": order})), "order_state")
            approval = {**request, "disposition": "restock", "location_id": LOCATION_A1_A01}
            done = inspect_return(approval)
            self.assertEqual((done["status"], done["invoice"], done["credit_total"]), ("returned", invoice["invoice"], "-20.0"))
            credit = frappe.get_doc("Sales Invoice", done["credit_note"])
            self.assertEqual((credit.docstatus, credit.is_return, credit.return_against, credit.update_stock), (1, 1, invoice["invoice"], 0))
            self.assertEqual(frappe.db.get_value("Bin", quarantine_bin, "actual_qty"), 0)
            self.assertEqual(stock_report(COMPANY_A)["total_unavailable"], "0")
            self.assertEqual(ledger(), moves + 3)
            notes, credits = frappe.db.count("Delivery Note"), frappe.db.count("Sales Invoice")
            self.assertEqual(return_shipment({"company_id": COMPANY_A, "order_id": order, "operation_reference": "r-2"}), done)
            self.assertEqual(inspect_return(approval), done)
            self.assertEqual((frappe.db.count("Delivery Note"), frappe.db.count("Sales Invoice")), (notes, credits))
            historical = return_history(COMPANY_A, order)["returns"]
            self.assertEqual([(row["return_id"], row["credit_note"]) for row in historical], [(None, done["credit_note"])])
            self.assertEqual(code(self, lambda: cancel_order({"company_id": COMPANY_A, "order_id": order})), "order_state")

    def test_an_uninvoiced_shipment_can_be_returned_without_a_credit_note(self):
        with signed_in_as(ADMINISTRATOR):
            order, _ = self.shipped("T-2", 1, invoiced=False)
            request = {"company_id": COMPANY_A, "order_id": order, "operation_reference": "r"}
            return_shipment(request)
            done = inspect_return({**request, "disposition": "scrap"})
            self.assertEqual((done["status"], done["credit_note"], done["invoice"]), ("returned", None, None))

    def test_a_split_order_posts_one_invoice_and_tracks_returns_per_delivery(self):
        with signed_in_as(ADMINISTRATOR):
            (order,) = reserved_orders("SPLIT-DELIVERY\ti1\t2026-12-01\tRAM-001\t3")
            base = {"company_id": COMPANY_A, "order_id": order}
            confirm_pick(base)
            (line,) = shipment_options(COMPANY_A, order)["lines"]
            first = {**base, "operation_reference": str(uuid4()), "lines": [{"item_code": line["item_code"], "quantity": 2}]}
            before = ledger()
            options = shipment_options(COMPANY_A, order)
            self.assertEqual((options["company_id"], options["order_id"], options["lines"]), (COMPANY_A, order, [line]))
            self.assertEqual(ledger(), before)
            read_scope = {**base, "operation_reference": first["operation_reference"]}
            self.assertEqual(dispatch_result(**read_scope), {**read_scope, "status": "unconfirmed"})
            self.assertEqual(ledger(), before)
            dispatched = dispatch_order(first)
            self.assertEqual(dispatched["status"], "partially_dispatched")
            after_dispatch = ledger()
            self.assertEqual(dispatch_result(**read_scope), {**read_scope, "status": "recorded",
                "shipment_id": dispatched["shipment_id"], "delivery_note": dispatched["delivery_note"]})
            with acting_as(VIEWER):
                self.assertEqual(code(self, lambda: dispatch_result(**read_scope)), "permission_denied")
            self.assertEqual(ledger(), after_dispatch)
            self.assertEqual(dispatch_order(first)["shipment_id"], dispatched["shipment_id"])
            self.assertEqual(shipment_options(COMPANY_A, order)["lines"][0]["quantity"], 1)
            too_many = {**first, "operation_reference": str(uuid4())}
            self.assertEqual(code(self, lambda: dispatch_order(too_many)), "validation_error")
            self.assertEqual(code(self, lambda: cancel_order(base)), "order_state")
            first_shipment = {**base, "shipment_id": dispatched["shipment_id"]}
            initial = issue_invoice({**first_shipment, "operation_reference": "invoice-1"})
            self.assertEqual((initial["delivery_note"], initial["total"]), (dispatched["delivery_note"], "20.0"))
            self.assertEqual(issue_invoice({**first_shipment, "operation_reference": "invoice-replay"}), initial)
            printed = print_invoice(COMPANY_A, order, shipment_id=dispatched["shipment_id"], locale="ar")
            self.assertEqual(printed["scope"], {
                "company_id": COMPANY_A, "order_id": order, "shipment_id": dispatched["shipment_id"],
                "invoice": initial["invoice"], "locale": "ar",
            })
            self.assertIn(initial["invoice"], printed["html"])
            delivery_print = print_delivery_note(COMPANY_A, order, shipment_id=dispatched["shipment_id"])
            self.assertIn("Lieferschein", delivery_print["html"])
            self.assertEqual(delivery_print["scope"], {
                "company_id": COMPANY_A, "order_id": order, "shipment_id": dispatched["shipment_id"],
                "delivery_note": dispatched["delivery_note"], "locale": "de",
            })
            self.assertEqual(code(self, lambda: get_invoice(COMPANY_A, order, str(uuid4()))), "shipment_not_found")

            back = return_shipment({**first_shipment, "operation_reference": "return-1",
                                    "lines": [{"item_code": line["item_code"], "quantity": 1}]})
            inspected = inspect_return({**first_shipment, "return_id": back["return_id"], "operation_reference": "inspection-1", "disposition": "scrap"})
            self.assertEqual(inspected["credit_total"], "-10.0")
            self.assertEqual(returnable_items(COMPANY_A, order, dispatched["shipment_id"])["lines"][0]["quantity"], 1)
            before_conflict = ledger()
            original_get_all = frappe.get_all
            original_detail = frappe.db.get_value("Delivery Note Item", {"parent": dispatched["delivery_note"]}, "name")
            self.assertEqual(frappe.db.get_value("Delivery Note Item", {"parent": back["delivery_return"]}, "dn_detail"),
                             original_detail)

            for injected_detail, injected_qty in [(original_detail, -2), ("UNRELATED-DELIVERY-DETAIL", -1)]:
                def inconsistent_return_rows(doctype, filters=None, *args, **kwargs):
                    rows = original_get_all(doctype, filters, *args, **kwargs)
                    if doctype == "Delivery Note Item" and isinstance(filters, dict) and filters.get("parenttype") == "Delivery Note" and rows:
                        return [*rows, frappe._dict(dn_detail=injected_detail, item_code=line["item_code"], qty=injected_qty)]
                    return rows

                with patch("smartstock.shipment_returns.frappe.get_all", side_effect=inconsistent_return_rows):
                    self.assertEqual(code(self, lambda: returnable_items(COMPANY_A, order, dispatched["shipment_id"])),
                                     "return_quantity_conflict")
            self.assertEqual(ledger(), before_conflict)
            self.assertEqual(shipment_options(COMPANY_A, order)["lines"][0]["quantity"], 1)
            final_dispatch = dispatch_order({**base, "operation_reference": str(uuid4())})
            self.assertEqual(final_dispatch["status"], "dispatched")
            final_invoice = issue_invoice({**base, "shipment_id": final_dispatch["shipment_id"], "operation_reference": "invoice-2"})
            self.assertEqual((final_invoice["total"], final_invoice["delivery_note"]), ("10.0", final_dispatch["delivery_note"]))
            self.assertNotEqual(initial["invoice"], final_invoice["invoice"])
            self.assertEqual(len(list_orders(COMPANY_A)["orders"][0]["shipments"]), 2)
            self.assertEqual(return_history(COMPANY_A, order, dispatched["shipment_id"])["returns"][0]["credit_note"], inspected["credit_note"])
            self.assertEqual(return_history(COMPANY_A, order, final_dispatch["shipment_id"])["returns"], [])
            stock_before_lookup = ledger()
            options = returnable_items(COMPANY_A, order, final_dispatch["shipment_id"])
            self.assertEqual((options["company_id"], options["order_id"], options["shipment_id"]),
                             (COMPANY_A, order, final_dispatch["shipment_id"]))
            self.assertEqual([(line["sku"], line["quantity"]) for line in options["lines"]], [("RAM-001", 1)])
            self.assertEqual(ledger(), stock_before_lookup)
            docs = [initial["invoice"], final_invoice["invoice"], inspected["credit_note"]]
            profile, period = self.datev_fixture(docs)
            self.assertEqual(float(summary(**period)["sales"][0]["total"]), 20.0)
            with patch.dict(frappe.conf, {"smartstock_datev": {COMPANY_A: profile}}):
                batch = create_batch(period)
                csv = base64.b64decode(download_batch(COMPANY_A, batch["batch_id"])["file_base64"]).decode("cp1252")
                for document in docs:
                    self.assertIn(document, csv)

    def test_installments_quarantine_and_credit_only_the_received_quantities(self):
        with signed_in_as(ADMINISTRATOR):
            order, invoice = self.shipped("T-PARTIAL", 3)
            item = invoice["lines"][0]["item_code"]
            options = lambda: returnable_items(COMPANY_A, order)["lines"]
            self.assertEqual(returnable_items(COMPANY_A, order), {
                "company_id": COMPANY_A, "order_id": order, "shipment_id": None,
                "lines": [{"item_code": item, "sku": "RAM-001", "quantity": 3}],
            })
            request = {"company_id": COMPANY_A, "order_id": order, "operation_reference": "first",
                       "lines": [{"item_code": item, "quantity": 1}]}
            first = return_shipment(request)
            self.assertTrue(first["return_id"])
            self.assertEqual((first["status"], first["credit_note"]), ("return_inspection", None))
            self.assertEqual(return_shipment(request), first)
            larger = {"lines": [{"item_code": item, "quantity": 3}]}
            self.assertEqual(code(self, lambda: return_shipment({**request, **larger})), "idempotency_conflict")
            self.assertEqual(stock_report(COMPANY_A)["total_unavailable"], "1")
            approval = {"company_id": COMPANY_A, "order_id": order, "return_id": first["return_id"],
                        "operation_reference": "check-first", "disposition": "restock", "location_id": LOCATION_A1_A01}
            done = inspect_return(approval)
            self.assertEqual((done["status"], done["credit_total"]), ("partially_returned", "-10.0"))
            self.assertEqual(inspect_return(approval), done)
            self.assertEqual(code(self, lambda: cancel_order({"company_id": COMPANY_A, "order_id": order})), "order_state")
            self.assertEqual(options()[0]["quantity"], 2)
            next_request = {"company_id": COMPANY_A, "order_id": order, "operation_reference": "second"}
            self.assertEqual(code(self, lambda: return_shipment({**next_request, **larger})), "validation_error")
            second = return_shipment(next_request)
            self.assertNotEqual(second["return_id"], first["return_id"])
            self.assertEqual((second["credit_note"], second["disposition"]), (None, None))
            self.assertEqual(stock_report(COMPANY_A)["total_unavailable"], "2")
            history = return_history(COMPANY_A, order)["returns"]
            self.assertEqual([(row["return_id"], row["disposition"]) for row in history],
                             [(second["return_id"], None), (first["return_id"], "restock")])
            finished = inspect_return({**next_request, "return_id": second["return_id"], "disposition": "scrap"})
            self.assertEqual((finished["status"], finished["credit_total"]), ("returned", "-20.0"))
            self.assertEqual(stock_report(COMPANY_A)["total_unavailable"], "0")
            credits = [done["credit_note"], finished["credit_note"]]
            history = return_history(COMPANY_A, order)["returns"]
            self.assertEqual([row["credit_note"] for row in history], credits[::-1])
            self.assertEqual([row["lines"] for row in history], [[{"sku": "RAM-001", "quantity": 2}], [{"sku": "RAM-001", "quantity": 1}]])
            self.assertEqual(frappe.db.count("Sales Invoice", {"return_against": invoice["invoice"], "name": ["in", credits], "docstatus": 1}), 2)
            self.assertEqual(return_shipment(request)["credit_note"], credits[0])
            profile, period = self.datev_fixture([invoice["invoice"], *credits])
            self.assertEqual(float(summary(**period)["sales"][0]["total"]), 0)
            with patch.dict(frappe.conf, {"smartstock_datev": {COMPANY_A: profile}}):
                batch = create_batch(period)
                saved = download_batch(COMPANY_A, batch["batch_id"])
                raw = base64.b64decode(saved["file_base64"]).decode("cp1252")
                for credit in credits:
                    self.assertIn(credit, raw)

    def test_a_return_needs_a_dispatched_order_and_the_right_role(self):
        with signed_in_as(ADMINISTRATOR):
            (order,) = reserved_orders("T-3\ti1\t2026-12-01\tRAM-001\t1")
            self.assertEqual(code(self, lambda: return_shipment({"company_id": COMPANY_A, "order_id": order, "operation_reference": "r"})), "order_state")
        for actor in (OWNER, VIEWER):
            with signed_in_as(actor):
                self.assertEqual(code(self, lambda: return_shipment({"company_id": COMPANY_A, "order_id": order, "operation_reference": "r"})), "permission_denied")
                self.assertEqual(code(self, lambda: return_history(COMPANY_A, order)), "permission_denied")

    def test_datev_reserves_postings_in_one_batch_and_records_a_fixture_reference(self):
        with signed_in_as(ADMINISTRATOR):
            _order, invoice = self.shipped("T-DATEV")
            invoice_name = invoice["invoice"]
            profile, period = self.datev_fixture([invoice_name])
            with patch.dict(frappe.conf, {"smartstock_datev": {COMPANY_A: profile}}):
                batch = create_batch(period)
                saved = download_batch(COMPANY_A, batch["batch_id"])
                raw = base64.b64decode(saved["file_base64"])
                self.assertEqual(hashlib.sha256(raw).hexdigest(), batch["file_sha256"])
                _, columns, *rows = csv.reader(io.StringIO(raw.decode("cp1252")), delimiter=";")
                self.assertEqual(columns, profile["columns"])
                self.assertEqual(len(rows), batch["row_count"])
                debtor = frappe.db.get_value("Sales Invoice", invoice_name, "debit_to")
                self.assertEqual({row[7] for row in rows}, {profile["accounts"][debtor]})
                self.assertEqual({row[10] for row in rows}, {invoice_name})
                debtor_total = sum(
                    Decimal(row[0].replace(",", ".")) * (1 if row[1] == "H" else -1)
                    for row in rows
                )
                self.assertEqual(debtor_total, Decimal(invoice["total"]))
                self.assertEqual(list_batches(COMPANY_A)["batches"][0]["status"], "prepared")
                self.assertEqual(code(self, lambda: create_batch(period)), "datev_empty")
                accepted = decide_batch({"company_id": COMPANY_A, "batch_id": batch["batch_id"], "status": "accepted", "reference": "FIXTURE-IMPORT"})
                self.assertEqual(accepted["status"], "accepted")
                self.assertEqual(download_batch(COMPANY_A, batch["batch_id"]), saved)
                order = get_invoice(COMPANY_A, _order)
                self.assertEqual(order["synchronization"]["external_reference"], "FIXTURE-IMPORT")


    def test_datev_readback_keeps_one_batch_and_the_exact_final_decision(self):
        with signed_in_as(ADMINISTRATOR):
            order_id, invoice = self.shipped("T-DATEV-READBACK")
            profile, period = self.datev_fixture([invoice["invoice"]])
            batch_type = "SmartStock DATEV Batch"
            posting_types = ("Sales Invoice", "Payment Entry", "GL Entry", "Stock Ledger Entry")

            def posting_counts():
                return {doctype: frappe.db.count(doctype) for doctype in posting_types}

            def audit_count(action, batch_id):
                return frappe.db.count(AUDIT, {"company": COMPANY_A, "target_user": batch_id, "action": action})

            counts = posting_counts()
            original_batch_count = frappe.db.count(batch_type, {"company": COMPANY_A})
            with patch.dict(frappe.conf, {"smartstock_datev": {COMPANY_A: profile},
                                         "smartstock_accounting_destination": None}):
                prepared = create_batch(period)
                batch_id = prepared["batch_id"]
                saved_file = download_batch(COMPANY_A, batch_id)
                self.assertEqual(prepared["status"], "prepared")
                self.assertIsNone(prepared["decision_reference"])
                self.assertEqual(list_batches(COMPANY_A)["batches"][0], prepared)
                self.assertEqual(audit_count("datev_batch_prepared", batch_id), 1)
                self.assertEqual(code(self, lambda: create_batch(period)), "datev_empty")

                # The app may miss this response; finding the batch requires only a read.
                decision = {"company_id": COMPANY_A, "batch_id": batch_id, "status": "accepted",
                            "reference": "FIXTURE-DATEV-READBACK"}
                accepted = decide_batch(decision)
                actual = next(row for row in list_batches(COMPANY_A)["batches"] if row["batch_id"] == batch_id)
                self.assertEqual(actual, accepted)
                self.assertEqual(actual, {**prepared, "status": "accepted", "decision_reference": decision["reference"]})
                self.assertEqual(decide_batch(decision), actual)
                conflict = {**decision, "reference": "UNCONFIRMED-SECOND-REFERENCE"}
                self.assertEqual(code(self, lambda: decide_batch(conflict)), "idempotency_conflict")
                self.assertEqual(list_batches(COMPANY_A)["batches"][0], actual)
                self.assertEqual(list_batches(COMPANY_A, batch_id), {"batches": [actual]})
                self.assertEqual(code(self, lambda: list_batches(COMPANY_A, str(uuid4()))), "datev_batch_not_found")
                self.assertEqual(audit_count("datev_batch_decided", batch_id), 1)
                self.assertEqual(download_batch(COMPANY_A, batch_id), saved_file)
                self.assertEqual(get_invoice(COMPANY_A, order_id)["synchronization"]["external_reference"],
                                 decision["reference"])
                self.assertEqual(frappe.db.count(batch_type, {"company": COMPANY_A}), original_batch_count + 1)
                self.assertEqual(posting_counts(), counts)


    def test_datev_exact_read_reaches_a_batch_older_than_the_recent_list(self):
        with signed_in_as(ADMINISTRATOR):
            batch_type = "SmartStock DATEV Batch"
            fixture_file = b"synthetic fixture only"
            fields = {"doctype": batch_type, "company": COMPANY_A,
                      "period_start": "2025-01-01", "period_end": "2025-01-31", "row_count": 1,
                      "documents": "[]", "file_base64": base64.b64encode(fixture_file).decode("ascii"),
                      "file_sha256": hashlib.sha256(fixture_file).hexdigest()}
            older = frappe.get_doc({**fields, "status": "accepted", "decision_reference": "DATEV-OLDER-FIXTURE"})
            older.insert(ignore_permissions=True)
            frappe.db.set_value(batch_type, older.name, "creation", "2025-02-01 09:00:00", update_modified=False)
            for _ in range(100):
                frappe.get_doc({**fields, "status": "prepared"}).insert(ignore_permissions=True)

            recent = list_batches(COMPANY_A)["batches"]
            self.assertEqual(len(recent), 100)
            self.assertNotIn(older.name, {row["batch_id"] for row in recent})
            read = list_batches(COMPANY_A, older.name)["batches"]
            self.assertEqual(read, [{"batch_id": older.name, "period_start": "2025-01-01",
                                    "period_end": "2025-01-31", "status": "accepted",
                                    "decision_reference": "DATEV-OLDER-FIXTURE", "row_count": 1,
                                    "file_sha256": fields["file_sha256"], "provider": "datev",
                                    "file_format": "csv", "summary": None}])
            self.assertEqual(list_batches(COMPANY_A)["batches"], recent)


SENT = []
FIXTURE_MODE_KEY = "smartstock_ci_accounting_mode"


def fixture_inspection_artifacts(company, order, voucher, source_invoice):
    """Return an explicit nonempty envelope even before the first inspection write."""
    site = frappe.local.site or ""
    if not site.startswith("fixture-") or not site.endswith("-a.smartstock.localhost"):
        raise ValueError("Use a disposable SmartStock fixture site.")

    def names(doctype, filters):
        return sorted(frappe.get_all(doctype, filters=filters, pluck="name"))

    return {
        "stock": names("Stock Entry", {"remarks": ["like", f"SmartStock inspection of return {voucher} [%"]}),
        "credits": names("Sales Invoice", {"is_return": 1, "return_against": source_invoice}),
        "audit": names(AUDIT, {"company": company, "membership": order, "action": "shipment_return_inspected"}),
    }


def set_fixture_accounting_mode(mode: str) -> None:
    """Set the browser fixture's mode in its database, not in a worker-local config cache."""
    site = frappe.local.site or ""
    if not site.startswith("fixture-") or not site.endswith("-a.smartstock.localhost"):
        raise ValueError("Use a disposable SmartStock fixture site.")
    if mode not in {"accept", "reject", "lose_ack"}:
        raise ValueError("Invalid synthetic accounting mode.")
    frappe.db.set_default(FIXTURE_MODE_KEY, mode)
    frappe.db.commit()


def synthetic(key, payload):
    """Synthetic destination: records postings by key and enforces the key like an idempotent API."""
    mode = frappe.conf.get("synthetic_mode")
    if mode is None:
        # Fresh per-call reads let Bench and browser workers see the same fixture state.
        mode = frappe.db.get_value("DefaultValue", {"parent": "__default", "defkey": FIXTURE_MODE_KEY}, "defvalue", cache=False)
    if mode == "reject":
        raise DeliveryRejected()
    if not any(k == key for k, _ in SENT):
        SENT.append((key, payload))
    if mode == "lose_ack":
        raise DeliveryUnknown()
    return f"EXT-{len(SENT)}"


class TestAccounting(IntegrationTestCase):
    def setUp(self):
        SENT.clear()
        # One outer session for the whole test; the connector's commits are switched off so the test data rolls back.
        session = signed_in_as(ADMINISTRATOR)
        session.__enter__()
        self.addCleanup(session.__exit__, None, None, None)
        patcher = patch("smartstock.accounting.commit", lambda: None)
        patcher.start()
        self.addCleanup(patcher.stop)
        frappe.conf.smartstock_accounting_destination = "smartstock.test_invoice.synthetic"
        frappe.conf.pop("synthetic_mode", None)
        synthetic.idempotent = True

    def tearDown(self):
        frappe.conf.pop("smartstock_accounting_destination", None)
        frappe.conf.pop("synthetic_mode", None)

    def issued(self, ref):
        _order, invoice = TestReturn("shipped").shipped(ref)
        (key,) = frappe.get_all("SmartStock Accounting Transfer", filters={"invoice": invoice["invoice"]}, pluck="name")
        return key

    def status(self, key):
        return frappe.db.get_value("SmartStock Accounting Transfer", key, ["status", "external_reference"], as_dict=True)

    def test_the_scan_delivers_a_pending_invoice_without_a_manual_retry_and_only_once(self):
        key = self.issued("ACC-1")
        self.assertEqual(self.status(key).status, "pending")
        self.assertEqual(scan()["delivered"] >= 1, True)
        self.assertEqual(self.status(key).status, "confirmed")
        self.assertEqual(scan()["delivered"], 0)
        self.assertEqual(deliver(key), "skipped")
        self.assertEqual([k for k, _ in SENT].count(key), 1)

    def test_rehearsal_target_does_not_send_or_queue_accounting_transfers(self):
        key, invoice = f"{COMPANY_A}:accounting-isolation-fixture", "ACCOUNTING-ISOLATION-FIXTURE"
        table = "SmartStock Accounting Transfer"
        self.addCleanup(frappe.db.delete, table, {"name": key})
        frappe.get_doc({
            "doctype": table, "company": COMPANY_A, "invoice": invoice,
            "destination": "default", "transfer_key": key, "status": "pending", "payload": "{}",
        }).insert(ignore_permissions=True)
        with patch.dict(frappe.conf, {"smartstock_migration_target": True}):
            with patch.object(frappe, "get_attr") as get_attr, patch.object(frappe, "enqueue") as enqueue:
                enqueue_after_commit(key)
                self.assertEqual(deliver(key), "not_configured")
                self.assertEqual(scan(), {"delivered": 0, "pending": 0})
            get_attr.assert_not_called()
            enqueue.assert_not_called()
            request = {"company_id": COMPANY_A, "invoice": invoice, "operation_reference": "fixture"}
            self.assertEqual(code(self, lambda: retry_transfer(request)), "transfer_rehearsal_disabled")
        self.assertEqual(self.status(key).status, "pending")
        self.assertEqual(SENT, [])

    def test_a_claimed_transfer_is_skipped_by_a_second_job(self):
        key = self.issued("ACC-2")
        frappe.db.set_value("SmartStock Accounting Transfer", key, "status", "in_flight")
        self.assertEqual(deliver(key), "skipped")
        self.assertEqual(SENT, [])

    def test_a_lost_acknowledgement_is_retried_with_the_same_key_on_an_idempotent_destination(self):
        key = self.issued("ACC-3")
        frappe.conf.synthetic_mode = "lose_ack"
        self.assertEqual(deliver(key), "pending")
        self.assertNotIn("last_failure_code", transfer_state(key))
        frappe.conf.pop("synthetic_mode")
        self.assertEqual(deliver(key), "confirmed")
        self.assertEqual([k for k, _ in SENT].count(key), 1)

    def test_a_lost_acknowledgement_needs_reconciliation_without_idempotency_and_finance_settles_it(self):
        synthetic.idempotent = False
        key = self.issued("ACC-4")
        frappe.conf.synthetic_mode = "lose_ack"
        self.assertEqual(deliver(key), "needs_reconciliation")
        frappe.conf.pop("synthetic_mode")
        self.assertEqual(deliver(key), "skipped")
        invoice = frappe.db.get_value("SmartStock Accounting Transfer", key, "invoice")
        with self.assertRaises(Exception):
            retry_transfer({"company_id": COMPANY_A, "invoice": invoice, "operation_reference": "r"})
        done = retry_transfer({"company_id": COMPANY_A, "invoice": invoice, "operation_reference": "r", "earlier_posting": "posted", "external_reference": "EXT-OLD"})
        self.assertEqual((done["status"], done["external_reference"]), ("confirmed", "EXT-OLD"))

    def test_fixture_destination_reads_the_current_database_mode(self):
        key = self.issued("ACC-MODE")
        try:
            frappe.db.set_default(FIXTURE_MODE_KEY, "reject")
            self.assertEqual(deliver(key), "pending")
            self.assertEqual(SENT, [])
            frappe.db.set_default(FIXTURE_MODE_KEY, "accept")
            self.assertEqual(deliver(key), "confirmed")
            self.assertEqual([k for k, _ in SENT].count(key), 1)
        finally:
            frappe.db.set_default(FIXTURE_MODE_KEY, "accept")

    def test_a_rejected_delivery_reports_failure_until_authorized_retry_succeeds(self):
        key = self.issued("ACC-5")
        frappe.conf.synthetic_mode = "reject"
        self.assertEqual(deliver(key), "pending")
        self.assertEqual(transfer_state(key)["last_failure_code"], "destination_rejected")
        invoice = frappe.db.get_value("SmartStock Accounting Transfer", key, "invoice")
        with acting_as(OWNER):
            with self.assertRaises(Exception):
                retry_transfer({"company_id": COMPANY_A, "invoice": invoice, "operation_reference": "r"})

        request = {"company_id": COMPANY_A, "invoice": invoice, "operation_reference": "retry-rejected"}
        self.assertEqual(retry_transfer(request)["last_failure_code"], "destination_rejected")
        frappe.conf.pop("synthetic_mode")
        result = retry_transfer({**request, "operation_reference": "retry-corrected"})
        self.assertEqual(result["status"], "confirmed")
        self.assertNotIn("last_failure_code", result)
        self.assertNotIn("last_failure_code", transfer_state(key))

    def test_an_abandoned_claim_is_settled_by_the_scan(self):
        key = self.issued("ACC-6")
        frappe.db.set_value("SmartStock Accounting Transfer", key, {"status": "in_flight", "modified": "2020-01-01 00:00:00"}, update_modified=False)
        scan()
        self.assertEqual(self.status(key).status, "confirmed")
