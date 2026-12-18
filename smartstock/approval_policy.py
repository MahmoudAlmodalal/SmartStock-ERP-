"""SS-01 core policy: companies, branches, operational roles and approvals.

Pure, fail-closed rules with no Frappe dependency, so every write path can
revalidate against freshly read membership/assignment rows (immediate
revocation, stale sessions) and unit tests can pin the semantics. Callers
own persistence; this module only decides.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

READ_CAPABILITIES = ("view_catalog", "view_stock")

# Canonical role -> capability map. Legacy roles keep their exact grants;
# operational roles get only their own narrow capabilities.
ROLE_CAPABILITIES = {
    "Owner": (
        *READ_CAPABILITIES,
        "manage_company_profile",
        "manage_memberships",
        "manage_owner_assignments",
        "review_supplier_price_proposals",
        "approve_operations",
        "approve_sensitive",
        "view_audit_history",
    ),
    "Administrator": (
        *READ_CAPABILITIES,
        "manage_company_profile",
        "manage_non_owner_memberships",
        "manage_catalog",
        "manage_locations",
        "manage_orders",
        "manage_invoices",
        "manage_stock_counts",
        "configure_pc",
        "assemble_pc",
        "approve_operations",
        "approve_sensitive",
        "view_audit_history",
    ),
    "Branch Manager": (
        *READ_CAPABILITIES,
        "manage_locations",
        "manage_orders",
        "manage_stock_counts",
        "approve_operations",
    ),
    "Warehouse Supervisor": (
        *READ_CAPABILITIES,
        "manage_locations",
        "manage_stock_counts",
        "approve_operations",
    ),
    "Receiver": (*READ_CAPABILITIES, "receive_stock"),
    "Picker": (*READ_CAPABILITIES, "pick_orders"),
    "Dispatcher": (*READ_CAPABILITIES, "dispatch_orders"),
    "Purchaser": (*READ_CAPABILITIES, "manage_purchasing"),
    "Sales": (*READ_CAPABILITIES, "manage_orders"),
    "Cashier": (*READ_CAPABILITIES, "record_payments"),
    "Technician": (*READ_CAPABILITIES, "configure_pc", "assemble_pc"),
    "Finance": (
        *READ_CAPABILITIES,
        "manage_invoices",
        "approve_operations",
        "approve_sensitive",
        "view_audit_history",
    ),
    "Auditor": (*READ_CAPABILITIES, "view_audit_history"),
    "Warehouse Employee": READ_CAPABILITIES,
    "Viewer": READ_CAPABILITIES,
}

OPERATIONAL_ROLES = tuple(ROLE_CAPABILITIES)
# Read-only roles must never pick up operational grant flags.
READ_ONLY_ROLES = frozenset({"Viewer", "Auditor"})
# Roles whose authority is company-wide; everyone else is branch/warehouse scoped.
COMPANY_WIDE_ROLES = frozenset({"Owner", "Administrator", "Finance", "Auditor"})
RECEIVING_ROLES = frozenset(
    {"Owner", "Administrator", "Branch Manager", "Warehouse Supervisor", "Receiver", "Warehouse Employee"}
)
# Operations that always need an independent approver, whatever the amount.
SENSITIVE_OPERATIONS = frozenset(
    {"stock_adjustment", "financial_correction", "price_override", "membership_change", "ownership_change"}
)


def capabilities_for(role: object) -> tuple[str, ...]:
    return ROLE_CAPABILITIES.get(role, ()) if isinstance(role, str) else ()


@dataclass(frozen=True)
class Branch:
    branch_id: str
    company_id: str
    active: bool = True
    warehouse_ids: frozenset = frozenset()  # branch-to-warehouse assignments


@dataclass(frozen=True)
class MembershipState:
    """A freshly read membership row; never trust a cached copy for writes."""

    user: str
    company_id: str
    role: str
    active: bool = True
    user_enabled: bool = True
    company_active: bool = True
    branch_ids: frozenset = frozenset()  # assigned branches
    warehouse_ids: frozenset = frozenset()  # direct warehouse assignments
    access_version: int = 0  # bumped on any revocation/role/scope change

    @property
    def usable(self) -> bool:
        return bool(
            self.user and self.company_id and self.active and self.user_enabled
            and self.company_active and self.role in ROLE_CAPABILITIES
        )

    @property
    def capabilities(self) -> tuple[str, ...]:
        return capabilities_for(self.role) if self.usable else ()


@dataclass(frozen=True)
class ApprovalLimit:
    """Configurable limit by company, branch, role and operation.

    ``branch_id=None`` is company-wide, ``role=None`` is any role and
    ``operation="*"`` is any operation; exact matches beat wildcards.
    """

    company_id: str
    operation: str
    currency: str
    max_amount: Decimal
    branch_id: str | None = None
    role: str | None = None


@dataclass(frozen=True)
class Delegation:
    """Temporary delegation; never widens the delegator's own authority."""

    delegator: str
    delegate: str
    company_id: str
    starts_at: datetime
    ends_at: datetime
    branch_id: str | None = None
    operations: frozenset = frozenset()  # empty = any operation the delegator may approve
    max_amount: Decimal | None = None
    revoked: bool = False


