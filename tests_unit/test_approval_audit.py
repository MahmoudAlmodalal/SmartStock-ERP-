"""SS-01 (#37): approval audit records, write/retry revalidation, owners."""

import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import conftest  # noqa: F401

from smartstock.approval_audit import (
    AuditError,
    OwnerChange,
    append_audit_record,
    audit_record_from_dict,
    build_audit_record,
    evaluate_owner_change,
    evaluate_owner_changes,
    revalidate_approval_retry,
    revalidate_write,
    verify_audit_chain,
)
from smartstock.approval_policy import (
    ApprovalLimit,
    ApprovalRequest,
    Branch,
    Decision,
    Delegation,
    MembershipState,
)

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)


def member(user, role, company="company-a", **kw):
    return MembershipState(user=user, company_id=company, role=role, **kw)


def request(amount="100", **kw):
    return ApprovalRequest("company-a", "purchase_order", Decimal(amount), "EUR",
                           "purchaser-1", **kw)


class AuditRecordTest(unittest.TestCase):
    def setUp(self):
        self.manager = member("manager-1", "Branch Manager",
                              branch_ids=frozenset({"branch-1"}), access_version=3)
        self.decision = Decision(True, "approved", Decimal("2000"), None)

    def build(self, **kw):
        args = dict(at=NOW, idempotency_key="req-1")
        args.update(kw)
        return build_audit_record(request(branch_id="branch-1"), self.decision,
                                  self.manager, **args)

    def test_record_round_trips_and_preserves_attribution(self):
        record = self.build(service_identity="SmartStock Posting")
        self.assertEqual(record.actor, "manager-1")
        self.assertEqual(record.service_identity, "SmartStock Posting")
        self.assertEqual(record.access_version, 3)
        restored = audit_record_from_dict(record.to_dict())
        self.assertEqual(restored, record)
        self.assertEqual(restored.amount, Decimal("100"))

    def test_denied_attempt_by_revoked_actor_is_still_recorded(self):
        revoked = replace(self.manager, active=False)
        record = build_audit_record(
            request(), Decision(False, "approver_not_active_member"), revoked,
            at=NOW, idempotency_key="req-2")
        self.assertFalse(record.allowed)
        self.assertEqual(record.reason, "approver_not_active_member")
        self.assertIsNone(record.effective_limit)

    def test_tampered_or_malformed_records_are_refused(self):
        data = self.build().to_dict()
        for change in ({"amount": "999"}, {"allowed": False}, {"actor": "owner-1"},
                       {"attempt": 0}, {"at": "2026-12-18T12:00:00"},
                       {"extra": 1}):
            with self.subTest(change=change), self.assertRaises(AuditError):
                audit_record_from_dict({**data, **change})
        incomplete = dict(data)
        del incomplete["reason"]
        with self.assertRaises(AuditError):
            audit_record_from_dict(incomplete)
        with self.assertRaises(AuditError):
            self.build(at=NOW.replace(tzinfo=None))
        with self.assertRaises(AuditError):
            self.build(idempotency_key="  ")
        with self.assertRaises(AuditError):
            self.build(attempt=0)


class AuditChainTest(unittest.TestCase):
    def setUp(self):
        self.manager = member("manager-1", "Branch Manager")
        self.first = build_audit_record(
            request(), Decision(False, "amount_exceeds_limit", Decimal("50")),
            self.manager, at=NOW, idempotency_key="req-1")
        self.second = build_audit_record(
            request("40"), Decision(True, "approved", Decimal("50")),
            self.manager, at=NOW + timedelta(minutes=5), idempotency_key="req-1",
            attempt=2, previous_fingerprint=self.first.fingerprint)

    def test_chain_appends_verifies_and_replays_as_noop(self):
        records, appended = append_audit_record((), self.first)
        self.assertTrue(appended)
        records, appended = append_audit_record(records, self.second)
        self.assertTrue(appended)
        self.assertTrue(verify_audit_chain(records).ok)
        replayed, appended = append_audit_record(records, self.second)
        self.assertFalse(appended)
        self.assertEqual(replayed, records)

    def test_conflicting_reuse_and_broken_links_raise(self):
        records, _ = append_audit_record((), self.first)
        conflict = build_audit_record(
            request("999"), Decision(True, "approved", Decimal("2000")),
            self.manager, at=NOW, idempotency_key="req-1")
        with self.assertRaises(AuditError):
            append_audit_record(records, conflict)
        unlinked = replace(self.second, previous_fingerprint="")
        unlinked = replace(unlinked, fingerprint=unlinked.computed_fingerprint())
        with self.assertRaises(AuditError):
            append_audit_record(records, unlinked)
        forged = replace(self.second, amount=Decimal("1"))  # fingerprint now stale
        with self.assertRaises(AuditError):
            append_audit_record(records, forged)

    def test_verify_detects_gaps_reordering_and_duplicates(self):
        gap = build_audit_record(
            request(), Decision(True, "approved"), self.manager,
            at=NOW + timedelta(minutes=1), idempotency_key="req-9", attempt=2,
            previous_fingerprint=self.first.fingerprint)
        result = verify_audit_chain((self.first, gap))
        self.assertEqual((result.ok, result.reason, result.index),
                         (False, "attempt_sequence_broken", 1))
        early = build_audit_record(
            request(), Decision(True, "approved"), self.manager,
            at=NOW - timedelta(minutes=1), idempotency_key="req-2",
            previous_fingerprint=self.first.fingerprint)
        self.assertEqual(verify_audit_chain((self.first, early)).reason,
                         "timestamps_out_of_order")
        self.assertEqual(verify_audit_chain((self.first, self.first)).reason,
                         "chain_link_broken")
        self.assertTrue(verify_audit_chain(()).ok)


