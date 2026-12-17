import json
import unittest
from datetime import date
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import subscriptions
from smartstock.access import AccessError
from smartstock.subscription_rules import Subscription, SubscriptionError

ENROLL = {
    "action": "enroll", "operator": "ops", "operation_ref": "first", "revision": 0,
    "through": "2026-12-31", "grace_days": 14, "plan": "retail", "warehouse_limit": 3,
}
INVOICE = {
    "action": "invoice", "operator": "ops", "operation_ref": "second", "revision": 1,
    "through": "2027-01-31", "invoice_ref": "INV-2", "amount_cents": 2500,
}
PAYMENT = {
    "action": "payment", "operator": "ops", "operation_ref": "third", "revision": 2,
    "invoice_ref": "INV-2", "payment_ref": "PAY-1", "amount_cents": 1000,
}


class SubscriptionRulesTests(unittest.TestCase):
    def setUp(self):
        self.sub = Subscription()
        self.assertTrue(self.sub.append(ENROLL))

    def test_last_contract_day_and_inclusive_grace_boundaries(self):
        self.assertEqual(self.sub.status(date(2026, 12, 31)), "active")
        self.assertEqual(self.sub.status(date(2027, 1, 1)), "grace")
        self.assertTrue(self.sub.can_expand(date(2027, 1, 14), 2))
        self.assertFalse(self.sub.can_expand(date(2027, 1, 14), 3))
        self.assertEqual(self.sub.status(date(2027, 1, 15)), "expired")
        self.assertFalse(self.sub.can_expand(date(2027, 1, 15), 0))

    def test_renew_only_after_exact_settlement_without_duplicate_credit(self):
        self.sub.append(INVOICE)
        self.sub.append(PAYMENT)
        self.assertFalse(self.sub.append(PAYMENT.copy()))
        self.assertEqual(self.sub.outstanding_cents, 1500)
        self.assertEqual(self.sub.through, date(2026, 12, 31))
        last = {**PAYMENT, "operation_ref": "fourth", "revision": 3, "amount_cents": 1500, "payment_ref": "PAY-2"}
        for change in ({"payment_ref": "PAY-1"}, {"amount_cents": 1501}, {"invoice_ref": "different"}):
            with self.assertRaises(SubscriptionError):
                self.sub.append({**last, **change})
        with self.assertRaises(SubscriptionError):
            self.sub.append(self.command("void_invoice", reason_ref="error", invoice_ref="INV-2"))
        self.sub.append(last)
        self.assertIsNone(self.sub.invoice_ref)
        self.assertEqual(self.sub.outstanding_cents, 0)
        self.assertEqual(self.sub.through, date(2027, 1, 31))
        with self.assertRaises(SubscriptionError):
            self.sub.append({**INVOICE, "revision": 4, "operation_ref": "fifth", "through": "2027-02-28"})

    def command(self, action, **fields):
        revision = len(self.sub.operations)
        return dict(operator="ops", operation_ref=f"op-{revision}", revision=revision, action=action, **fields)

    def test_manual_suspension_survives_payment_and_reactivation_does_not_extend_a_term(self):
        self.sub.append(INVOICE)
        self.sub.append(self.command("suspend", reason_ref="ticket-1"))
        self.sub.append({**PAYMENT, "revision": 3, "amount_cents": 2500})
        self.assertEqual(self.sub.status(date(2027, 1, 1)), "suspended")
        self.sub.append(self.command("reactivate", reason_ref="ticket-2"))
        self.assertEqual(self.sub.status(date(2027, 1, 1)), "active")
        self.assertEqual(self.sub.status(date(2027, 3, 1)), "expired")

    def test_void_unpaid_invoice_preserves_original_term_and_reference(self):
        self.sub.append(INVOICE)
        self.sub.append(self.command("void_invoice", invoice_ref="INV-2", reason_ref="ticket"))
        self.assertIsNone(self.sub.invoice_ref)
        self.assertEqual(self.sub.through, date(2026, 12, 31))
        with self.assertRaises(SubscriptionError):
            self.sub.append({**INVOICE, "revision": 3, "operation_ref": "different"})

    def test_reject_malformed_values_stale_writes_and_changed_replays(self):
        for change in (
            {"operator": ""}, {"payment_ref": "private"}, {"operation_ref": "a\nb"},
            {"amount_cents": 1.5}, {"amount_cents": True}, {"amount_cents": 0},
            {"amount_cents": 2**31}, {"amount_cents": "2500"}, {"through": "2027-02-29"},
            {"through": "2026-12-31"}, {"revision": 0}, {"action": "apply"},
        ):
            with self.subTest(change=change), self.assertRaises(SubscriptionError):
                self.sub.append({**INVOICE, **change})
        with self.assertRaises(SubscriptionError):
            self.sub.append({**ENROLL, "plan": "other"})
        for change in ({"warehouse_limit": 0}, {"warehouse_limit": True}, {"grace_days": -1}, {"grace_days": 366}):
            with self.assertRaises(SubscriptionError):
                Subscription().append({**ENROLL, **change})
        self.assertEqual(self.sub.operations, {"first": ENROLL})


