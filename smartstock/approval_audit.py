"""SS-01 (#37) approval audit records, write/retry revalidation, owner guard.

Pure, fail-closed rules on top of ``approval_policy`` (which decides who may
approve). This module covers the three things around that decision:

- an immutable, hash-chained ``ApprovalAuditRecord`` per approval attempt,
  including denials, so history cannot be quietly rewritten or replayed
  under a reused idempotency key with different content;
- permission revalidation at write time and on retry: an earlier approval
  or a session's claimed access never carries over a revocation, role or
  scope change -- the fresh membership row decides, every time;
- owner preservation for membership changes, evaluated atomically over a
  whole change set (a transfer that demotes one owner and promotes another
  passes; any set leaving the company without an active owner fails).

Callers own persistence; records serialise to plain dicts for storage.
A posting service identity is recorded alongside, never instead of, the
original actor/requester attribution.
"""

import hashlib
import json
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal, InvalidOperation

from smartstock.approval_policy import (
    ROLE_CAPABILITIES,
    ApprovalRequest,
    Decision,
    MembershipState,
    active_owners,
    evaluate_approval,
    member_can_access_branch,
    member_can_access_warehouse,
    revalidate_access,
)


class AuditError(ValueError):
    pass


_RECORD_FIELDS = (
    "idempotency_key", "attempt", "company_id", "branch_id", "operation",
    "requester", "actor", "actor_company_id", "actor_role", "access_version",
    "on_behalf_of", "amount", "currency", "allowed", "reason",
    "effective_limit", "service_identity", "at", "previous_fingerprint",
    "fingerprint",
)


