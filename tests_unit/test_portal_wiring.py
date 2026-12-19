"""SS-16 (#52) portal wiring tests: strict rows, fail-closed config."""

import hashlib
import hmac
import unittest

from smartstock.portal_policy import PortalError
from smartstock.portal_wiring import (
    account_from_config, alert_preview, connection_from_config,
    delivery_preview, document_download_preview, estimate_decision_preview,
    integration_call_preview, integration_retry_preview,
    notification_preview, notification_retry_preview, order_list_preview,
    order_preview, repair_preview, return_request_preview, webhook_preview,
)

CONFIG = {
    "smartstock_portal_grants": {
        "acc-1": {"customer_id": "cust-1", "company_id": "co-1",
                  "contact_id": "contact-1", "grant_active": True},
        "acc-revoked": {"customer_id": "cust-1", "company_id": "co-1",
                        "contact_id": "contact-2", "grant_active": False},
        "acc-implicit": {"customer_id": "cust-1", "company_id": "co-1",
                         "contact_id": "contact-3"},
    },
    "smartstock_notification_preferences": {
        "cust-1": {"email": True, "sms": "yes"},
    },
    "smartstock_integration_connections": {
        "amz-1": {"kind": "amazon_sp_api", "approved": True,
                  "test_environment_qualified": True, "mode": "live"},
        "carrier-1": {"kind": "carrier", "approved": True, "mode": "live"},
        "hook-1": {"kind": "webhook", "approved": "yes", "mode": "test"},
    },
    "smartstock_webhook_secrets": {"hook-1": "s3cret-value"},
}

ORDER = {"order_id": "SO-1", "customer_id": "cust-1", "company_id": "co-1",
         "status": "delivered", "delivered_quantity": 4}
OTHER_ORDER = {"order_id": "SO-2", "customer_id": "cust-2",
               "company_id": "co-1", "status": "shipped",
               "delivered_quantity": 0}


