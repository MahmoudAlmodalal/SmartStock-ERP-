"""SS-01 wiring: approval_policy decisions against live membership rows.

Persistence/API layer for issue #37. Memberships are re-read on every call
(immediate revocation), approval limits come from site config
``smartstock_approval_limits`` keyed by company id (or ``"*"``), and an
unconfigured operation is denied. Branch scope is derived from current
warehouse assignments. These checks do not authorize a subsequent write.
"""

from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

import frappe

from smartstock.access import AccessError, require_company_access
from smartstock.approval_policy import (
    ApprovalLimit,
    ApprovalRequest,
    COMPANY_WIDE_ROLES,
    Decision,
    Delegation,
    MembershipState,
    audit_event,
    evaluate_approval,
)

MEMBERSHIP = "SmartStock Company Membership"
COMPANY = "SmartStock Company"


def membership_state(row, *, company_active=True, user_enabled=True):
    return MembershipState(
        user=row.get("user") or "",
        company_id=row.get("company") or "",
        role=row.get("role") or "",
        active=row.get("active") == 1,
        user_enabled=bool(user_enabled),
        company_active=bool(company_active),
    )


def parse_limits(config, company_id):
    """Config rows -> ApprovalLimit tuple; malformed rows are dropped (deny)."""
    if not isinstance(config, dict):
        return ()
    rows = []
    for key in (company_id, "*"):
        value = config.get(key)
        if isinstance(value, list):
            rows.extend(value)
    limits = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            amount = Decimal(str(row.get("max_amount")))
        except (InvalidOperation, ValueError):
            continue
        operation = row.get("operation")
        currency = row.get("currency")
        if not isinstance(operation, str) or not operation:
            continue
        if not isinstance(currency, str) or not currency:
            continue
        branch_id = row.get("branch_id")
        role = row.get("role")
        if any(v is not None and (not isinstance(v, str) or not v.strip()) for v in (branch_id, role)):
            continue
        limits.append(
            ApprovalLimit(
                company_id=company_id,
                operation=operation,
                currency=currency,
                max_amount=amount,
                branch_id=branch_id if isinstance(branch_id, str) and branch_id else None,
                role=role if isinstance(role, str) and role else None,
            )
        )
    return tuple(limits)


def parse_request(body, *, company_id, default_requester):
    if not isinstance(body, dict):
        raise AccessError("validation_error", 400, "Invalid request.")
    operation = body.get("operation")
    currency = body.get("currency")
    requester = body.get("requester") or default_requester
    branch_id = body.get("branch_id")
    try:
        amount = Decimal(str(body.get("amount")))
    except (InvalidOperation, ValueError):
        amount = Decimal("NaN")
    if not isinstance(operation, str) or not operation:
        raise AccessError("validation_error", 400, "Invalid request.", {"operation": "Required."})
    if not isinstance(currency, str) or not currency:
        raise AccessError("validation_error", 400, "Invalid request.", {"currency": "Required."})
    if not isinstance(requester, str) or not requester:
        raise AccessError("validation_error", 400, "Invalid request.", {"requester": "Required."})
    if branch_id is not None and (not isinstance(branch_id, str) or not branch_id.strip()):
        raise AccessError("validation_error", 400, "Invalid request.", {"branch_id": "Expected text."})
    return ApprovalRequest(
        company_id=company_id,
        operation=operation,
        amount=amount,
        currency=currency,
        requester=requester,
        branch_id=branch_id,
        sensitive=body.get("sensitive") in (1, True, "1", "true"),
    )


def _branch_members(company_id, branch_id, rows):
    config = frappe.conf.get("smartstock_branches")
    branches = config.get(company_id) if isinstance(config, dict) else None
    branch = branches.get(branch_id) if isinstance(branches, dict) else None
    if not isinstance(branch, dict) or branch.get("active") is not True:
        return None
    warehouses = branch.get("warehouses")
    if not isinstance(warehouses, list) or not warehouses or not all(
        isinstance(name, str) and name.strip() for name in warehouses
    ):
        return None
    valid = {r.name for r in frappe.db.get_all(
        "SmartStock Warehouse", filters={"name": ["in", warehouses], "company": company_id, "active": 1},
        fields=["name"],
    )}
    if valid != set(warehouses) or not rows:
        return None
    assignments = frappe.db.get_all(
        "SmartStock Warehouse Assignment",
        filters={"warehouse": ["in", sorted(valid)], "membership": ["in", [r.name for r in rows]]},
        fields=["membership", "warehouse"],
    )
    return {r.membership for r in assignments if r.warehouse in valid}