@dataclass(frozen=True)
class ApprovalAuditRecord:
    idempotency_key: str
    attempt: int
    company_id: str
    branch_id: str | None
    operation: str
    requester: str
    actor: str
    actor_company_id: str
    actor_role: str
    access_version: int
    on_behalf_of: str | None
    amount: Decimal
    currency: str
    allowed: bool
    reason: str
    effective_limit: Decimal | None
    service_identity: str | None
    at: datetime
    previous_fingerprint: str = ""
    fingerprint: str = ""

    def _payload(self):
        return {
            "idempotency_key": self.idempotency_key,
            "attempt": self.attempt,
            "company_id": self.company_id,
            "branch_id": self.branch_id,
            "operation": self.operation,
            "requester": self.requester,
            "actor": self.actor,
            "actor_company_id": self.actor_company_id,
            "actor_role": self.actor_role,
            "access_version": self.access_version,
            "on_behalf_of": self.on_behalf_of,
            "amount": str(self.amount),
            "currency": self.currency,
            "allowed": self.allowed,
            "reason": self.reason,
            "effective_limit": (
                str(self.effective_limit) if self.effective_limit is not None else None
            ),
            "service_identity": self.service_identity,
            "at": self.at.isoformat(),
            "previous_fingerprint": self.previous_fingerprint,
        }

    def computed_fingerprint(self):
        canonical = json.dumps(self._payload(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()

    def to_dict(self):
        return {**self._payload(), "fingerprint": self.fingerprint}


def build_audit_record(request, decision, actor, *, at, idempotency_key,
                       attempt=1, service_identity=None, previous_fingerprint=""):
    """Build the audit record for one approval attempt, allowed or denied.

    ``actor`` is the freshly read membership row the decision was made
    against; a revoked actor's denial is still recorded with that state.
    """
    if not isinstance(request, ApprovalRequest) or not isinstance(decision, Decision):
        raise AuditError("Expected an approval request and decision.")
    if not isinstance(actor, MembershipState) or not actor.user:
        raise AuditError("Expected the actor's membership state.")
    if not isinstance(at, datetime) or at.tzinfo is None:
        raise AuditError("Expected a timezone-aware timestamp.")
    if not isinstance(idempotency_key, str) or not idempotency_key.strip():
        raise AuditError("Expected an idempotency key.")
    if type(attempt) is not int or attempt < 1:
        raise AuditError("Attempt must be a positive whole number.")
    if not isinstance(previous_fingerprint, str):
        raise AuditError("Expected the previous record fingerprint.")
    record = ApprovalAuditRecord(
        idempotency_key=idempotency_key,
        attempt=attempt,
        company_id=request.company_id,
        branch_id=request.branch_id,
        operation=request.operation,
        requester=request.requester,
        actor=actor.user,
        actor_company_id=actor.company_id,
        actor_role=actor.role,
        access_version=actor.access_version,
        on_behalf_of=decision.on_behalf_of,
        amount=request.amount,
        currency=request.currency,
        allowed=decision.allowed,
        reason=decision.reason,
        effective_limit=decision.effective_limit,
        service_identity=service_identity,
        at=at,
        previous_fingerprint=previous_fingerprint,
    )
    return replace(record, fingerprint=record.computed_fingerprint())


def audit_record_from_dict(data):
    """Strict inverse of ``to_dict``; anything malformed is refused."""
    if not isinstance(data, dict) or set(data) != set(_RECORD_FIELDS):
        raise AuditError("Audit record fields do not match the schema.")
    try:
        amount = Decimal(data["amount"])
        limit = Decimal(data["effective_limit"]) if data["effective_limit"] is not None else None
        at = datetime.fromisoformat(data["at"])
    except (InvalidOperation, TypeError, ValueError):
        raise AuditError("Audit record values are malformed.") from None
    if at.tzinfo is None or not amount.is_finite() or amount < 0 \
            or (limit is not None and (not limit.is_finite() or limit < 0)) \
            or type(data["attempt"]) is not int or data["attempt"] < 1 \
            or type(data["allowed"]) is not bool \
            or type(data["access_version"]) is not int:
        raise AuditError("Audit record values are malformed.")
    for field in ("idempotency_key", "company_id", "operation", "requester",
                  "actor", "actor_company_id", "actor_role", "currency", "reason",
                  "previous_fingerprint", "fingerprint"):
        if not isinstance(data[field], str):
            raise AuditError("Audit record values are malformed.")
    for field in ("branch_id", "on_behalf_of", "service_identity"):
        if data[field] is not None and not isinstance(data[field], str):
            raise AuditError("Audit record values are malformed.")
    record = ApprovalAuditRecord(
        idempotency_key=data["idempotency_key"], attempt=data["attempt"],
        company_id=data["company_id"], branch_id=data["branch_id"],
        operation=data["operation"], requester=data["requester"],
        actor=data["actor"], actor_company_id=data["actor_company_id"],
        actor_role=data["actor_role"], access_version=data["access_version"],
        on_behalf_of=data["on_behalf_of"], amount=amount, currency=data["currency"],
        allowed=data["allowed"], reason=data["reason"], effective_limit=limit,
        service_identity=data["service_identity"], at=at,
        previous_fingerprint=data["previous_fingerprint"],
        fingerprint=data["fingerprint"],
    )
    if record.fingerprint != record.computed_fingerprint():
        raise AuditError("Audit record fingerprint does not match its content.")
    return record


@dataclass(frozen=True)
class ChainResult:
    ok: bool
    reason: str
    index: int | None = None  # first offending record, when not ok


def verify_audit_chain(records):
    """Verify fingerprints, hash links, ordering and attempt sequences."""
    seen_keys = {}
    previous = ""
    last_at = None
    for index, record in enumerate(records or ()):
        if not isinstance(record, ApprovalAuditRecord):
            return ChainResult(False, "not_an_audit_record", index)
        if record.fingerprint != record.computed_fingerprint():
            return ChainResult(False, "fingerprint_mismatch", index)
        if record.previous_fingerprint != previous:
            return ChainResult(False, "chain_link_broken", index)
        if last_at is not None and record.at < last_at:
            return ChainResult(False, "timestamps_out_of_order", index)
        identity = (record.idempotency_key, record.attempt)
        if identity in seen_keys:
            return ChainResult(False, "duplicate_attempt", index)
        attempts = seen_keys.setdefault(record.idempotency_key, [])
        if attempts and record.attempt != attempts[-1] + 1:
            return ChainResult(False, "attempt_sequence_broken", index)
        if not attempts and record.attempt != 1:
            return ChainResult(False, "attempt_sequence_broken", index)
        attempts.append(record.attempt)
        seen_keys[identity] = True
        previous = record.fingerprint
        last_at = record.at
    return ChainResult(True, "chain_intact")


def append_audit_record(records, record):
    """Append to a chain; exact replays are no-ops, conflicts raise.

    Returns ``(records, appended)``. Reusing an idempotency key+attempt
    with different content, or linking to anything but the current head,
    is refused so a retry can never rewrite approval history.
    """
    records = tuple(records or ())
    if not isinstance(record, ApprovalAuditRecord) \
            or record.fingerprint != record.computed_fingerprint():
        raise AuditError("Audit record fingerprint does not match its content.")
    for existing in records:
        if (existing.idempotency_key, existing.attempt) == \
                (record.idempotency_key, record.attempt):
            if existing == record:
                return records, False
            raise AuditError("Idempotency key already used with different content.")
    head = records[-1].fingerprint if records else ""
    if record.previous_fingerprint != head:
        raise AuditError("Audit record does not link to the current chain head.")
    result = verify_audit_chain((*records, record))
    if not result.ok:
        raise AuditError(f"Audit chain would break: {result.reason}")
    return (*records, record), True


def _scope_changed(claimed, fresh):
    return (
        claimed.role != fresh.role
        or claimed.access_version != fresh.access_version
        or claimed.branch_ids != fresh.branch_ids
        or claimed.warehouse_ids != fresh.warehouse_ids
    )


def revalidate_write(claimed, fresh, *, capability=None, branch=None,
                     warehouse_id=None, branches=()):
    """Re-check claimed access against fresh state before a write lands.

    Revocation, deactivation, company switch, role/scope/access-version
    change, a missing capability, or losing the target branch/warehouse
    assignment all deny the write; nothing is grandfathered from sign-in.
    """
    decision = revalidate_access(claimed, fresh, capability=capability)
    if not decision.allowed:
        return decision
    if _scope_changed(claimed, fresh):
        return Decision(False, "access_changed_revalidate")
    if branch is not None and not member_can_access_branch(fresh, branch):
        return Decision(False, "branch_access_revoked")
    if warehouse_id is not None and not member_can_access_warehouse(
            fresh, warehouse_id, branches):
        return Decision(False, "warehouse_access_revoked")
    return Decision(True, "access_current")


def revalidate_approval_retry(request, claimed_approver, fresh_approver, limits, *,
                              claimed_delegator=None, fresh_delegator=None,
                              delegations=(), now=None):
    """Re-decide an approval on retry; the earlier decision never carries.

    Any access change for approver or delegator since the claim was issued
    denies the retry outright (a fresh approval must be sought); unchanged
    access is still re-evaluated against the current limits and state.
    """
    for claimed, fresh in ((claimed_approver, fresh_approver),
                           (claimed_delegator, fresh_delegator)):
        if claimed is None and fresh is None:
            continue
        if claimed is None or fresh is None or not fresh.usable:
            return Decision(False, "access_revoked")
        if (claimed.user, claimed.company_id) != (fresh.user, fresh.company_id):
            return Decision(False, "access_scope_changed")
        if _scope_changed(claimed, fresh):
            return Decision(False, "access_changed_revalidate")
    return evaluate_approval(
        request, fresh_approver, limits, delegator=fresh_delegator,
        delegations=delegations, now=now,
    )


@dataclass(frozen=True)
class OwnerChange:
    user: str
    new_role: str | None = None
    new_active: bool | None = None
    new_user_enabled: bool | None = None


def evaluate_owner_changes(members, company_id, actor, changes):
    """Decide a membership change set with owner preservation, atomically.

    The actor needs ``manage_owner_assignments`` for any change touching an
    owner (current or resulting); non-owner changes need
    ``manage_non_owner_memberships`` (or full owner authority). The company
    must retain at least one active, enabled owner after the whole set --
    so a transfer (promote + demote together) passes while demoting,
    deactivating or disabling the last owner, in any combination, fails.
    """
    members = list(members or ())
    changes = list(changes or ())
    if not changes:
        return Decision(False, "no_changes")
    if actor is None or not actor.usable or actor.company_id != company_id:
        return Decision(False, "actor_not_active_member")
    by_user = {}
    for member in members:
        if member.company_id != company_id:
            continue
        if member.user in by_user:
            return Decision(False, "duplicate_membership_rows")
        by_user[member.user] = member
    if actor.user not in by_user:
        return Decision(False, "actor_not_active_member")
    # Authority comes from the fresh row, never the caller's claimed copy.
    actor = by_user[actor.user]
    if not actor.usable:
        return Decision(False, "actor_not_active_member")
    targets = [change.user for change in changes if isinstance(change, OwnerChange)]
    if len(targets) != len(changes) or len(set(targets)) != len(targets):
        return Decision(False, "duplicate_change_target")
    updated = dict(by_user)
    for change in changes:
        target = by_user.get(change.user)
        if target is None:
            return Decision(False, "target_not_member")
        if change.new_role is not None and change.new_role not in ROLE_CAPABILITIES:
            return Decision(False, "invalid_change")
        for value in (change.new_active, change.new_user_enabled):
            if value is not None and type(value) is not bool:
                return Decision(False, "invalid_change")
        touches_owner = target.role == "Owner" or change.new_role == "Owner"
        if touches_owner:
            if "manage_owner_assignments" not in actor.capabilities:
                return Decision(False, "owner_change_not_permitted")
        elif not {"manage_owner_assignments", "manage_non_owner_memberships"} \
                & set(actor.capabilities):
            return Decision(False, "membership_change_not_permitted")
        updated[change.user] = replace(
            target,
            role=target.role if change.new_role is None else change.new_role,
            active=target.active if change.new_active is None else change.new_active,
            user_enabled=(target.user_enabled if change.new_user_enabled is None
                          else change.new_user_enabled),
        )
    if not active_owners(updated.values(), company_id):
        return Decision(False, "would_leave_company_without_owner")
    return Decision(True, "owner_preserved")


def evaluate_owner_change(members, company_id, actor, target_user, **change):
    """Single-change convenience wrapper over ``evaluate_owner_changes``."""
    return evaluate_owner_changes(
        members, company_id, actor, [OwnerChange(target_user, **change)])
