"""SS-19 (#55) subscription lifecycle policy on top of ``subscription_rules``.

Pure, fail-closed decisions with no Frappe dependency. The event register in
``subscription_rules.Subscription`` stays the source of truth for enrolment,
invoices, payments, manual suspension and reactivation; this module answers
the lifecycle questions callers must not re-derive inconsistently:

- what a tenant is entitled to right now (entitlements),
- whether the warehouse allowance permits expansion, and why not,
- what suspend/reactivate would do before the operator records it,
- whether an incoming event is new, an exact replay, or a conflicting
  duplicate (duplicate-event protection), without mutating anything.

Commercial boundary (docs/market-readiness/MANAGED_SUBSCRIPTIONS.md): the only
entitlement a lapsed or suspended subscription removes is warehouse
*expansion*. Existing warehouses and existing work are always preserved;
reducing the allowance below current usage never disables anything, it only
blocks adding more. Reactivation removes the manual hold and never extends
the term, so reactivating after the grace period lands in ``expired``.
"""

import copy
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from smartstock.subscription_rules import Subscription, SubscriptionError

# Statuses in which expansion is possible at all (allowance still applies).
EXPANSION_STATUSES = ("active", "grace")


@dataclass(frozen=True)
class Entitlements:
    """One consistent snapshot of what the subscription currently allows."""

    status: str  # unconfigured | active | grace | expired | suspended
    plan: str | None
    through: date | None
    grace_ends: date | None
    days_remaining: int | None  # contract days left; negative once past `through`
    grace_days_remaining: int | None  # grace days left; 0 once grace is over
    warehouse_limit: int
    active_warehouses: int
    warehouse_headroom: int  # slots that could still be added by allowance
    warehouse_excess: int  # existing warehouses above the allowance (preserved)
    can_expand_warehouses: bool
    expansion_reason: str
    can_operate_existing: bool  # existing warehouses/work are never switched off
    can_renew: bool  # a renewal invoice may be opened (none already open)
    open_invoice: str | None
    outstanding_cents: int
    next_transition_on: date | None  # next automatic status change, if any


@dataclass(frozen=True)
class AllowanceDecision:
    allowed: bool
    reason: str
    headroom: int
    excess: int
    existing_warehouses_preserved: bool = True


@dataclass(frozen=True)
class TransitionPreview:
    action: str  # suspend | reactivate
    allowed: bool
    reason: str
    status_before: str
    status_after: str | None  # None when the transition is not allowed
    through: date | None  # unchanged by either transition, by design


@dataclass(frozen=True)
class EventClassification:
    outcome: str  # new | replay | conflict | invalid
    reason: str
    operation_ref: str | None = None

    @property
    def is_duplicate(self) -> bool:
        return self.outcome in ("replay", "conflict")


@dataclass(frozen=True)
class ApplyOutcome:
    applied: bool  # a new event was appended
    replayed: bool  # an identical event was already recorded; nothing changed
    classification: EventClassification
    revision: int  # subscription revision after the call


def _check_inputs(subscription, today, active_warehouses):
    if not isinstance(subscription, Subscription):
        raise SubscriptionError("Expected a Subscription.")
    if not isinstance(today, date) or isinstance(today, datetime):
        raise SubscriptionError("Expected a calendar date.")
    if type(active_warehouses) is not int or active_warehouses < 0:
        raise SubscriptionError("Active warehouses must be a whole number.")


def _expansion_reason(status, active_warehouses, warehouse_limit, requested=1):
    if status == "unconfigured":
        return "subscription_unconfigured"
    if status == "suspended":
        return "subscription_suspended"
    if status == "expired":
        return "subscription_expired"
    if active_warehouses > warehouse_limit:
        return "warehouse_allowance_exceeded"
    if active_warehouses + requested > warehouse_limit:
        return "warehouse_limit_reached"
    return "allowed"


def entitlements(subscription, today, active_warehouses):
    """Snapshot entitlements for ``today``; never mutates the subscription."""
    _check_inputs(subscription, today, active_warehouses)
    status = subscription.status(today)
    through = subscription.through
    grace_ends = through + timedelta(days=subscription.grace_days) if through else None
    reason = _expansion_reason(status, active_warehouses, subscription.warehouse_limit)
    if status == "active":
        next_transition = through + timedelta(days=1)
    elif status == "grace":
        next_transition = grace_ends + timedelta(days=1)
    else:
        # unconfigured/expired need an operator event; suspended is manual.
        next_transition = None
    return Entitlements(
        status=status,
        plan=subscription.plan,
        through=through,
        grace_ends=grace_ends,
        days_remaining=(through - today).days if through else None,
        grace_days_remaining=max(0, (grace_ends - today).days) if grace_ends else None,
        warehouse_limit=subscription.warehouse_limit,
        active_warehouses=active_warehouses,
        warehouse_headroom=max(0, subscription.warehouse_limit - active_warehouses),
        warehouse_excess=max(0, active_warehouses - subscription.warehouse_limit),
        can_expand_warehouses=reason == "allowed",
        expansion_reason=reason,
        # A managed subscription never switches off existing work; only an
        # unenrolled site has no entitlement at all.
        can_operate_existing=through is not None,
        can_renew=through is not None and subscription.invoice_ref is None,
        open_invoice=subscription.invoice_ref,
        outstanding_cents=subscription.outstanding_cents,
        next_transition_on=next_transition,
    )