class PortalWiringTests(unittest.TestCase):
    def setUp(self):
        self.account = account_from_config(CONFIG, "acc-1")

    def test_unknown_account_denied(self):
        with self.assertRaises(PortalError):
            account_from_config(CONFIG, "acc-nope")
        with self.assertRaises(PortalError):
            account_from_config({}, "acc-1")

    def test_grant_active_only_when_explicit_true(self):
        revoked = account_from_config(CONFIG, "acc-revoked")
        implicit = account_from_config(CONFIG, "acc-implicit")
        for account in (revoked, implicit):
            with self.assertRaises(PortalError):
                order_preview(account, ORDER)

    def test_order_list_filters_other_customers(self):
        rows = order_list_preview(self.account, [ORDER, OTHER_ORDER])
        self.assertEqual([r["order_id"] for r in rows], ["SO-1"])

    def test_account_switch_detected(self):
        with self.assertRaises(PortalError):
            order_preview(self.account, ORDER, session_customer_id="cust-2")

    def test_cross_customer_order_not_accessible(self):
        with self.assertRaises(PortalError):
            order_preview(self.account, OTHER_ORDER)

    def test_unknown_row_fields_rejected(self):
        with self.assertRaises(PortalError):
            order_preview(self.account, {**ORDER, "internal_note": "x"})

    def test_repair_and_document_previews(self):
        repair = repair_preview(self.account, {
            "repair_id": "REP-1", "customer_id": "cust-1",
            "company_id": "co-1", "status": "estimate_pending",
            "warranty_until": "2027-01-31"})
        self.assertEqual(repair["warranty_until"], "2027-01-31")
        doc = document_download_preview(self.account, {
            "document_id": "INV-1", "kind": "invoice",
            "customer_id": "cust-1", "company_id": "co-1"})
        self.assertEqual(doc["document_id"], "INV-1")
        with self.assertRaises(PortalError):
            document_download_preview(self.account, {
                "document_id": "INV-2", "kind": "invoice",
                "customer_id": "cust-2", "company_id": "co-1"})

    def test_estimate_decision_recorded_once(self):
        row = {"estimate_id": "EST-1", "repair_id": "REP-1",
               "customer_id": "cust-1", "company_id": "co-1",
               "amount_cents": 12000, "expires_on": "2026-12-31"}
        decided = estimate_decision_preview(
            self.account, row, decision="approved", on="2026-12-19",
            decision_reference="portal-click-1")
        self.assertEqual(decided["status"], "approved")
        self.assertEqual(decided["decided_by"], "contact-1")
        with self.assertRaises(PortalError):
            estimate_decision_preview(
                self.account, {**row, "status": "approved"},
                decision="declined", on="2026-12-19",
                decision_reference="portal-click-2")
        with self.assertRaises(PortalError):
            estimate_decision_preview(
                self.account, row, decision="approved", on="2027-01-01",
                decision_reference="portal-click-3")

    def test_return_bounded_by_delivered(self):
        request = return_request_preview(
            self.account, ORDER, request_id="RET-1", quantity=3,
            reason="damaged", open_return_quantity=1)
        self.assertEqual(request["status"], "requested")
        with self.assertRaises(PortalError):
            return_request_preview(
                self.account, ORDER, request_id="RET-2", quantity=2,
                reason="damaged", open_return_quantity=3)

    def test_notification_post_commit_and_dedupe(self):
        row = {"business_event_id": "order:SO-1:shipped",
               "recipient_id": "cust-9", "channel": "email",
               "template": "order_shipped", "committed": True}
        first = notification_preview(CONFIG, row)
        self.assertFalse(first["deduplicated"])
        replay = notification_preview(
            CONFIG, row, seen_dedupe_keys=(first["dedupe_key"],))
        self.assertTrue(replay["deduplicated"])
        with self.assertRaises(PortalError):
            notification_preview(CONFIG, {**row, "committed": False})
        with self.assertRaises(PortalError):
            notification_preview(CONFIG, {**row, "marketing": True})

    def test_notification_opt_out_and_essential(self):
        row = {"business_event_id": "order:SO-1:shipped",
               "recipient_id": "cust-1", "channel": "email",
               "template": "order_shipped", "committed": True}
        self.assertEqual(notification_preview(CONFIG, row)["status"],
                         "suppressed")
        essential = notification_preview(CONFIG, {**row, "essential": True})
        self.assertEqual(essential["status"], "queued")
        # Malformed opt-out ("yes") does not suppress.
        sms = notification_preview(CONFIG, {**row, "channel": "sms"})
        self.assertEqual(sms["status"], "queued")

    def test_delivery_and_retry(self):
        row = {"business_event_id": "order:SO-1:shipped",
               "recipient_id": "cust-9", "channel": "email",
               "template": "order_shipped"}
        failed = delivery_preview(row, delivered=False)
        self.assertEqual((failed["status"], failed["attempts"]),
                         ("failed", 1))
        retried = notification_retry_preview({**row, "status": "failed",
                                              "attempts": 1})
        self.assertEqual(retried["status"], "queued")
        with self.assertRaises(PortalError):
            notification_retry_preview({**row, "status": "delivered",
                                        "attempts": 1})
        with self.assertRaises(PortalError):
            notification_retry_preview({**row, "status": "failed",
                                        "attempts": 5})

    def test_alerts(self):
        low = alert_preview({"kind": "low_stock", "sku": "SKU-1",
                             "available": 0, "reorder_level": 5})
        self.assertEqual({a["recipient_role"] for a in low},
                         {"warehouse", "purchasing"})
        self.assertTrue(all(a["severity"] == "critical" for a in low))
        self.assertEqual(alert_preview(
            {"kind": "low_stock", "sku": "SKU-1", "available": 9,
             "reorder_level": 5}), ())
        overdue = alert_preview({"kind": "overdue_transfer",
                                 "transfer_id": "TR-1",
                                 "due_on": "2026-12-18",
                                 "as_of": "2026-12-19"})
        self.assertEqual(len(overdue), 2)
        deduped = alert_preview(
            {"kind": "failed_payment", "reference": "PAY-1"},
            seen_dedupe_keys=("alert:failed_payment:PAY-1:finance",))
        self.assertEqual(deduped, ())
        approval = alert_preview({"kind": "approval_pending",
                                  "approval_id": "APR-1",
                                  "amount_cents": 5000,
                                  "threshold_cents": 5000})
        self.assertEqual(approval[0]["severity"], "critical")
        with self.assertRaises(PortalError):
            alert_preview({"kind": "marketing_blast"})

    def test_connections_fail_closed(self):
        self.assertEqual(connection_from_config(CONFIG, "amz-1").kind,
                         "amazon_sp_api")
        with self.assertRaises(PortalError):  # live, test env not qualified
            connection_from_config(CONFIG, "carrier-1")
        with self.assertRaises(PortalError):  # approved not explicit true
            connection_from_config(CONFIG, "hook-1")
        with self.assertRaises(PortalError):
            connection_from_config(CONFIG, "unknown-1")

    def test_integration_call_idempotent_and_retry(self):
        call = integration_call_preview(
            CONFIG, connection_id="amz-1", operation="sync_orders",
            business_ref="batch-1")
        self.assertEqual(call["status"], "pending")
        with self.assertRaises(PortalError):
            integration_call_preview(
                CONFIG, connection_id="amz-1", operation="sync_orders",
                business_ref="batch-1",
                seen_idempotency_keys=(call["idempotency_key"],))
        row = {"connection_id": "amz-1", "operation": "sync_orders",
               "idempotency_key": call["idempotency_key"],
               "status": "failed", "attempts": 1}
        self.assertEqual(integration_retry_preview(
            row, remote_state="applied")["status"], "succeeded")
        self.assertEqual(integration_retry_preview(
            row, remote_state="unknown")["status"], "uncertain")
        retried = integration_retry_preview(row, remote_state="not_applied")
        self.assertEqual((retried["status"], retried["attempts"]),
                         ("pending", 2))

    def test_webhook_signature_and_replay(self):
        payload = b'{"event":"order.shipped"}'
        signature = hmac.new(b"s3cret-value", payload,
                             hashlib.sha256).hexdigest()
        accepted = webhook_preview(
            CONFIG, connection_id="hook-1", payload=payload,
            signature=signature, event_id="evt-1")
        self.assertTrue(accepted["accepted"])
        with self.assertRaises(PortalError):
            webhook_preview(CONFIG, connection_id="hook-1", payload=payload,
                            signature="deadbeef", event_id="evt-2")
        with self.assertRaises(PortalError):
            webhook_preview(CONFIG, connection_id="hook-1", payload=payload,
                            signature=signature, event_id="evt-1",
                            seen_event_ids=("evt-1",))
        with self.assertRaises(PortalError):
            webhook_preview(CONFIG, connection_id="amz-1", payload=payload,
                            signature=signature, event_id="evt-3")


if __name__ == "__main__":
    unittest.main()
