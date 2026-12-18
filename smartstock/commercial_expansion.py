"""SS-21 (#57) commercial expansion and operational automation policy.

Pure, fail-closed decisions with no Frappe dependency, following the
``subscription_lifecycle`` / ``migration_validation`` pattern. Each expansion
capability in #57 gets its deterministic core rule here so the eventual
persistence, API and UI wiring cannot re-derive it inconsistently:

1. customer pipeline stage transitions and weighted value,
2. loyalty points and voucher redemption,
3. replenishment *recommendations* (never autonomous purchasing),
4. configurable FIFO / FEFO lot allocation,
5. scheduled-report due dates and exception alerts,
6. marketplace connector health, retry backoff and duplicate protection,
7. channel stock/price synchronisation that cannot oversell,
8. company-scoped API credentials and signed event delivery,
9. centralised subscription administration summary,
10. optimised picking route order and inter-warehouse transfer suggestions.

Existing deterministic stock and financial rules are preserved: money is
integer cents, quantities are whole units, allocation never exceeds a lot,
channel availability never goes negative, and every recommendation carries
``requires_approval=True`` -- autonomous purchasing or financial posting is
explicitly out of scope for #57.
"""

import hashlib
import hmac
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from math import ceil


class ExpansionError(ValueError):
    """Invalid expansion input; callers must fail closed."""


def _whole(value, field, minimum=0):
    if type(value) is not int or value < minimum:
        raise ExpansionError(f"{field} must be a whole number >= {minimum}.")
    return value


def _text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ExpansionError(f"{field} must be a non-empty string.")
    return value.strip()


def _day(value, field):
    if not isinstance(value, date) or isinstance(value, datetime):
        raise ExpansionError(f"{field} must be a calendar date.")
    return value


# --------------------------------------------------------------------------
# 1. Customer pipeline
# --------------------------------------------------------------------------

PIPELINE_STAGES = ("lead", "qualified", "proposal", "negotiation", "won", "lost")
# Win probability per open stage, percent. Terminal stages are facts.
STAGE_PROBABILITY = {"lead": 10, "qualified": 30, "proposal": 60, "negotiation": 80,
                     "won": 100, "lost": 0}
_TERMINAL = ("won", "lost")


@dataclass(frozen=True)
class PipelineDecision:
    allowed: bool
    reason: str
    from_stage: str
    to_stage: str


def pipeline_transition(from_stage, to_stage):
    """Allow forward movement, losing from anywhere open, and reopening lost.

    Skipping backwards or leaving ``won`` is rejected: history must stay an
    honest funnel, and a won opportunity is a financial fact, not a stage
    someone can quietly rewind.
    """
    if from_stage not in PIPELINE_STAGES or to_stage not in PIPELINE_STAGES:
        raise ExpansionError("Unknown pipeline stage.")
    if from_stage == to_stage:
        return PipelineDecision(False, "stage_unchanged", from_stage, to_stage)
    if from_stage == "won":
        return PipelineDecision(False, "won_is_terminal", from_stage, to_stage)
    if from_stage == "lost":
        if to_stage == "lead":
            return PipelineDecision(True, "reopened", from_stage, to_stage)
        return PipelineDecision(False, "lost_reopens_as_lead_only", from_stage, to_stage)
    if to_stage == "lost":
        return PipelineDecision(True, "marked_lost", from_stage, to_stage)
    if PIPELINE_STAGES.index(to_stage) > PIPELINE_STAGES.index(from_stage):
        return PipelineDecision(True, "advanced", from_stage, to_stage)
    return PipelineDecision(False, "stage_cannot_move_backwards", from_stage, to_stage)


@dataclass(frozen=True)
class OpportunitySummary:
    stage: str
    value_cents: int
    probability_percent: int
    weighted_value_cents: int
    stale: bool
    is_open: bool


