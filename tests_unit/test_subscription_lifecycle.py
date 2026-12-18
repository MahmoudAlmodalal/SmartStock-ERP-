"""SS-19 (#55): subscription lifecycle entitlements, allowance, duplicates."""

import unittest
from datetime import date, datetime, timezone

import conftest  # noqa: F401

from smartstock.subscription_lifecycle import (
    apply_event,
    classify_event,
    entitlements,
    preview_transition,
    warehouse_allowance,
)
from smartstock.subscription_rules import Subscription, SubscriptionError

ENROLL = {
    "action": "enroll", "operator": "ops", "operation_ref": "OP-1", "revision": 0,
    "through": "2026-12-31", "grace_days": 14, "plan": "retail", "warehouse_limit": 3,
}
INVOICE = {
    "action": "invoice", "operator": "ops", "operation_ref": "OP-2", "revision": 1,
    "through": "2027-01-31", "invoice_ref": "INV-2", "amount_cents": 2500,
}
PAYMENT = {
    "action": "payment", "operator": "ops", "operation_ref": "OP-3", "revision": 2,
    "invoice_ref": "INV-2", "payment_ref": "PAY-1", "amount_cents": 1000,
}


def enrolled(**changes):
    sub = Subscription()
    sub.append({**ENROLL, **changes})
    return sub


def command(sub, action, **fields):
    revision = len(sub.operations)
    return dict(operator="ops", operation_ref=f"OP-X{revision}", revision=revision,
                action=action, **fields)


class EntitlementsTest(unittest.TestCase):
    def test_active_snapshot_counts_down_to_grace_transition(self):
        snap = entitlements(enrolled(), date(2026, 12, 20), 2)
        self.assertEqual(snap.status, "active")
        self.assertEqual(snap.days_remaining, 11)
        self.assertEqual(snap.grace_ends, date(2027, 1, 14))
        self.assertEqual(snap.next_transition_on, date(2027, 1, 1))
        self.assertTrue(snap.can_expand_warehouses)
        self.assertEqual(snap.expansion_reason, "allowed")
        self.assertEqual((snap.warehouse_headroom, snap.warehouse_excess), (1, 0))
        self.assertTrue(snap.can_operate_existing)
        self.assertTrue(snap.can_renew)

    def test_grace_keeps_expansion_until_the_last_grace_day(self):
        sub = enrolled()
        snap = entitlements(sub, date(2027, 1, 14), 2)
        self.assertEqual((snap.status, snap.grace_days_remaining), ("grace", 0))
        self.assertTrue(snap.can_expand_warehouses)
        self.assertEqual(snap.next_transition_on, date(2027, 1, 15))
        expired = entitlements(sub, date(2027, 1, 15), 0)
        self.assertEqual(expired.status, "expired")
        self.assertFalse(expired.can_expand_warehouses)
        self.assertEqual(expired.expansion_reason, "subscription_expired")
        self.assertIsNone(expired.next_transition_on)
        # Existing work and the renewal path survive expiry.
        self.assertTrue(expired.can_operate_existing)
        self.assertTrue(expired.can_renew)

    def test_zero_grace_expires_the_day_after_the_term(self):
        sub = enrolled(grace_days=0)
        self.assertEqual(entitlements(sub, date(2026, 12, 31), 0).status, "active")
        snap = entitlements(sub, date(2027, 1, 1), 0)
        self.assertEqual((snap.status, snap.grace_days_remaining), ("expired", 0))

    def test_suspension_blocks_expansion_but_preserves_existing_work(self):
        sub = enrolled()
        sub.append(command(sub, "suspend", reason_ref="CASE-1"))
        snap = entitlements(sub, date(2026, 12, 20), 1)
        self.assertEqual(snap.status, "suspended")
        self.assertEqual(snap.expansion_reason, "subscription_suspended")
        self.assertFalse(snap.can_expand_warehouses)
        self.assertTrue(snap.can_operate_existing)
        self.assertIsNone(snap.next_transition_on)

    def test_unconfigured_has_no_entitlements(self):
        snap = entitlements(Subscription(), date(2026, 12, 20), 0)
        self.assertEqual(snap.status, "unconfigured")
        self.assertEqual(snap.expansion_reason, "subscription_unconfigured")
        self.assertFalse(snap.can_operate_existing)
        self.assertFalse(snap.can_renew)
        self.assertIsNone(snap.days_remaining)

    def test_open_invoice_blocks_a_second_renewal_invoice(self):
        sub = enrolled()
        sub.append(INVOICE)
        snap = entitlements(sub, date(2026, 12, 20), 0)
        self.assertFalse(snap.can_renew)
        self.assertEqual(snap.open_invoice, "INV-2")
        self.assertEqual(snap.outstanding_cents, 2500)

    def test_bad_inputs_fail_closed(self):
        sub = enrolled()
        for today, active in ((datetime(2026, 12, 20, tzinfo=timezone.utc), 0),
                              ("2026-12-20", 0), (date(2026, 12, 20), -1),
                              (date(2026, 12, 20), True), (date(2026, 12, 20), 1.5)):
            with self.subTest(today=today, active=active), self.assertRaises(SubscriptionError):
                entitlements(sub, today, active)


