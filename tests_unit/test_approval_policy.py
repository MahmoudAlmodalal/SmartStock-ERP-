"""SS-01: companies, branches, operational roles and approval policies."""

import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from smartstock.approval_policy import (
    ROLE_CAPABILITIES,
    ApprovalLimit,
    ApprovalRequest,
    Branch,
    Delegation,
    MembershipState,
    active_owners,
    audit_event,
    authorized_company_ids,
    capabilities_for,
    eligible_approvers,
    evaluate_approval,
    member_can_access_branch,
    member_can_access_warehouse,
    resolve_limit,
    revalidate_access,
    would_leave_company_without_owner,
)

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
EUR = Decimal


def member(user, role, company="company-a", **kw):
    return MembershipState(user=user, company_id=company, role=role, **kw)


def limit(amount, operation="purchase_order", **kw):
    return ApprovalLimit("company-a", operation, "EUR", EUR(amount), **kw)


def request(amount="100", operation="purchase_order", requester="purchaser-1", **kw):
    return ApprovalRequest("company-a", operation, EUR(amount), "EUR", requester, **kw)


class RoleTest(unittest.TestCase):
    def test_all_issue_roles_exist_with_narrow_capabilities(self):
        for role in ("Owner", "Administrator", "Branch Manager", "Warehouse Supervisor",
                     "Receiver", "Picker", "Dispatcher", "Purchaser", "Sales", "Cashier",
                     "Technician", "Finance", "Auditor"):
            self.assertIn(role, ROLE_CAPABILITIES)
        self.assertEqual(capabilities_for("Picker"), ("view_catalog", "view_stock", "pick_orders"))
        self.assertNotIn("manage_memberships", capabilities_for("Administrator"))
        self.assertNotIn("approve_sensitive", capabilities_for("Branch Manager"))
        self.assertIn("approve_sensitive", capabilities_for("Finance"))
        # Auditor is read-only: no operational or approval capability.
        self.assertTrue(set(capabilities_for("Auditor")) <= {"view_catalog", "view_stock", "view_audit_history"})
        self.assertEqual(capabilities_for("Superuser"), ())
        self.assertEqual(capabilities_for(None), ())

    def test_legacy_roles_keep_their_grants(self):
        self.assertIn("manage_owner_assignments", capabilities_for("Owner"))
        self.assertEqual(capabilities_for("Warehouse Employee"), ("view_catalog", "view_stock"))
        self.assertEqual(capabilities_for("Viewer"), ("view_catalog", "view_stock"))


class BranchScopeTest(unittest.TestCase):
    def setUp(self):
        self.branch = Branch("branch-1", "company-a", warehouse_ids=frozenset({"wh-1", "wh-2"}))
        self.other = Branch("branch-2", "company-a", warehouse_ids=frozenset({"wh-3"}))

    def test_branch_assignment_scopes_warehouse_access(self):
        picker = member("picker-1", "Picker", branch_ids=frozenset({"branch-1"}))
        self.assertTrue(member_can_access_branch(picker, self.branch))
        self.assertFalse(member_can_access_branch(picker, self.other))
        self.assertTrue(member_can_access_warehouse(picker, "wh-2", [self.branch, self.other]))
        self.assertFalse(member_can_access_warehouse(picker, "wh-3", [self.branch, self.other]))

    def test_direct_warehouse_assignment_and_company_wide_roles(self):
        receiver = member("recv-1", "Receiver", warehouse_ids=frozenset({"wh-9"}))
        self.assertTrue(member_can_access_warehouse(receiver, "wh-9"))
        self.assertFalse(member_can_access_warehouse(receiver, "wh-1", [self.branch]))
        self.assertTrue(member_can_access_warehouse(member("fin-1", "Finance"), "wh-1", [self.branch]))

    def test_cross_company_and_inactive_branch_or_member_denied(self):
        picker = member("picker-1", "Picker", branch_ids=frozenset({"branch-1"}))
        self.assertFalse(member_can_access_branch(picker, replace(self.branch, company_id="company-b")))
        self.assertFalse(member_can_access_branch(picker, replace(self.branch, active=False)))
        revoked = replace(picker, active=False)
        self.assertFalse(member_can_access_warehouse(revoked, "wh-1", [self.branch]))
        self.assertEqual(revoked.capabilities, ())


