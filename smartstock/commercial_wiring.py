"""SS-21 (#57) commercial expansion wiring: strict rows, fail-closed config.

Authored fresh for the wiring slice on top of ``commercial_expansion``.
Every expansion capability is independently deployable and default-off:
a capability preview only runs when site config explicitly enables it,
so unconfigured deployments keep the qualified P0 behaviour untouched.

Site config keys (all fail-closed):

- ``smartstock_expansion_capabilities``: capability names enabled for
  this deployment (pipeline, loyalty, vouchers, replenishment,
  allocation, scheduled_reports, connectors, channel_sync, api_events,
  subscription_admin, picking). Unconfigured means none enabled.
- ``smartstock_loyalty_program``: mapping with ``points_per_euro``,
  ``cents_per_point`` and ``max_basket_percent``; malformed or missing
  means loyalty previews are refused, never guessed.
- ``smartstock_voucher_catalog``: mapping of voucher code to its terms
  (exactly one of ``percent_off`` / ``amount_off_cents``, optional
  ``minimum_basket_cents``, ``valid_from``, ``valid_until``,
  ``max_discount_cents``, ``single_use``). Unknown codes are refused.
- ``smartstock_allocation_strategy``: ``fifo`` or ``fefo``; anything
  else (including unconfigured) refuses allocation previews.
- ``smartstock_connector_channels``: marketplace channels this
  deployment may address; each channel is evaluated independently
  (Shopify, eBay, Kaufland, OTTO, ...), unconfigured means none.
- ``smartstock_channel_safety_buffer``: units held back from every
  channel publish quantity; malformed means previews are refused
  rather than publishing without the oversell guard.
- ``smartstock_api_credentials``: mapping of credential id to
  ``company``, ``scopes``, ``revoked``, ``expires_on`` and the signing
  ``secret``. Secrets are only ever used to sign/verify here and are
  never returned in any preview.
- ``smartstock_subscription_admins``: operator ids allowed the fleet
  summary; unconfigured means nobody.

Previews/decisions only: nothing here creates opportunities, moves
points, redeems vouchers, purchases stock, publishes to a channel,
delivers events or moves inventory. Replenishment and transfer
suggestions always carry ``requires_approval=True`` -- autonomous
purchasing or financial posting is out of scope for #57.
"""

import hashlib
import json
import re
from datetime import date, datetime

from smartstock.commercial_expansion import (
    API_SCOPES,
    CONNECTOR_CHANNELS,
    PIPELINE_STAGES,
    REPORT_CADENCES,
    ExpansionError,
    Lot,
    PickStop,
    allocate_lots,
    baseline_comparison,
    channel_sync_plan,
    classify_connector_event,
    connector_health,
    credential_authorizes,
    exception_alerts,
    loyalty_earn,
    loyalty_redeem,
    opportunity_summary,
    picking_route,
    pipeline_transition,
    reconcile_channel_stock,
    replenishment_recommendation,
    report_schedule,
    sign_event,
    subscription_admin_summary,
    transfer_suggestions,
    verify_event_signature,
    voucher_redeem,
)

_IDENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@/-]{0,127}$")
CAPABILITIES = (
    "pipeline", "loyalty", "vouchers", "replenishment", "allocation",
    "scheduled_reports", "connectors", "channel_sync", "api_events",
    "subscription_admin", "picking",
)
# #57 testing decisions: outcomes measured against established baselines.
BASELINE_METRICS = (
    "stockout_rate", "reporting_effort_minutes", "connector_mismatches",
    "duplicate_events", "overselling_incidents", "workflow_minutes",
)


class CommercialWiringError(ValueError):
    """Raised with a stable machine-readable code."""


def _ident(value, field):
    if not isinstance(value, str) or not _IDENT_RE.match(value):
        raise CommercialWiringError(f"invalid_{field}")
    return value


def _count(value, field, minimum=0):
    if type(value) is not int or value < minimum:
        raise CommercialWiringError(f"invalid_{field}")
    return value


def _day(value, field):
    if isinstance(value, str):
        try:
            value = date.fromisoformat(value)
        except ValueError:
            raise CommercialWiringError(f"invalid_{field}") from None
    if not isinstance(value, date) or isinstance(value, datetime):
        raise CommercialWiringError(f"invalid_{field}")
    return value


def _row(value, field):
    if not isinstance(value, dict):
        raise CommercialWiringError(f"invalid_{field}")
    return value


