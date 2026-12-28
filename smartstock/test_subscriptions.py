"""Integration tests against the isolated two-company ERPNext fixture."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from werkzeug.wrappers import Request

from smartstock import subscriptions
from smartstock.access import AccessError
from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, WAREHOUSE_A1
from smartstock.locations import create_warehouse, list_warehouses
from smartstock.subscription_rules import SubscriptionError
from smartstock.test_invitations import acting_as
from smartstock.test_locations import loc


def event(revision, action, **fields):
    return dict(operator="ops-1", operation_ref=f"sub-{revision}", revision=revision, action=action, **fields)


def enroll(limit):
    return event(0, "enroll", plan="retail", through=frappe.utils.nowdate(), warehouse_limit=limit, grace_days=14)


class TestManagedSubscriptions(IntegrationTestCase):
    def setUp(self):
        super().setUp()
        if not frappe.local.site.startswith("fixture-") or not frappe.local.site.endswith(".smartstock.localhost"):
            self.skipTest("Managed subscription tests require a disposable SmartStock site.")
        config = patch.dict(frappe.conf, {subscriptions.SETTING: 1})
        config.start()
        self.addCleanup(config.stop)
        # A connection-local, empty copy shadows the table for this transaction.
        # This also isolates previously committed simulation records without
        # deleting them. Always roll back before removing the temporary table.
        self.addCleanup(frappe.db.sql, "DROP TEMPORARY TABLE IF EXISTS `tabSmartStock Subscription Event`")
        self.addCleanup(frappe.db.rollback)
        definition = frappe.db.sql("SHOW CREATE TABLE `tabSmartStock Subscription Event`")[0][1]
        self.assertTrue(definition.startswith("CREATE TABLE "))
        frappe.db.sql(definition.replace("CREATE TABLE ", "CREATE TEMPORARY TABLE ", 1))

    def test_site_limit_includes_other_companies_and_preserves_existing_warehouse_work(self):
        used = subscriptions.status()["active_warehouses"]
        with acting_as(ADMINISTRATOR):
            self.assertGreater(used, list_warehouses(COMPANY_A)["total"])
        self.assertTrue(subscriptions.record(enroll(used + 1))["can_expand"])
        with acting_as(ADMINISTRATOR):
            create_warehouse({"company_id": COMPANY_A, "name": "Subscribed Annex"})
            before = frappe.db.count("Warehouse")
            with self.assertRaises(AccessError) as denied:
                create_warehouse({"company_id": COMPANY_A, "name": "Excess Annex"})
            self.assertEqual(denied.exception.code, "warehouse_expansion_restricted")
            self.assertEqual(frappe.db.count("Warehouse"), before)
        subscriptions.record(event(1, "suspend", reason_ref="case-1"))
        with acting_as(ADMINISTRATOR):
            self.assertTrue(loc(WAREHOUSE_A1, location_code="SUB-TEST")["active"])
        self.assertFalse(subscriptions.record(event(2, "reactivate", reason_ref="case-2"))["can_expand"])
        self.assertTrue(subscriptions.record(event(
            3, "change_plan", plan="expanded", warehouse_limit=used + 2, grace_days=14,
        ))["can_expand"])

    def test_history_replays_exactly_and_persists_paid_renewal_once(self):
        first = enroll(5)
        subscriptions.record(first)
        end = str(frappe.utils.add_days(first["through"], 30))
        invoice = event(1, "invoice", invoice_ref="inv-12", amount_cents=1234, through=end)
        subscriptions.record(invoice)
        payment = event(2, "payment", invoice_ref="inv-12", payment_ref="pay-12", amount_cents=1234)
        self.assertEqual(subscriptions.record(payment)["through"], end)
        self.assertTrue(subscriptions.record(payment)["replayed"])
        with self.assertRaises(SubscriptionError):
            subscriptions.record({**payment, "amount_cents": 1235})
        self.assertEqual(subscriptions.history(), [first, invoice, payment])
        self.assertEqual(frappe.db.count(subscriptions.EVENT), 3)

    def test_site_limit_also_blocks_reactivation_in_desk(self):
        warehouse = frappe.get_doc("SmartStock Warehouse", WAREHOUSE_A1)
        warehouse.active = 0
        warehouse.save(ignore_permissions=True)
        used = subscriptions.status()["active_warehouses"]
        subscriptions.record(enroll(used))
        warehouse.active = 1
        with self.assertRaises(AccessError) as denied:
            warehouse.save(ignore_permissions=True)
        self.assertEqual(denied.exception.code, "warehouse_expansion_restricted")
        self.assertEqual(subscriptions.status()["active_warehouses"], used)
        subscriptions.record(event(1, "change_plan", plan="expanded", warehouse_limit=used + 1, grace_days=14))
        warehouse.reload()
        warehouse.active = 1
        warehouse.save(ignore_permissions=True)
        self.assertFalse(subscriptions.status()["can_expand"])

    def test_http_session_is_not_a_subscription_operator(self):
        # Creating a session can commit the fixture transaction. Exercise the
        # request guard even for the privileged Bench identity, without a login.
        with patch.object(frappe.local, "request", Request.from_values(), create=True):
            with self.assertRaises(PermissionError):
                subscriptions.record(enroll(5))
            with self.assertRaises(PermissionError):
                subscriptions.history()
            self.assertFalse(frappe.has_permission(subscriptions.EVENT, "read", user=ADMINISTRATOR))

    def test_history_rejects_direct_inserts_edits_and_deletion(self):
        subscriptions.record(enroll(5))
        doc = frappe.get_doc(subscriptions.EVENT, frappe.db.get_value(subscriptions.EVENT, {"event_number": 1}))
        with self.assertRaises(frappe.ValidationError):
            doc.operation_ref = "edited"
            doc.save(ignore_permissions=True)
        with self.assertRaises(frappe.ValidationError):
            frappe.delete_doc(subscriptions.EVENT, doc.name, ignore_permissions=True)
        with self.assertRaises(frappe.ValidationError):
            frappe.get_doc({
                "doctype": subscriptions.EVENT, "event_number": 2, "operation_ref": "direct", "event_json": "{}",
            }).insert(ignore_permissions=True)
