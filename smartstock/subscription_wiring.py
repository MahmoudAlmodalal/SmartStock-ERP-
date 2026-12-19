"""SS-19 (#55) managed-subscription wiring: strict rows, fail-closed config.

Authored fresh for the wiring slice on top of ``subscription_lifecycle``
(which sits on the ``subscription_rules`` event register). Site config keys
(all fail-closed, default-off):

- ``smartstock_subscription_enabled``: only explicit ``True`` enables
  operator event recording; anything else refuses every mutation preview.
- ``smartstock_subscription_operators``: operator ids allowed to record
  subscription events; unconfigured means nobody may.
- ``smartstock_subscription_tenants``: tenant ids this site may provision;
  unconfigured means no tenant may be provisioned here.

Decisions/previews only: no persistence, charging, collection or remote
licensing enforcement here. Subscription money stays in integer cents and
is never mixed into retailer ledgers by this layer; support history views
redact amounts for non-operators. Existing warehouses/work are always
preserved -- a lapsed, suspended or over-allowance subscription only blocks
expansion, never daily operations.
"""

import re
from datetime import date, datetime

from smartstock.subscription_lifecycle import (
    apply_event,
    classify_event,
    entitlements,
    preview_transition,
    warehouse_allowance,
)
from smartstock.subscription_rules import Subscription, SubscriptionError

_IDENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@/-]{0,127}$")
_ACTIONS = ("enroll", "change_plan", "invoice", "payment", "void_invoice",
            "suspend", "reactivate")


class SubscriptionWiringError(ValueError):
    """Raised with a stable machine-readable code."""


def _ident(value, field):
    if not isinstance(value, str) or not _IDENT_RE.match(value):
        raise SubscriptionWiringError(f"invalid_{field}")
    return value


def _config_ids(config, key):
    if not isinstance(config, dict):
        return frozenset()
    value = config.get(key)
    if not isinstance(value, (list, tuple)):
        return frozenset()
    return frozenset(v for v in value if isinstance(v, str) and _IDENT_RE.match(v))


def _enabled(config):
    return isinstance(config, dict) and config.get(
        "smartstock_subscription_enabled") is True


def _today(value):
    if isinstance(value, datetime) or not isinstance(value, date):
        raise SubscriptionWiringError("invalid_today")
    return value


def _count(value, field):
    if type(value) is not int or value < 0:
        raise SubscriptionWiringError(f"invalid_{field}")
    return value


def rebuild_subscription(event_rows):
    """Replay ordered register rows into a Subscription, strictly.

    Rows must be exact register events in revision order; a replayed or
    out-of-order row refuses the whole rebuild instead of guessing.
    """
    if not isinstance(event_rows, (list, tuple)):
        raise SubscriptionWiringError("invalid_event_rows")
    subscription = Subscription()
    for row in event_rows:
        if not isinstance(row, dict):
            raise SubscriptionWiringError("invalid_event_row")
        try:
            appended = subscription.append(dict(row))
        except SubscriptionError as error:
            raise SubscriptionWiringError(f"invalid_event_row:{error}") from None
        if not appended:
            raise SubscriptionWiringError("duplicate_event_row")
    return subscription


def operator_gate(config, operator):
    """Whether ``operator`` may record events on this site right now."""
    _ident(operator, "operator")
    if not _enabled(config):
        return {"allowed": False, "reason": "subscription_disabled"}
    if operator not in _config_ids(config, "smartstock_subscription_operators"):
        return {"allowed": False, "reason": "operator_not_configured"}
    return {"allowed": True, "reason": "allowed"}


def provision_tenant_preview(config, tenant_id, operator, plan,
                             warehouse_limit, grace_days, through):
    """Preview provisioning a tenant; refuses unless explicitly configured."""
    _ident(tenant_id, "tenant_id")
    gate = operator_gate(config, operator)
    if not gate["allowed"]:
        return {"allowed": False, "reason": gate["reason"], "event": None}
    if tenant_id not in _config_ids(config, "smartstock_subscription_tenants"):
        return {"allowed": False, "reason": "tenant_not_configured", "event": None}
    event = {
        "action": "enroll", "operator": operator,
        "operation_ref": f"enroll-{tenant_id}", "revision": 0,
        "plan": plan, "warehouse_limit": warehouse_limit,
        "grace_days": grace_days, "through": through,
    }
    probe = Subscription()
    try:
        probe.append(dict(event))
    except SubscriptionError as error:
        return {"allowed": False, "reason": f"invalid_enroll:{error}", "event": None}
    return {"allowed": True, "reason": "allowed", "event": event,
            "tenant_id": tenant_id, "existing_work_preserved": True}


def record_event_preview(config, subscription, event):
    """Classify + gate an incoming event without mutating the register."""
    if not isinstance(subscription, Subscription):
        raise SubscriptionWiringError("invalid_subscription")
    if not isinstance(event, dict):
        return {"allowed": False, "reason": "event_not_an_object",
                "classification": "invalid"}
    gate = operator_gate(config, event.get("operator"))
    if not gate["allowed"]:
        return {"allowed": False, "reason": gate["reason"],
                "classification": "blocked"}
    if event.get("action") not in _ACTIONS:
        return {"allowed": False, "reason": "unknown_action",
                "classification": "invalid"}
    classification = classify_event(subscription, event)
    return {
        "allowed": classification.outcome in ("new", "replay"),
        "reason": classification.reason,
        "classification": classification.outcome,
        "operation_ref": classification.operation_ref,
        "revision": len(subscription.operations),
    }


