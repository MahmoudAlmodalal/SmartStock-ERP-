from base64 import b64decode
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

import frappe
from frappe.tests import IntegrationTestCase

from smartstock import customer_portal, inventory_trace, repair_component_checks, repair_replacements, repairs, test_invoice
from smartstock.catalog import PRODUCT, create_product
from smartstock.datev import create_batch
from smartstock.fixture_data import ADMINISTRATOR, BOTH_RECEIVER, COMPANY_A, COMPANY_B, LOCATION_A1_A01, LOCATION_A1_B03, PRODUCT_A, PRODUCT_B, SINGLE_RECEIVER, VIEWER, WAREHOUSE_A1
from smartstock.operations_report import summary
from smartstock.orders import _as_erpnext
from smartstock.quotes import create_customer
from smartstock.receipt_rules import page_window
from smartstock.receipts import post_receipt
from smartstock.test_invitations import acting_as
from smartstock.test_orders import balance, code, put_stock
from smartstock.test_picking import reserved_orders
from smartstock.test_receiving import signed_in_as


class TestRepairs(IntegrationTestCase):
    def test_device_custody_parts_labor_and_service_invoice_are_independent(self):
        # Exercise compatibility with existing repair records before opting in to approval policy.
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, {"smartstock_repairs": {}}):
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
            self.assertIsNone(detail["invoice_summary"])
            self.assertEqual((detail["parts_cost"], detail["labor_cost"]), ("10.00", "45.00"))
            self.assertEqual(len(detail["activities"]), 2)
            part_history = next(row for row in detail["activities"] if row["kind"] == "parts")
            self.assertEqual((part_history["sku"], part_history["quantity"], part_history["stock_entry"]),
                             ("RAM-001", 1, issued["stock_entry"]))
            self.assertEqual(part_history["stock_issue_state"], "posted")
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
            with patch.dict(frappe.conf, {"smartstock_repairs": {COMPANY_A: {"diagnosis_only": True}}}):
                self.assertEqual(repairs.issue_invoice({**base, "fee": "80.00"})["invoice"], invoice["invoice"])
                self.assertIn("Reparatur", repairs.print_invoice(**base)["html"])
                arabic = repairs.print_invoice(**base, locale="ar")["html"]
                self.assertIn('lang="ar" dir="rtl"', arabic)
                self.assertIn("الصيانة", arabic)
                self.assertIn(invoice["invoice"], arabic)
                self.assertRegex(arabic, r"<td>80(?:\.0+)?</td>")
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
                for locale, direction, label in (("de", "ltr", "Reparatur"), ("en", "ltr", "Repair"),
                                                  ("ar", "rtl", "الصيانة")):
                    with self.subTest(locale=locale):
                        html = customer_portal.repair_invoice(grant, received["repair_id"], format="html", locale=locale)["html"]
                        self.assertIn(f'lang="{locale}" dir="{direction}"', html)
                        self.assertIn(invoice["invoice"], html)
                        self.assertIn(label, html)
                        self.assertRegex(html, r"<td>80(?:\.0+)?</td>")
                pdf = customer_portal.repair_invoice(grant, received["repair_id"], locale="ar")["pdf_base64"]
                self.assertTrue(b64decode(pdf).startswith(b"%PDF-"))
                self.assertEqual(code(self, lambda: customer_portal.repair_invoice(grant, received["repair_id"], locale="xx")),
                                 "validation_error")
            with acting_as(VIEWER):
                self.assertEqual(code(self, lambda: repairs.list_repairs(COMPANY_A)), "permission_denied")
                self.assertEqual(code(self, lambda: customer_portal.repair_invoice(grant, received["repair_id"])), "portal_not_found")

    def test_customer_approval_is_scoped_append_only_and_does_not_post(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(3)
            customer = create_customer({"company_id": COMPANY_A, "display_name": "Fixture repair approval",
                                        "shipping_address": "Werkstr. 6, Berlin", "destination_country": "DE"})
            intake = {"company_id": COMPANY_A, "customer_id": customer["customer_id"], "device": "Fixture approval device",
                      "serial_number": "FIXTURE-REPAIR-APPROVAL", "intake_condition": "Fixture service request"}
            ticket = repairs.intake({**intake, "operation_reference": str(uuid4())})
            base = {"company_id": COMPANY_A, "repair_id": ticket["repair_id"]}
            request = {**base, "operation_reference": str(uuid4()), "approved_at": "2025-01-01T09:00:00+01:00",
                       "channel": "phone", "evidence_reference": "APPROVAL-001", "currency": "EUR", "max_gross": "0.00",
                       "parts": [{"product_id": PRODUCT_A, "quantity": 1}]}
            before = balance()
            native_counts = {doctype: frappe.db.count(doctype) for doctype in ("Stock Entry", "Sales Invoice")}
            with acting_as(VIEWER):
                self.assertEqual(code(self, lambda: repairs.record_approval(request)), "permission_denied")
            self.assertEqual(code(self, lambda: repairs.record_approval({**request, "parts": [
                {"product_id": PRODUCT_B, "quantity": 1},
            ]})), "validation_error")
            first = repairs.record_approval(request)
            self.assertEqual(repairs.record_approval({**request, "approved_at": "2025-01-01T08:00:00Z", "max_gross": "0"}), first)
            self.assertEqual(code(self, lambda: repairs.record_approval({**request, "max_gross": "20.00"})), "idempotency_conflict")
            self.assertEqual(repairs.record_approval({**request, "operation_reference": str(uuid4())}), first)
            self.assertEqual(code(self, lambda: repairs.record_approval({**request, "operation_reference": str(uuid4()),
                                                                        "max_gross": "20.00"})), "repair_approval_chronology")
            renewal = repairs.record_approval({**request, "operation_reference": str(uuid4()),
                                               "evidence_reference": "APPROVAL-002", "approved_at": "2025-01-01T10:00:00+01:00",
                                               "max_gross": "20.00"})
            self.assertNotEqual(renewal["approval_id"], first["approval_id"])
            self.assertEqual(code(self, lambda: repairs.record_approval({**request, "operation_reference": str(uuid4()),
                                                                        "approved_at": "2025-01-01T08:30:00Z"})),
                             "repair_approval_chronology")
            original = frappe.get_doc(repairs.APPROVAL, first["approval_id"])
            self.assertEqual(original.customer, customer["customer_id"])
            self.assertEqual(frappe.parse_json(original.request_json)["max_gross"], "0")
            self.assertEqual(frappe.db.count(repairs.APPROVAL, {"repair": ticket["repair_id"]}), 2)
            self.assertEqual(repairs.repair_detail(**base)["activities"], [])
            self.assertIsNone(repairs.repair_detail(**base)["invoice"])
            self.assertEqual(balance(), before)
            self.assertEqual({doctype: frappe.db.count(doctype) for doctype in native_counts}, native_counts)
            for status in ("in_repair", "ready", "returned"):
                repairs.status_update({**base, "status": status, **({"diagnosis": "Fixture diagnosis"} if status == "ready" else {})})
            self.assertEqual(repairs.record_approval(request), first)
            self.assertEqual(repairs.record_approval({**request, "operation_reference": str(uuid4())}), first)
            self.assertEqual(code(self, lambda: repairs.record_approval({**request, "operation_reference": str(uuid4()),
                                                                        "evidence_reference": "AFTER-HANDOVER"})), "repair_state")
            repeat = repairs.intake({**intake, "operation_reference": str(uuid4())})
            self.assertEqual(code(self, lambda: repairs.record_approval({**request, "repair_id": repeat["repair_id"]})),
                             "idempotency_conflict")

    def test_replacement_approval_limits_cumulative_stock_and_keeps_replay_read_only(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(5)
            customer = create_customer({"company_id": COMPANY_A, "display_name": "Fixture approved replacement",
                                        "shipping_address": "Werkstr. 7, Berlin", "destination_country": "DE"})
            ticket = repairs.intake({"company_id": COMPANY_A, "customer_id": customer["customer_id"],
                                     "device": "Fixture warranty device", "serial_number": "FIXTURE-APPROVED-PART",
                                     "intake_condition": "Fixture warranty repair", "operation_reference": str(uuid4())})
            base = {"company_id": COMPANY_A, "repair_id": ticket["repair_id"]}
            request = {**base, "product_id": PRODUCT_A, "location_id": LOCATION_A1_A01, "quantity": 1,
                       "operation_reference": str(uuid4())}
            approval = {**base, "operation_reference": str(uuid4()), "approved_at": "2025-01-01T09:00:00Z",
                        "channel": "written", "evidence_reference": "FIXTURE-WARRANTY", "currency": "EUR", "max_gross": "0",
                        "parts": [{"product_id": PRODUCT_A, "quantity": 1}]}
            initial = float(balance()[0])
            repairs.status_update({**base, "status": "in_repair"})
            with patch.dict(frappe.conf, {"smartstock_repairs": {COMPANY_A: {"require_approval": True}}}):
                self.assertTrue(repairs.repair_detail(**base)["requires_approval"])
                self.assertIsNone(repairs.repair_detail(**base)["current_approval"])
                self.assertEqual(code(self, lambda: repairs.issue_part(request)), "repair_approval_required")
                self.assertEqual(float(balance()[0]), initial)
                recorded = repairs.record_approval(approval)
                self.assertEqual(repairs.repair_detail(**base)["current_approval"], {
                    "approval_id": recorded["approval_id"], "max_gross": "0", "currency": "EUR",
                    "parts": [{"product_id": PRODUCT_A, "quantity": 1, "sku": "RAM-001"}],
                })
                first = repairs.issue_part(request)
                self.assertEqual(repairs.issue_part(request), first)
                second_request = {**request, "operation_reference": str(uuid4())}
                self.assertEqual(code(self, lambda: repairs.issue_part(second_request)), "repair_approval_required")
                self.assertEqual(float(balance()[0]), initial - 1)
                repairs.record_approval({**approval, "operation_reference": str(uuid4()), "approved_at": "2025-01-01T10:00:00Z",
                                         "evidence_reference": "FIXTURE-RENEWED", "parts": [{"product_id": PRODUCT_A, "quantity": 2}]})
                second = repairs.issue_part(second_request)
                self.assertNotEqual(first["stock_entry"], second["stock_entry"])
                self.assertEqual(float(balance()[0]), initial - 2)
                with _as_erpnext():
                    native = frappe.get_doc("Stock Entry", second["stock_entry"])
                    native.flags.ignore_permissions = True
                    native.cancel()
                entry_count = frappe.db.count("Stock Entry")
                self.assertEqual(repairs.issue_part(second_request), second)
                self.assertEqual(frappe.db.count("Stock Entry"), entry_count)
                states = {row["stock_entry"]: row["stock_issue_state"] for row in repairs.repair_detail(**base)["activities"]}
                self.assertEqual(states, {first["stock_entry"]: "posted", second["stock_entry"]: "cancelled"})
                self.assertEqual(float(balance()[0]), initial - 1)
                repairs.status_update({**base, "status": "ready", "diagnosis": "Replaced approved modules."})
                self.assertEqual(code(self, lambda: repairs.issue_invoice({**base, "fee": "1.00"})), "repair_charge_approval_required")
                self.assertIsNone(repairs.repair_detail(**base)["invoice"])

    def test_scanned_repair_issue_needs_approval_and_posts_the_exact_shelf_serial_once(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, {"smartstock_repairs": {}}):
            from smartstock.assembly import assemble_order, complete_build, pick_build
            from smartstock.test_assembly import TestAssemblyToOrder

            frappe.db.set_single_value("Stock Settings", "enable_serial_and_batch_no_for_item", 1)
            put_stock(3)
            order, bom, host_item = TestAssemblyToOrder().device_order(tracking="serial")
            work = assemble_order({"company_id": COMPANY_A, "order_id": order, "bom": bom})["work_order"]
            build = {"company_id": COMPANY_A, "work_order": work}
            pick_build({**build, "operation_reference": "fixture-visit-host-pick"})
            host_serial = "FIXTURE-REPAIR-HOST"
            complete_build({**build, "operation_reference": "fixture-visit-host-build", "device_serial": host_serial})
            host_product = frappe.db.get_value(PRODUCT, {"company": COMPANY_A, "item": host_item}, "name")

            product = create_product({"company_id": COMPANY_A, "sku": "REPAIR-SERIAL-PART", "name": "Fixture serialized part",
                                      "tracking": "serial", "unit_code": "pcs", "approved_rate": "10"})
            product_id = product["product_id"]
            stock = {"company_id": COMPANY_A, "product_id": product_id, "warehouse_id": WAREHOUSE_A1, "expected_unit_code": "pcs"}
            with acting_as(BOTH_RECEIVER):
                post_receipt({**stock, "location_id": LOCATION_A1_A01, "operation_ref": str(uuid4()), "quantity": "2",
                              "serial_numbers": ["FIXTURE-REPAIR-PART-A", "FIXTURE-REPAIR-PART-B"]})
                post_receipt({**stock, "location_id": LOCATION_A1_B03, "operation_ref": str(uuid4()), "quantity": "1",
                              "serial_numbers": ["FIXTURE-REPAIR-PART-C"]})
            customer = create_customer({"company_id": COMPANY_A, "display_name": "Fixture scanned repair",
                                        "shipping_address": "Fixture address, Berlin", "destination_country": "DE"})
            ticket = repairs.intake({"company_id": COMPANY_A, "customer_id": customer["customer_id"],
                                     "device": "Fixture serialized repair", "serial_number": "FIXTURE-REPAIR-HOST",
                                     "intake_condition": "Fixture repair", "operation_reference": str(uuid4())})
            base = {"company_id": COMPANY_A, "repair_id": ticket["repair_id"]}
            repairs.status_update({**base, "status": "in_repair"})
            part = {**base, "product_id": product_id, "location_id": LOCATION_A1_A01, "quantity": 1,
                    "operation_reference": str(uuid4())}
            request = {**part, "part_serial": "FIXTURE-REPAIR-PART-B"}
            tables = ("Stock Entry", "Stock Ledger Entry", repairs.ACTIVITY)
            before = {table: frappe.db.count(table) for table in tables}
            self.assertEqual(code(self, lambda: repairs.issue_part(part)), "validation_error")
            self.assertEqual(code(self, lambda: repairs.issue_part(request)), "repair_approval_required")
            repairs.record_approval({**base, "operation_reference": str(uuid4()),
                                     "approved_at": "2025-01-01T09:00:00Z", "channel": "written",
                                     "evidence_reference": "FIXTURE-SCANNED-PART-APPROVAL", "currency": "EUR",
                                     "max_gross": "0", "parts": [{"product_id": product_id, "quantity": 2}]})
            self.assertEqual(code(self, lambda: repairs.issue_part({**request, "quantity": 2})), "validation_error")
            self.assertEqual(code(self, lambda: repairs.issue_part({**request, "part_serial": "FIXTURE-REPAIR-PART-C"})),
                             "validation_error")
            with patch.object(repairs, "_issued_serial_matches", return_value=False):
                self.assertEqual(code(self, lambda: repairs.issue_part(request)), "repair_parts_available")
            self.assertEqual({table: frappe.db.count(table) for table in tables}, before)
            issued = repairs.issue_part(request)
            self.assertEqual(issued["part_serial"], request["part_serial"])
            self.assertEqual(repairs.issue_part(request), issued)
            self.assertEqual(code(self, lambda: repairs.issue_part({**request, "part_serial": "FIXTURE-REPAIR-PART-A"})),
                             "idempotency_conflict")
            self.assertEqual(frappe.db.count("Stock Entry"), before["Stock Entry"] + 1)
            for serial, expected in ((request["part_serial"], 1), ("FIXTURE-REPAIR-PART-A", 0), ("FIXTURE-REPAIR-PART-C", 0)):
                movements = inventory_trace.trace(COMPANY_A, product_id, "serial", serial)["movements"]
                outbound = [row for row in movements if row["voucher_no"] == issued["stock_entry"] and row["quantity"] == "-1"]
                self.assertEqual(len(outbound), expected)
            history = repairs.repair_detail(**base)["activities"]
            self.assertEqual(len(history), 1)
            self.assertEqual((history[0]["part_serial"], history[0]["stock_issue_state"]), (request["part_serial"], "posted"))
            install = {**base, "issue_activity_id": issued["activity_id"], "part_serial": request["part_serial"],
                       "operation_reference": str(uuid4()), "evidence_reference": "FIXTURE-TECHNICIAN-CHECK",
                       "physical_check_confirmed": True}
            stock_counts = {table: frappe.db.count(table) for table in ("Stock Entry", "Stock Ledger Entry", "Sales Invoice")}
            with acting_as(VIEWER):
                self.assertEqual(code(self, lambda: repairs.record_installation(install)), "permission_denied")
            with patch.dict(frappe.conf, {"smartstock_repairs": {COMPANY_A: {"diagnosis_only": True}}}):
                self.assertEqual(code(self, lambda: repairs.record_installation(install)), "repair_diagnosis_only")
            self.assertEqual(code(self, lambda: repairs.record_installation({**install, "physical_check_confirmed": False})),
                             "validation_error")
            self.assertEqual(code(self, lambda: repairs.record_installation({**install, "evidence_reference": "plain notes here"})),
                             "validation_error")
            self.assertEqual(code(self, lambda: repairs.record_installation({**install, "part_serial": "FIXTURE-REPAIR-PART-A"})),
                             "validation_error")
            other = repairs.intake({"company_id": COMPANY_A, "customer_id": customer["customer_id"],
                                    "device": "Unrelated fixture", "serial_number": "FIXTURE-REPAIR-OTHER-HOST",
                                    "intake_condition": "Fixture", "operation_reference": str(uuid4())})
            repairs.status_update({"company_id": COMPANY_A, "repair_id": other["repair_id"], "status": "in_repair"})
            self.assertEqual(code(self, lambda: repairs.record_installation({**install, "repair_id": other["repair_id"]})),
                             "validation_error")
            removed_serial = "FIXTURE-OBSERVED-REMOVED"
            before_replacement = repair_component_checks.record({
                **base, "host_product_id": host_product, "device_serial": host_serial, "physical_check_confirmed": True,
                "operation_reference": str(uuid4()), "evidence_reference": "FIXTURE-BEFORE-SWAP",
                "components": [{"slot": "MEMORY-2", "product_id": product_id, "part_serial": removed_serial}],
            })
            posted_install = repairs.record_installation(install)
            # Distinct times in the fixture preserve the chronological bracket across database clocks.
            frappe.db.set_value(repair_component_checks.CHECK, before_replacement["component_check_id"], "creation", "2023-01-01 10:00:00")
            frappe.db.set_value(repairs.INSTALLATION, posted_install["installation_id"], "creation", "2024-01-01 10:00:00")
            candidate_scope = {**base, "installation_id": posted_install["installation_id"]}
            candidate_echo = {"repair_id": base["repair_id"], "installation_id": posted_install["installation_id"]}
            self.assertEqual(repair_replacements.candidates(**candidate_scope), {**candidate_echo, "candidates": []})
            self.assertEqual(repairs.record_installation(install), posted_install)
            self.assertEqual(code(self, lambda: repairs.record_installation({**install, "evidence_reference": "DIFFERENT-CHECK"})),
                             "idempotency_conflict")
            self.assertEqual(code(self, lambda: repairs.record_installation({**install, "operation_reference": str(uuid4())})),
                             "repair_state")
            recorded = repairs.repair_detail(**base)["installations"]
            self.assertEqual(len(recorded), 1)
            self.assertEqual(recorded[0]["installation_id"], posted_install["installation_id"])
            self.assertEqual(recorded[0]["device_serial"], "FIXTURE-REPAIR-HOST")
            self.assertEqual(recorded[0]["recorded_by"], ADMINISTRATOR)
            self.assertEqual(recorded[0]["stock_issue_state"], "posted")
            exact = inventory_trace.trace(COMPANY_A, host_product, "serial", host_serial)
            checked = exact["installation_history"]["checks"]
            self.assertEqual(len(checked), 1)
            self.assertEqual(checked[0]["part_serial"], request["part_serial"])
            self.assertEqual(checked[0]["repair_id"], ticket["repair_id"])
            self.assertEqual(checked[0]["stock_issue_state"], "posted")
            self.assertEqual(set(checked[0]), {
                "installation_id", "repair_id", "display_code", "part_serial", "stock_entry", "recorded_date", "stock_issue_state",
            })
            self.assertEqual(checked[0]["display_code"], ticket["display_code"])
            unrelated = inventory_trace.trace(COMPANY_A, host_product, "serial", "FIXTURE-REPAIR-OTHER-HOST")
            self.assertIsNone(unrelated["installation_history"])
            self.assertIsNone(unrelated["latest_component_check"])
            self.assertEqual(exact["latest_component_check"]["component_check_id"], before_replacement["component_check_id"])
            self.assertEqual(exact["latest_component_check"]["observed_slots"][0]["part_serial"], removed_serial)
            observed_b = {"product_id": product_id, "part_serial": request["part_serial"], "slot": "Memory-2"}
            observed_a = {"product_id": product_id, "part_serial": "FIXTURE-OBSERVED-EXTERNAL", "slot": "memory-1"}
            snapshot = {**base, "host_product_id": host_product, "device_serial": host_serial, "physical_check_confirmed": True,
                        "operation_reference": str(uuid4()), "evidence_reference": "FIXTURE-PHYSICAL-BASELINE",
                        "components": [observed_b, observed_a]}
            with acting_as(VIEWER):
                self.assertEqual(code(self, lambda: repair_component_checks.record(snapshot)), "permission_denied")
            self.assertEqual(code(self, lambda: repair_component_checks.record({**snapshot, "repair_id": other["repair_id"]})),
                             "validation_error")
            self.assertEqual(code(self, lambda: repair_component_checks.record({**snapshot, "host_product_id": product_id})),
                             "validation_error")
            self.assertEqual(code(self, lambda: repair_component_checks.record({**snapshot, "physical_check_confirmed": False})),
                             "validation_error")
            for invalid in (
                [observed_b, {**observed_a, "slot": "MEMORY-2"}],
                [observed_b, {**observed_a, "part_serial": observed_b["part_serial"].lower()}],
                [{**observed_b, "product_id": PRODUCT_B}],
                [{**observed_b, "part_serial": host_serial}],
            ):
                self.assertEqual(code(self, lambda: repair_component_checks.record({**snapshot, "components": invalid})),
                                 "validation_error")
            first_check = repair_component_checks.record(snapshot)
            self.assertEqual((first_check["repair_id"], first_check["operation_reference"]),
                             (snapshot["repair_id"], snapshot["operation_reference"]))
            self.assertEqual(repair_component_checks.record({**snapshot, "components": snapshot["components"][::-1]}), first_check)
            self.assertEqual(code(self, lambda: repair_component_checks.record({**snapshot, "components": [observed_b]})),
                             "idempotency_conflict")
            checked_slots = inventory_trace.trace(COMPANY_A, host_product, "serial", host_serial)["latest_component_check"]
            self.assertEqual(checked_slots["component_check_id"], first_check["component_check_id"])
            self.assertEqual([line["slot"] for line in checked_slots["observed_slots"]], ["MEMORY-1", "MEMORY-2"])
            self.assertNotIn("evidence_reference", checked_slots)
            # Make the chronology deterministic even if both insert timestamps share a clock tick.
            frappe.db.set_value(repair_component_checks.CHECK, first_check["component_check_id"], "creation", "2025-01-01 10:00:00")
            second_check = repair_component_checks.record({**snapshot, "operation_reference": str(uuid4()), "components": [observed_b]})
            latest = inventory_trace.trace(COMPANY_A, host_product, "serial", host_serial)["latest_component_check"]
            self.assertEqual(latest["component_check_id"], second_check["component_check_id"])
            self.assertEqual([line["slot"] for line in latest["observed_slots"]], ["MEMORY-2"])
            self.assertEqual(frappe.db.count(repair_component_checks.CHECK, {"repair": ticket["repair_id"]}), 3)
            replacement = {**base, "installation_id": posted_install["installation_id"], "slot": "memory-2",
                           "before_check_id": before_replacement["component_check_id"], "after_check_id": first_check["component_check_id"],
                           "removed_serial": removed_serial, "evidence_reference": "FIXTURE-SWAP-ATTESTATION",
                           "physical_replacement_confirmed": True, "operation_reference": str(uuid4())}
            for problem in ({"after_check_id": second_check["component_check_id"]}, {"slot": "MEMORY-1"},
                            {"removed_serial": "FIXTURE-WRONG-REMOVAL"}, {"physical_replacement_confirmed": False}):
                self.assertEqual(code(self, lambda: repair_replacements.record({**replacement, **problem})), "validation_error")
            with acting_as(VIEWER):
                self.assertEqual(code(self, lambda: repair_replacements.record(replacement)), "permission_denied")
            with acting_as(VIEWER):
                self.assertEqual(code(self, lambda: repair_replacements.candidates(**candidate_scope)), "permission_denied")
            self.assertEqual(repair_replacements.candidates(**candidate_scope), {**candidate_echo, "candidates": [{
                "slot": "MEMORY-2", "observed_before_serial": removed_serial, "installed_serial": request["part_serial"],
                "before_check_id": before_replacement["component_check_id"], "after_check_id": first_check["component_check_id"],
            }]})
            self.assertEqual(frappe.db.count(repair_replacements.REPLACEMENT, {"repair": ticket["repair_id"]}), 0)
            saved_replacement = repair_replacements.record(replacement)
            self.assertEqual(tuple(saved_replacement[key] for key in ("repair_id", "installation_id", "operation_reference")),
                             tuple(replacement[key] for key in ("repair_id", "installation_id", "operation_reference")))
            self.assertEqual(repair_replacements.candidates(**candidate_scope), {**candidate_echo, "candidates": []})
            self.assertEqual(repair_replacements.record(replacement), saved_replacement)
            self.assertEqual(code(self, lambda: repair_replacements.record({**replacement, "operation_reference": str(uuid4())})),
                             "repair_state")
            self.assertEqual(code(self, lambda: repair_replacements.record({**replacement, "evidence_reference": "WRONG-REUSE"})),
                             "idempotency_conflict")
            swaps = repairs.repair_detail(**base)["replacements"]
            self.assertEqual(len(swaps), 1)
            self.assertEqual((swaps[0]["replacement_id"], swaps[0]["removed_serial"], swaps[0]["installed_serial"]),
                             (saved_replacement["replacement_id"], removed_serial, request["part_serial"]))
            self.assertEqual(swaps[0]["stock_issue_state"], "posted")
            self.assertEqual({table: frappe.db.count(table) for table in stock_counts}, stock_counts)
            with _as_erpnext():
                native = frappe.get_doc("Stock Entry", issued["stock_entry"])
                native.flags.ignore_permissions = True
                native.cancel()
            self.assertEqual(repairs.record_installation(install), posted_install)
            self.assertEqual(repairs.repair_detail(**base)["installations"][0]["stock_issue_state"], "cancelled")
            self.assertEqual(repairs.repair_detail(**base)["replacements"][0]["stock_issue_state"], "cancelled")
            self.assertEqual(inventory_trace.trace(COMPANY_A, host_product, "serial", host_serial)
                             ["installation_history"]["checks"][0]["stock_issue_state"], "cancelled")

    def test_repair_invoice_preserves_fee_cents_and_requires_approval_for_total_with_tax(self):
        with signed_in_as(ADMINISTRATOR):
            company = frappe.db.get_value("SmartStock Company", COMPANY_A, "company")
            customer = create_customer({"company_id": COMPANY_A, "display_name": "Fixture capped service",
                                        "shipping_address": "Werkstr. 8, Berlin", "destination_country": "DE"})
            ticket = repairs.intake({"company_id": COMPANY_A, "customer_id": customer["customer_id"],
                                     "device": "Fixture invoice approval device", "serial_number": "FIXTURE-APPROVED-FEE",
                                     "intake_condition": "Fixture paid service", "operation_reference": str(uuid4())})
            base = {"company_id": COMPANY_A, "repair_id": ticket["repair_id"]}
            repairs.status_update({**base, "status": "in_repair"})
            repairs.status_update({**base, "status": "ready", "diagnosis": "Finished fixture service."})
            with _as_erpnext():
                service = frappe.get_doc({"doctype": "Item", "item_code": "SS-REPAIR-CAPPED-FEE", "item_name": "Fixture approved repair service",
                                          "item_group": "All Item Groups", "stock_uom": "Nos",
                                          "is_stock_item": 0, "is_sales_item": 1}).insert()
                parent = frappe.db.get_value("Account", {"company": company, "root_type": "Liability",
                                                         "parent_account": ["is", "not set"], "is_group": 1}, "name")
                tax = frappe.get_doc({"doctype": "Account", "account_name": "Fixture repair charge tax", "company": company,
                                      "parent_account": parent, "account_type": "Tax", "is_group": 0}).insert()
            def apply_fixture_tax(invoice, _billing):
                invoice.append("taxes", {"charge_type": "On Net Total", "account_head": tax.name,
                                         "description": "Fixture tax", "rate": 20})

            request = {**base, "fee": "80.25"}
            approval = {**base, "operation_reference": str(uuid4()), "approved_at": "2025-01-01T09:00:00Z",
                        "channel": "written", "evidence_reference": "FIXTURE-FEE-ESTIMATE", "currency": "EUR",
                        "max_gross": "85", "parts": []}
            doctypes = ("Sales Invoice", "GL Entry", "Stock Entry", "SmartStock Accounting Transfer")
            counts = {doctype: frappe.db.count(doctype) for doctype in doctypes}
            profile = {"service_item": service.name, "require_approval": True}
            with patch.dict(frappe.conf, {"smartstock_repairs": {COMPANY_A: profile}}), patch(
                "smartstock.invoice.apply_billing", side_effect=apply_fixture_tax,
            ):
                self.assertEqual(code(self, lambda: repairs.issue_invoice(request)), "repair_charge_approval_required")
                repairs.record_approval(approval)
                self.assertEqual(code(self, lambda: repairs.issue_invoice(request)), "repair_charge_approval_required")
                self.assertEqual({doctype: frappe.db.count(doctype) for doctype in doctypes}, counts)
                self.assertIsNone(repairs.repair_detail(**base)["invoice"])
                repairs.record_approval({**approval, "operation_reference": str(uuid4()), "approved_at": "2025-01-01T10:00:00Z",
                                         "max_gross": "96.29", "evidence_reference": "FIXTURE-FEE-BELOW-TOTAL"})
                self.assertEqual(code(self, lambda: repairs.issue_invoice(request)), "repair_charge_approval_required")
                self.assertEqual({doctype: frappe.db.count(doctype) for doctype in doctypes}, counts)
                repairs.record_approval({**approval, "operation_reference": str(uuid4()), "approved_at": "2025-01-01T11:00:00Z",
                                         "max_gross": "96.30", "evidence_reference": "FIXTURE-FEE-RENEWED"})
                invoice = repairs.issue_invoice(request)
                self.assertEqual((Decimal(invoice["net_total"]), Decimal(invoice["total"])), (Decimal("80.25"), Decimal("96.30")))
                self.assertEqual(Decimal(invoice["lines"][0]["rate"]), Decimal("80.25"))
                self.assertEqual(repairs.issue_invoice({**request, "fee": "080.25"}), invoice)
                self.assertEqual(code(self, lambda: repairs.issue_invoice({**request, "fee": "80.26"})), "idempotency_conflict")
                shared = repairs.repair_detail(**base)["invoice_summary"]
                self.assertEqual(shared["total"], "96.30")
                self.assertEqual(set(shared["items"][0]), {"name", "quantity"})
                self.assertEqual(frappe.db.count("Sales Invoice"), counts["Sales Invoice"] + 1)
                self.assertEqual(frappe.db.count("Stock Entry"), counts["Stock Entry"])

    def test_diagnosis_only_allows_custody_and_labor_without_new_stock_or_invoices(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(3)
            customer = create_customer({"company_id": COMPANY_A, "display_name": "Fixture diagnosis only",
                                        "shipping_address": "Werkstr. 5, Berlin", "destination_country": "DE"})
            self.assertFalse(repairs.list_repairs(COMPANY_A)["diagnosis_only"])
            with patch.dict(frappe.conf, {"smartstock_repairs": {COMPANY_A: {"diagnosis_only": True}}}):
                self.assertTrue(repairs.list_repairs(COMPANY_A)["diagnosis_only"])
                self.assertTrue(repairs.list_repairs(COMPANY_A, serial_number="NOT-YET-RECEIVED")["diagnosis_only"])
                ticket = repairs.intake({"company_id": COMPANY_A, "customer_id": customer["customer_id"],
                                         "device": "Fixture diagnosis device", "serial_number": "FIXTURE-DIAG-ONLY",
                                         "intake_condition": "Intermittent power", "operation_reference": str(uuid4())})
                base = {"company_id": COMPANY_A, "repair_id": ticket["repair_id"]}
                before = balance()
                repairs.status_update({**base, "status": "in_repair"})
                labor = repairs.record_labor({**base, "operation_reference": str(uuid4()), "minutes": 30, "hourly_cost": "40"})
                request = {**base, "product_id": PRODUCT_A, "location_id": LOCATION_A1_A01,
                           "quantity": 1, "operation_reference": str(uuid4())}
                self.assertEqual(code(self, lambda: repairs.issue_part(request)), "repair_diagnosis_only")
                repairs.status_update({**base, "status": "ready", "diagnosis": "Checked power supply; no part replaced."})
                self.assertEqual(code(self, lambda: repairs.issue_invoice({**base, "fee": "20"})), "repair_diagnosis_only")
                self.assertEqual(repairs.status_update({**base, "status": "returned"})["status"], "returned")
                detail = repairs.repair_detail(**base)
                self.assertEqual([entry["activity_id"] for entry in detail["activities"]], [labor["activity_id"]])
                self.assertIsNone(detail["invoice"])
                self.assertEqual(balance(), before)

    def test_repair_part_replay_reuses_stock_entry_but_a_new_request_deducts_one_more_unit(self):
        # Exercise compatibility with existing repair records before opting in to approval policy.
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, {"smartstock_repairs": {}}):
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
            with patch.dict(frappe.conf, {"smartstock_repairs": {COMPANY_A: {"diagnosis_only": True}}}):
                self.assertEqual(repairs.issue_part(request), first)
            self.assertEqual(float(balance()[0]), start - 1)
            second = repairs.issue_part({**request, "operation_reference": str(uuid4())})
            self.assertNotEqual(first["stock_entry"], second["stock_entry"])
            self.assertEqual(float(balance()[0]), start - 2)
            activities = repairs.repair_detail(**base)["activities"]
            self.assertEqual({row["stock_entry"] for row in activities}, {first["stock_entry"], second["stock_entry"]})
            self.assertEqual(len(activities), 2)

    def test_intake_result_resolves_only_the_original_visit_without_writing(self):
        with signed_in_as(ADMINISTRATOR):
            customer = create_customer({"company_id": COMPANY_A, "display_name": "Fixture intake resolution",
                                        "shipping_address": "Werkstr. 4, Berlin", "destination_country": "DE"})
            request = {"company_id": COMPANY_A, "customer_id": customer["customer_id"], "device": "Fixture intake device",
                       "serial_number": "FIXTURE-INTAKE-REF", "intake_condition": "Fixture notes",
                       "operation_reference": str(uuid4())}
            previous = repairs.intake(request)
            for status in ("in_repair", "ready", "returned"):
                repairs.status_update({"company_id": COMPANY_A, "repair_id": previous["repair_id"],
                                       "status": status, **({"diagnosis": "Fixture work"} if status == "ready" else {})})
            repeat = repairs.intake({**request, "operation_reference": str(uuid4())})
            self.assertNotEqual(previous["repair_id"], repeat["repair_id"])
            ref = request["operation_reference"]
            self.assertEqual(repairs.repair_intake_result(COMPANY_A, ref),
                             {"repair_id": previous["repair_id"], "display_code": previous["display_code"]})
            self.assertEqual(repairs.repair_intake_result(COMPANY_A, str(uuid4())), {"repair_id": None})
            self.assertEqual(len(repairs.list_repairs(COMPANY_A, serial_number=request["serial_number"])["repairs"]), 2)
            frappe.get_doc({
                "doctype": "SmartStock Company Membership", "company": COMPANY_B, "user": ADMINISTRATOR,
                "role": "Administrator", "active": 1, "can_receive": 0,
            }).insert(ignore_permissions=True)
            self.assertEqual(repairs.repair_intake_result(COMPANY_B, ref), {"repair_id": None})
            frappe.db.set_value("SmartStock Company Membership", {"company": COMPANY_A, "user": SINGLE_RECEIVER},
                                "role", "Administrator")
            with acting_as(SINGLE_RECEIVER):
                self.assertEqual(repairs.repair_intake_result(COMPANY_A, ref), {"repair_id": None})

    def test_exact_serial_finds_repeat_visits_outside_the_first_repair_page(self):
        with signed_in_as(ADMINISTRATOR):
            customer = create_customer({"company_id": COMPANY_A, "display_name": "Fixture serial history",
                                        "shipping_address": "Werkstr. 3, Berlin", "destination_country": "DE"})
            serial = "FIXTURE-SERIAL-42"
            request = {"company_id": COMPANY_A, "customer_id": customer["customer_id"], "device": "Fixture repeat device",
                       "serial_number": serial, "intake_condition": "Fixture intake", "operation_reference": str(uuid4())}
            previous = repairs.intake(request)
            statuses = [("in_repair", None), ("ready", "Fixture service"), ("returned", None)]
            for status, diagnosis in statuses:
                values = {"company_id": COMPANY_A, "repair_id": previous["repair_id"], "status": status}
                if diagnosis:
                    values["diagnosis"] = diagnosis
                repairs.status_update(values)
            repeat = repairs.intake({**request, "operation_reference": str(uuid4())})
            for row in (previous, repeat):
                frappe.db.set_value(repairs.REPAIR, row["repair_id"], "creation", frappe.utils.now_datetime() - timedelta(hours=2))
            source = frappe.get_doc(repairs.REPAIR, repeat["repair_id"])
            for index in range(page_window(1, None)[1]):
                newer = frappe.copy_doc(source)
                newer.serial_number = f"FIXTURE-NEWER-{index}"
                newer.operation_reference = str(uuid4())
                newer.insert(ignore_permissions=True)
            first_page = repairs.list_repairs(COMPANY_A)
            self.assertTrue(first_page["has_more"])
            self.assertNotIn(serial, [row["serial_number"] for row in first_page["repairs"]])
            matches = repairs.list_repairs(COMPANY_A, serial_number=f" {serial} ")
            self.assertEqual({row["repair_id"] for row in matches["repairs"]}, {previous["repair_id"], repeat["repair_id"]})
            self.assertEqual({row["status"] for row in matches["repairs"]}, {"received", "returned"})
            self.assertFalse(matches["has_more"])
            self.assertEqual(repairs.list_repairs(COMPANY_A, serial_number="FIXTURE-SERIAL")["repairs"], [])
            frappe.get_doc({
                "doctype": "SmartStock Company Membership", "company": COMPANY_B, "user": ADMINISTRATOR,
                "role": "Administrator", "active": 1, "can_receive": 0,
            }).insert(ignore_permissions=True)
            self.assertEqual(repairs.list_repairs(COMPANY_B, serial_number=serial)["repairs"], [])