@dataclass(frozen=True)
class ApprovalRequest:
    company_id: str
    operation: str
    amount: Decimal
    currency: str
    requester: str
    branch_id: str | None = None
    sensitive: bool = False


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str
    effective_limit: Decimal | None = None
    on_behalf_of: str | None = None  # delegator, when acting under delegation


def _deny(reason: str) -> Decision:
    return Decision(False, reason)


def _valid_amount(value: object) -> bool:
    return isinstance(value, Decimal) and value.is_finite() and value >= 0


def resolve_limit(limits, *, company_id, branch_id, role, operation, currency):
    """Most specific matching limit; ties take the smallest (most restrictive).

    Returns None when no policy applies, which callers must treat as deny:
    an unconfigured operation is not an unlimited one.
    """
    best_score = None
    best_amount = None
    for limit in limits or ():
        if (
            limit.company_id != company_id or limit.currency != currency
            or not _valid_amount(limit.max_amount)
            or (limit.branch_id is not None and limit.branch_id != branch_id)
            or (limit.role is not None and limit.role != role)
            or limit.operation not in (operation, "*")
        ):
            continue
        score = (limit.branch_id is not None, limit.role is not None, limit.operation == operation)
        if best_score is None or score > best_score:
            best_score, best_amount = score, limit.max_amount
        elif score == best_score:
            best_amount = min(best_amount, limit.max_amount)
    return best_amount


def member_can_access_branch(member: MembershipState, branch: Branch) -> bool:
    if not member.usable or not branch.active or branch.company_id != member.company_id:
        return False
    return member.role in COMPANY_WIDE_ROLES or branch.branch_id in member.branch_ids


def member_can_access_warehouse(member: MembershipState, warehouse_id: str, branches=()) -> bool:
    """Direct assignment, or via an assigned active branch of the same company."""
    if not member.usable or not warehouse_id:
        return False
    if member.role in COMPANY_WIDE_ROLES or warehouse_id in member.warehouse_ids:
        return True
    return any(
        warehouse_id in branch.warehouse_ids and member_can_access_branch(member, branch)
        for branch in branches or ()
    )


def _delegation_for(delegations, request, approver, now):
    """The single usable delegation for this approver, or None (fail closed)."""
    if not isinstance(now, datetime) or now.tzinfo is None:
        return None
    usable = []
    for delegation in delegations or ():
        if (
            delegation.delegate != approver.user or delegation.delegator == approver.user
            or delegation.company_id != request.company_id or delegation.revoked
            or (delegation.branch_id is not None and delegation.branch_id != request.branch_id)
            or (delegation.operations and request.operation not in delegation.operations)
            or delegation.starts_at.tzinfo is None or delegation.ends_at.tzinfo is None
            or not delegation.starts_at <= now < delegation.ends_at
            or (delegation.max_amount is not None and not _valid_amount(delegation.max_amount))
        ):
            continue
        usable.append(delegation)
    # Overlapping delegations from different delegators are ambiguous.
    return usable[0] if len({d.delegator for d in usable}) == 1 and usable else None