def opportunity_summary(stage, value_cents, last_activity_on, today, stale_after_days=30):
    """Weighted pipeline value and staleness for one opportunity."""
    if stage not in PIPELINE_STAGES:
        raise ExpansionError("Unknown pipeline stage.")
    _whole(value_cents, "value_cents")
    _day(last_activity_on, "last_activity_on")
    _day(today, "today")
    _whole(stale_after_days, "stale_after_days", 1)
    if last_activity_on > today:
        raise ExpansionError("last_activity_on cannot be in the future.")
    probability = STAGE_PROBABILITY[stage]
    is_open = stage not in _TERMINAL
    return OpportunitySummary(
        stage=stage,
        value_cents=value_cents,
        probability_percent=probability,
        weighted_value_cents=value_cents * probability // 100,
        stale=is_open and (today - last_activity_on).days > stale_after_days,
        is_open=is_open,
    )


# --------------------------------------------------------------------------
# 2. Loyalty and vouchers
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class LoyaltyDecision:
    points_earned: int
    points_redeemed: int
    discount_cents: int
    payable_cents: int
    reason: str


def loyalty_earn(basket_cents, points_per_euro=1):
    """Whole points for a paid basket; sub-euro remainders earn nothing."""
    _whole(basket_cents, "basket_cents")
    _whole(points_per_euro, "points_per_euro", 1)
    return basket_cents // 100 * points_per_euro


def loyalty_redeem(balance_points, requested_points, basket_cents,
                   cents_per_point=1, max_basket_percent=50):
    """Redeem points capped by balance and by a share of the basket.

    The cap keeps loyalty a discount, never a way to zero a basket (and its
    tax base) out. Redemption is clipped, not rejected, and says why.
    """
    _whole(balance_points, "balance_points")
    _whole(requested_points, "requested_points")
    _whole(basket_cents, "basket_cents")
    _whole(cents_per_point, "cents_per_point", 1)
    if type(max_basket_percent) is not int or not 0 <= max_basket_percent <= 100:
        raise ExpansionError("max_basket_percent must be 0..100.")
    cap_cents = basket_cents * max_basket_percent // 100
    cap_points = cap_cents // cents_per_point
    redeemed = min(balance_points, requested_points, cap_points)
    if redeemed == requested_points:
        reason = "redeemed_as_requested"
    elif redeemed == balance_points and balance_points <= cap_points:
        reason = "capped_by_balance"
    else:
        reason = "capped_by_basket_share"
    discount = redeemed * cents_per_point
    return LoyaltyDecision(0, redeemed, discount, basket_cents - discount, reason)


@dataclass(frozen=True)
class VoucherDecision:
    allowed: bool
    reason: str
    discount_cents: int
    payable_cents: int


def voucher_redeem(code, basket_cents, today, *, percent_off=None, amount_off_cents=None,
                   minimum_basket_cents=0, valid_from=None, valid_until=None,
                   max_discount_cents=None, already_redeemed=False, single_use=True):
    """Validate one voucher against a basket; exactly one discount kind."""
    _text(code, "code")
    _whole(basket_cents, "basket_cents")
    _day(today, "today")
    _whole(minimum_basket_cents, "minimum_basket_cents")
    if (percent_off is None) == (amount_off_cents is None):
        raise ExpansionError("Give exactly one of percent_off / amount_off_cents.")
    if percent_off is not None and (type(percent_off) is not int or not 1 <= percent_off <= 100):
        raise ExpansionError("percent_off must be 1..100.")
    if amount_off_cents is not None:
        _whole(amount_off_cents, "amount_off_cents", 1)
    if max_discount_cents is not None:
        _whole(max_discount_cents, "max_discount_cents", 1)
    for bound in (valid_from, valid_until):
        if bound is not None:
            _day(bound, "validity bound")
    if valid_from and valid_until and valid_from > valid_until:
        raise ExpansionError("valid_from cannot be after valid_until.")

    def reject(reason):
        return VoucherDecision(False, reason, 0, basket_cents)

    if single_use and already_redeemed:
        return reject("voucher_already_redeemed")
    if valid_from and today < valid_from:
        return reject("voucher_not_yet_valid")
    if valid_until and today > valid_until:
        return reject("voucher_expired")
    if basket_cents < minimum_basket_cents:
        return reject("basket_below_minimum")
    discount = (basket_cents * percent_off // 100 if percent_off is not None
                else amount_off_cents)
    if max_discount_cents is not None:
        discount = min(discount, max_discount_cents)
    discount = min(discount, basket_cents)  # never a negative payable
    return VoucherDecision(True, "applied", discount, basket_cents - discount)


