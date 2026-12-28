"""SS-05 native ERPNext verification on the disposable tenant-A fixture only."""
import re
from unittest.mock import patch
from uuid import uuid4

import frappe
from frappe.tests import IntegrationTestCase

from smartstock import transfer_operations as api
from smartstock.access import AccessError
from smartstock.fixture_data import (
    ADMINISTRATOR,
    BOTH_RECEIVER,
    COMPANY_A,
    ITEM_A,
    LOCATION_A1_A01,
    LOCATION_A2_A01,
    WAREHOUSE_A1,
    WAREHOUSE_A2,
)
from smartstock.orders import _as_erpnext
from smartstock.stock_report import stock_totals
from smartstock.restore_fixture import FIXTURE_SITE
from smartstock.test_invitations import acting_as
from smartstock.test_orders import put_stock
from smartstock.test_receiving import signed_in_as


def _membership(user):
    return frappe.db.get_value("SmartStock Company Membership", {"user": user, "company": COMPANY_A}, "name")


def _actual(warehouse):
    return frappe.db.get_value("Bin", {"item_code": ITEM_A, "warehouse": warehouse}, "actual_qty") or 0


def _command(transfer, action, **extra):
    return dict(company_id=COMPANY_A, transfer_id=transfer["transfer_id"], revision=transfer["revision"],
                operation_ref=str(uuid4()), action=action, **extra)


class TestWarehouseTransfer(IntegrationTestCase):
    def test_same_shelf_code_partial_reception_and_revoked_dispatch(self):
        if not frappe.in_test or not re.fullmatch(FIXTURE_SITE, frappe.local.site):
            self.skipTest("Disposable ERPNext fixture required.")
        with signed_in_as(ADMINISTRATOR):
            source = frappe.db.get_value("SmartStock Location", LOCATION_A1_A01, "erpnext_warehouse")
            destination = frappe.db.get_value("SmartStock Location", LOCATION_A2_A01, "erpnext_warehouse")
            company = frappe.db.get_value("SmartStock Company", COMPANY_A, "company")
            self.assertEqual(company, "Fixture Company A")
            parent = frappe.db.get_value("Warehouse", source, "parent_warehouse")
            route = {"enabled": True, "operators": [BOTH_RECEIVER, ADMINISTRATOR],
                     "source": WAREHOUSE_A1, "destination": WAREHOUSE_A2}
            with _as_erpnext():
                for key, label in api.BUFFER_NAMES.items():
                    route[key] = frappe.get_doc({
                        "doctype": "Warehouse", "warehouse_name": label, "company": company,
                        "parent_warehouse": parent, "is_group": 0, "disabled": 0,
                    }).insert(ignore_permissions=True).name
                for warehouse in [WAREHOUSE_A1, WAREHOUSE_A2]:
                    mapping = {"warehouse": warehouse, "membership": _membership(ADMINISTRATOR)}
                    if not frappe.db.exists("SmartStock Warehouse Assignment", mapping):
                        frappe.get_doc({"doctype": "SmartStock Warehouse Assignment", **mapping}).insert(
                            ignore_permissions=True)
                membership = _membership(BOTH_RECEIVER)
                frappe.db.set_value("SmartStock Company Membership", membership, "dispatch_orders", 1)
                put_stock(5)
            before = _actual(source), _actual(destination)
            config = {"smartstock_interwarehouse": {COMPANY_A: route},
                      "smartstock_transfer_approvers": {COMPANY_A: [ADMINISTRATOR]}}
            body = dict(company_id=COMPANY_A, operation_ref=str(uuid4()), source_location=LOCATION_A1_A01,
                        destination_location=LOCATION_A2_A01, sku="RAM-001", quantity=4)
            with patch.dict(frappe.conf, config):
                with acting_as(BOTH_RECEIVER):
                    saved = api.request_transfer(body)
                    self.assertEqual(api.request_transfer(body), saved)
                    with self.assertRaises(AccessError):
                        api.advance_transfer(_command(saved, "reserve"))
                with acting_as(ADMINISTRATOR):
                    original = stock_totals(COMPANY_A)
                    approve = _command(saved, "reserve")
                    saved = api.advance_transfer(approve)
                    self.assertEqual(api.advance_transfer(approve), saved)
                    self.assertEqual(_actual(source), before[0] - 4)
                    self.assertEqual(_actual(route["reserved"]), 4)
                    self.assertEqual(stock_totals(COMPANY_A)["on_hand"], original["on_hand"])
                with acting_as(BOTH_RECEIVER):
                    saved = api.advance_transfer(_command(saved, "prepare"))
                    saved = api.advance_transfer(_command(saved, "dispatch"))
                    self.assertEqual(_actual(route["transit"]), 4)
                    partial = _command(saved, "receive", quantity=1)
                    saved = api.advance_transfer(partial)
                    self.assertEqual(_actual(route["transit"]), 3)
                    self.assertEqual(_actual(route["received"]), 1)
                    self.assertEqual(_actual(destination), before[1])
                    with self.assertRaises(AccessError):
                        api.advance_transfer(_command(saved, "close"))
                    incident = _command(saved, "loss", reason="Missing box")
                    saved = api.advance_transfer(incident)
                    self.assertEqual(saved, api.advance_transfer(incident))
                    with self.assertRaises(AccessError):
                        api.advance_transfer(_command(saved, "receive", quantity=3))
                with acting_as(ADMINISTRATOR):
                    held = stock_totals(COMPANY_A)
                    self.assertEqual(held["on_hand"], original["on_hand"])
                    self.assertEqual(held["value"], original["value"])
                    self.assertEqual(float(held["unavailable"]), float(original["unavailable"]) + 4)
                    saved = api.advance_transfer(_command(saved, "clear", reason="Found intact in truck"))
                    self.assertEqual(_actual(route["transit"]), 3)
                with acting_as(BOTH_RECEIVER):
                    saved = api.advance_transfer(_command(saved, "receive", quantity=3))
                    saved = api.advance_transfer(_command(saved, "close"))
                    self.assertEqual(saved["status"], "closed")
                    self.assertEqual(_actual(destination), before[1] + 4)
                    self.assertEqual([_actual(route[k]) for k in api.BUFFERS], [0, 0, 0])
                    self.assertEqual(frappe.db.count(api.EVENT, {"transfer": saved["transfer_id"]}), 9)
                    vouchers = frappe.get_all(api.EVENT, {"transfer": saved["transfer_id"]}, pluck="stock_entry")
                    posted = [v for v in vouchers if v]
                    self.assertEqual(len(set(posted)), 5)
                    self.assertEqual(frappe.db.count("Stock Ledger Entry", {
                        "voucher_type": "Stock Entry", "voucher_no": ["in", posted], "is_cancelled": 0,
                    }), 10)
                    frappe.db.set_value("SmartStock Company Membership", membership, "dispatch_orders", 0)
                    with self.assertRaises(AccessError):
                        api.transfer_result(COMPANY_A, body["operation_ref"])