class WarehouseAllowanceTest(unittest.TestCase):
    def test_limit_reached_and_batch_requests(self):
        sub = enrolled()
        self.assertTrue(warehouse_allowance(sub, date(2026, 12, 20), 1, requested_new=2).allowed)
        decision = warehouse_allowance(sub, date(2026, 12, 20), 2, requested_new=2)
        self.assertEqual((decision.allowed, decision.reason, decision.headroom),
                         (False, "warehouse_limit_reached", 1))
        at_limit = warehouse_allowance(sub, date(2026, 12, 20), 3)
        self.assertEqual(at_limit.reason, "warehouse_limit_reached")

    def test_downgrade_below_usage_preserves_existing_warehouses(self):
        sub = enrolled()
        sub.append(command(sub, "change_plan", plan="small", warehouse_limit=1, grace_days=14))
        decision = warehouse_allowance(sub, date(2026, 12, 20), 3)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "warehouse_allowance_exceeded")
        self.assertEqual(decision.excess, 2)
        self.assertTrue(decision.existing_warehouses_preserved)
        snap = entitlements(sub, date(2026, 12, 20), 3)
        self.assertTrue(snap.can_operate_existing)
        self.assertEqual(snap.warehouse_excess, 2)

    def test_requested_new_must_be_positive_whole(self):
        for bad in (0, -1, True, 1.5, "1"):
            with self.subTest(bad=bad), self.assertRaises(SubscriptionError):
                warehouse_allowance(enrolled(), date(2026, 12, 20), 0, requested_new=bad)


class TransitionPreviewTest(unittest.TestCase):
    def test_suspend_and_reactivate_previews_do_not_mutate(self):
        sub = enrolled()
        preview = preview_transition(sub, "suspend", date(2026, 12, 20))
        self.assertEqual((preview.allowed, preview.status_before, preview.status_after),
                         (True, "active", "suspended"))
        self.assertFalse(sub.suspended)
        sub.append(command(sub, "suspend", reason_ref="CASE-1"))
        again = preview_transition(sub, "suspend", date(2026, 12, 20))
        self.assertEqual((again.allowed, again.reason), (False, "already_suspended"))
        back = preview_transition(sub, "reactivate", date(2026, 12, 20))
        self.assertEqual((back.allowed, back.status_after, back.through),
                         (True, "active", date(2026, 12, 31)))
        self.assertTrue(sub.suspended)

    def test_reactivation_after_grace_lands_in_expired_without_extending(self):
        sub = enrolled()
        sub.append(command(sub, "suspend", reason_ref="CASE-1"))
        preview = preview_transition(sub, "reactivate", date(2027, 3, 1))
        self.assertTrue(preview.allowed)
        self.assertEqual(preview.status_after, "expired")
        self.assertEqual(preview.through, date(2026, 12, 31))
        in_grace = preview_transition(sub, "reactivate", date(2027, 1, 10))
        self.assertEqual(in_grace.status_after, "grace")

    def test_invalid_transitions(self):
        self.assertEqual(preview_transition(Subscription(), "suspend", date(2026, 12, 20)).reason,
                         "subscription_unconfigured")
        self.assertEqual(preview_transition(enrolled(), "reactivate", date(2026, 12, 20)).reason,
                         "not_suspended")
        with self.assertRaises(SubscriptionError):
            preview_transition(enrolled(), "cancel", date(2026, 12, 20))