# --------------------------------------------------------------------------
# 3. Replenishment recommendations (approval always required)
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class ReplenishmentRecommendation:
    sku: str
    projected_units: int
    reorder_point: int
    suggested_units: int
    days_of_cover: int | None  # None when there is no demand signal
    urgency: str  # none | watch | reorder | stockout_risk
    requires_approval: bool = True
    autonomous_purchase: bool = False


def replenishment_recommendation(sku, *, on_hand, reserved=0, incoming=0,
                                 average_daily_demand_milli=0, lead_days=0,
                                 safety_days=0, target_cover_days=30, pack_size=1):
    """Recommend a quantity; a human still approves any purchase (#57 scope).

    Demand is milli-units/day so fractional rates stay integer-exact.
    Reorder point = lead-time demand + safety demand. Suggestion restores
    ``target_cover_days`` of cover, rounded up to whole supplier packs.
    """
    _text(sku, "sku")
    for field, value in (("on_hand", on_hand), ("reserved", reserved),
                         ("incoming", incoming), ("lead_days", lead_days),
                         ("safety_days", safety_days)):
        _whole(value, field)
    _whole(average_daily_demand_milli, "average_daily_demand_milli")
    _whole(target_cover_days, "target_cover_days", 1)
    _whole(pack_size, "pack_size", 1)
    projected = on_hand - reserved + incoming
    daily = average_daily_demand_milli
    reorder_point = ceil(daily * (lead_days + safety_days) / 1000)
    target_units = ceil(daily * target_cover_days / 1000)
    days_of_cover = projected * 1000 // daily if daily else None
    if daily == 0 or projected > reorder_point:
        suggested, urgency = 0, "none"
        if daily and days_of_cover is not None and days_of_cover <= target_cover_days:
            urgency = "watch"
    else:
        shortfall = max(0, target_units - projected)
        suggested = ceil(shortfall / pack_size) * pack_size if shortfall else 0
        urgency = "stockout_risk" if projected <= 0 or (
            days_of_cover is not None and days_of_cover <= lead_days) else "reorder"
    return ReplenishmentRecommendation(
        sku=sku, projected_units=projected, reorder_point=reorder_point,
        suggested_units=suggested, days_of_cover=days_of_cover, urgency=urgency)


# --------------------------------------------------------------------------
# 4. FIFO / FEFO lot allocation
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Lot:
    lot_id: str
    quantity: int
    received_on: date
    expires_on: date | None = None


@dataclass(frozen=True)
class AllocationLine:
    lot_id: str
    quantity: int


@dataclass(frozen=True)
class Allocation:
    strategy: str
    lines: tuple
    allocated: int
    shortfall: int
    expired_excluded: int