def _rows(value, field):
    if not isinstance(value, (list, tuple)):
        raise CommercialWiringError(f"invalid_{field}")
    return [_row(item, field) for item in value]


def _config(config):
    return config if isinstance(config, dict) else {}


def _enabled(config, capability):
    value = _config(config).get("smartstock_expansion_capabilities")
    names = value if isinstance(value, (list, tuple)) else ()
    if capability not in names:
        raise CommercialWiringError("capability_not_enabled")


def _core(call):
    """Run a core decision, translating its error to a stable code."""
    try:
        return call()
    except ExpansionError as error:
        raise CommercialWiringError("invalid_expansion_input") from error


# --------------------------------------------------------------------------
# 1. Customer pipeline
# --------------------------------------------------------------------------

def pipeline_preview(config, opportunity, to_stage, today):
    """Stage transition + weighted value for one strict opportunity row."""
    _enabled(config, "pipeline")
    row = _row(opportunity, "opportunity")
    opportunity_id = _ident(row.get("id"), "opportunity_id")
    _ident(row.get("customer_id"), "customer_id")
    stage = row.get("stage")
    if stage not in PIPELINE_STAGES or to_stage not in PIPELINE_STAGES:
        raise CommercialWiringError("invalid_stage")
    value_cents = _count(row.get("value_cents"), "value_cents")
    last_activity = _day(row.get("last_activity_on"), "last_activity_on")
    today = _day(today, "today")
    decision = _core(lambda: pipeline_transition(stage, to_stage))
    summary = _core(lambda: opportunity_summary(
        to_stage if decision.allowed else stage, value_cents,
        last_activity, today))
    return {
        "opportunity_id": opportunity_id,
        "allowed": decision.allowed,
        "reason": decision.reason,
        "from_stage": decision.from_stage,
        "to_stage": decision.to_stage,
        "weighted_value_cents": summary.weighted_value_cents,
        "probability_percent": summary.probability_percent,
        "stale": summary.stale,
        "is_open": summary.is_open,
        "applied": False,
    }


# --------------------------------------------------------------------------
# 2. Loyalty and vouchers
# --------------------------------------------------------------------------

def _loyalty_program(config):
    program = _config(config).get("smartstock_loyalty_program")
    if not isinstance(program, dict):
        raise CommercialWiringError("loyalty_program_not_configured")
    points_per_euro = program.get("points_per_euro")
    cents_per_point = program.get("cents_per_point")
    max_basket_percent = program.get("max_basket_percent")
    if (type(points_per_euro) is not int or points_per_euro < 1
            or type(cents_per_point) is not int or cents_per_point < 1
            or type(max_basket_percent) is not int
            or not 0 <= max_basket_percent <= 100):
        raise CommercialWiringError("loyalty_program_not_configured")
    return points_per_euro, cents_per_point, max_basket_percent


def loyalty_preview(config, basket_cents, balance_points=0,
                    requested_points=0):
    """Earn + redeem preview under the configured program terms only."""
    _enabled(config, "loyalty")
    points_per_euro, cents_per_point, max_percent = _loyalty_program(config)
    basket_cents = _count(basket_cents, "basket_cents")
    balance_points = _count(balance_points, "balance_points")
    requested_points = _count(requested_points, "requested_points")
    earned = _core(lambda: loyalty_earn(basket_cents, points_per_euro))
    decision = _core(lambda: loyalty_redeem(
        balance_points, requested_points, basket_cents,
        cents_per_point=cents_per_point, max_basket_percent=max_percent))
    return {
        "points_earned": earned,
        "points_redeemed": decision.points_redeemed,
        "discount_cents": decision.discount_cents,
        "payable_cents": decision.payable_cents,
        "reason": decision.reason,
        "applied": False,
    }


