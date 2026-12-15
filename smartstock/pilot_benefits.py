"""Derive pilot benefits from frozen historical volumes and matched warehouse results."""

import re
from datetime import date
from fractions import Fraction

from smartstock.pilot_matching import WORKFLOWS


def _nonnegative(value, label):
    if value is not None and (type(value) is not int or value < 0):
        raise ValueError(f"{label} must be a nonnegative whole number or null")
    return value


def _mapping(value, label):
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a map")
    return value


def _month(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", value):
        raise ValueError("History months must use YYYY-MM")
    year, month = map(int, value.split("-"))
    if not year:
        raise ValueError("History year cannot be zero")
    return year * 12 + month - 1


def _weights(evidence, missing):
    switch = evidence.get("switch_date")
    if switch is None:
        missing.append("benefit_switch_date")
        planned = None
    elif not isinstance(switch, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", switch):
        raise ValueError("Switch date must use YYYY-MM-DD")
    else:
        day = date.fromisoformat(switch)
        cutoff = day.year * 12 + day.month - 1
        planned = set(range(cutoff - 3, cutoff))

    rows = evidence.get("history", [])
    if not isinstance(rows, list):
        raise ValueError("Benefit history must be a list of calendar months")
    history = {}
    for row in rows:
        row = _mapping(row, "Historical row")
        month = _month(row["month"])
        if month in history:
            raise ValueError("Duplicate historical month")
        if planned is not None and month not in planned:
            raise ValueError("Use the three complete calendar months immediately before switching")
        history[month] = row
    if planned is None or history.keys() != planned:
        missing.append("benefit_history_coverage")

    weights = {}
    for kind in WORKFLOWS:
        weights[kind] = {}
        for field in ("jobs", "confirmed_lines"):
            values = [_nonnegative(_mapping(row.get(kind), kind).get(field), f"{kind} historical {field}") for row in history.values()]
            if planned is None or history.keys() != planned or None in values:
                missing.append(f"benefit_{kind}_{field}")
                weights[kind][field] = None
            else:
                weights[kind][field] = Fraction(sum(values), 3)
    return weights


def derive_benefits(evidence, baseline, pilot, *, matched_evidence_ready, cutover_problem=None):
    """Use exact rational cents; missing evidence never earns benefit credit."""
    if not isinstance(evidence, dict):
        raise ValueError("Benefit evidence must be a map")
    if cutover_problem:
        return {"by_workflow": {kind: dict.fromkeys(("monthly_jobs", "monthly_confirmed_lines",
                                                    "time_value_cents", "avoided_correction_cents"))
                                for kind in WORKFLOWS},
                "monthly_savings_cents": None, "missing_fields": [cutover_problem]}
    missing = []
    weights = _weights(evidence, missing)
    rates = _mapping(evidence.get("rates"), "Benefit rates")
    if set(rates) - set(WORKFLOWS):
        raise ValueError("Enter benefit rates only for stocked orders and PC builds")
    breakdown = {}
    if not matched_evidence_ready:
        missing.append("benefit_matched_workload")
    for kind in WORKFLOWS:
        values = _mapping(rates.get(kind), kind)
        wages = _nonnegative(values.get("loaded_hourly_cents"), f"{kind} loaded rate")
        correction_rate = _nonnegative(values.get("correction_cost_per_line_cents"), f"{kind} correction cost")
        if wages is None:
            missing.append(f"benefit_{kind}_loaded_rate")
        if correction_rate is None:
            missing.append(f"benefit_{kind}_correction_rate")
        time_delta = error_delta = None
        if matched_evidence_ready:
            base_time, pilot_time = (phase["median_seconds"][kind] for phase in (baseline, pilot))
            base_errors, pilot_errors = (
                phase["accuracy_by_workflow"][kind]["errors_per_100"] for phase in (baseline, pilot)
            )
            if None not in (base_time, pilot_time):
                time_delta = Fraction(base_time) - Fraction(pilot_time)
            if None not in (base_errors, pilot_errors):
                error_delta = (Fraction(base_errors) - Fraction(pilot_errors)) / 100
        if time_delta is None:
            missing.append(f"benefit_{kind}_timing")
        if error_delta is None:
            missing.append(f"benefit_{kind}_correction_evidence")

        count, lines = (weights[kind][key] for key in ("jobs", "confirmed_lines"))
        labor = count * time_delta * wages / 3600 if None not in (count, time_delta, wages) else None
        corrections = lines * error_delta * correction_rate if None not in (lines, error_delta, correction_rate) else None
        breakdown[kind] = {"monthly_jobs": count, "monthly_confirmed_lines": lines,
                           "time_value_cents": labor, "avoided_correction_cents": corrections}
    values = [row[field] for row in breakdown.values() for field in ("time_value_cents", "avoided_correction_cents")]
    return {"by_workflow": breakdown, "monthly_savings_cents": sum(values) if None not in values else None,
            "missing_fields": missing}
