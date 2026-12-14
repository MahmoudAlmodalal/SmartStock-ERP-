"""Run against an isolated migrated SmartStock fixture site."""
from uuid import uuid4

import frappe
from frappe.tests import IntegrationTestCase

from smartstock import catalog, delivery, notifications, orders, quotes, receipts, repairs, stock_reads, workspace
from smartstock.access import AccessError
from smartstock.fixture_data import (ADMINISTRATOR, BOTH_RECEIVER, COMPANY_A, OWNER,
                                     SINGLE_RECEIVER, VIEWER, WAREHOUSE_A1, WAREHOUSE_A2)
from smartstock.test_receipts import receipt
from smartstock.test_receiving import signed_in_as
from smartstock.test_invitations import acting_as


class TestEnhancements(IntegrationTestCase):
    def setUp(self):
        super().setUp()
        self.scope = dict(company_id=COMPANY_A, warehouse=WAREHOUSE_A1, delivery=str(uuid4()))

    def add(self, **fields):
        reference = str(uuid4())
        request = receipt(reference, **fields)
        body = dict(**self.scope, action="add", reference=reference, request=request)
        line = delivery.change(body)
        self.assertEqual(line["id"], delivery.change(body)["id"])
        return dict(**self.scope, id=line["id"], revision=line["revision"])

    def test_http_deadlock_retry(self):
        from unittest.mock import patch
        command = dict(**self.scope, action="confirm", id=str(uuid4()), revision=1)
        with patch.object(frappe.db, "rollback") as rollback, patch.object(
            delivery, "change", side_effect=[frappe.QueryDeadlockError(), {"result": "existing"}]
        ) as change:
            self.assertEqual(delivery.submit(command), {"result": "existing"})
            rollback.assert_called_once()
            self.assertEqual(change.call_count, 2)
        with patch.object(frappe.db, "rollback"), patch.object(
            delivery, "change", side_effect=frappe.QueryDeadlockError()
        ) as change:
            with self.assertRaises(AccessError):
                delivery.submit(command)
            self.assertEqual(change.call_count, 3)

    def test_receiver_only_and_replay(self):
        with signed_in_as(SINGLE_RECEIVER):
            self.assertEqual(delivery.draft_key(COMPANY_A, WAREHOUSE_A1), delivery.draft_key(COMPANY_A, WAREHOUSE_A1))
            with self.assertRaises(AccessError):
                delivery.draft_key(COMPANY_A, WAREHOUSE_A2)
            line = self.add()
            request = delivery.read(**self.scope)["lines"][0]["request"]
            with self.assertRaises(AccessError):
                receipts.post_receipt(request)
            self.assertTrue(any(row["label"] == line["delivery"] for row in notifications.inbox(COMPANY_A)["events"]))
            with self.assertRaises(AccessError):
                delivery.read(COMPANY_A, WAREHOUSE_A2, line["delivery"])
            with acting_as(BOTH_RECEIVER):
                with self.assertRaises(AccessError):
                    delivery.change(dict(**line, action="confirm"))
            with acting_as(SINGLE_RECEIVER):
                command = dict(**line, action="confirm")
                result = delivery.change(command)
                self.assertTrue(result["result"]["movement_id"])
                self.assertEqual(delivery.change(command)["result"], result["result"])
                self.assertFalse(any(row["label"] == line["delivery"] for row in notifications.inbox(COMPANY_A)["events"]))

    def test_supervised_handover(self):
        with signed_in_as(SINGLE_RECEIVER):
            line = self.add()
            with acting_as(OWNER):
                delivery.supervisors(COMPANY_A, BOTH_RECEIVER, WAREHOUSE_A1, 1)
            with acting_as(BOTH_RECEIVER):
                with self.assertRaises(AccessError):
                    delivery.change(dict(**line, action="confirm"))
                changed = delivery.change(dict(**line, action="transfer", target=BOTH_RECEIVER, reason="Shift ended"))
                self.assertEqual(changed["assignee"], BOTH_RECEIVER)
                self.assertEqual(changed["history"][-1]["reason"], "Shift ended")
                with self.assertRaises(AccessError):
                    delivery.change(dict(**line, action="confirm"))

    def test_serial_conflict(self):
        with signed_in_as(BOTH_RECEIVER):
            delivery._reserve(dict(operation_ref=str(uuid4()), serial_numbers=["DRAFT-1"]))
            with self.assertRaises(AccessError):
                delivery._reserve(dict(operation_ref=str(uuid4()), serial_numbers=["draft-1"]))

    def test_personal_and_shared(self):
        key = "template-overview"
        with signed_in_as(OWNER):
            p = workspace.preference(COMPANY_A, key)
            update = {"revision": p["revision"], "value": {"hidden": ["statAvailable"]}}
            workspace.preference(COMPANY_A, key, update)
            with self.assertRaises(AccessError):
                workspace.preference(COMPANY_A, key, update)
            with acting_as(VIEWER):
                self.assertEqual(workspace.preference(COMPANY_A, key)["value"], update["value"])
                with self.assertRaises(AccessError):
                    workspace.preference(COMPANY_A, key, update)
                with self.assertRaises(AccessError):
                    workspace.preference(COMPANY_A, "quote")

    def test_catalog_revisions_and_barcode(self):
        with signed_in_as(ADMINISTRATOR):
            product = stock_reads.list_products(COMPANY_A, search="RAM-001", exact=1)["products"][0]
            command = dict(company_id=COMPANY_A, product_id=product["product_id"],
                           revision=product["revision"], barcode="00123456")
            catalog.update_product(command)
            self.assertEqual(stock_reads.list_products(COMPANY_A, search="00123456", exact=1)["total"], 1)
            from base64 import b64decode
            from io import BytesIO
            from openpyxl import load_workbook
            selection = {"company_id": COMPANY_A, "product_ids": [product["product_id"]], "locale": "ar"}
            file = catalog.export_products(selection)["file"]
            sheet = load_workbook(BytesIO(b64decode(file))).active
            self.assertEqual(sheet["C2"].value, "00123456")
            self.assertTrue(sheet.sheet_view.rightToLeft)
            with acting_as(VIEWER), self.assertRaises(AccessError):
                catalog.export_products(selection)
            with self.assertRaises(AccessError):
                catalog.update_product(command)

    def test_daily_backlog(self):
        with signed_in_as(ADMINISTRATOR):
            frappe.db.delete(workspace.SNAP, {"company": COMPANY_A})
            workspace.snapshot()
            workspace.snapshot()
            days = workspace.backlog(COMPANY_A)["days"]
            self.assertEqual(len([d for d in days if d["day"] == frappe.utils.today()]), 1)
            self.assertEqual(days[0]["orders"], orders.list_orders(COMPANY_A, stage="waiting")["total"])
            orders.list_orders(COMPANY_A, search="nonexistent")
            quotes.list_sales(COMPANY_A, search="nonexistent")
            repairs.list_repairs(COMPANY_A, search="nonexistent")
            notifications.inbox(COMPANY_A)
        with signed_in_as(VIEWER):
            with self.assertRaises(AccessError):
                workspace.backlog(COMPANY_A)