def voucher_preview(config, code, basket_cents, today, redeemed_codes=()):
    """Redeem preview against the configured catalog; unknown refused."""
    _enabled(config, "vouchers")
    code = _ident(code, "voucher_code")
    basket_cents = _count(basket_cents, "basket_cents")
    today = _day(today, "today")
    catalog = _config(config).get("smartstock_voucher_catalog")
    terms = catalog.get(code) if isinstance(catalog, dict) else None
    if not isinstance(terms, dict):
        raise CommercialWiringError("voucher_not_configured")
    redeemed = redeemed_codes if isinstance(redeemed_codes, (list, tuple)) else ()
    decision = _core(lambda: voucher_redeem(
        code, basket_cents, today,
        percent_off=terms.get("percent_off"),
        amount_off_cents=terms.get("amount_off_cents"),
        minimum_basket_cents=terms.get("minimum_basket_cents", 0),
        valid_from=(_day(terms["valid_from"], "valid_from")
                    if terms.get("valid_from") is not None else None),
        valid_until=(_day(terms["valid_until"], "valid_until")
                     if terms.get("valid_until") is not None else None),
        max_discount_cents=terms.get("max_discount_cents"),
        already_redeemed=code in redeemed,
        single_use=terms.get("single_use", True) is not False))
    return {
        "code": code,
        "allowed": decision.allowed,
        "reason": decision.reason,
        "discount_cents": decision.discount_cents,
        "payable_cents": decision.payable_cents,
        "applied": False,
    }


# --------------------------------------------------------------------------
# 3. Replenishment recommendations (approval always required)
# --------------------------------------------------------------------------

def replenishment_preview(config, stock_rows):
    """Recommendations for strict stock rows; never a purchase order."""
    _enabled(config, "replenishment")
    previews = []
    seen = set()
    for row in _rows(stock_rows, "stock_rows"):
        sku = _ident(row.get("sku"), "sku")
        if sku in seen:
            raise CommercialWiringError("duplicate_sku")
        seen.add(sku)
        recommendation = _core(lambda row=row, sku=sku:
                               replenishment_recommendation(
            sku,
            on_hand=_count(row.get("on_hand"), "on_hand"),
            reserved=_count(row.get("reserved", 0), "reserved"),
            incoming=_count(row.get("incoming", 0), "incoming"),
            average_daily_demand_milli=_count(
                row.get("average_daily_demand_milli", 0),
                "average_daily_demand_milli"),
            lead_days=_count(row.get("lead_days", 0), "lead_days"),
            safety_days=_count(row.get("safety_days", 0), "safety_days"),
            target_cover_days=_count(
                row.get("target_cover_days", 30), "target_cover_days", 1),
            pack_size=_count(row.get("pack_size", 1), "pack_size", 1)))
        previews.append({
            "sku": recommendation.sku,
            "projected_units": recommendation.projected_units,
            "reorder_point": recommendation.reorder_point,
            "suggested_units": recommendation.suggested_units,
            "days_of_cover": recommendation.days_of_cover,
            "urgency": recommendation.urgency,
            "requires_approval": True,
            "autonomous_purchase": False,
        })
    return tuple(previews)


# --------------------------------------------------------------------------
# 4. FIFO / FEFO lot allocation
# --------------------------------------------------------------------------

def allocation_preview(config, lot_rows, requested, today):
    """Allocate under the configured strategy only; expired excluded."""
    _enabled(config, "allocation")
    strategy = _config(config).get("smartstock_allocation_strategy")
    if strategy not in ("fifo", "fefo"):
        raise CommercialWiringError("allocation_strategy_not_configured")
    requested = _count(requested, "requested", 1)
    today = _day(today, "today")
    lots = []
    for row in _rows(lot_rows, "lot_rows"):
        lots.append(Lot(
            lot_id=_ident(row.get("lot_id"), "lot_id"),
            quantity=_count(row.get("quantity"), "quantity"),
            received_on=_day(row.get("received_on"), "received_on"),
            expires_on=(_day(row["expires_on"], "expires_on")
                        if row.get("expires_on") is not None else None)))
    allocation = _core(lambda: allocate_lots(
        lots, requested, strategy=strategy, today=today))
    return {
        "strategy": allocation.strategy,
        "lines": tuple({"lot_id": line.lot_id, "quantity": line.quantity}
                       for line in allocation.lines),
        "allocated": allocation.allocated,
        "shortfall": allocation.shortfall,
        "expired_excluded": allocation.expired_excluded,
        "applied": False,
    }


# --------------------------------------------------------------------------
# 5. Scheduled reports and exception alerts
# --------------------------------------------------------------------------