class LimitResolutionTest(unittest.TestCase):
    def resolve(self, limits, **kw):
        args = dict(company_id="company-a", branch_id="branch-1", role="Branch Manager",
                    operation="purchase_order", currency="EUR")
        return resolve_limit(limits, **{**args, **kw})

    def test_most_specific_limit_wins(self):
        limits = [limit("10000"), limit("5000", branch_id="branch-1"),
                  limit("2000", branch_id="branch-1", role="Branch Manager"),
                  limit("99999", role="Owner"), limit("88888", branch_id="branch-2")]
        self.assertEqual(self.resolve(limits), EUR("2000"))
        self.assertEqual(self.resolve(limits, branch_id="branch-2"), EUR("88888"))
        self.assertEqual(self.resolve(limits, branch_id=None), EUR("10000"))

    def test_operation_wildcard_and_currency_and_company_must_match(self):
        self.assertEqual(self.resolve([limit("700", operation="*")]), EUR("700"))
        self.assertIsNone(self.resolve([limit("700", operation="refund")]))
        self.assertIsNone(self.resolve([replace(limit("700"), currency="USD")]))
        self.assertIsNone(self.resolve([replace(limit("700"), company_id="company-b")]))

    def test_ties_and_invalid_limits_fail_closed(self):
        tied = [limit("3000", branch_id="branch-1"), limit("1500", branch_id="branch-1")]
        self.assertEqual(self.resolve(tied), EUR("1500"))
        self.assertIsNone(self.resolve([limit("-5"), limit("NaN"), limit("Infinity")]))
        self.assertIsNone(self.resolve([]))


class ApprovalTest(unittest.TestCase):
    def setUp(self):
        self.manager = member("manager-1", "Branch Manager", branch_ids=frozenset({"branch-1"}))
        self.limits = [limit("2000", branch_id="branch-1", role="Branch Manager")]

    def test_within_limit_in_assigned_branch_approved(self):
        decision = evaluate_approval(request("2000", branch_id="branch-1"), self.manager, self.limits)
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.effective_limit, EUR("2000"))

    def test_over_limit_and_unconfigured_operation_denied(self):
        over = evaluate_approval(request("2000.01", branch_id="branch-1"), self.manager, self.limits)
        self.assertEqual((over.allowed, over.reason), (False, "amount_exceeds_limit"))
        none = evaluate_approval(request("1", operation="refund", branch_id="branch-1"),
                                 self.manager, self.limits)
        self.assertEqual(none.reason, "no_approval_limit_configured")

    def test_cross_company_revoked_and_outside_branch_denied(self):
        req = request("100", branch_id="branch-1")
        self.assertEqual(evaluate_approval(req, member("m", "Branch Manager", company="company-b",
                                                       branch_ids=frozenset({"branch-1"})), self.limits).reason,
                         "approver_not_active_member")
        self.assertEqual(evaluate_approval(req, replace(self.manager, active=False), self.limits).reason,
                         "approver_not_active_member")
        self.assertEqual(evaluate_approval(req, replace(self.manager, user_enabled=False), self.limits).reason,
                         "approver_not_active_member")
        outside = member("manager-2", "Branch Manager", branch_ids=frozenset({"branch-2"}))
        self.assertEqual(evaluate_approval(req, outside, self.limits).reason, "approver_outside_branch")

    def test_role_without_approval_capability_denied(self):
        picker = member("picker-1", "Picker", branch_ids=frozenset({"branch-1"}))
        decision = evaluate_approval(request("100", branch_id="branch-1"), picker,
                                     [limit("2000", branch_id="branch-1")])
        self.assertEqual(decision.reason, "approver_lacks_capability")

    def test_sensitive_operation_needs_independent_sensitive_approver(self):
        req = request("100", operation="stock_adjustment", requester="finance-1")
        limits = [limit("5000", operation="stock_adjustment", role="Finance"),
                  limit("5000", operation="stock_adjustment", role="Branch Manager")]
        finance = member("finance-1", "Finance")
        self.assertEqual(evaluate_approval(req, finance, limits).reason, "self_approval_forbidden")
        manager = member("manager-1", "Branch Manager")
        self.assertEqual(evaluate_approval(req, manager, limits).reason,
                         "approver_lacks_sensitive_capability")
        other_finance = member("finance-2", "Finance")
        self.assertTrue(evaluate_approval(req, other_finance, limits).allowed)

    def test_self_approval_only_within_own_non_sensitive_limit(self):
        req = request("1500", requester="manager-1", branch_id="branch-1")
        self.assertTrue(evaluate_approval(req, self.manager, self.limits).allowed)
        over = request("2500", requester="manager-1", branch_id="branch-1")
        self.assertEqual(evaluate_approval(over, self.manager, self.limits).reason,
                         "independent_approver_required")

    def test_invalid_amounts_denied(self):
        for amount in ("0", "-1", "NaN", "Infinity"):
            decision = evaluate_approval(request(amount, branch_id="branch-1"), self.manager, self.limits)
            self.assertEqual(decision.reason, "invalid_amount", amount)


