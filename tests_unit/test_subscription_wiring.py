"""SS-19 (#55) subscription wiring tests: strict rows, fail-closed config."""

import unittest
from datetime import date

from smartstock.subscription_rules import Subscription
from smartstock.subscription_wiring import (
    SubscriptionWiringError,
    entitlement_preview,
    expansion_allocation_preview,
    operator_gate,
    provision_tenant_preview,
    rebuild_subscription,
    record_event,
    record_event_preview,
    renewal_preview,
    support_history_preview,
    transition_preview,
)

TODAY = date(2026, 12, 19)
CONFIG = {
    "smartstock_subscription_enabled": True,
    "smartstock_subscription_operators": ["op-1"],
    "smartstock_subscription_tenants": ["tenant-1"],
}


def enroll(**over):
    event = {"action": "enroll", "operator": "op-1", "operation_ref": "op-enroll",
             "revision": 0, "plan": "growth", "warehouse_limit": 2,
             "grace_days": 14, "through": "2027-01-31"}
    event.update(over)
    return event


def enrolled(**over):
    return rebuild_subscription([enroll(**over)])


class GateTests(unittest.TestCase):
    def test_default_off_refuses_everything(self):
        self.assertEqual(operator_gate({}, "op-1")["reason"],
                         "subscription_disabled")
        self.assertEqual(operator_gate(
            {"smartstock_subscription_enabled": "yes"}, "op-1")["reason"],
            "subscription_disabled")

    def test_unconfigured_operator_refused(self):
        self.assertEqual(operator_gate(CONFIG, "op-2")["reason"],
                         "operator_not_configured")
        self.assertTrue(operator_gate(CONFIG, "op-1")["allowed"])

    def test_provision_requires_configured_tenant(self):
        ok = provision_tenant_preview(CONFIG, "tenant-1", "op-1", "growth",
                                      2, 14, "2027-01-31")
        self.assertTrue(ok["allowed"])
        self.assertEqual(ok["event"]["action"], "enroll")
        no = provision_tenant_preview(CONFIG, "tenant-9", "op-1", "growth",
                                      2, 14, "2027-01-31")
        self.assertEqual(no["reason"], "tenant_not_configured")

    def test_provision_invalid_plan_refused(self):
        bad = provision_tenant_preview(CONFIG, "tenant-1", "op-1", "growth",
                                       0, 14, "2027-01-31")
        self.assertFalse(bad["allowed"])


class RebuildTests(unittest.TestCase):
    def test_rebuild_ordered_rows(self):
        sub = enrolled()
        self.assertEqual(sub.plan, "growth")
        self.assertEqual(sub.warehouse_limit, 2)

    def test_rebuild_refuses_duplicate_and_stale(self):
        with self.assertRaises(SubscriptionWiringError):
            rebuild_subscription([enroll(), enroll()])
        with self.assertRaises(SubscriptionWiringError):
            rebuild_subscription([enroll(revision=3)])
        with self.assertRaises(SubscriptionWiringError):
            rebuild_subscription("nope")


class RecordTests(unittest.TestCase):
    def invoice(self, **over):
        event = {"action": "invoice", "operator": "op-1",
                 "operation_ref": "op-inv", "revision": 1,
                 "invoice_ref": "inv-1", "amount_cents": 12000,
                 "through": "2027-02-28"}
        event.update(over)
        return event

    def test_record_invoice_and_replay(self):
        sub = enrolled()
        first = record_event(CONFIG, sub, self.invoice())
        self.assertTrue(first["applied"])
        again = record_event(CONFIG, sub, self.invoice())
        self.assertTrue(again["replayed"])
        self.assertEqual(len(sub.operations), 2)

    def test_conflicting_duplicate_refused(self):
        sub = enrolled()
        record_event(CONFIG, sub, self.invoice())
        with self.assertRaises(SubscriptionWiringError):
            record_event(CONFIG, sub, self.invoice(amount_cents=1))

    def test_non_operator_cannot_record(self):
        sub = enrolled()
        preview = record_event_preview(CONFIG, sub,
                                       self.invoice(operator="op-2"))
        self.assertFalse(preview["allowed"])
        self.assertEqual(preview["reason"], "operator_not_configured")

    def test_payment_extends_term_only_when_settled(self):
        sub = enrolled()
        record_event(CONFIG, sub, self.invoice())
        record_event(CONFIG, sub, {"action": "payment", "operator": "op-1",
                                   "operation_ref": "op-pay", "revision": 2,
                                   "invoice_ref": "inv-1",
                                   "amount_cents": 12000,
                                   "payment_ref": "pay-1"})
        self.assertEqual(sub.through.isoformat(), "2027-02-28")
        self.assertEqual(sub.outstanding_cents, 0)