def record_event(config, subscription, event):
    """Apply an event exactly once, only for a configured operator."""
    preview = record_event_preview(config, subscription, event)
    if preview["classification"] == "replay":
        return {"applied": False, "replayed": True, **preview}
    if not preview["allowed"]:
        raise SubscriptionWiringError(
            f"event_rejected:{preview['classification']}:{preview['reason']}")
    outcome = apply_event(subscription, event)
    return {"applied": outcome.applied, "replayed": outcome.replayed,
            "allowed": True, "reason": "allowed",
            "classification": outcome.classification.outcome,
            "operation_ref": outcome.classification.operation_ref,
            "revision": outcome.revision}


def entitlement_preview(subscription, today, active_warehouses):
    """Owner-facing limits explanation; existing work always preserved."""
    if not isinstance(subscription, Subscription):
        raise SubscriptionWiringError("invalid_subscription")
    snap = entitlements(subscription, _today(today),
                        _count(active_warehouses, "active_warehouses"))
    return {
        "status": snap.status, "plan": snap.plan,
        "through": snap.through.isoformat() if snap.through else None,
        "grace_ends": snap.grace_ends.isoformat() if snap.grace_ends else None,
        "days_remaining": snap.days_remaining,
        "warehouse_limit": snap.warehouse_limit,
        "active_warehouses": snap.active_warehouses,
        "warehouse_headroom": snap.warehouse_headroom,
        "warehouse_excess": snap.warehouse_excess,
        "can_expand_warehouses": snap.can_expand_warehouses,
        "expansion_reason": snap.expansion_reason,
        "can_operate_existing": snap.can_operate_existing,
        "can_renew": snap.can_renew, "open_invoice": snap.open_invoice,
        "outstanding_cents": snap.outstanding_cents,
        "next_transition_on": (snap.next_transition_on.isoformat()
                               if snap.next_transition_on else None),
        "existing_work_preserved": True,
    }


def expansion_allocation_preview(subscription, today, active_warehouses,
                                 requests):
    """Allocate expansion slots across companies in request order.

    Concurrent requests for the final slot: exactly the requests that fit
    the allowance (in the given order, the caller's lock order) are
    allowed; the rest are refused with the allowance reason. Nothing is
    reserved here -- the caller must re-check under its lock at write time.
    """
    if not isinstance(subscription, Subscription):
        raise SubscriptionWiringError("invalid_subscription")
    _today(today)
    active = _count(active_warehouses, "active_warehouses")
    if not isinstance(requests, (list, tuple)):
        raise SubscriptionWiringError("invalid_requests")
    decisions, taken = [], 0
    for request in requests:
        if not isinstance(request, dict) or set(request) - {"company_id", "requested"}:
            raise SubscriptionWiringError("invalid_request")
        company = _ident(request.get("company_id"), "company_id")
        requested = request.get("requested", 1)
        if type(requested) is not int or requested < 1:
            raise SubscriptionWiringError("invalid_requested")
        decision = warehouse_allowance(subscription, today, active + taken,
                                       requested)
        if decision.allowed:
            taken += requested
        decisions.append({"company_id": company, "requested": requested,
                          "allowed": decision.allowed,
                          "reason": decision.reason,
                          "existing_warehouses_preserved": True})
    return {"decisions": decisions, "allocated": taken,
            "active_warehouses": active,
            "warehouse_limit": subscription.warehouse_limit}


def transition_preview(config, subscription, action, operator, today):
    """Suspend/reactivate preview, gated to configured operators."""
    if not isinstance(subscription, Subscription):
        raise SubscriptionWiringError("invalid_subscription")
    gate = operator_gate(config, operator)
    if not gate["allowed"]:
        return {"allowed": False, "reason": gate["reason"], "action": action}
    try:
        preview = preview_transition(subscription, action, _today(today))
    except SubscriptionError as error:
        raise SubscriptionWiringError(f"invalid_transition:{error}") from None
    return {"allowed": preview.allowed, "reason": preview.reason,
            "action": preview.action, "status_before": preview.status_before,
            "status_after": preview.status_after,
            "through": preview.through.isoformat() if preview.through else None,
            "existing_work_preserved": True}


def renewal_preview(subscription, today, active_warehouses):
    """Whether a renewal invoice may be opened, and what is outstanding."""
    snap = entitlement_preview(subscription, today, active_warehouses)
    if snap["status"] == "unconfigured":
        reason = "subscription_unconfigured"
    elif snap["open_invoice"]:
        reason = "invoice_already_open"
    else:
        reason = "allowed"
    return {"can_renew": reason == "allowed", "reason": reason,
            "status": snap["status"], "through": snap["through"],
            "open_invoice": snap["open_invoice"],
            "outstanding_cents": snap["outstanding_cents"],
            "currency": "EUR", "retailer_ledger_touched": False}


def support_history_preview(config, subscription, viewer):
    """Ordered subscription history for support; amounts operator-only."""
    if not isinstance(subscription, Subscription):
        raise SubscriptionWiringError("invalid_subscription")
    _ident(viewer, "viewer")
    is_operator = operator_gate(config, viewer)["allowed"]
    events = []
    for event in sorted(subscription.operations.values(),
                        key=lambda e: e["revision"]):
        row = {"revision": event["revision"], "action": event["action"],
               "operation_ref": event["operation_ref"]}
        if is_operator:
            row["operator"] = event["operator"]
            if "amount_cents" in event:
                row["amount_cents"] = event["amount_cents"]
            for key in ("plan", "through", "invoice_ref", "payment_ref"):
                if key in event:
                    row[key] = event[key]
        events.append(row)
    return {"events": events, "revision": len(subscription.operations),
            "amounts_visible": is_operator}
