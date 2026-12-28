"""Notification tests with a synthetic channel. Nothing real is sent."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, OWNER, VIEWER
from smartstock.notifications import NOTIFICATION, NotificationRejected, deliver, frappe_email, queue_message, scan, set_notifications
from smartstock.operations import scan as scan_operations
from smartstock.test_invitations import acting_as
from smartstock.test_invoice import TestReturn
from smartstock.test_orders import code
from smartstock.test_receiving import signed_in_as

SENT = []


def channel(key, recipient, message):
    mode = frappe.conf.get("synthetic_channel_mode")
    if mode == "reject":
        raise NotificationRejected()
    if not any(k == key for k, _, _ in SENT):
        SENT.append((key, recipient, message))
    if mode == "lose_ack":
        raise RuntimeError("acknowledgement lost")
    return f"MSG-{len(SENT)}"


class TestNotifications(IntegrationTestCase):
    def setUp(self):
        SENT.clear()
        session = signed_in_as(ADMINISTRATOR)
        session.__enter__()
        self.addCleanup(session.__exit__, None, None, None)
        patcher = patch("smartstock.notifications.commit", lambda: None)
        patcher.start()
        self.addCleanup(patcher.stop)
        frappe.conf.smartstock_notification_channel = "smartstock.test_notifications.channel"
        frappe.conf.pop("synthetic_channel_mode", None)
        channel.idempotent = False
        frappe.db.set_value("SmartStock Company", COMPANY_A, "contact_email", "ops@example.test")
        self.addCleanup(lambda: [frappe.conf.pop(k, None) for k in ("smartstock_notification_channel", "synthetic_channel_mode")])

    def dispatched(self, ref):
        order, _ = TestReturn("shipped").shipped(ref, invoiced=False)
        return order, frappe.get_all(NOTIFICATION, filters={"event_key": f"{COMPANY_A}:order_dispatched:{order}"}, pluck="name")

    def test_a_company_that_did_not_opt_in_gets_no_message(self):
        _order, rows = self.dispatched("N-1")
        self.assertEqual(rows, [])

    def test_opting_in_queues_one_company_scoped_message_at_dispatch_and_the_scan_sends_it_once(self):
        set_notifications({"company_id": COMPANY_A, "notify_dispatch": True})
        order, rows = self.dispatched("N-2")
        display_code = frappe.db.get_value("SmartStock Order", order, "portal_reference")
        self.assertRegex(display_code, r"^SO-\d{4}-\d{4,}$")
        (key,) = rows
        self.assertEqual(frappe.db.get_value(NOTIFICATION, key, "status"), "pending")
        self.assertGreaterEqual(scan()["sent"], 1)
        self.assertEqual(frappe.db.get_value(NOTIFICATION, key, ["status", "recipient"], as_dict=True).recipient, "ops@example.test")
        self.assertEqual(scan()["sent"], 0)
        self.assertEqual(deliver(key), "skipped")
        mine = [m for k, _r, m in SENT if k == key]
        self.assertEqual(mine, [f"Order {display_code} was dispatched."])

    def test_no_contact_email_queues_nothing(self):
        set_notifications({"company_id": COMPANY_A, "notify_dispatch": True})
        frappe.db.set_value("SmartStock Company", COMPANY_A, "contact_email", "")
        self.assertEqual(self.dispatched("N-3")[1], [])

    def test_without_a_channel_nothing_is_sent(self):
        set_notifications({"company_id": COMPANY_A, "notify_dispatch": True})
        (key,) = self.dispatched("N-4")[1]
        frappe.conf.pop("smartstock_notification_channel")
        self.assertEqual(deliver(key), "not_configured")
        self.assertEqual((SENT, frappe.db.get_value(NOTIFICATION, key, "status")), ([], "pending"))

    def test_revoked_dispatch_consent_stops_delayed_worker(self):
        set_notifications({"company_id": COMPANY_A, "notify_dispatch": True})
        with patch.dict(frappe.conf, smartstock_immediate_dispatch=True), patch.object(frappe, "enqueue") as enqueue:
            (key,) = self.dispatched("N-9")[1]
            enqueue.assert_any_call("smartstock.notifications.deliver", key=key, enqueue_after_commit=True, queue="short")
        set_notifications({"company_id": COMPANY_A, "notify_dispatch": False})
        self.assertEqual(deliver(key), "needs_check")
        self.assertEqual(SENT, [])

    def test_marked_rehearsal_keeps_notifications_pending_without_resolving_the_channel(self):
        key = f"{COMPANY_A}:message-isolation-fixture"
        self.addCleanup(frappe.db.delete, NOTIFICATION, {"name": key})
        queue_message(COMPANY_A, "isolation_fixture", key, "recipient@example.invalid", "Synthetic notification")
        with (
            patch.dict(frappe.conf, {
                "smartstock_migration_target": True,
                "smartstock_operations_email": {"company_id": COMPANY_A, "recipient": "recipient@example.invalid"},
            }),
            patch.object(frappe, "get_attr") as get_attr,
            patch.object(frappe, "sendmail") as sendmail,
            patch("smartstock.operations.queue_message") as queue_alert,
        ):
            self.assertEqual(scan(), {"sent": 0})
            self.assertEqual(deliver(key), "not_configured")
            self.assertEqual(scan_operations(), {"queued": 0})
            with self.assertRaisesRegex(NotificationRejected, "disabled on a migration rehearsal target"):
                frappe_email(key, "recipient@example.invalid", "Synthetic notification")
        for dependency in (get_attr, sendmail, queue_alert):
            dependency.assert_not_called()
        self.assertEqual(frappe.db.get_value(NOTIFICATION, key, "status"), "pending")
        self.assertEqual([msg for msg in SENT if msg[0] == key], [])

    def test_a_lost_acknowledgement_is_never_resent_on_a_channel_without_a_key(self):
        set_notifications({"company_id": COMPANY_A, "notify_dispatch": True})
        (key,) = self.dispatched("N-5")[1]
        frappe.conf.synthetic_channel_mode = "lose_ack"
        self.assertEqual(deliver(key), "needs_check")
        frappe.conf.pop("synthetic_channel_mode")
        self.assertEqual((deliver(key), scan()["sent"]), ("skipped", 0))
        self.assertEqual([k for k, _r, _m in SENT].count(key), 1)

    def test_an_idempotent_channel_is_tried_again_with_the_same_key_and_a_rejection_waits(self):
        channel.idempotent = True
        set_notifications({"company_id": COMPANY_A, "notify_dispatch": True})
        (key,) = self.dispatched("N-6")[1]
        frappe.conf.synthetic_channel_mode = "reject"
        self.assertEqual(deliver(key), "pending")
        frappe.conf.synthetic_channel_mode = "lose_ack"
        self.assertEqual(deliver(key), "pending")
        frappe.conf.pop("synthetic_channel_mode")
        self.assertEqual(deliver(key), "sent")
        self.assertEqual([k for k, _r, _m in SENT].count(key), 1)

    def test_a_repeated_dispatch_queues_no_second_message(self):
        set_notifications({"company_id": COMPANY_A, "notify_dispatch": True})
        order, rows = self.dispatched("N-7")
        from smartstock.picking import dispatch_order

        dispatch_order({"company_id": COMPANY_A, "order_id": order})
        self.assertEqual(frappe.db.count(NOTIFICATION, {"event_key": rows[0]}), 1)

    def test_only_those_who_manage_the_profile_can_change_the_opt_in(self):
        with acting_as(OWNER):
            self.assertTrue(set_notifications({"company_id": COMPANY_A, "notify_dispatch": True})["notify_dispatch"])
            self.assertEqual(code(self, lambda: set_notifications({"company_id": COMPANY_A, "notify_dispatch": "yes"})), "validation_error")
        with acting_as(VIEWER):
            self.assertEqual(code(self, lambda: set_notifications({"company_id": COMPANY_A, "notify_dispatch": False})), "permission_denied")
        self.assertEqual(frappe.db.get_value("SmartStock Company", COMPANY_A, "notify_dispatch"), 1)