class OperatorTests(unittest.TestCase):
    def setUp(self):
        self.site = Mock(
            conf={subscriptions.SETTING: 1}, local=SimpleNamespace(request=None),
            session=SimpleNamespace(user="Administrator"),
        )
        context = patch.object(subscriptions, "frappe", self.site)
        context.start()
        self.addCleanup(context.stop)
        self.site.utils.nowdate.return_value = "2027-01-12"
        self.rows = []
        self.active = 2

        def sql(query, **kwargs):
            self.assertIn("FOR UPDATE", query)
            return self.rows if "Subscription Event" in query else [("warehouse",)] * self.active

        self.site.db.sql.side_effect = sql

        def get_doc(fields):
            doc = Mock()
            doc.insert.side_effect = lambda ignore_permissions: self.rows.append(SimpleNamespace(**fields))
            return doc

        self.site.get_doc.side_effect = get_doc

    def test_off_by_default_and_operator_only(self):
        self.site.conf.clear()
        subscriptions.require_warehouse_expansion()
        with self.assertRaises(SubscriptionError):
            subscriptions.status()
        self.site.conf[subscriptions.SETTING] = 1
        self.site.local.request = object()
        with self.assertRaises(PermissionError):
            subscriptions.record(ENROLL)
        self.site.local.request = None
        self.site.session.user = "Member"
        with self.assertRaises(PermissionError):
            subscriptions.history()
        self.site.db.sql.assert_not_called()

    def test_site_lock_replay_scope_and_usage(self):
        with self.assertRaises(AccessError):
            subscriptions.require_warehouse_expansion()
        self.assertTrue(subscriptions.record(ENROLL)["can_expand"])
        self.site.db.get_value.assert_called_with("DocType", subscriptions.EVENT, "name", for_update=True)
        self.assertTrue(subscriptions.record(ENROLL)["replayed"])
        self.assertEqual(subscriptions.history(), [ENROLL])
        subscriptions.require_warehouse_expansion()
        self.active = 3
        with self.assertRaises(AccessError) as denial:
            subscriptions.require_warehouse_expansion()
        self.assertEqual(denial.exception.code, "warehouse_expansion_restricted")
        self.assertEqual(len(self.rows), 1)
        self.site.db.commit.assert_not_called()
        self.rows[0].event_number = 2
        with self.assertRaises(SubscriptionError):
            subscriptions.status()

    def test_private_schema_has_both_unique_keys(self):
        folder = Path(__file__).resolve().parents[1] / "smartstock/smartstock/doctype/smartstock_subscription_event"
        schema = json.loads((folder / "smartstock_subscription_event.json").read_text())
        self.assertEqual(schema["permissions"], [])
        self.assertEqual({f["fieldname"] for f in schema["fields"] if f.get("unique")}, {"event_number", "operation_ref"})

    def test_operator_guide_commands_are_valid_and_replay_without_double_collection(self):
        guide = Path(__file__).resolve().parents[1] / "docs/market-readiness/MANAGED_SUBSCRIPTIONS.md"
        examples = guide.read_text().split("```jsonl\n")[1].split("```")[0].strip().splitlines()
        for replay in (False, True):
            for line in examples:
                with patch("sys.stdin", StringIO(line)):
                    summary = subscriptions.record_from_stdin()
                self.assertEqual(summary["replayed"], replay)
            self.assertEqual(summary["revision"], 7)
            self.assertEqual(summary["through"], "2027-01-31")
            self.assertEqual(summary["warehouse_limit"], 6)
            self.assertEqual(summary["status"], "active")
            self.assertIsNone(summary["open_invoice"])
