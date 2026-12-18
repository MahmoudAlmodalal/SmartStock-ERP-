"""SS-16 (#52): customer portal, notifications and integrations."""

import hashlib
import hmac
import unittest
from datetime import date

from smartstock.portal_policy import (
    IntegrationConnection,
    PortalAccount,
    PortalDocument,
    PortalError,
    PortalOrder,
    PortalRepair,
    RepairEstimate,
    accept_webhook_event,
    approval_alerts,
    decide_estimate,
    dedupe_alerts,
    download_document,
    enqueue_notification,
    failure_alerts,
    low_stock_alerts,
    overdue_transfer_alerts,
    record_delivery,
    request_return,
    require_connection_allowed,
    retry_integration_call,
    retry_notification,
    start_integration_call,
    verify_webhook_signature,
    view_order,
    view_repair,
    visible_orders,
)

ON = date(2026, 12, 18)
ADA = PortalAccount("acc-1", "cust-1", "company-1", "contact-1")
BEN = PortalAccount("acc-2", "cust-2", "company-1", "contact-2")
ORDER = PortalOrder("SO-1", "cust-1", "company-1", status="delivered",
                    delivered_quantity=5)
REPAIR = PortalRepair("REP-1", "cust-1", "company-1", status="in_repair",
                      warranty_until=date(2027, 12, 31))


def estimate(**kw):
    return RepairEstimate("EST-1", "REP-1", "cust-1", "company-1", 25000,
                          date(2026, 12, 31), **kw)


class ScopeIsolationTest(unittest.TestCase):
    def test_own_order_and_repair_visible_other_customer_not(self):
        self.assertEqual(view_order(ADA, ORDER).order_id, "SO-1")
        self.assertEqual(view_repair(ADA, REPAIR).status, "in_repair")
        with self.assertRaises(PortalError):
            view_order(BEN, ORDER)
        with self.assertRaises(PortalError):
            view_repair(BEN, REPAIR)
        other_company = PortalOrder("SO-9", "cust-1", "company-2")
        with self.assertRaises(PortalError):  # same customer, other company
            view_order(ADA, other_company)

    def test_list_filters_to_scope(self):
        orders = (ORDER, PortalOrder("SO-2", "cust-2", "company-1"),
                  PortalOrder("SO-3", "cust-1", "company-2"))
        self.assertEqual([o.order_id for o in visible_orders(ADA, orders)],
                         ["SO-1"])

    def test_revoked_grant_and_account_switch_blocked(self):
        revoked = PortalAccount("acc-1", "cust-1", "company-1", "contact-1",
                                grant_active=False)
        with self.assertRaises(PortalError):
            view_order(revoked, ORDER)
        with self.assertRaises(PortalError):
            visible_orders(revoked, (ORDER,))
        with self.assertRaises(PortalError):  # stale session after switching
            view_order(ADA, ORDER, session_customer_id="cust-2")

    def test_document_download_revalidates_scope(self):
        invoice = PortalDocument("INV-1", "invoice", "cust-1", "company-1")
        note = PortalDocument("DN-1", "delivery_note", "cust-1", "company-1")
        self.assertEqual(download_document(ADA, invoice), "INV-1")
        self.assertEqual(download_document(ADA, note), "DN-1")
        with self.assertRaises(PortalError):
            download_document(BEN, invoice)
        revoked = PortalAccount("acc-1", "cust-1", "company-1", "contact-1",
                                grant_active=False)
        with self.assertRaises(PortalError):  # revoked after listing
            download_document(revoked, invoice)