def scheduled_reports_preview(config, schedule_rows, metrics, thresholds,
                              today):
    """Due reports + breached exception alerts; nothing is sent."""
    _enabled(config, "scheduled_reports")
    today = _day(today, "today")
    schedules = []
    seen = set()
    for row in _rows(schedule_rows, "schedule_rows"):
        name = _ident(row.get("name"), "report_name")
        if name in seen:
            raise CommercialWiringError("duplicate_report")
        seen.add(name)
        cadence = row.get("cadence")
        if cadence not in REPORT_CADENCES:
            raise CommercialWiringError("invalid_cadence")
        schedule = _core(lambda row=row, name=name, cadence=cadence:
                         report_schedule(
                             name, cadence,
                             _day(row.get("last_sent_on"), "last_sent_on"),
                             today))
        schedules.append({
            "name": schedule.name,
            "cadence": schedule.cadence,
            "due_on": schedule.due_on.isoformat(),
            "is_due": schedule.is_due,
            "overdue_days": schedule.overdue_days,
        })
    if not isinstance(metrics, dict) or not isinstance(thresholds, dict):
        raise CommercialWiringError("invalid_metrics")
    parsed_thresholds = {}
    for metric, rule in thresholds.items():
        _ident(metric, "metric")
        if (not isinstance(rule, (list, tuple)) or len(rule) != 2
                or rule[0] not in ("above", "below")):
            raise CommercialWiringError("invalid_threshold")
        parsed_thresholds[metric] = (rule[0], _count(rule[1], "threshold"))
    parsed_metrics = {metric: _count(metrics.get(metric), "metric_value")
                      for metric in parsed_thresholds}
    alerts = _core(lambda: exception_alerts(parsed_metrics,
                                            parsed_thresholds))
    return {
        "schedules": tuple(schedules),
        "alerts": tuple({
            "metric": alert.metric, "value": alert.value,
            "threshold": alert.threshold, "direction": alert.direction,
            "breached": alert.breached} for alert in alerts),
        "sent": False,
    }


# --------------------------------------------------------------------------
# 6/7. Marketplace connectors and channel synchronisation
# --------------------------------------------------------------------------

def _channel(config, channel):
    if channel not in CONNECTOR_CHANNELS:
        raise CommercialWiringError("invalid_channel")
    configured = _config(config).get("smartstock_connector_channels")
    names = configured if isinstance(configured, (list, tuple)) else ()
    if channel not in names:
        raise CommercialWiringError("channel_not_configured")
    return channel


def connector_preview(config, channel, state, event=None, seen_events=None):
    """Health verdict + duplicate classification for one channel."""
    _enabled(config, "connectors")
    channel = _channel(config, channel)
    row = _row(state, "connector_state")
    health = _core(lambda: connector_health(
        channel,
        enabled=row.get("enabled") is True,
        consecutive_failures=_count(
            row.get("consecutive_failures", 0), "consecutive_failures"),
        last_success_age_minutes=(
            _count(row["last_success_age_minutes"],
                   "last_success_age_minutes")
            if row.get("last_success_age_minutes") is not None else None),
        stale_after_minutes=_count(
            row.get("stale_after_minutes", 60), "stale_after_minutes", 1)))
    preview = {
        "channel": health.channel,
        "state": health.state,
        "reason": health.reason,
        "next_retry_seconds": health.next_retry_seconds,
        "duplicate": None,
    }
    if event is not None:
        event_row = _row(event, "connector_event")
        event_id = _ident(event_row.get("event_id"), "event_id")
        payload = event_row.get("payload")
        if not isinstance(payload, dict):
            raise CommercialWiringError("invalid_payload")
        try:
            canonical = json.dumps(payload, sort_keys=True,
                                   separators=(",", ":"), ensure_ascii=False)
        except (TypeError, ValueError):
            raise CommercialWiringError("invalid_payload") from None
        fingerprint = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        seen = seen_events if isinstance(seen_events, dict) else {}
        decision = _core(lambda: classify_connector_event(
            seen, event_id, fingerprint))
        preview["duplicate"] = {
            "event_id": event_id,
            "fingerprint": fingerprint,
            "outcome": decision.outcome,
            "reason": decision.reason,
            "accepted": decision.outcome == "new",
        }
    return preview