class DelegationTest(unittest.TestCase):
    def setUp(self):
        self.manager = member("manager-1", "Branch Manager", branch_ids=frozenset({"branch-1"}))
        self.supervisor = member("supervisor-1", "Warehouse Supervisor",
                                 branch_ids=frozenset({"branch-1"}))
        self.limits = [limit("2000", branch_id="branch-1", role="Branch Manager"),
                       limit("500", branch_id="branch-1", role="Warehouse Supervisor")]
        self.delegation = Delegation(
            "manager-1", "supervisor-1", "company-a",
            NOW - timedelta(days=1), NOW + timedelta(days=6),
            branch_id="branch-1", operations=frozenset({"purchase_order"}),
            max_amount=EUR("1200"),
        )

    def decide(self, amount="1000", delegation=None, delegator=None, now=NOW, **req_kw):
        return evaluate_approval(
            request(amount, branch_id="branch-1", **req_kw), self.supervisor, self.limits,
            delegator=self.manager if delegator is None else delegator,
            delegations=[self.delegation if delegation is None else delegation], now=now,
        )

    def test_delegation_extends_to_delegator_limit_capped_by_delegation(self):
        decision = self.decide("1200")
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.on_behalf_of, "manager-1")
        self.assertEqual(decision.effective_limit, EUR("1200"))
        self.assertEqual(self.decide("1200.01").reason, "amount_exceeds_limit")

    def test_own_authority_is_not_attributed_to_delegator(self):
        decision = self.decide("400")
        self.assertTrue(decision.allowed)
        self.assertIsNone(decision.on_behalf_of)

    def test_expired_revoked_wrong_scope_and_naive_time_denied(self):
        self.assertEqual(self.decide(now=NOW + timedelta(days=6)).reason, "delegation_not_valid")
        self.assertEqual(self.decide(delegation=replace(self.delegation, revoked=True)).reason,
                         "delegation_not_valid")
        self.assertEqual(self.decide(delegation=replace(self.delegation, branch_id="branch-2")).reason,
                         "delegation_not_valid")
        self.assertEqual(self.decide(delegation=replace(
            self.delegation, operations=frozenset({"refund"}))).reason, "delegation_not_valid")
        self.assertEqual(self.decide(now=NOW.replace(tzinfo=None)).reason, "delegation_not_valid")

    def test_revoked_delegator_and_self_delegation_denied(self):
        self.assertEqual(self.decide(delegator=replace(self.manager, active=False)).reason,
                         "delegator_not_active_member")
        selfish = replace(self.delegation, delegator="supervisor-1")
        self.assertEqual(self.decide(delegation=selfish,
                                     delegator=self.supervisor).reason, "delegation_not_valid")

    def test_delegation_cannot_launder_self_approval(self):
        # Requester is the delegator: the delegate approving for them is not independent.
        decision = self.decide("1000", requester="manager-1")
        self.assertFalse(decision.allowed)
        sensitive = evaluate_approval(
            request("100", operation="stock_adjustment", requester="supervisor-1"),
            self.supervisor,
            [limit("5000", operation="stock_adjustment", role="Finance")],
            delegator=member("finance-1", "Finance"),
            delegations=[Delegation("finance-1", "supervisor-1", "company-a",
                                    NOW - timedelta(days=1), NOW + timedelta(days=1))],
            now=NOW,
        )
        self.assertEqual(sensitive.reason, "self_approval_forbidden")