class DuplicateEventTest(unittest.TestCase):
    def setUp(self):
        self.sub = enrolled()
        self.sub.append(INVOICE)
        self.sub.append(PAYMENT)

    def test_identical_replay_is_acknowledged_once(self):
        outcome = apply_event(self.sub, PAYMENT.copy())
        self.assertEqual((outcome.applied, outcome.replayed, outcome.revision), (False, True, 3))
        self.assertEqual(self.sub.outstanding_cents, 1500)  # not credited twice
        self.assertEqual(classify_event(self.sub, ENROLL.copy()).outcome, "replay")

    def test_reused_operation_ref_with_different_input_conflicts_case_insensitively(self):
        changed = {**PAYMENT, "operation_ref": "op-3", "amount_cents": 500}
        classification = classify_event(self.sub, changed)
        self.assertEqual((classification.outcome, classification.reason),
                         ("conflict", "operation_ref_reused_with_different_input"))
        self.assertTrue(classification.is_duplicate)
        with self.assertRaises(SubscriptionError):
            apply_event(self.sub, changed)
        self.assertEqual(self.sub.outstanding_cents, 1500)

    def test_duplicate_payment_and_invoice_references_conflict(self):
        repay = command(self.sub, "payment", invoice_ref="INV-2",
                        payment_ref="pay-1", amount_cents=1500)
        self.assertEqual(classify_event(self.sub, repay).reason, "duplicate_payment_reference")
        with self.assertRaises(SubscriptionError):
            apply_event(self.sub, repay)
        reissue = command(self.sub, "invoice", invoice_ref="inv-2",
                          through="2027-02-28", amount_cents=2500)
        self.assertEqual(classify_event(self.sub, reissue).reason, "duplicate_invoice_reference")

    def test_new_event_applies_and_stale_or_malformed_events_are_invalid(self):
        settle = command(self.sub, "payment", invoice_ref="INV-2",
                         payment_ref="PAY-2", amount_cents=1500)
        self.assertEqual(classify_event(self.sub, settle).outcome, "new")
        outcome = apply_event(self.sub, settle)
        self.assertEqual((outcome.applied, outcome.replayed, outcome.revision), (True, False, 4))
        self.assertEqual(self.sub.through, date(2027, 1, 31))

        stale = command(self.sub, "suspend", reason_ref="CASE-9")
        stale["revision"] = 1
        self.assertEqual(classify_event(self.sub, stale).reason, "stale_revision")
        for bad in (None, [], {}, {"operation_ref": ""}, {"operation_ref": 7}):
            with self.subTest(bad=bad):
                self.assertEqual(classify_event(self.sub, bad).outcome, "invalid")
        malformed = command(self.sub, "suspend", reason_ref="bad ref!")
        self.assertEqual(classify_event(self.sub, malformed).outcome, "invalid")
        with self.assertRaises(SubscriptionError):
            apply_event(self.sub, stale)
        self.assertFalse(self.sub.suspended)

    def test_classification_never_mutates(self):
        before = (len(self.sub.operations), self.sub.outstanding_cents, self.sub.through)
        classify_event(self.sub, command(self.sub, "suspend", reason_ref="CASE-2"))
        classify_event(self.sub, PAYMENT.copy())
        self.assertEqual((len(self.sub.operations), self.sub.outstanding_cents, self.sub.through),
                         before)


if __name__ == "__main__":
    unittest.main()
