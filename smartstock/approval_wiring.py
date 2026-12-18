"""SS-01 wiring: approval_policy decisions against live membership rows.

Persistence/API layer for issue #37. Memberships are re-read on every call
(immediate revocation), approval limits come from site config
``smartstock_approval_limits`` keyed by company id (or ``"*"``), and an
unconfigured operation is denied, never unlimited. Membership rows carry no
branch assignments yet, so branch-scoped requests fail closed for
non-company-wide roles until branch assignment fields land.
"""

from decimal import Decimal, InvalidOperation

import frappe

from smartstock.access import AccessError, require_company_access
from smartstock.approval_policy import (
    ApprovalLimit,
    ApprovalRequest,
    MembershipState,
    audit_event,
    eligible_approvers,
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
    branch_id = body.get("branch_id") or None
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
    if branch_id is not None and not isinstance(branch_id, str):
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


def _fresh_members(company_id):
    company_active = frappe.db.get_value(COMPANY, company_id, "active") == 1
    rows = frappe.db.get_all(
        MEMBERSHIP,
        filters={"company": company_id},
        fields=["user", "company", "role", "active"],
    )
    users = {row.user for row in rows}
    enabled = {}
    if users:
        for user in frappe.db.get_all(
            "User", filters={"name": ["in", sorted(users)]}, fields=["name", "enabled"]
        ):
            enabled[user.name] = user.enabled == 1
    return tuple(
        membership_state(
            {"user": r.user, "company": r.company, "role": r.role, "active": r.active},
            company_active=company_active,
            user_enabled=enabled.get(r.user, False),
        )
        for r in rows
    )


def _limits(company_id):
    return parse_limits(frappe.conf.get("smartstock_approval_limits"), company_id)


def check_approval(body):
    """Evaluate the signed-in actor as approver for one operation."""
    if not isinstance(body, dict):
        raise AccessError("validation_error", 400, "Invalid request.")
    access = require_company_access(body.get("company_id") or "")
    request = parse_request(body, company_id=access.company_id, default_requester=access.actor)
    members = _fresh_members(access.company_id)
    approver = next((m for m in members if m.user == access.actor), None)
    decision = evaluate_approval(request, approver, _limits(access.company_id))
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
    members = _fresh_members(access.company_id)
    return {
        "eligible_approvers": list(
            eligible_approvers(request, members, _limits(access.company_id))
        )
    }