def allocate_lots(lots, requested, strategy="fifo", today=None):
    """Allocate whole units FIFO (oldest receipt) or FEFO (earliest expiry).

    FEFO excludes expired lots and lots without an expiry date sort last;
    FIFO still excludes expired lots when ``today`` is given, because selling
    expired stock is never a strategy. Ties break by lot id, deterministically.
    Shortfall is reported, never silently over-allocated.
    """
    if strategy not in ("fifo", "fefo"):
        raise ExpansionError("strategy must be fifo or fefo.")
    _whole(requested, "requested", 1)
    if today is not None:
        _day(today, "today")
    if strategy == "fefo" and today is None:
        raise ExpansionError("FEFO allocation needs today to exclude expired lots.")
    seen = set()
    usable, expired = [], 0
    for lot in lots:
        if not isinstance(lot, Lot):
            raise ExpansionError("Expected Lot values.")
        _text(lot.lot_id, "lot_id")
        _whole(lot.quantity, "lot quantity")
        _day(lot.received_on, "received_on")
        if lot.expires_on is not None:
            _day(lot.expires_on, "expires_on")
        if lot.lot_id in seen:
            raise ExpansionError(f"Duplicate lot {lot.lot_id}.")
        seen.add(lot.lot_id)
        if today is not None and lot.expires_on is not None and lot.expires_on < today:
            expired += lot.quantity
            continue
        if lot.quantity:
            usable.append(lot)
    if strategy == "fifo":
        usable.sort(key=lambda lot: (lot.received_on, lot.lot_id))
    else:
        usable.sort(key=lambda lot: (lot.expires_on is None, lot.expires_on or date.max,
                                     lot.received_on, lot.lot_id))
    lines, remaining = [], requested
    for lot in usable:
        if not remaining:
            break
        take = min(lot.quantity, remaining)
        lines.append(AllocationLine(lot.lot_id, take))
        remaining -= take
    return Allocation(strategy, tuple(lines), requested - remaining, remaining, expired)


# --------------------------------------------------------------------------
# 5. Scheduled reports and exception alerts
# --------------------------------------------------------------------------

REPORT_CADENCES = ("daily", "weekly", "monthly")


def next_report_due(cadence, last_sent_on):
    """Next due date; monthly keeps the day-of-month, clamped to month end."""
    if cadence not in REPORT_CADENCES:
        raise ExpansionError("Unknown report cadence.")
    _day(last_sent_on, "last_sent_on")
    if cadence == "daily":
        return last_sent_on + timedelta(days=1)
    if cadence == "weekly":
        return last_sent_on + timedelta(days=7)
    year, month = (last_sent_on.year + 1, 1) if last_sent_on.month == 12 \
        else (last_sent_on.year, last_sent_on.month + 1)
    # Last day of the target month.
    following = date(year + (month == 12), month % 12 + 1, 1)
    month_end = (following - timedelta(days=1)).day
    return date(year, month, min(last_sent_on.day, month_end))


@dataclass(frozen=True)
class ReportSchedule:
    name: str
    cadence: str
    due_on: date
    is_due: bool
    overdue_days: int


def report_schedule(name, cadence, last_sent_on, today):
    _text(name, "name")
    _day(today, "today")
    due = next_report_due(cadence, last_sent_on)
    return ReportSchedule(name, cadence, due, today >= due, max(0, (today - due).days))


@dataclass(frozen=True)
class ExceptionAlert:
    metric: str
    value: int
    threshold: int
    direction: str  # above | below
    breached: bool


def exception_alerts(metrics, thresholds):
    """Flag metrics breaching their (direction, threshold) rule, sorted."""
    alerts = []
    for metric in sorted(thresholds):
        direction, threshold = thresholds[metric]
        if direction not in ("above", "below"):
            raise ExpansionError("Alert direction must be above or below.")
        _whole(threshold, "threshold")
        if metric not in metrics:
            raise ExpansionError(f"Missing metric {metric}.")
        value = _whole(metrics[metric], metric)
        breached = value > threshold if direction == "above" else value < threshold
        alerts.append(ExceptionAlert(metric, value, threshold, direction, breached))
    return tuple(alerts)


# --------------------------------------------------------------------------
# 6/7. Marketplace connectors: health, retries, duplicates, channel sync
# --------------------------------------------------------------------------

CONNECTOR_CHANNELS = ("shopify", "ebay", "kaufland", "otto", "amazon", "custom")


def connector_retry_delay_seconds(attempt, base_seconds=30, cap_seconds=3600):
    """Exponential backoff with a hard cap; attempt counting starts at 1."""
    _whole(attempt, "attempt", 1)
    _whole(base_seconds, "base_seconds", 1)
    _whole(cap_seconds, "cap_seconds", 1)
    if cap_seconds < base_seconds:
        raise ExpansionError("cap_seconds cannot be below base_seconds.")
    return min(cap_seconds, base_seconds * 2 ** (attempt - 1))