class RevalidationTest(unittest.TestCase):
    def setUp(self):
        self.branch = Branch("branch-1", "company-a", warehouse_ids=frozenset({"wh-1"}))
        self.picker = member("picker-1", "Picker", branch_ids=frozenset({"branch-1"}),
                             access_version=3)
        self.manager = member("manager-1", "Branch Manager",
                              branch_ids=frozenset({"branch-1"}), access_version=2)
        self.limits = [ApprovalLimit("company-a", "purchase_order", "EUR",
                                     Decimal("2000"), branch_id="branch-1",
                                     role="Branch Manager")]

    def test_write_revalidation_catches_revocation_and_scope_loss(self):
        ok = revalidate_write(self.picker, self.picker, capability="pick_orders",
                              branch=self.branch, warehouse_id="wh-1",
                              branches=[self.branch])
        self.assertTrue(ok.allowed)
        cases = [
            (replace(self.picker, active=False), {}, "access_revoked"),
            (replace(self.picker, user_enabled=False), {}, "access_revoked"),
            (replace(self.picker, company_id="company-b"), {}, "access_scope_changed"),
            (replace(self.picker, access_version=4), {}, "access_changed_revalidate"),
            (replace(self.picker, role="Viewer"), {}, "access_changed_revalidate"),
            (replace(self.picker, branch_ids=frozenset()), {}, "access_changed_revalidate"),
            (self.picker, {"capability": "dispatch_orders"}, "capability_not_granted"),
            (self.picker, {"branch": replace(self.branch, active=False)},
             "branch_access_revoked"),
            (self.picker, {"warehouse_id": "wh-9", "branches": [self.branch]},
             "warehouse_access_revoked"),
        ]
        for fresh, kw, reason in cases:
            with self.subTest(reason=reason):
                decision = revalidate_write(self.picker, fresh, **kw)
                self.assertEqual((decision.allowed, decision.reason), (False, reason))
        self.assertEqual(revalidate_write(self.picker, None).reason, "access_revoked")

    def test_retry_redecides_instead_of_carrying_the_earlier_approval(self):
        req = request("1500", branch_id="branch-1")
        self.assertTrue(revalidate_approval_retry(
            req, self.manager, self.manager, self.limits).allowed)
        # Limit tightened since the first approval: the retry sees it.
        tighter = [replace(self.limits[0], max_amount=Decimal("1000"))]
        self.assertEqual(revalidate_approval_retry(
            req, self.manager, self.manager, tighter).reason, "amount_exceeds_limit")
        # Revocation or any access change denies outright.
        self.assertEqual(revalidate_approval_retry(
            req, self.manager, replace(self.manager, active=False),
            self.limits).reason, "access_revoked")
        self.assertEqual(revalidate_approval_retry(
            req, self.manager, replace(self.manager, access_version=3),
            self.limits).reason, "access_changed_revalidate")
        self.assertEqual(revalidate_approval_retry(
            req, self.manager, replace(self.manager, branch_ids=frozenset({"branch-2"})),
            self.limits).reason, "access_changed_revalidate")

    def test_retry_revalidates_the_delegator_too(self):
        supervisor = member("supervisor-1", "Warehouse Supervisor",
                            branch_ids=frozenset({"branch-1"}))
        delegation = Delegation("manager-1", "supervisor-1", "company-a",
                                NOW - timedelta(days=1), NOW + timedelta(days=1),
                                branch_id="branch-1")
        req = request("1500", branch_id="branch-1")
        decision = revalidate_approval_retry(
            req, supervisor, supervisor, self.limits,
            claimed_delegator=self.manager,
            fresh_delegator=replace(self.manager, access_version=9),
            delegations=[delegation], now=NOW)
        self.assertEqual(decision.reason, "access_changed_revalidate")
        decision = revalidate_approval_retry(
            req, supervisor, supervisor, self.limits,
            claimed_delegator=self.manager, fresh_delegator=self.manager,
            delegations=[replace(delegation, revoked=True)], now=NOW)
        self.assertEqual(decision.reason, "delegation_not_valid")