def _fresh_members(company_id, branch_id=None):
    company_active = frappe.db.get_value(COMPANY, company_id, "active") == 1
    rows = frappe.db.get_all(
        MEMBERSHIP,
        filters={"company": company_id},
        fields=["name", "user", "company", "role", "active"],
    )
    users = {row.user for row in rows}
    enabled = {}
    if users:
        for user in frappe.db.get_all(
            "User", filters={"name": ["in", sorted(users)]}, fields=["name", "enabled"]
        ):
            enabled[user.name] = user.enabled == 1
    assigned = _branch_members(company_id, branch_id, rows) if branch_id else set()
    if assigned is None:
        return ()
    members = []
    for r in rows:
        member = membership_state(
            {"user": r.user, "company": r.company, "role": r.role, "active": r.active},
            company_active=company_active,
            user_enabled=enabled.get(r.user, False),
        )
        if branch_id and r.name in assigned:
            member = replace(member, branch_ids=frozenset({branch_id}))
        members.append(member)
    return tuple(members)


def _limits(company_id):
    return parse_limits(frappe.conf.get("smartstock_approval_limits"), company_id)


def _delegations(request, now):
    config = frappe.conf.get("smartstock_approval_delegations")
    rows = config.get(request.company_id) if isinstance(config, dict) else None
    if not isinstance(rows, list) or not request.branch_id:
        return ()
    grants = []
    for row in rows:
        if (not isinstance(row, dict) or row.get("revoked") is not False
                or row.get("branch_id") != request.branch_id or row.get("operation") != request.operation
                or row.get("currency") != request.currency
                or not all(isinstance(row.get(k), str) and row[k] for k in ("delegator", "delegate"))):
            continue
        try:
            start = datetime.fromisoformat(row["starts_at"])
            end = datetime.fromisoformat(row["ends_at"])
            cap = Decimal(str(row["max_amount"]))
            if not start <= now < end or not cap.is_finite() or cap <= 0:
                continue
        except (KeyError, TypeError, ValueError, InvalidOperation):
            continue
        grants.append(Delegation(row["delegator"], row["delegate"], request.company_id, start, end,
                                 request.branch_id, frozenset({request.operation}), cap))
    return tuple(grants)


def _decisions(request):
    members = {m.user: m for m in _fresh_members(request.company_id, request.branch_id)}
    requester = members.get(request.requester)
    if not requester or not requester.usable:
        for user in members:
            yield user, Decision(False, "requester_not_active_member")
        return
    limits = _limits(request.company_id)
    now = datetime.now(timezone.utc)
    grants = _delegations(request, now)
    for user, member in members.items():
        if user == request.requester:
            yield user, Decision(False, "self_approval_forbidden")
            continue
        direct = evaluate_approval(request, member, limits)
        available = [g for g in grants if g.delegate == user]
        if (direct.allowed or len(available) != 1 or "approve_operations" not in member.capabilities
                or (member.role not in COMPANY_WIDE_ROLES and request.branch_id not in member.branch_ids)):
            yield user, direct
            continue
        delegator = members.get(available[0].delegator)
        yield user, evaluate_approval(request, member, limits, delegator=delegator,
                                      delegations=available, now=now)


def check_approval(body):
    """Evaluate the signed-in actor as approver for one operation."""
    if not isinstance(body, dict):
        raise AccessError("validation_error", 400, "Invalid request.")
    access = require_company_access(body.get("company_id") or "")
    request = parse_request(body, company_id=access.company_id, default_requester=access.actor)
    decision = dict(_decisions(request)).get(access.actor, Decision(False, "approver_not_active_member"))
    return {
        "allowed": decision.allowed,
        "reason": decision.reason,
        "effective_limit": (
            str(decision.effective_limit) if decision.effective_limit is not None else None
        ),
        "on_behalf_of": decision.on_behalf_of,
        "audit": audit_event(
            actor=access.actor,
            company_id=access.company_id,
            operation=request.operation,
            decision=decision,
            requester=request.requester,
            branch_id=request.branch_id,
            amount=request.amount,
            currency=request.currency,
        ),
    }


def list_eligible_approvers(company_id, operation, amount, currency, requester=None, branch_id=None):
    """Route an exception: members who could approve it right now."""
    access = require_company_access(company_id or "")
    request = parse_request(
        {
            "operation": operation,
            "amount": amount,
            "currency": currency,
            "requester": requester,
            "branch_id": branch_id,
        },
        company_id=access.company_id,
        default_requester=access.actor,
    )
    return {
        "eligible_approvers": [user for user, decision in _decisions(request) if decision.allowed]
    }