@dataclass(frozen=True)
class ConnectorHealth:
    channel: str
    state: str  # healthy | degraded | down | disabled
    reason: str
    next_retry_seconds: int | None


def connector_health(channel, *, enabled=True, consecutive_failures=0,
                     last_success_age_minutes=None, stale_after_minutes=60):
    """One health verdict per connector; disabled beats every other signal."""
    if channel not in CONNECTOR_CHANNELS:
        raise ExpansionError("Unknown connector channel.")
    _whole(consecutive_failures, "consecutive_failures")
    _whole(stale_after_minutes, "stale_after_minutes", 1)
    if last_success_age_minutes is not None:
        _whole(last_success_age_minutes, "last_success_age_minutes")
    if not enabled:
        return ConnectorHealth(channel, "disabled", "connector_disabled", None)
    if consecutive_failures >= 5:
        return ConnectorHealth(channel, "down", "repeated_failures",
                               connector_retry_delay_seconds(consecutive_failures))
    if consecutive_failures:
        return ConnectorHealth(channel, "degraded", "recent_failures",
                               connector_retry_delay_seconds(consecutive_failures))
    if last_success_age_minutes is None:
        return ConnectorHealth(channel, "degraded", "never_succeeded", None)
    if last_success_age_minutes > stale_after_minutes:
        return ConnectorHealth(channel, "degraded", "sync_stale", None)
    return ConnectorHealth(channel, "healthy", "sync_current", None)


@dataclass(frozen=True)
class DuplicateDecision:
    outcome: str  # new | replay | conflict
    reason: str


def classify_connector_event(seen, event_id, payload_fingerprint):
    """Duplicate protection: same id + same payload replays, else conflict.

    ``seen`` maps event ids to the fingerprint first recorded for them and
    is never mutated here.
    """
    _text(event_id, "event_id")
    _text(payload_fingerprint, "payload_fingerprint")
    if not isinstance(seen, dict):
        raise ExpansionError("seen must be a mapping of event id to fingerprint.")
    recorded = seen.get(event_id)
    if recorded is None:
        return DuplicateDecision("new", "not_seen_before")
    if recorded == payload_fingerprint:
        return DuplicateDecision("replay", "identical_event_replayed")
    return DuplicateDecision("conflict", "event_id_reused_with_different_payload")


@dataclass(frozen=True)
class ChannelSyncPlan:
    sku: str
    channel: str
    publish_quantity: int
    publish_price_cents: int
    stock_changed: bool
    price_changed: bool
    oversell_protected: bool


def channel_sync_plan(sku, channel, *, on_hand, reserved=0, safety_buffer=0,
                      price_cents, channel_quantity=None, channel_price_cents=None):
    """What a channel may show: available minus buffer, never negative.

    This is the overselling guard for story 7 -- a channel can never be
    told about stock that is reserved or held back as safety buffer, and a
    negative internal position publishes zero, not a negative quantity.
    """
    _text(sku, "sku")
    if channel not in CONNECTOR_CHANNELS:
        raise ExpansionError("Unknown connector channel.")
    _whole(on_hand, "on_hand")
    _whole(reserved, "reserved")
    _whole(safety_buffer, "safety_buffer")
    _whole(price_cents, "price_cents")
    publish = max(0, on_hand - reserved - safety_buffer)
    return ChannelSyncPlan(
        sku=sku, channel=channel, publish_quantity=publish,
        publish_price_cents=price_cents,
        stock_changed=channel_quantity != publish,
        price_changed=channel_price_cents != price_cents,
        oversell_protected=publish <= max(0, on_hand - reserved),
    )


@dataclass(frozen=True)
class Reconciliation:
    sku: str
    expected: int
    reported: int
    difference: int
    state: str  # matched | channel_overstates | channel_understates


def reconcile_channel_stock(sku, expected_quantity, reported_quantity):
    """Connector reconciliation: a channel overstating stock is the danger."""
    _text(sku, "sku")
    _whole(expected_quantity, "expected_quantity")
    _whole(reported_quantity, "reported_quantity")
    difference = reported_quantity - expected_quantity
    state = ("matched" if difference == 0 else
             "channel_overstates" if difference > 0 else "channel_understates")
    return Reconciliation(sku, expected_quantity, reported_quantity, difference, state)


