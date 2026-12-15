from datetime import timedelta
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import now_datetime

from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, PRODUCT_A, VIEWER
from smartstock.inbox_alerts import aged_stock
from smartstock.invoice import TRANSFER, issue_invoice, return_shipment
from smartstock.notifications import inbox
from smartstock.picking import confirm_pick, dispatch_order
from smartstock.replenishment import set_rule
from smartstock.suppliers import add_supplier, create_supplier_order
from smartstock.orders import ORDER, confirm_order
from smartstock.test_orders import put_stock, run
from smartstock.test_invitations import acting_as


def reserve(reference):
    frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)
    put_stock(5)
    run(f"{reference}\tline\t2026-12-01\tRAM-001\t2")
    order = frappe.db.get_value(ORDER, {"company": COMPANY_A, "external_order_id": reference})
    confirm_order({"company_id": COMPANY_A, "order_id": order})
    return order


def events(kind):
    return [e for e in inbox(COMPANY_A)["events"] if e["kind"] == kind]


class TestInbox(IntegrationTestCase):
    def test_available_excludes_reservations_and_incoming(self):
        with acting_as(ADMINISTRATOR):
            from smartstock.replenishment import list_rules
            reserve("ALERT-1")
            supplier = add_supplier({"company_id": COMPANY_A, "name": "Alert supplier"})["supplier_id"]
            product = dict(company_id=COMPANY_A, product_id=PRODUCT_A, supplier_id=supplier)
            create_supplier_order({**product, "quantity": 10})
            set_rule({**product, "minimum": 1, "target": 12, "lead_days": 1})
            available = int(next(r["available"] for r in list_rules(COMPANY_A)["rules"] if r["product_id"] == PRODUCT_A))
            prior = None
            for gap, expected in ((-1, False), (0, False), (1, True), (0, False), (1, True)):
                minimum = available + gap
                set_rule({**product, "minimum": minimum, "target": available + 12, "lead_days": 1})
                alerts = [e for e in events("lowStock") if e["product"] == PRODUCT_A]
                self.assertEqual(bool(alerts), expected)
                if expected:
                    self.assertEqual(alerts[0]["available"], str(available))
                    self.assertIn(alerts[0], events("lowStock"))
                    self.assertNotEqual(prior, alerts[0]["id"])
                    prior = alerts[0]["id"]
                    self.assertTrue(alerts[0]["time"].endswith("+00:00"))
            self.assertTrue(events("order"))
        with acting_as(VIEWER):
            self.assertFalse(inbox(COMPANY_A)["events"])

    def test_quarantine_fifo_and_serials(self):
        cutoff = now_datetime() - timedelta(days=7)
        old = cutoff - timedelta(seconds=1)

        def move(time, quantity, serial=None):
            return frappe._dict(item_code="A", posting_datetime=time, serial_no=serial, actual_qty=quantity,
                                qty=1 if serial else None)

        rows = [move(old, 3), move(cutoff, 4), move(cutoff, -2)]
        self.assertEqual(aged_stock(rows, cutoff), {"A": (old, 1)})
        self.assertFalse(aged_stock(rows + [move(cutoff, -1)], cutoff))
        rows = [move(old, 1, "a"), move(cutoff, 1, "b"), move(cutoff, -1, "b")]
        self.assertEqual(aged_stock(rows, cutoff), {"A": (old, 1)})
        self.assertFalse(aged_stock(rows + [move(cutoff, -1, "a")], cutoff))

    def test_rejected_batches_open_finance_and_clear_when_voided(self):
        from smartstock import datev, exports
        with acting_as(ADMINISTRATOR):
            for table in (datev.BATCH, exports.BATCH):
                batch = frappe.get_doc(dict(
                    doctype=table, company=COMPANY_A, period_start="2026-12-01", period_end="2026-12-15",
                    status="rejected", documents="[]", row_count=1, file_base64="YQ==", file_sha256="a" * 64,
                    reconciliation="{}", provider="generic", file_format="csv", mapping_snapshot="{}",
                )).insert(ignore_permissions=True)
                alert, = [e for e in events("sync") if e.get("record") == batch.name]
                self.assertEqual((alert["view"], alert["start"]), ("finance", "2026-12-01"))
                frappe.db.set_value(table, batch.name, "status", "voided")
                self.assertFalse(any(e.get("record") == batch.name for e in events("sync")))

    def test_invoice_sync_and_return(self):
        with acting_as(ADMINISTRATOR):
            frappe.db.set_value("SmartStock Company", COMPANY_A, "commerce_settings", '{"provider":"legacy"}')
            order = reserve("ALERT-2")
            source = dict(company_id=COMPANY_A, order_id=order)
            confirm_pick(source)
            dispatch_order(source)
            invoice = issue_invoice({**source, "operation_reference": "alert-invoice"})["invoice"]
            key = frappe.db.get_value(TRANSFER, {"company": COMPANY_A, "invoice": invoice})
            self.assertFalse(events("sync"))
            frappe.db.set_value(TRANSFER, key, "last_failure_code", "closed_period")
            alert, = events("sync")
            self.assertEqual((alert["query"], alert["invoice"], alert["reason"]), (frappe.db.get_value("SmartStock Order", order, "portal_reference"), invoice, "closed_period"))
            frappe.db.set_value(TRANSFER, key, {"last_failure_code": None, "status": "needs_reconciliation"})
            self.assertEqual(events("sync")[0]["status"], "needs_reconciliation")
            frappe.db.set_value(TRANSFER, key, "status", "confirmed")
            self.assertFalse(events("sync"))
            return_shipment({**source, "operation_reference": "alert-return"})
            self.assertFalse(events("quarantine"))
            with patch("smartstock.inbox_alerts.now_datetime", return_value=now_datetime() + timedelta(days=8)):
                alert, = events("quarantine")
                self.assertEqual((alert["query"], alert["quantity"]), ("RAM-001", "2"))