class OwnerPreservationTest(unittest.TestCase):
    def setUp(self):
        self.owner = member("owner-1", "Owner")
        self.admin = member("admin-1", "Administrator")
        self.picker = member("picker-1", "Picker")
        self.members = [self.owner, self.admin, self.picker]

    def test_last_owner_cannot_be_demoted_deactivated_or_disabled(self):
        for change in ({"new_role": "Administrator"}, {"new_active": False},
                       {"new_user_enabled": False}):
            with self.subTest(change=change):
                decision = evaluate_owner_change(
                    self.members, "company-a", self.owner, "owner-1", **change)
                self.assertEqual((decision.allowed, decision.reason),
                                 (False, "would_leave_company_without_owner"))

    def test_atomic_transfer_promote_and_demote_together_passes(self):
        decision = evaluate_owner_changes(self.members, "company-a", self.owner, [
            OwnerChange("admin-1", new_role="Owner"),
            OwnerChange("owner-1", new_role="Administrator"),
        ])
        self.assertTrue(decision.allowed, decision)
        # Either half alone in the wrong order would strand the company.
        self.assertFalse(evaluate_owner_change(
            self.members, "company-a", self.owner, "owner-1",
            new_role="Administrator").allowed)

    def test_second_owner_allows_demotion_but_disabled_owner_does_not_count(self):
        members = [*self.members, member("owner-2", "Owner")]
        self.assertTrue(evaluate_owner_change(
            members, "company-a", self.owner, "owner-1", new_active=False).allowed)
        members[-1] = member("owner-2", "Owner", user_enabled=False)
        self.assertFalse(evaluate_owner_change(
            members, "company-a", self.owner, "owner-1", new_active=False).allowed)

    def test_admin_manages_non_owners_but_never_owner_assignments(self):
        self.assertTrue(evaluate_owner_change(
            self.members, "company-a", self.admin, "picker-1",
            new_role="Receiver").allowed)
        for target, change in (("owner-1", {"new_active": False}),
                               ("picker-1", {"new_role": "Owner"})):
            decision = evaluate_owner_change(
                self.members, "company-a", self.admin, target, **change)
            self.assertEqual(decision.reason, "owner_change_not_permitted")
        self.assertEqual(evaluate_owner_change(
            self.members, "company-a", self.picker, "picker-1",
            new_role="Receiver").reason, "membership_change_not_permitted")

    def test_actor_authority_comes_from_the_fresh_row(self):
        # Claimed Owner, but the fresh row was demoted to Administrator.
        members = [member("owner-1", "Owner"), member("owner-2", "Administrator")]
        decision = evaluate_owner_change(
            members, "company-a", member("owner-2", "Owner"), "owner-1",
            new_role="Administrator")
        self.assertEqual(decision.reason, "owner_change_not_permitted")

    def test_invalid_change_sets_fail_closed(self):
        cases = [
            ([], "no_changes"),
            ([OwnerChange("ghost", new_active=False)], "target_not_member"),
            ([OwnerChange("picker-1", new_role="Superuser")], "invalid_change"),
            ([OwnerChange("picker-1", new_active=0)], "invalid_change"),
            ([OwnerChange("picker-1", new_active=False),
              OwnerChange("picker-1", new_role="Receiver")], "duplicate_change_target"),
        ]
        for changes, reason in cases:
            with self.subTest(reason=reason):
                self.assertEqual(evaluate_owner_changes(
                    self.members, "company-a", self.owner, changes).reason, reason)
        duplicated = [*self.members, member("picker-1", "Receiver")]
        self.assertEqual(evaluate_owner_change(
            duplicated, "company-a", self.owner, "picker-1",
            new_active=False).reason, "duplicate_membership_rows")
        self.assertEqual(evaluate_owner_change(
            self.members, "company-a", member("owner-1", "Owner", company="company-b"),
            "picker-1", new_active=False).reason, "actor_not_active_member")


if __name__ == "__main__":
    unittest.main()