# --------------------------------------------------------------------------
# 8. Company-scoped API credentials and signed event delivery
# --------------------------------------------------------------------------

API_SCOPES = ("stock.read", "orders.read", "orders.write", "events.subscribe",
              "reports.read")


@dataclass(frozen=True)
class CredentialDecision:
    allowed: bool
    reason: str


def credential_authorizes(*, credential_company, requested_company, scopes,
                          required_scope, revoked=False, expires_on=None, today=None):
    """A credential only ever acts inside its own company and scopes."""
    _text(credential_company, "credential_company")
    _text(requested_company, "requested_company")
    if required_scope not in API_SCOPES:
        raise ExpansionError("Unknown API scope.")
    if revoked:
        return CredentialDecision(False, "credential_revoked")
    if expires_on is not None:
        _day(expires_on, "expires_on")
        if today is None:
            raise ExpansionError("Checking expiry needs today.")
        _day(today, "today")
        if today > expires_on:
            return CredentialDecision(False, "credential_expired")
    if credential_company != requested_company:
        return CredentialDecision(False, "company_scope_mismatch")
    if required_scope not in set(scopes or ()):
        return CredentialDecision(False, "scope_not_granted")
    return CredentialDecision(True, "allowed")


def sign_event(secret, timestamp, body):
    """HMAC-SHA256 over ``timestamp.body``; the timestamp bounds replays."""
    _text(secret, "secret")
    _whole(timestamp, "timestamp")
    if not isinstance(body, (bytes, bytearray)):
        raise ExpansionError("body must be bytes.")
    message = str(timestamp).encode() + b"." + bytes(body)
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def verify_event_signature(secret, timestamp, body, signature, *,
                           now, tolerance_seconds=300):
    """Constant-time verify inside a freshness window; stale means reject."""
    _whole(now, "now")
    _whole(tolerance_seconds, "tolerance_seconds", 1)
    if not isinstance(signature, str) or not signature:
        return False
    expected = sign_event(secret, timestamp, body)
    if abs(now - timestamp) > tolerance_seconds:
        return False
    return hmac.compare_digest(expected, signature)


# --------------------------------------------------------------------------
# 9. Centralised subscription administration
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class SubscriptionAdminSummary:
    deployments: int
    by_status: tuple  # sorted (status, count) pairs
    by_plan: tuple
    expansion_blocked: tuple  # deployment ids that cannot expand, sorted
    outstanding_cents: int


def subscription_admin_summary(deployments):
    """Fleet view for the platform operator across customer deployments.

    Each deployment is a mapping with ``id``, ``status``, ``plan``,
    ``can_expand`` and ``outstanding_cents`` -- the shape
    ``subscription_lifecycle.entitlements`` already produces per tenant.
    """
    by_status, by_plan, blocked, outstanding = {}, {}, [], 0
    seen = set()
    for deployment in deployments:
        if not isinstance(deployment, dict):
            raise ExpansionError("Deployments must be mappings.")
        deployment_id = _text(deployment.get("id"), "deployment id")
        if deployment_id in seen:
            raise ExpansionError(f"Duplicate deployment {deployment_id}.")
        seen.add(deployment_id)
        status = _text(deployment.get("status"), "status")
        plan = deployment.get("plan") or "unconfigured"
        _text(plan, "plan")
        outstanding += _whole(deployment.get("outstanding_cents", 0), "outstanding_cents")
        by_status[status] = by_status.get(status, 0) + 1
        by_plan[plan] = by_plan.get(plan, 0) + 1
        if not deployment.get("can_expand"):
            blocked.append(deployment_id)
    return SubscriptionAdminSummary(
        deployments=len(seen), by_status=tuple(sorted(by_status.items())),
        by_plan=tuple(sorted(by_plan.items())),
        expansion_blocked=tuple(sorted(blocked)), outstanding_cents=outstanding)