class EntitlementTests(unittest.TestCase):
    def test_active_entitlements(self):
        snap = entitlement_preview(enrolled(), TODAY, 1)
        self.assertEqual(snap["status"], "active")
        self.assertTrue(snap["can_expand_warehouses"])
        self.assertTrue(snap["can_operate_existing"])

    def test_expired_blocks_expansion_preserves_existing(self):
        snap = entitlement_preview(enrolled(through="2026-11-01"), TODAY, 2)
        self.assertEqual(snap["status"], "expired")
        self.assertFalse(snap["can_expand_warehouses"])
        self.assertTrue(snap["can_operate_existing"])
        self.assertTrue(snap["existing_work_preserved"])

    def test_over_allowance_preserved(self):
        snap = entitlement_preview(enrolled(), TODAY, 3)
        self.assertEqual(snap["warehouse_excess"], 1)
        self.assertEqual(snap["expansion_reason"],
                         "warehouse_allowance_exceeded")

    def test_final_slot_allocation_is_exclusive(self):
        result = expansion_allocation_preview(
            enrolled(), TODAY, 1,
            [{"company_id": "co-a"}, {"company_id": "co-b"}])
        self.assertEqual([d["allowed"] for d in result["decisions"]],
                         [True, False])
        self.assertEqual(result["allocated"], 1)

    def test_invalid_counts_refused(self):
        with self.assertRaises(SubscriptionWiringError):
            entitlement_preview(enrolled(), TODAY, True)


class TransitionAndHistoryTests(unittest.TestCase):
    def test_suspend_reactivate_preview_gated(self):
        sub = enrolled()
        ok = transition_preview(CONFIG, sub, "suspend", "op-1", TODAY)
        self.assertEqual(ok["status_after"], "suspended")
        no = transition_preview(CONFIG, sub, "suspend", "op-2", TODAY)
        self.assertFalse(no["allowed"])

    def test_renewal_preview_open_invoice(self):
        sub = enrolled()
        self.assertTrue(renewal_preview(sub, TODAY, 1)["can_renew"])
        record_event(CONFIG, sub, {"action": "invoice", "operator": "op-1",
                                   "operation_ref": "op-inv", "revision": 1,
                                   "invoice_ref": "inv-1",
                                   "amount_cents": 500,
                                   "through": "2027-02-28"})
        renew = renewal_preview(sub, TODAY, 1)
        self.assertEqual(renew["reason"], "invoice_already_open")
        self.assertFalse(renew["retailer_ledger_touched"])

    def test_support_history_redacts_amounts_for_non_operator(self):
        sub = enrolled()
        record_event(CONFIG, sub, {"action": "invoice", "operator": "op-1",
                                   "operation_ref": "op-inv", "revision": 1,
                                   "invoice_ref": "inv-1",
                                   "amount_cents": 500,
                                   "through": "2027-02-28"})
        staff = support_history_preview(CONFIG, sub, "staff-1")
        self.assertFalse(staff["amounts_visible"])
        self.assertNotIn("amount_cents", staff["events"][1])
        operator = support_history_preview(CONFIG, sub, "op-1")
        self.assertEqual(operator["events"][1]["amount_cents"], 500)

    def test_unconfigured_subscription(self):
        snap = entitlement_preview(Subscription(), TODAY, 0)
        self.assertEqual(snap["status"], "unconfigured")
        self.assertFalse(snap["can_operate_existing"])


if __name__ == "__main__":
    unittest.main()
