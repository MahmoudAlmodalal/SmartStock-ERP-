from unittest.mock import patch
from dataclasses import replace
from decimal import Decimal
from uuid import uuid4

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import get_datetime

from smartstock.access import AccessError
from smartstock.catalog import create_product
from smartstock.fixture_data import ADMINISTRATOR, BOTH_RECEIVER, COMPANY_A, LOCATION_A1_A01, LOCATION_A1_B03, PRODUCT_B, WAREHOUSE_A1
from smartstock.inventory_trace import trace
from smartstock.invoice import inspect_return, issue_invoice, print_invoice, return_history, return_shipment, returnable_items
from smartstock.orders import confirm_order, list_orders
from smartstock.picking import confirm_pick, dispatch_order, get_pick_list
from smartstock.receipts import post_receipt
from smartstock.stock_reads import list_products
from smartstock.test_invitations import acting_as
from smartstock.test_orders import code, run
from smartstock.test_receiving import signed_in_as


class TestInventoryTrace(IntegrationTestCase):
    def test_serial_opening_reconciliation_reads_exact_synthetic_ledger_evidence(self):
        from smartstock.serialized_opening_rehearsal import SerialOpeningRow, compare_serial_opening

        with signed_in_as(ADMINISTRATOR):
            frappe.db.set_single_value("Stock Settings", "enable_serial_and_batch_no_for_item", 1)
            product_id = create_product({"company_id": COMPANY_A, "sku": "OPENING-SERIAL-FIXTURE",
                                         "name": "Opening reconciliation test item", "tracking": "serial",
                                         "unit_code": "pcs", "approved_rate": "10.00"})["product_id"]
            manifest = [
                SerialOpeningRow(COMPANY_A, product_id, LOCATION_A1_A01, "OPENING-FIXTURE-01", "EUR", Decimal("10")),
                SerialOpeningRow(COMPANY_A, product_id, LOCATION_A1_B03, "OPENING-FIXTURE-02", "EUR", Decimal("10")),
            ]
            observed = []
            with acting_as(BOTH_RECEIVER):
                for row in manifest:
                    status, receipt = post_receipt({
                        "company_id": COMPANY_A, "product_id": product_id, "warehouse_id": WAREHOUSE_A1,
                        "location_id": row.location_id, "operation_ref": str(uuid4()), "quantity": "1",
                        "expected_unit_code": "pcs", "serial_numbers": [row.serial],
                    })
                    self.assertEqual(status, 201)
                    ledger = frappe.db.get_value("Stock Ledger Entry", receipt["movement_id"],
                                                 ["company", "item_code", "warehouse", "serial_and_batch_bundle",
                                                  "actual_qty", "stock_value_difference", "is_cancelled"], as_dict=True)
                    self.assertEqual((ledger.actual_qty, ledger.is_cancelled), (1, 0))
                    self.assertTrue(ledger.serial_and_batch_bundle)
                    identity, = frappe.get_all("Serial and Batch Entry", filters={"parent": ledger.serial_and_batch_bundle,
                                                                                "parenttype": "Serial and Batch Bundle"},
                                               fields=["serial_no", "qty", "batch_no"])
                    self.assertEqual((identity.qty, bool(identity.batch_no)), (1, False))
                    company_id = frappe.db.get_value("SmartStock Company", {"company": ledger.company}, "name")
                    product_key = frappe.db.get_value("SmartStock Company Product",
                                                      {"company": company_id, "item": ledger.item_code}, "name")
                    location_id = frappe.db.get_value("SmartStock Location",
                                                       {"warehouse": WAREHOUSE_A1, "erpnext_warehouse": ledger.warehouse}, "name")
                    currency = frappe.db.get_value("Company", ledger.company, "default_currency")
                    observed.append(SerialOpeningRow(company_id, product_key, location_id, identity.serial_no, currency,
                                                      Decimal(str(ledger.stock_value_difference))))
            baseline = frappe.db.count("Stock Ledger Entry")
            self.assertTrue(compare_serial_opening(manifest, observed)["match"])
            first, second = observed
            swapped = [replace(first, location_id=second.location_id), replace(second, location_id=first.location_id)]
            result = compare_serial_opening(manifest, swapped)
            self.assertFalse(result["match"])
            self.assertEqual(result["issues"]["shelf_changed"], 2)
            self.assertEqual(frappe.db.count("Stock Ledger Entry"), baseline)

    def test_batch_opening_reconciliation_reads_native_shelf_allocations_and_expiry(self):
        from datetime import date

        from smartstock.batch_opening_rehearsal import BatchOpeningRow, compare_batch_opening
        from smartstock.receipt_rules import batch_name

        with signed_in_as(ADMINISTRATOR):
            frappe.db.set_single_value("Stock Settings", "enable_serial_and_batch_no_for_item", 1)
            product_id = create_product({"company_id": COMPANY_A, "sku": "OPENING-BATCH-FIXTURE",
                                         "name": "Opening batch reconciliation fixture", "tracking": "batch",
                                         "unit_code": "pcs", "approved_rate": "10.00"})["product_id"]
            batch = "OPENING-TEST-LOT"
            expiry = date(2099, 1, 31)
            manifest = [
                BatchOpeningRow(COMPANY_A, product_id, LOCATION_A1_A01, batch, expiry, 2, "EUR", Decimal("10")),
                BatchOpeningRow(COMPANY_A, product_id, LOCATION_A1_B03, batch, expiry, 3, "EUR", Decimal("10")),
            ]
            movements = []
            with acting_as(BOTH_RECEIVER):
                for row in manifest:
                    status, receipt = post_receipt({
                        "company_id": COMPANY_A, "product_id": product_id, "warehouse_id": WAREHOUSE_A1,
                        "location_id": row.location_id, "operation_ref": str(uuid4()), "quantity": str(row.quantity),
                        "expected_unit_code": "pcs", "batch_number": batch,
                    })
                    self.assertEqual(status, 201)
                    movements.append(receipt["movement_id"])
            item = frappe.db.get_value("SmartStock Company Product", product_id, "item")
            frappe.db.set_value("Batch", batch_name(item, batch), "expiry_date", expiry)
            observed = []
            for movement in movements:
                ledger = frappe.db.get_value("Stock Ledger Entry", movement,
                                             ["company", "item_code", "warehouse", "serial_and_batch_bundle",
                                              "actual_qty", "stock_value_difference", "is_cancelled"], as_dict=True)
                self.assertEqual(ledger.is_cancelled, 0)
                self.assertTrue(ledger.serial_and_batch_bundle)
                entry, = frappe.get_all("Serial and Batch Entry",
                                        filters={"parent": ledger.serial_and_batch_bundle, "parenttype": "Serial and Batch Bundle"},
                                        fields=["batch_no", "serial_no", "qty"])
                self.assertEqual((entry.batch_no, bool(entry.serial_no), entry.qty),
                                 (batch_name(ledger.item_code, batch), False, ledger.actual_qty))
                company_id = frappe.db.get_value("SmartStock Company", {"company": ledger.company}, "name")
                product_key = frappe.db.get_value("SmartStock Company Product",
                                                  {"company": company_id, "item": ledger.item_code}, "name")
                location_id = frappe.db.get_value("SmartStock Location",
                                                   {"warehouse": WAREHOUSE_A1, "erpnext_warehouse": ledger.warehouse}, "name")
                currency = frappe.db.get_value("Company", ledger.company, "default_currency")
                unit_value = Decimal(str(ledger.stock_value_difference)) / int(ledger.actual_qty)
                native_expiry = frappe.db.get_value("Batch", entry.batch_no, "expiry_date")
                observed.append(BatchOpeningRow(company_id, product_key, location_id,
                                                entry.batch_no.removeprefix(batch_name(ledger.item_code, "")),
                                                date.fromisoformat(str(native_expiry)), int(entry.qty), currency, unit_value))
            baseline = frappe.db.count("Stock Ledger Entry")
            self.assertTrue(compare_batch_opening(manifest, observed)["match"])
            first, second = observed
            swapped = [replace(first, quantity=second.quantity), replace(second, quantity=first.quantity)]
            self.assertEqual(compare_batch_opening(manifest, swapped)["issues"]["quantity_changed"], 2)
            missing_expiry = compare_batch_opening(manifest, [first, replace(second, expiry=None)])
            self.assertFalse(missing_expiry["match"])
            self.assertEqual(missing_expiry["issues"]["expiry_changed"], 1)
            self.assertEqual(frappe.db.count("Stock Ledger Entry"), baseline)

    def test_combined_opening_reconciliation_requires_exact_native_serial_to_batch_link(self):
        from datetime import date

        from smartstock.combined_opening_rehearsal import CombinedOpeningRow, compare_combined_opening
        from smartstock.receipt_rules import batch_name

        with signed_in_as(ADMINISTRATOR):
            frappe.db.set_single_value("Stock Settings", "enable_serial_and_batch_no_for_item", 1)
            product_id = create_product({"company_id": COMPANY_A, "sku": "OPENING-COMBINED-FIXTURE",
                                         "name": "Synthetic combined tracking fixture", "tracking": "serial_batch",
                                         "unit_code": "pcs", "approved_rate": "10.00"})["product_id"]
            expiry = date(2099, 1, 31)
            manifest = [
                CombinedOpeningRow(COMPANY_A, product_id, LOCATION_A1_A01, serial, "EUR", Decimal("10"), batch, expiry)
                for serial, batch in (("FIXTURE-LINK-01", "FIXTURE-LOT-01"), ("FIXTURE-LINK-02", "FIXTURE-LOT-02"))
            ]
            observed = []
            with acting_as(BOTH_RECEIVER):
                for row in manifest:
                    status, receipt = post_receipt({
                        "company_id": COMPANY_A, "product_id": product_id, "warehouse_id": WAREHOUSE_A1,
                        "location_id": row.location_id, "operation_ref": str(uuid4()), "quantity": "1",
                        "expected_unit_code": "pcs", "serial_numbers": [row.serial], "batch_number": row.batch,
                    })
                    self.assertEqual(status, 201)
                    ledger = frappe.db.get_value("Stock Ledger Entry", receipt["movement_id"],
                                                 ["company", "item_code", "warehouse", "serial_and_batch_bundle",
                                                  "actual_qty", "stock_value_difference", "is_cancelled"], as_dict=True)
                    self.assertEqual((ledger.actual_qty, ledger.is_cancelled), (1, 0))
                    self.assertTrue(ledger.serial_and_batch_bundle)
                    identity, = frappe.get_all("Serial and Batch Entry",
                                               filters={"parent": ledger.serial_and_batch_bundle,
                                                        "parenttype": "Serial and Batch Bundle"},
                                               fields=["serial_no", "batch_no", "qty"])
                    self.assertEqual(identity.qty, 1)
                    self.assertTrue(identity.serial_no and identity.batch_no)
                    company_id = frappe.db.get_value("SmartStock Company", {"company": ledger.company}, "name")
                    product_key = frappe.db.get_value("SmartStock Company Product",
                                                      {"company": company_id, "item": ledger.item_code}, "name")
                    location_id = frappe.db.get_value("SmartStock Location",
                                                       {"warehouse": WAREHOUSE_A1, "erpnext_warehouse": ledger.warehouse}, "name")
                    currency = frappe.db.get_value("Company", ledger.company, "default_currency")
                    frappe.db.set_value("Batch", identity.batch_no, "expiry_date", expiry)
                    observed_expiry = date.fromisoformat(str(frappe.db.get_value("Batch", identity.batch_no, "expiry_date")))
                    observed.append(CombinedOpeningRow(company_id, product_key, location_id, identity.serial_no,
                                                        currency, Decimal(str(ledger.stock_value_difference)),
                                                        identity.batch_no.removeprefix(batch_name(ledger.item_code, "")), observed_expiry))
            baseline = frappe.db.count("Stock Ledger Entry")
            self.assertTrue(compare_combined_opening(manifest, observed)["match"])
            first, second = observed
            result = compare_combined_opening(manifest, [replace(first, batch=second.batch), replace(second, batch=first.batch)])
            self.assertFalse(result["match"])
            self.assertEqual(result["issues"]["assigned_batch_changed"], 2)
            self.assertEqual(frappe.db.count("Stock Ledger Entry"), baseline)

    def test_trace_same_printed_lot_on_two_products_keeps_native_movements_separate(self):
        from smartstock.receipt_rules import batch_name

        with signed_in_as(ADMINISTRATOR):
            frappe.db.set_single_value("Stock Settings", "enable_serial_and_batch_no_for_item", 1)
            lot = "COMMON-FIXTURE-LOT"
            receipts = []
            for suffix in ("A", "B"):
                serial = f"TRACE-SAME-LOT-{suffix}"
                product_id = create_product({"company_id": COMPANY_A, "sku": f"TRACE-SAME-LOT-{suffix}",
                                             "name": "Synthetic reused supplier lot label", "tracking": "serial_batch",
                                             "unit_code": "pcs", "approved_rate": "10.00"})["product_id"]
                with acting_as(BOTH_RECEIVER):
                    status, receipt = post_receipt({
                        "company_id": COMPANY_A, "product_id": product_id, "warehouse_id": WAREHOUSE_A1,
                        "location_id": LOCATION_A1_A01, "operation_ref": str(uuid4()), "quantity": "1",
                        "expected_unit_code": "pcs", "serial_numbers": [serial], "batch_number": lot,
                    })
                self.assertEqual(status, 201)
                item = frappe.db.get_value("SmartStock Company Product", product_id, "item")
                receipts.append((product_id, serial, batch_name(item, lot), receipt["movement_id"]))
            self.assertNotEqual(receipts[0][2], receipts[1][2])
            baseline = frappe.db.count("Stock Ledger Entry")
            for own, other in (receipts, receipts[::-1]):
                product_id, serial, native_batch, movement = own
                for kind, identity in (("serial", serial), ("batch", lot), ("batch", native_batch)):
                    result = trace(COMPANY_A, product_id, kind, identity)
                    self.assertEqual((result["product_id"], result["kind"], result["identifier"]), (product_id, kind, identity))
                    self.assertEqual([(row["movement_id"], row["quantity"]) for row in result["movements"]], [(movement, "1")])
                self.assertEqual(trace(COMPANY_A, product_id, "serial", other[1])["movements"], [])
                self.assertEqual(trace(COMPANY_A, product_id, "batch", other[2])["movements"], [])
            self.assertEqual(frappe.db.count("Stock Ledger Entry"), baseline)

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
                for bad in (["ONE"], ["ONE", "one"]):
                    self.assertEqual(code(self, lambda: post_receipt({**request, "operation_ref": str(uuid4()), "serial_numbers": bad})), "validation_error")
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
            self.assertEqual(code(self, lambda: confirm_pick(shipment)), "validation_error")
            ready = confirm_pick({**shipment, "picked": [{**collected, "serial_numbers": ["TEST-SERIAL-B"]}]})
            self.assertEqual(ready["lines"][0]["serial_numbers"], ["TEST-SERIAL-B"])
            delivery = dispatch_order(shipment)["delivery_note"]
            native_order = frappe.db.get_value("Delivery Note Item", {"parent": delivery}, "against_sales_order")
            reservation = frappe.db.get_value("Stock Reservation Entry", {"voucher_no": native_order, "docstatus": 1})
            staged = frappe.get_doc("Stock Reservation Entry", reservation)
            self.assertEqual((staged.reservation_based_on, staged.delivered_qty, staged.sb_entries[0].delivered_qty),
                             ("Serial and Batch", 1, 1), staged.as_dict())
            issued = issue_invoice({**shipment, "operation_reference": "tracked-sale"})
            from smartstock.warranty import lookup
            from smartstock.picking import print_delivery_note
            self.assertIn("TEST-SERIAL-B", print_delivery_note(**shipment)["html"])
            self.assertEqual(lookup(COMPANY_A, "TEST-SERIAL-B")["sales"][0].name, issued["invoice"])
            invoice = issued["invoice"]
            self.assertEqual(issued["lines"][0]["batch_numbers"], ["TEST-LOT-1"])
            serial_number, = issued["lines"][0]["serial_numbers"]
            self.assertEqual(serial_number, "TEST-SERIAL-B")
            self.assertIn(serial_number, print_invoice(COMPANY_A, order["order_id"])["html"])
            shipped = [row for row in trace(COMPANY_A, product["product_id"], "batch", "TEST-LOT-1")["movements"]
                       if row["voucher_type"] == "Delivery Note"]
            self.assertEqual([(row["voucher_no"], row["quantity"], row["invoices"]) for row in shipped], [(delivery, "-1", [invoice])])
            self.assertEqual(returnable_items(**shipment)["lines"][0]["serial_numbers"], ["TEST-SERIAL-B"])
            before_return = trace(COMPANY_A, product["product_id"], "serial", serial_number)["movements"]
            self.assertGreaterEqual(len(before_return), 2)
            first_before_return = trace(COMPANY_A, product["product_id"], "serial", serial_number, page=1, page_size=1)
            boundary = first_before_return["next_after_movement"]
            self.assertEqual(first_before_return["movements"][0]["voucher_no"], delivery)
            self.assertEqual(boundary, first_before_return["movements"][0]["movement_id"])
            continuation = trace(COMPANY_A, product["product_id"], "serial", serial_number,
                                 page=2, page_size=1, after_movement=boundary)
            self.assertEqual(continuation["movements"], before_return[1:2])
            self.assertEqual(continuation["has_more"], len(before_return) > 2)
            self.assertEqual(continuation["next_after_movement"],
                             before_return[1]["movement_id"] if len(before_return) > 2 else None)
            self.assertEqual(code(self, lambda: trace(COMPANY_A, product["product_id"], "serial", "TEST-SERIAL-A",
                                                     page=2, page_size=1, after_movement=boundary)), "validation_error")
            return_shipment({**shipment, "operation_reference": "tracked-return"})
            self.assertEqual(frappe.get_doc("Stock Reservation Entry", reservation).sb_entries[0].delivered_qty, 1)
            returned = inspect_return({**shipment, "operation_reference": "tracked-inspection", "disposition": "restock",
                                       "location_id": LOCATION_A1_A01})
            self.assertEqual(returned["credit_total"], "-10.0")
            self.assertTrue(lookup(COMPANY_A, serial_number)["returns"])
            movements = trace(COMPANY_A, product["product_id"], "serial", serial_number)["movements"]
            self.assertEqual(sum(int(m["quantity"]) for m in movements), 1)
            self.assertEqual(movements[0]["voucher_no"], returned["stock_entry"])
            retried = trace(COMPANY_A, product["product_id"], "serial", serial_number,
                            page=2, page_size=1, after_movement=boundary)
            self.assertEqual(retried["movements"], continuation["movements"])
            self.assertEqual(retried["has_more"], continuation["has_more"])
            # ERPNext can create multiple native rows during the return. Compare the
            # ordinary offset against the actual refreshed ledger, not a guessed row count.
            refreshed_offset = trace(COMPANY_A, product["product_id"], "serial", serial_number,
                                     page=2, page_size=1)["movements"]
            self.assertEqual(refreshed_offset, movements[1:2])
            self.assertNotEqual(refreshed_offset, retried["movements"])

            # Exercise paging with native receipt, dispatch and return movements,
            # not just page-shaped mock results. Retrying a read must be stable.
            self.assertGreaterEqual(len(movements), 3)
            ledger_count = frappe.db.count("Stock Ledger Entry")
            paged = []
            for index in range(1, len(movements) + 1):
                page = trace(COMPANY_A, product["product_id"], "serial", serial_number, page=index, page_size=1)
                self.assertEqual(page["page"], index)
                self.assertEqual(page["has_more"], index < len(movements))
                self.assertEqual(len(page["movements"]), 1)
                paged.extend(page["movements"])
                if index == 2:
                    self.assertEqual(trace(COMPANY_A, product["product_id"], "serial", serial_number,
                                           page=index, page_size=1), page)
            self.assertEqual(paged, movements)
            for movement in paged:
                native_time = frappe.db.get_value("Stock Ledger Entry", movement["movement_id"], "posting_datetime")
                self.assertEqual(movement["posting_datetime"], get_datetime(native_time).strftime("%Y-%m-%dT%H:%M:%S"))
            self.assertEqual(len({row["movement_id"] for row in paged}), len(movements))
            past_end = trace(COMPANY_A, product["product_id"], "serial", serial_number,
                             page=len(movements) + 1, page_size=1)
            self.assertEqual(past_end["movements"], [])
            self.assertFalse(past_end["has_more"])
            self.assertEqual(frappe.db.count("Stock Ledger Entry"), ledger_count)

            # Catalog history stays reachable even after the company product is archived.
            frappe.db.set_value("SmartStock Company Product", product["product_id"], "active", 0)
            try:
                archived, = list_products(COMPANY_A, search=product["sku"])["products"]
                self.assertFalse(archived["active"])
                self.assertEqual(archived["tracking"], "serial_batch")
                self.assertEqual(list_products(COMPANY_A, search=product["sku"], active=1)["products"], [])
                self.assertEqual(trace(COMPANY_A, archived["product_id"], "serial", serial_number)["movements"], movements)
            finally:
                frappe.db.set_value("SmartStock Company Product", product["product_id"], "active", 1)

    def test_uninvoiced_one_of_two_serial_return_currently_stays_blocked_without_writes(self):
        """Characterize the current guard; #47 still needs a Warehouse-to-Finance path."""
        with signed_in_as(ADMINISTRATOR):
            for setting in ("enable_serial_and_batch_no_for_item", "enable_stock_reservation",
                            "auto_create_serial_and_batch_bundle_for_outward"):
                frappe.db.set_single_value("Stock Settings", setting, 1)
            sku, reference = "PREBILL-SSD", "PREBILL-RETURN-ONE-OF-TWO"
            serials = ["PREBILL-SSD-A", "PREBILL-SSD-B"]
            product = create_product({"company_id": COMPANY_A, "sku": sku, "name": "Synthetic serial SSD",
                                      "tracking": "serial", "unit_code": "pcs", "approved_rate": "10.00"})
            product_id = product["product_id"]
            item_code = frappe.db.get_value("SmartStock Company Product", product_id, "item")
            with acting_as(BOTH_RECEIVER):
                status, _receipt = post_receipt({
                    "company_id": COMPANY_A, "product_id": product_id, "warehouse_id": WAREHOUSE_A1,
                    "location_id": LOCATION_A1_A01, "operation_ref": str(uuid4()), "quantity": "2",
                    "expected_unit_code": "pcs", "serial_numbers": serials,
                })
                self.assertEqual(status, 201)

            run(f"{reference}\ti1\t2026-12-01\t{sku}\t2")
            order, = [row for row in list_orders(COMPANY_A)["orders"] if row["external_order_id"] == reference]
            scope = {"company_id": COMPANY_A, "order_id": order["order_id"]}
            confirm_order(scope)
            row, = get_pick_list(**scope)["lines"]
            self.assertEqual(row["quantity"], 2)
            confirm_pick({**scope, "picked": [{
                "location_id": row["location_id"], "sku": sku, "quantity": 2, "serial_numbers": serials,
            }]})
            dispatch = dispatch_order(scope)
            self.assertEqual(dispatch["status"], "dispatched")
            delivery = dispatch["delivery_note"]
            before = {serial: trace(COMPANY_A, product_id, "serial", serial)["movements"] for serial in serials}
            for movements in before.values():
                self.assertEqual([(row["voucher_no"], row["quantity"]) for row in movements
                                  if row["voucher_type"] == "Delivery Note"], [(delivery, "-1")])
            tracked_tables = ("Stock Ledger Entry", "Delivery Note", "Sales Invoice", "Payment Entry",
                              "SmartStock Shipment Return")
            counts_before = {table: frappe.db.count(table) for table in tracked_tables}
            request = {**scope, "operation_reference": "prebill-ssd-one",
                       "lines": [{"item_code": item_code, "quantity": 1, "serial_numbers": serials[:1]}]}

            for attempt in (lambda: returnable_items(**scope),
                            lambda: return_shipment(request), lambda: return_shipment(request)):
                with self.assertRaisesRegex(AccessError, "Issue the shipment invoice") as rejected:
                    attempt()
                self.assertEqual((rejected.exception.code, rejected.exception.status), ("order_state", 409))

            self.assertEqual(return_history(**scope)["returns"], [])
            self.assertEqual({table: frappe.db.count(table) for table in tracked_tables}, counts_before)
            self.assertEqual({serial: trace(COMPANY_A, product_id, "serial", serial)["movements"]
                              for serial in serials}, before)
            after, = [row for row in list_orders(COMPANY_A)["orders"] if row["order_id"] == scope["order_id"]]
            self.assertEqual(after["status"], "dispatched")
            self.assertFalse(after.get("sales_invoice"))
            self.assertFalse(after.get("delivery_return"))
            self.assertFalse(after.get("credit_note"))

    def test_partial_return_uses_exact_original_serials_and_lots(self):
        with signed_in_as(ADMINISTRATOR):
            for setting in ("enable_serial_and_batch_no_for_item", "enable_stock_reservation", "auto_create_serial_and_batch_bundle_for_outward"):
                frappe.db.set_single_value("Stock Settings", setting, 1)

            def receive(sku, mode, receipts):
                product = create_product({"company_id": COMPANY_A, "sku": sku, "name": sku, "tracking": mode,
                                          "unit_code": "pcs", "approved_rate": "10.00"})
                with acting_as(BOTH_RECEIVER):
                    for quantity, fields in receipts:
                        post_receipt({"company_id": COMPANY_A, "product_id": product["product_id"], "warehouse_id": WAREHOUSE_A1,
                                      "location_id": LOCATION_A1_A01, "operation_ref": str(uuid4()), "quantity": str(quantity),
                                      "expected_unit_code": "pcs", **fields})
                return product["product_id"]

            serial_product = receive("TRACE-SERIAL", "serial_batch", [
                (1, {"serial_numbers": ["RETURN-A"], "batch_number": "SERIAL-LOT-A"}),
                (1, {"serial_numbers": ["RETURN-B"], "batch_number": "SERIAL-LOT-B"}),
            ])
            lot_product = receive("TRACE-LOT", "batch", [(2, {"batch_number": "LOT-A"}), (1, {"batch_number": "LOT-B"})])
            run("TRACKED-PARTIAL\ti1\t2026-12-01\tTRACE-SERIAL\t2", "TRACKED-PARTIAL\ti2\t2026-12-01\tTRACE-LOT\t3")
            order, = list_orders(COMPANY_A)["orders"]
            shipment = {"company_id": COMPANY_A, "order_id": order["order_id"]}
            confirm_order(shipment)
            picked = []
            for line in get_pick_list(**shipment)["lines"]:
                fields = {"serial_numbers": ["RETURN-A", "RETURN-B"]} if line["sku"] == "TRACE-SERIAL" else {}
                picked.append({"location_id": line["location_id"], "sku": line["sku"], "quantity": line["quantity"], **fields})
            confirm_pick({**shipment, "picked": picked})
            dispatch_order(shipment)
            issue_invoice({**shipment, "operation_reference": "partial-tracked-sale"})

            choices = {line["sku"]: line for line in returnable_items(**shipment)["lines"]}
            serial_item, lot_item = (choices[sku]["item_code"] for sku in ("TRACE-SERIAL", "TRACE-LOT"))
            before_conflict = frappe.db.count("Stock Ledger Entry")
            reflected = {serial_item: {"kind": "serial", "serial_numbers": {"RETURN-A"}}}
            with patch("smartstock.shipment_returns.return_identities.grouped", return_value=reflected):
                self.assertEqual(code(self, lambda: returnable_items(**shipment)), "return_quantity_conflict")
                self.assertEqual(code(self, lambda: return_shipment({**shipment, "operation_reference": "missing-trace", "lines": [
                    {"item_code": serial_item, "quantity": 1, "serial_numbers": ["RETURN-A"]},
                ]})), "return_quantity_conflict")
            self.assertEqual(frappe.db.count("Stock Ledger Entry"), before_conflict)
            lot_b = next(lot["batch_id"] for lot in choices["TRACE-LOT"]["batches"] if lot["batch_number"] == "LOT-B")
            base = {**shipment, "operation_reference": "partial-tracked-1"}
            self.assertEqual(code(self, lambda: return_shipment({**base, "lines": [{"item_code": serial_item, "quantity": 1}]})),
                             "validation_error")
            self.assertEqual(code(self, lambda: return_shipment({**base, "lines": [
                {"item_code": serial_item, "quantity": 1, "serial_numbers": ["UNSHIPPED"]},
            ]})), "validation_error")
            self.assertEqual(code(self, lambda: return_shipment({**base, "lines": [
                {"item_code": lot_item, "quantity": 2, "batches": {lot_b: 2}},
            ]})), "validation_error")
            selection = [{"item_code": serial_item, "quantity": 1, "serial_numbers": ["RETURN-B"]},
                         {"item_code": lot_item, "quantity": 1, "batches": {lot_b: 1}}]
            receipt = return_shipment({**base, "lines": selection})
            self.assertEqual(return_shipment({**base, "lines": selection})["return_id"], receipt["return_id"])
            history, = return_history(**shipment)["returns"]
            returned_lines = {line["sku"]: line for line in history["lines"]}
            self.assertEqual(returned_lines["TRACE-SERIAL"]["serial_numbers"], ["RETURN-B"])
            self.assertEqual(returned_lines["TRACE-SERIAL"]["batch_numbers"], ["SERIAL-LOT-B"])
            self.assertEqual(returned_lines["TRACE-LOT"]["batch_numbers"], ["LOT-B"])
            accepted = inspect_return({**shipment, "operation_reference": "inspection", "return_id": receipt["return_id"],
                                       "disposition": "restock", "location_id": LOCATION_A1_A01})
            self.assertEqual((accepted["status"], accepted["credit_total"]), ("partially_returned", "-20.0"))
            self.assertIn("Quarantine", trace(COMPANY_A, serial_product, "serial", "RETURN-B")["movements"][1]["warehouse"])
            self.assertTrue(any(row["voucher_no"] == receipt["delivery_return"]
                                for row in trace(COMPANY_A, lot_product, "batch", "LOT-B")["movements"]))
            rest = {line["sku"]: line for line in returnable_items(**shipment)["lines"]}
            self.assertEqual(rest["TRACE-SERIAL"]["serial_numbers"], ["RETURN-A"])
            self.assertEqual([lot["batch_number"] for lot in rest["TRACE-LOT"]["batches"]], ["LOT-A"])
            self.assertEqual(code(self, lambda: return_shipment({**shipment, "operation_reference": "duplicate-serial", "lines": [
                {"item_code": serial_item, "quantity": 1, "serial_numbers": ["RETURN-B"]},
            ]})), "validation_error")
            received_remaining = return_shipment({**shipment, "operation_reference": "remaining"})
            completed = inspect_return({**shipment, "operation_reference": "last-inspection", "return_id": received_remaining["return_id"],
                                        "disposition": "scrap"})
            self.assertEqual((completed["status"], completed["credit_total"]), ("returned", "-30.0"))