class RoutingOwnerAndRevalidationTest(unittest.TestCase):
    def test_eligible_approvers_excludes_requester_revoked_and_over_limit(self):
        limits = [limit("2000", role="Branch Manager"), limit("500", role="Warehouse Supervisor")]
        candidates = [
            member("manager-1", "Branch Manager", branch_ids=frozenset({"branch-1"})),
            member("manager-2", "Branch Manager", branch_ids=frozenset({"branch-1"}), active=False),
            member("supervisor-1", "Warehouse Supervisor", branch_ids=frozenset({"branch-1"})),
            member("picker-1", "Picker", branch_ids=frozenset({"branch-1"})),
        ]
        req = request("1500", requester="manager-1", branch_id="branch-1")
        self.assertEqual(eligible_approvers(req, candidates, limits, now=NOW), ())

        candidates.append(member("manager-3", "Branch Manager", branch_ids=frozenset({"branch-1"})))
        self.assertEqual(eligible_approvers(req, candidates, limits, now=NOW), ("manager-3",))

    def test_at_least_one_active_owner_is_preserved(self):
        members = [member("owner-1", "Owner"), member("admin-1", "Administrator"),
                   member("owner-2", "Owner", user_enabled=False)]
        self.assertEqual(active_owners(members, "company-a"), ("owner-1",))
        self.assertTrue(would_leave_company_without_owner(
            members, "company-a", "owner-1", new_role="Administrator"))
        self.assertTrue(would_leave_company_without_owner(
            members, "company-a", "owner-1", new_active=False))
        self.assertFalse(would_leave_company_without_owner(members, "company-a", "owner-1"))
        members.append(member("owner-3", "Owner"))
        self.assertFalse(would_leave_company_without_owner(
            members, "company-a", "owner-1", new_active=False))

    def test_revalidation_catches_revocation_role_change_and_company_switch(self):
        claimed = member("picker-1", "Picker", access_version=3)
        self.assertTrue(revalidate_access(claimed, claimed, capability="pick_orders").allowed)
        self.assertEqual(revalidate_access(claimed, replace(claimed, active=False)).reason,
                         "access_revoked")
        self.assertEqual(revalidate_access(claimed, replace(claimed, access_version=4)).reason,
                         "access_changed_revalidate")
        self.assertEqual(revalidate_access(claimed, replace(claimed, role="Viewer")).reason,
                         "access_changed_revalidate")
        self.assertEqual(revalidate_access(claimed, replace(claimed, company_id="company-b")).reason,
                         "access_scope_changed")
        self.assertEqual(revalidate_access(claimed, claimed, capability="dispatch_orders").reason,
                         "capability_not_granted")
        self.assertEqual(revalidate_access(claimed, None).reason, "access_revoked")

    def test_company_switching_only_to_active_memberships(self):
        members = [member("user-1", "Owner"),
                   member("user-1", "Picker", company="company-b"),
                   member("user-1", "Viewer", company="company-c", active=False),
                   member("user-1", "Viewer", company="company-d", company_active=False),
                   member("user-2", "Owner", company="company-e")]
        self.assertEqual(authorized_company_ids(members, "user-1"), ("company-a", "company-b"))

    def test_audit_event_preserves_original_actor_over_service_identity(self):
        decision = evaluate_approval(
            request("100", branch_id="branch-1"),
            member("manager-1", "Branch Manager", branch_ids=frozenset({"branch-1"})),
            [limit("2000", branch_id="branch-1", role="Branch Manager")],
        )
        event = audit_event(actor="manager-1", requester="purchaser-1", company_id="company-a",
                            branch_id="branch-1", operation="purchase_order",
                            amount=EUR("100"), currency="EUR", decision=decision,
                            service_identity="SmartStock Posting", at=NOW)
        self.assertEqual(event["actor"], "manager-1")
        self.assertEqual(event["service_identity"], "SmartStock Posting")
        self.assertTrue(event["allowed"])
        self.assertEqual(event["effective_limit"], "2000")
        self.assertEqual(event["at"], NOW.isoformat())


if __name__ == "__main__":
    unittest.main()