class EstimateAndReturnTest(unittest.TestCase):
    def test_approve_and_decline_recorded_once(self):
        approved = decide_estimate(ADA, estimate(), decision="approved",
                                   on=ON, decision_reference="portal-1")
        self.assertEqual(approved.status, "approved")
        self.assertEqual(approved.decided_by, "contact-1")
        self.assertEqual(approved.decided_on, ON)
        declined = decide_estimate(ADA, estimate(), decision="declined",
                                   on=ON, decision_reference="portal-2")
        self.assertEqual(declined.status, "declined")
        with self.assertRaises(PortalError):  # second decision refused
            decide_estimate(ADA, approved, decision="declined", on=ON,
                            decision_reference="portal-3")

    def test_estimate_wrong_customer_or_expired(self):
        with self.assertRaises(PortalError):
            decide_estimate(BEN, estimate(), decision="approved", on=ON,
                            decision_reference="x")
        with self.assertRaises(PortalError):
            decide_estimate(ADA, estimate(), decision="approved",
                            on=date(2027, 1, 1), decision_reference="x")

    def test_return_request_bounded_by_delivered(self):
        request = request_return(ADA, ORDER, request_id="RET-1", quantity=2,
                                 reason="wrong model", open_return_quantity=3)
        self.assertEqual(request.status, "requested")
        with self.assertRaises(PortalError):  # 3 open + 3 > 5 delivered
            request_return(ADA, ORDER, request_id="RET-2", quantity=3,
                           reason="x", open_return_quantity=3)
        with self.assertRaises(PortalError):  # not delivered yet
            request_return(ADA, PortalOrder("SO-5", "cust-1", "company-1"),
                           request_id="RET-3", quantity=1, reason="x")
        with self.assertRaises(PortalError):  # someone else's order
            request_return(BEN, ORDER, request_id="RET-4", quantity=1,
                           reason="x")


class NotificationTest(unittest.TestCase):
    def enqueue(self, **kw):
        kw.setdefault("business_event_id", "order:SO-1:shipped")
        kw.setdefault("recipient_id", "cust-1")
        kw.setdefault("channel", "email")
        kw.setdefault("template", "order_shipped")
        kw.setdefault("committed", True)
        return enqueue_notification(**kw)

    def test_post_commit_only_and_no_marketing(self):
        with self.assertRaises(PortalError):
            self.enqueue(committed=False)
        with self.assertRaises(PortalError):
            self.enqueue(marketing=True)
        self.assertFalse(self.enqueue().deduplicated)

    def test_dedupe_by_event_and_recipient_replay_safe(self):
        first = self.enqueue()
        replay = self.enqueue(seen_dedupe_keys=(first.notification.dedupe_key,))
        self.assertTrue(replay.deduplicated)
        self.assertEqual(replay.notification.dedupe_key,
                         first.notification.dedupe_key)
        other = self.enqueue(recipient_id="cust-2",
                             seen_dedupe_keys=(first.notification.dedupe_key,))
        self.assertFalse(other.deduplicated)  # different recipient sends

    def test_preferences_suppress_non_essential_only(self):
        suppressed = self.enqueue(opted_out=True)
        self.assertEqual(suppressed.notification.status, "suppressed")
        essential = self.enqueue(opted_out=True, essential=True)
        self.assertEqual(essential.notification.status, "queued")

    def test_retry_same_key_bounded_never_resend_delivered(self):
        failed = record_delivery(self.enqueue().notification, delivered=False)
        retried = retry_notification(failed)
        self.assertEqual(retried.status, "queued")
        self.assertEqual(retried.dedupe_key, failed.dedupe_key)
        delivered = record_delivery(retried, delivered=True)
        with self.assertRaises(PortalError):
            retry_notification(delivered)
        exhausted = failed
        for _ in range(4):
            exhausted = record_delivery(retry_notification(exhausted),
                                        delivered=False)
        self.assertEqual(exhausted.attempts, 5)
        with self.assertRaises(PortalError):
            retry_notification(exhausted)