def evaluate_approval(request, approver, limits, *, delegator=None, delegations=(), now=None):
    """Decide one approval against freshly read approver/delegator state.

    ``delegator`` is the delegator's fresh MembershipState when the approver
    claims a delegation; without it a delegation grants nothing.
    """
    if not isinstance(request, ApprovalRequest) or not _valid_amount(request.amount) or request.amount == 0:
        return _deny("invalid_amount")
    if not request.company_id or not request.operation or not request.currency or not request.requester:
        return _deny("invalid_request")
    if approver is None or not approver.usable or approver.company_id != request.company_id:
        return _deny("approver_not_active_member")
    sensitive = request.sensitive or request.operation in SENSITIVE_OPERATIONS
    if "approve_operations" not in approver.capabilities and delegator is None:
        return _deny("approver_lacks_capability")
    if sensitive and "approve_sensitive" not in approver.capabilities and delegator is None:
        return _deny("approver_lacks_sensitive_capability")
    if (
        request.branch_id is not None
        and approver.role not in COMPANY_WIDE_ROLES
        and request.branch_id not in approver.branch_ids
        and delegator is None
    ):
        return _deny("approver_outside_branch")

    own_limit = resolve_limit(
        limits, company_id=request.company_id, branch_id=request.branch_id,
        role=approver.role, operation=request.operation, currency=request.currency,
    )
    on_behalf_of = None
    effective = own_limit
    if delegator is not None:
        delegation = _delegation_for(delegations, request, approver, now)
        if delegation is None or delegation.delegator != delegator.user:
            return _deny("delegation_not_valid")
        if not delegator.usable or delegator.company_id != request.company_id:
            return _deny("delegator_not_active_member")
        if "approve_operations" not in delegator.capabilities or (
            sensitive and "approve_sensitive" not in delegator.capabilities
        ):
            return _deny("delegator_lacks_capability")
        if (
            request.branch_id is not None and delegator.role not in COMPANY_WIDE_ROLES
            and request.branch_id not in delegator.branch_ids
        ):
            return _deny("delegator_outside_branch")
        delegator_limit = resolve_limit(
            limits, company_id=request.company_id, branch_id=request.branch_id,
            role=delegator.role, operation=request.operation, currency=request.currency,
        )
        if delegator_limit is None:
            return _deny("no_approval_limit_configured")
        # Delegation caps at the delegator's limit (and its own ceiling);
        # it never adds to whatever the delegate could already approve.
        delegated = delegator_limit
        if delegation.max_amount is not None:
            delegated = min(delegated, delegation.max_amount)
        own_authority = (
            own_limit is not None and request.amount <= own_limit
            and "approve_operations" in approver.capabilities
            and (not sensitive or "approve_sensitive" in approver.capabilities)
            and (request.branch_id is None or approver.role in COMPANY_WIDE_ROLES
                 or request.branch_id in approver.branch_ids)
        )
        # Attribute to the delegate's own authority when it already covers
        # the request; otherwise the approval is on the delegator's behalf.
        effective = own_limit if own_authority else delegated
        on_behalf_of = None if own_authority else delegator.user

    if effective is None:
        return _deny("no_approval_limit_configured")
    # Independent approval: sensitive work, and anything beyond the
    # requester's own authority, can never be approved by the requester,
    # directly or through a delegation from/to themselves.
    if on_behalf_of is not None and on_behalf_of == request.requester:
        # Approving with the requester's own delegated authority is not
        # independent approval, whatever the amount.
        return _deny("self_approval_forbidden")
    if approver.user == request.requester:
        if sensitive:
            return _deny("self_approval_forbidden")
        if request.amount > effective:
            return _deny("independent_approver_required")
    if request.amount > effective:
        return Decision(False, "amount_exceeds_limit", effective, on_behalf_of)
    return Decision(True, "approved", effective, on_behalf_of)


def eligible_approvers(request, candidates, limits, *, now=None, delegations=(), members_by_user=None):
    """Route an exception: every candidate who could approve it right now."""
    members_by_user = members_by_user or {}
    eligible = []
    for candidate in candidates or ():
        delegator = None
        delegation = _delegation_for(delegations, request, candidate, now) if now else None
        if delegation is not None:
            delegator = members_by_user.get(delegation.delegator)
        decision = evaluate_approval(
            request, candidate, limits, delegator=delegator, delegations=delegations, now=now
        )
        # Routing means someone other than the requester.
        if decision.allowed and candidate.user != request.requester:
            eligible.append(candidate.user)
    return tuple(eligible)


def active_owners(members, company_id):
    return tuple(
        m.user for m in members or ()
        if m.company_id == company_id and m.role == "Owner" and m.usable
    )


def would_leave_company_without_owner(members, company_id, user, *, new_role=None, new_active=None):
    """True when applying this role/active change removes the last active owner."""
    owners = set(active_owners(members, company_id))
    target = next((m for m in members or () if m.user == user and m.company_id == company_id), None)
    if target is None or user not in owners:
        return False
    still_owner = (new_role or target.role) == "Owner" and (
        target.active if new_active is None else new_active
    ) and target.user_enabled and target.company_active
    return not still_owner and len(owners) == 1


def revalidate_access(claimed: MembershipState, fresh: MembershipState | None, *, capability=None):
    """Re-check a session's claimed access against freshly read state.

    Any revocation, role/scope change (access_version bump), company switch
    or deactivation since the claim was issued denies the write/download.
    """
    if claimed is None or fresh is None or not fresh.usable:
        return _deny("access_revoked")
    if (claimed.user, claimed.company_id) != (fresh.user, fresh.company_id):
        return _deny("access_scope_changed")
    if claimed.access_version != fresh.access_version or claimed.role != fresh.role:
        return _deny("access_changed_revalidate")
    if capability is not None and capability not in fresh.capabilities:
        return _deny("capability_not_granted")
    return Decision(True, "access_current")


def authorized_company_ids(members, user):
    """Companies this user may switch into right now (fresh memberships only)."""
    return tuple(sorted({m.company_id for m in members or () if m.user == user and m.usable}))


def audit_event(*, actor, company_id, operation, decision, requester=None, branch_id=None,
                amount=None, currency=None, service_identity=None, at=None):
    """Actor/approval history row; a posting service identity never replaces
    the original user attribution."""
    return {
        "actor": actor,
        "requester": requester,
        "on_behalf_of": decision.on_behalf_of if decision else None,
        "company_id": company_id,
        "branch_id": branch_id,
        "operation": operation,
        "amount": str(amount) if amount is not None else None,
        "currency": currency,
        "allowed": bool(decision and decision.allowed),
        "reason": decision.reason if decision else "no_decision",
        "effective_limit": (
            str(decision.effective_limit) if decision and decision.effective_limit is not None else None
        ),
        "service_identity": service_identity,
        "at": at.isoformat() if isinstance(at, datetime) else at,
    }