def warehouse_allowance(subscription, today, active_warehouses, requested_new=1):
    """Decide adding ``requested_new`` warehouses against status + allowance.

    Existing warehouses above the allowance are preserved, never disabled;
    they only make expansion fail with ``warehouse_allowance_exceeded``.
    """
    _check_inputs(subscription, today, active_warehouses)
    if type(requested_new) is not int or requested_new < 1:
        raise SubscriptionError("Requested warehouses must be a positive whole number.")
    status = subscription.status(today)
    reason = _expansion_reason(
        status, active_warehouses, subscription.warehouse_limit, requested_new
    )
    return AllowanceDecision(
        allowed=reason == "allowed",
        reason=reason,
        headroom=max(0, subscription.warehouse_limit - active_warehouses),
        excess=max(0, active_warehouses - subscription.warehouse_limit),
    )


def preview_transition(subscription, action, today):
    """Preview suspend/reactivate without recording anything.

    Suspension overrides every date-based status, including a paid-up term.
    Reactivation only removes the manual hold: the original term and grace
    dates decide the resulting status, so it can land straight in ``expired``.
    """
    _check_inputs(subscription, today, 0)
    if action not in ("suspend", "reactivate"):
        raise SubscriptionError("Expected suspend or reactivate.")
    before = subscription.status(today)
    if subscription.through is None:
        return TransitionPreview(action, False, "subscription_unconfigured", before, None, None)
    if action == "suspend" and subscription.suspended:
        return TransitionPreview(action, False, "already_suspended", before, None,
                                 subscription.through)
    if action == "reactivate" and not subscription.suspended:
        return TransitionPreview(action, False, "not_suspended", before, None,
                                 subscription.through)
    simulated = copy.deepcopy(subscription)
    simulated.suspended = action == "suspend"
    return TransitionPreview(
        action, True, "allowed", before, simulated.status(today), subscription.through
    )


def classify_event(subscription, event):
    """Classify an incoming event without mutating the subscription.

    ``replay`` is the identical command (including its original revision)
    arriving again after a lost response: safe to acknowledge, must not be
    applied twice. ``conflict`` is a duplicate identity with different
    content -- a reused operation reference, payment reference or invoice
    reference -- and must be rejected, never merged. Reference identity is
    case-insensitive, matching the register's unique index.
    """
    if not isinstance(subscription, Subscription):
        raise SubscriptionError("Expected a Subscription.")
    if not isinstance(event, dict):
        return EventClassification("invalid", "event_not_an_object")
    ref = event.get("operation_ref")
    if not isinstance(ref, str) or not ref:
        return EventClassification("invalid", "missing_operation_ref")
    recorded = subscription.operations.get(ref.lower())
    if recorded is not None:
        if recorded == event:
            return EventClassification("replay", "identical_event_replayed", ref)
        return EventClassification("conflict", "operation_ref_reused_with_different_input", ref)
    payment_ref = event.get("payment_ref")
    if isinstance(payment_ref, str) and payment_ref.lower() in subscription.payments:
        return EventClassification("conflict", "duplicate_payment_reference", ref)
    invoice_ref = event.get("invoice_ref")
    if (
        event.get("action") == "invoice"
        and isinstance(invoice_ref, str)
        and invoice_ref.lower() in subscription.invoices
    ):
        return EventClassification("conflict", "duplicate_invoice_reference", ref)
    simulated = copy.deepcopy(subscription)
    try:
        appended = simulated.append(event)
    except SubscriptionError as error:
        revision = event.get("revision")
        if type(revision) is int and revision != len(subscription.operations):
            return EventClassification("invalid", "stale_revision", ref)
        return EventClassification("invalid", str(error), ref)
    if not appended:  # pragma: no cover - replay is classified above
        return EventClassification("replay", "identical_event_replayed", ref)
    return EventClassification("new", "allowed", ref)


def apply_event(subscription, event):
    """Append ``event`` exactly once; replays are acknowledged, not reapplied.

    Conflicting duplicates and invalid events raise ``SubscriptionError``
    with the subscription untouched, preserving the register's behaviour.
    """
    classification = classify_event(subscription, event)
    if classification.outcome == "replay":
        return ApplyOutcome(False, True, classification, len(subscription.operations))
    if classification.outcome != "new":
        raise SubscriptionError(
            f"Subscription event rejected ({classification.outcome}): {classification.reason}"
        )
    if not subscription.append(event):  # pragma: no cover - classified as new
        raise SubscriptionError("Subscription event was not appended.")
    return ApplyOutcome(True, False, classification, len(subscription.operations))