class AlertTest(unittest.TestCase):
    def test_low_stock_alert_once_per_unresolved_shortage(self):
        alerts = low_stock_alerts(sku="GPU-1", available=0, reorder_level=2)
        self.assertEqual({a.recipient_role for a in alerts},
                         {"warehouse", "purchasing"})
        self.assertTrue(all(a.severity == "critical" for a in alerts))
        self.assertEqual(low_stock_alerts(sku="GPU-1", available=5,
                                          reorder_level=2), ())
        self.assertEqual(low_stock_alerts(
            sku="GPU-1", available=0, reorder_level=2,
            already_alerted_unresolved=True), ())

    def test_overdue_approval_and_failure_alerts(self):
        self.assertEqual(overdue_transfer_alerts(
            transfer_id="TR-1", due_on=ON, as_of=ON), ())
        overdue = overdue_transfer_alerts(
            transfer_id="TR-1", due_on=date(2026, 12, 17), as_of=ON)
        self.assertEqual(len(overdue), 2)
        approval = approval_alerts(approval_id="APR-1", amount_cents=90000,
                                   threshold_cents=50000)
        self.assertEqual(approval[0].recipient_role, "manager")
        self.assertEqual(approval[0].severity, "critical")
        failed = failure_alerts(kind="failed_export", reference="B-1")
        self.assertEqual(failed[0].recipient_role, "finance")
        with self.assertRaises(PortalError):
            failure_alerts(kind="low_stock", reference="x")

    def test_alert_dedupe(self):
        alerts = low_stock_alerts(sku="GPU-1", available=1, reorder_level=2)
        fresh = dedupe_alerts(alerts + alerts)
        self.assertEqual(len(fresh), len(alerts))
        self.assertEqual(dedupe_alerts(
            alerts, seen_dedupe_keys=tuple(a.dedupe_key for a in alerts)), ())


class IntegrationTest(unittest.TestCase):
    def test_approved_and_qualified_test_env_gate(self):
        with self.assertRaises(PortalError):  # unapproved connection
            require_connection_allowed(
                IntegrationConnection("c1", "amazon_sp_api"))
        test_conn = IntegrationConnection("c1", "amazon_sp_api", approved=True)
        self.assertTrue(require_connection_allowed(test_conn))
        live_unqualified = IntegrationConnection(
            "c1", "carrier", approved=True, mode="live")
        with self.assertRaises(PortalError):
            require_connection_allowed(live_unqualified)
        live = IntegrationConnection("c1", "carrier", approved=True,
                                     test_environment_qualified=True,
                                     mode="live")
        self.assertTrue(require_connection_allowed(live))

    def test_idempotent_start_and_safe_retry(self):
        conn = IntegrationConnection("c1", "carrier", approved=True)
        call = start_integration_call(conn, operation="create_label",
                                      business_ref="SO-1")
        with self.assertRaises(PortalError):  # replay of same business ref
            start_integration_call(conn, operation="create_label",
                                   business_ref="SO-1",
                                   seen_idempotency_keys=(call.idempotency_key,))
        uncertain = retry_integration_call(call, remote_state="unknown")
        self.assertEqual(uncertain.status, "uncertain")  # no blind retry
        adopted = retry_integration_call(call, remote_state="applied")
        self.assertEqual(adopted.status, "succeeded")
        with self.assertRaises(PortalError):
            retry_integration_call(adopted, remote_state="not_applied")
        retried = retry_integration_call(call, remote_state="not_applied")
        self.assertEqual(retried.attempts, 2)
        self.assertEqual(retried.idempotency_key, call.idempotency_key)

    def test_signed_webhook_and_replay_protection(self):
        payload, secret = b'{"event":"delivered"}', "s3cret"
        signature = hmac.new(secret.encode(), payload,
                             hashlib.sha256).hexdigest()
        self.assertTrue(verify_webhook_signature(
            payload=payload, signature=signature, secret=secret))
        with self.assertRaises(PortalError):
            verify_webhook_signature(payload=payload, signature="0" * 64,
                                     secret=secret)
        with self.assertRaises(PortalError):  # tampered payload
            verify_webhook_signature(payload=b'{"event":"x"}',
                                     signature=signature, secret=secret)
        self.assertEqual(accept_webhook_event(event_id="evt-1"), "evt-1")
        with self.assertRaises(PortalError):
            accept_webhook_event(event_id="evt-1",
                                 seen_event_ids=("evt-1",))


if __name__ == "__main__":
    unittest.main()