def channel_sync_preview(config, channel, stock_rows):
    """Publish quantities/prices that cannot oversell; nothing sent."""
    _enabled(config, "channel_sync")
    channel = _channel(config, channel)
    buffer_value = _config(config).get("smartstock_channel_safety_buffer", 0)
    safety_buffer = _count(buffer_value, "channel_safety_buffer")
    plans = []
    seen = set()
    for row in _rows(stock_rows, "stock_rows"):
        sku = _ident(row.get("sku"), "sku")
        if sku in seen:
            raise CommercialWiringError("duplicate_sku")
        seen.add(sku)
        plan = _core(lambda row=row, sku=sku: channel_sync_plan(
            sku, channel,
            on_hand=_count(row.get("on_hand"), "on_hand"),
            reserved=_count(row.get("reserved", 0), "reserved"),
            safety_buffer=safety_buffer,
            price_cents=_count(row.get("price_cents"), "price_cents"),
            channel_quantity=(
                _count(row["channel_quantity"], "channel_quantity")
                if row.get("channel_quantity") is not None else None),
            channel_price_cents=(
                _count(row["channel_price_cents"], "channel_price_cents")
                if row.get("channel_price_cents") is not None else None)))
        reconciliation = None
        if row.get("reported_quantity") is not None:
            result = _core(lambda row=row, sku=sku, plan=plan:
                           reconcile_channel_stock(
                               sku, plan.publish_quantity,
                               _count(row.get("reported_quantity"),
                                      "reported_quantity")))
            reconciliation = {"state": result.state,
                              "difference": result.difference}
        plans.append({
            "sku": plan.sku,
            "channel": plan.channel,
            "publish_quantity": plan.publish_quantity,
            "publish_price_cents": plan.publish_price_cents,
            "stock_changed": plan.stock_changed,
            "price_changed": plan.price_changed,
            "oversell_protected": plan.oversell_protected,
            "reconciliation": reconciliation,
            "published": False,
        })
    return tuple(plans)


# --------------------------------------------------------------------------
# 8. Company-scoped API credentials and signed event delivery
# --------------------------------------------------------------------------

def _credential(config, credential_id):
    credential_id = _ident(credential_id, "credential_id")
    credentials = _config(config).get("smartstock_api_credentials")
    record = credentials.get(credential_id) \
        if isinstance(credentials, dict) else None
    if not isinstance(record, dict):
        raise CommercialWiringError("credential_not_configured")
    return credential_id, record


def api_credential_preview(config, credential_id, company, scope, today):
    """Scope/company verdict for a configured credential; no secret out."""
    _enabled(config, "api_events")
    credential_id, record = _credential(config, credential_id)
    company = _ident(company, "company")
    if scope not in API_SCOPES:
        raise CommercialWiringError("invalid_scope")
    today = _day(today, "today")
    scopes = record.get("scopes")
    decision = _core(lambda: credential_authorizes(
        credential_company=_ident(record.get("company"), "company"),
        requested_company=company,
        scopes=[s for s in scopes if s in API_SCOPES]
        if isinstance(scopes, (list, tuple)) else [],
        required_scope=scope,
        revoked=record.get("revoked") is True,
        expires_on=(_day(record["expires_on"], "expires_on")
                    if record.get("expires_on") is not None else None),
        today=today))
    return {
        "credential_id": credential_id,
        "company": company,
        "scope": scope,
        "allowed": decision.allowed,
        "reason": decision.reason,
    }


def _event_body(event):
    row = _row(event, "event")
    event_type = _ident(row.get("type"), "event_type")
    payload = row.get("payload")
    if not isinstance(payload, dict):
        raise CommercialWiringError("invalid_payload")
    try:
        canonical = json.dumps({"type": event_type, "payload": payload},
                               sort_keys=True, separators=(",", ":"),
                               ensure_ascii=False)
    except (TypeError, ValueError):
        raise CommercialWiringError("invalid_payload") from None
    return event_type, canonical.encode("utf-8")


def signed_event_preview(config, credential_id, event, timestamp):
    """Signature for one event under the credential's configured secret."""
    _enabled(config, "api_events")
    credential_id, record = _credential(config, credential_id)
    secret = record.get("secret")
    if not isinstance(secret, str) or not secret.strip():
        raise CommercialWiringError("credential_secret_not_configured")
    timestamp = _count(timestamp, "timestamp")
    event_type, body = _event_body(event)
    return {
        "credential_id": credential_id,
        "type": event_type,
        "timestamp": timestamp,
        "signature": _core(lambda: sign_event(secret, timestamp, body)),
        "delivered": False,
    }


def verify_event_preview(config, credential_id, event, timestamp, signature,
                         now, tolerance_seconds=300):
    """Freshness-bounded signature check; stale or forged means reject."""
    _enabled(config, "api_events")
    credential_id, record = _credential(config, credential_id)
    secret = record.get("secret")
    if not isinstance(secret, str) or not secret.strip():
        raise CommercialWiringError("credential_secret_not_configured")
    timestamp = _count(timestamp, "timestamp")
    now = _count(now, "now")
    tolerance_seconds = _count(tolerance_seconds, "tolerance_seconds", 1)
    event_type, body = _event_body(event)
    verified = _core(lambda: verify_event_signature(
        secret, timestamp, body, signature, now=now,
        tolerance_seconds=tolerance_seconds))
    return {
        "credential_id": credential_id,
        "type": event_type,
        "verified": verified,
        "accepted": verified,
    }