# --------------------------------------------------------------------------
# 10. Picking routes and transfer suggestions
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class PickStop:
    stop_id: str
    aisle: int
    bay: int
    level: int = 0


@dataclass(frozen=True)
class PickingRoute:
    stops: tuple  # stop ids in visit order
    travel_units: int  # Manhattan distance incl. return to origin


def picking_route(stops, origin=(0, 0, 0)):
    """Deterministic nearest-neighbour route; ties break by stop id.

    Travel is Manhattan distance over (aisle, bay, level) including the
    return leg, so route quality is measurable against the baseline order.
    """
    remaining, seen = [], set()
    for stop in stops:
        if not isinstance(stop, PickStop):
            raise ExpansionError("Expected PickStop values.")
        _text(stop.stop_id, "stop_id")
        for field in ("aisle", "bay", "level"):
            _whole(getattr(stop, field), field)
        if stop.stop_id in seen:
            raise ExpansionError(f"Duplicate stop {stop.stop_id}.")
        seen.add(stop.stop_id)
        remaining.append(stop)
    if len(origin) != 3 or any(type(v) is not int or v < 0 for v in origin):
        raise ExpansionError("origin must be three whole numbers.")

    def distance(point, stop):
        return (abs(point[0] - stop.aisle) + abs(point[1] - stop.bay)
                + abs(point[2] - stop.level))

    order, travel, point = [], 0, tuple(origin)
    while remaining:
        nxt = min(remaining, key=lambda s: (distance(point, s), s.stop_id))
        travel += distance(point, nxt)
        point = (nxt.aisle, nxt.bay, nxt.level)
        order.append(nxt.stop_id)
        remaining.remove(nxt)
    travel += abs(point[0] - origin[0]) + abs(point[1] - origin[1]) \
        + abs(point[2] - origin[2])
    return PickingRoute(tuple(order), travel)


@dataclass(frozen=True)
class TransferSuggestion:
    sku: str
    from_warehouse: str
    to_warehouse: str
    quantity: int
    requires_approval: bool = True


def transfer_suggestions(sku, positions, minimums):
    """Move surplus above a warehouse minimum toward warehouses below theirs.

    ``positions`` / ``minimums`` map warehouse id to units. A donor never
    drops below its own minimum and a receiver never exceeds its minimum,
    so suggestions cannot create the next shortage. Sorted deterministically;
    approval is always required before stock moves.
    """
    _text(sku, "sku")
    if not isinstance(positions, dict) or not isinstance(minimums, dict):
        raise ExpansionError("positions and minimums must be mappings.")
    surplus, deficit = {}, {}
    for warehouse in sorted(set(positions) | set(minimums)):
        _text(warehouse, "warehouse")
        have = _whole(positions.get(warehouse, 0), "position")
        keep = _whole(minimums.get(warehouse, 0), "minimum")
        if have > keep:
            surplus[warehouse] = have - keep
        elif have < keep:
            deficit[warehouse] = keep - have
    suggestions = []
    for receiver in sorted(deficit):
        need = deficit[receiver]
        for donor in sorted(surplus):
            if not need:
                break
            move = min(surplus[donor], need)
            if move:
                suggestions.append(TransferSuggestion(sku, donor, receiver, move))
                surplus[donor] -= move
                need -= move
    return tuple(suggestions)


# --------------------------------------------------------------------------
# Testing-decision metrics: outcome against an established baseline
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class BaselineComparison:
    metric: str
    baseline: int
    current: int
    change_percent: int | None  # None when the baseline is zero
    improved: bool | None  # None when unchanged or unmeasurable


def baseline_comparison(metric, baseline, current, lower_is_better=True):
    """#57 measures stockouts, duplicates, overselling etc. vs. baselines."""
    _text(metric, "metric")
    _whole(baseline, "baseline")
    _whole(current, "current")
    change = None if baseline == 0 else (current - baseline) * 100 // baseline
    if current == baseline:
        improved = None
    else:
        improved = current < baseline if lower_is_better else current > baseline
    return BaselineComparison(metric, baseline, current, change, improved)