# --------------------------------------------------------------------------
# 9. Centralised subscription administration
# --------------------------------------------------------------------------

def subscription_admin_preview(config, operator, deployment_rows):
    """Fleet summary for configured operators only; amounts stay totals."""
    _enabled(config, "subscription_admin")
    operator = _ident(operator, "operator")
    admins = _config(config).get("smartstock_subscription_admins")
    names = admins if isinstance(admins, (list, tuple)) else ()
    if operator not in names:
        raise CommercialWiringError("operator_not_configured")
    deployments = []
    for row in _rows(deployment_rows, "deployment_rows"):
        deployments.append({
            "id": _ident(row.get("id"), "deployment_id"),
            "status": _ident(row.get("status"), "status"),
            "plan": _ident(row["plan"], "plan")
            if row.get("plan") is not None else None,
            "can_expand": row.get("can_expand") is True,
            "outstanding_cents": _count(
                row.get("outstanding_cents", 0), "outstanding_cents"),
        })
    summary = _core(lambda: subscription_admin_summary(deployments))
    return {
        "deployments": summary.deployments,
        "by_status": summary.by_status,
        "by_plan": summary.by_plan,
        "expansion_blocked": summary.expansion_blocked,
        "outstanding_cents": summary.outstanding_cents,
    }


# --------------------------------------------------------------------------
# 10. Picking routes and transfer suggestions
# --------------------------------------------------------------------------

def picking_preview(config, stop_rows, sku=None, positions=None,
                    minimums=None):
    """Optimised route + approval-gated transfer suggestions."""
    _enabled(config, "picking")
    stops = []
    for row in _rows(stop_rows, "stop_rows"):
        stops.append(PickStop(
            stop_id=_ident(row.get("stop_id"), "stop_id"),
            aisle=_count(row.get("aisle"), "aisle"),
            bay=_count(row.get("bay"), "bay"),
            level=_count(row.get("level", 0), "level")))
    route = _core(lambda: picking_route(stops))
    suggestions = ()
    if sku is not None:
        sku = _ident(sku, "sku")
        if not isinstance(positions, dict) or not isinstance(minimums, dict):
            raise CommercialWiringError("invalid_positions")
        parsed_positions = {_ident(k, "warehouse"): _count(v, "position")
                            for k, v in positions.items()}
        parsed_minimums = {_ident(k, "warehouse"): _count(v, "minimum")
                           for k, v in minimums.items()}
        suggestions = tuple({
            "sku": item.sku,
            "from_warehouse": item.from_warehouse,
            "to_warehouse": item.to_warehouse,
            "quantity": item.quantity,
            "requires_approval": True,
        } for item in _core(lambda: transfer_suggestions(
            sku, parsed_positions, parsed_minimums)))
    return {
        "stops": route.stops,
        "travel_units": route.travel_units,
        "transfer_suggestions": suggestions,
        "applied": False,
    }


# --------------------------------------------------------------------------
# Testing-decision metrics against established baselines
# --------------------------------------------------------------------------

def baseline_preview(config, baseline_rows, current_rows):
    """#57 outcome metrics vs. baselines; unmeasured stays unmeasured."""
    _enabled(config, "scheduled_reports")
    baselines = _row(baseline_rows, "baselines")
    currents = _row(current_rows, "currents")
    comparisons = []
    for metric in BASELINE_METRICS:
        if metric not in baselines and metric not in currents:
            continue
        if metric not in baselines or metric not in currents:
            raise CommercialWiringError("baseline_pair_incomplete")
        comparison = _core(lambda metric=metric: baseline_comparison(
            metric, _count(baselines.get(metric), "baseline"),
            _count(currents.get(metric), "current"),
            lower_is_better=True))
        comparisons.append({
            "metric": comparison.metric,
            "baseline": comparison.baseline,
            "current": comparison.current,
            "change_percent": comparison.change_percent,
            "improved": comparison.improved,
        })
    if not comparisons:
        raise CommercialWiringError("no_baseline_metrics")
    return tuple(comparisons)
