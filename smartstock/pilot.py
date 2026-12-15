"""Offline warehouse pilot assessment. Run with python3 -m smartstock.pilot --help."""

import argparse
import json
import math
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path
from statistics import median

from smartstock.pilot_benefits import derive_benefits
from smartstock.pilot_counts import compare_count_cycles
from smartstock.pilot_matching import WORKFLOWS, benefit_cutover_problem, match_registers

CHECKS = ("inventory_integrity", "finance_reconciled", "one_day_migration", "training_passed")


def example():
    """Generate anonymous pick observations for the two runbook orders."""
    def sample(weeks, seconds):
        return {
            "weeks": weeks,
            "orders": [
                {"ref": f"{kind}-{i}", "workflow": kind, "seconds": seconds + extra,
                 "lines": lines, "corrected": int(i == 0)}
                for kind, size, lines, extra in (("stocked", 25 * weeks, 5, 0), ("build", 5 * weeks // 2, 8, 240))
                for i in range(size)
            ],
        }

    return {
        "source": "synthetic",
        "baseline": sample(2, 600),
        "pilot": sample(4, 420),
        "counts": [{"sku": "SSD", "location": "A1", "rate_cents": 6000,
                    "baseline_difference": -2, "pilot_difference": 1}],
        "comparable_evidence": True,
        "extension_used": False,
        "checks": dict.fromkeys(CHECKS, True),
        "costs": {"currency": "USD", "subscription_cents": 4900, "extra_seats_cents": 0,
                  "labor_saved_cents": 12000, "errors_saved_cents": 2700, "onboarding_cents": 0,
                  "hardware_cents": 9800, "pilot_fee_cents": 4900, "credit_cents": 4900,
                  "other_monthly_cents": 0},
        "owner": {"decision": "pending", "subscription_paid": False, "continued_days": 0},
    }


def example_with_rounds():
    """Show count cycles and matched-job registers with fictional records."""
    data = example()
    paired = data.pop("counts")[0]
    key = {field: paired[field] for field in ("sku", "location")}

    def period(prefix, differences):
        refs = [f"{prefix}{i}" for i in range(1, len(differences) + 1)]
        return {"scheduled": refs, "rounds": [
            {"ref": ref, "counts": [{**key, "difference": difference}]}
            for ref, difference in zip(refs, differences)
        ]}

    data["count_cycles"] = [{
        "scope": "Full cycle A", "fixed_rates": [{**key, "rate_cents": paired["rate_cents"]}],
        "baseline": period("B", [-1, 3]), "pilot": period("P", [1, 1, 0, 2]),
    }]
    for phase, start in (("baseline", 1), ("pilot", 15)):
        weeks = data[phase]["weeks"]
        start_date = datetime(2026, 6, start, tzinfo=timezone.utc)
        jobs = data[phase].pop("orders")
        register = []
        for index, row in enumerate(jobs):
            week = int(row["ref"].rsplit("-", 1)[1]) % weeks
            time = start_date + timedelta(weeks=week, minutes=index)
            register.append({
                **row, "ref": phase + "-" + row["ref"], "week": week + 1, "started_at": time.isoformat(),
                "picker_or_team": "Team A", "shift_type": "Day", "workload_band": "Medium",
                "subtype": "Standard", "planned_lines": row["lines"],
            })
        data[phase]["register"] = register
    return data


def integer(row, key, minimum=0):
    value = row[key]
    if type(value) is not int or value < minimum:
        raise ValueError(f"{key} must be an integer ≥ {minimum}")
    return value


def flag(row, key):
    if type(row[key]) is not bool:
        raise ValueError(f"{key} must be true or false")
    return row[key]


def identifier(row, key):
    value = row[key]
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Invalid {key}")
    return value.strip()


def sample_metrics(sample, *, permit_gaps=False):
    seconds = {kind: [] for kind in WORKFLOWS}
    seen = set()
    lines = dict.fromkeys(WORKFLOWS, 0)
    corrections = dict.fromkeys(WORKFLOWS, 0)
    jobs = dict.fromkeys(WORKFLOWS, 0)
    missing_timing = dict.fromkeys(WORKFLOWS, 0)
    missing_accuracy = dict.fromkeys(WORKFLOWS, 0)
    for order in sample["orders"]:
        ref = identifier(order, "ref")
        kind = order["workflow"]
        if ref in seen or kind not in WORKFLOWS:
            raise ValueError("Duplicate order or unknown workflow")
        seen.add(ref)
        jobs[kind] += 1
        if permit_gaps and order.get("seconds") is None:
            missing_timing[kind] += 1
        else:
            seconds[kind].append(Fraction(integer(order, "seconds", 1)))
        count = None if permit_gaps and order.get("lines") is None else integer(order, "lines", 0 if permit_gaps else 1)
        errors = None if permit_gaps and order.get("corrected") is None else integer(order, "corrected")
        if count is not None and errors is not None and errors > count:
            raise ValueError("Too many corrected lines for an order")
        if not count or errors is None:
            missing_accuracy[kind] += 1
        else:
            lines[kind] += count
            corrections[kind] += errors

    return {
        "weeks": integer(sample, "weeks"),
        "orders": {**jobs, "all": sum(jobs.values())},
        "median_seconds": {k: median(times) if times and not missing_timing[k] else None for k, times in seconds.items()},
        "accuracy_by_workflow": {
            kind: {"confirmed_lines": lines[kind], "corrected_lines": corrections[kind],
                   "errors_per_100": Fraction(100 * corrections[kind], lines[kind])
                   if lines[kind] and not missing_accuracy[kind] else None}
            for kind in WORKFLOWS
        },
        "missing_timing_by_workflow": missing_timing,
        "missing_accuracy_by_workflow": missing_accuracy,
    }


def variances(counts):
    seen = set()
    totals = {"baseline": 0, "pilot": 0}
    for row in counts:
        key = identifier(row, "sku"), identifier(row, "location")
        if key in seen:
            raise ValueError("Duplicate SKU and location")
        seen.add(key)
        rate = integer(row, "rate_cents", 1)
        for phase in totals:
            difference = row[phase + "_difference"]
            if type(difference) is not int:
                raise ValueError("Count differences must be signed whole units")
            totals[phase] += abs(difference) * rate
    return totals


def financials(costs, *, synthetic=False, derived_benefits=None):
    """Compute both accepted gates without substituting zero for missing costs."""
    if not isinstance(costs, dict):
        raise ValueError("Costs must be a map of named, whole-cent amounts")
    missing = []

    def amount(key, minimum=0):
        if key == "other_monthly_cents" and synthetic and key not in costs:
            return 0  # Accept older synthetic example files only.
        if costs.get(key) is None:
            missing.append(key)
            return None
        if minimum is not None:
            return integer(costs, key, minimum)
        value = costs[key]
        if type(value) is not int:
            raise ValueError(f"{key} must be signed whole cents")
        return value

    def sum_known(*amounts):
        return sum(amounts) if None not in amounts else None

    currency = costs.get("currency")
    if currency is None:
        missing.append("currency")
    else:
        currency = identifier(costs, "currency")
    subscription = sum_known(amount("subscription_cents", 1), amount("extra_seats_cents"))
    if derived_benefits is None:
        savings = sum_known(amount("labor_saved_cents", None), amount("errors_saved_cents", None))
    else:
        if {"labor_saved_cents", "errors_saved_cents"} & costs.keys():
            raise ValueError("Enter derived benefit evidence or verified aggregate savings, not both")
        savings = derived_benefits["monthly_savings_cents"]
        missing.extend(derived_benefits["missing_fields"])
    setup = sum_known(amount("onboarding_cents"), amount("hardware_cents"))
    fee, credit = amount("pilot_fee_cents"), amount("credit_cents")
    if credit is not None and any(limit is not None and credit > limit for limit in (fee, subscription)):
        raise ValueError("Pilot credit exceeds the fee or first subscription payment")
    uncredited = fee - credit if None not in (fee, credit) else None
    upfront = sum_known(setup, uncredited)
    other = amount("other_monthly_cents")
    running = sum_known(subscription, other)
    net = savings - running if None not in (savings, running) else None
    annual_cost = upfront + 12 * running if None not in (upfront, running) else None
    year_one_net = 12 * savings - annual_cost if None not in (savings, annual_cost) else None
    return {
        "currency": currency,
        "monthly_subscription_cents": subscription,
        "monthly_savings_cents": savings,
        "other_monthly_cents": other,
        "monthly_net_cents": net,
        "upfront_cost_cents": upfront,
        "uncredited_pilot_fee_cents": uncredited,
        "payback_months": Fraction(upfront, net) if upfront is not None and net is not None and net > 0 else None,
        "year_one_cost_cents": annual_cost,
        "year_one_net_cents": year_one_net,
        "year_one_roi_percent": Fraction(100 * year_one_net, annual_cost) if annual_cost and year_one_net is not None else None,
        "missing_fields": missing,
    }


def reduction(before, after):
    return 100 * (1 - Fraction(after, before)) if before and after is not None else None


def _workload(data, extension):
    base, evaluation = (data[name] for name in ("baseline", "pilot"))
    has_register = "register" in base or "register" in evaluation
    if not has_register:
        return sample_metrics(base), sample_metrics(evaluation), None, data["source"] == "synthetic"
    if "orders" in base or "orders" in evaluation:
        raise ValueError("Choose full registers or the synthetic orders example, not both")
    baseline_weeks, elapsed_weeks = integer(base, "weeks"), integer(evaluation, "weeks")
    # At retest only the new corrective weeks are registered, never the initial four.
    comparison_weeks = integer(evaluation, "comparison_weeks") if extension else elapsed_weeks
    if extension and comparison_weeks > max(elapsed_weeks - 4, 0):
        raise ValueError("Corrective register must use only fresh weeks after the initial four")
    correction_started = identifier(evaluation, "comparison_started_at") if extension else None
    base_jobs, pilot_jobs, report = match_registers(
        base.get("register", []), evaluation.get("register", []), max(1, baseline_weeks), max(1, comparison_weeks),
        correction_started_at=correction_started,
    )
    complete = (
        report["baseline"]["registered"] == report["baseline"]["matched"]
        and not any(report[name]["missing_weeks"][kind] for name in ("baseline", "pilot") for kind in WORKFLOWS)
        and (not extension or comparison_weeks >= 2)
    )
    return (sample_metrics({"weeks": baseline_weeks, "orders": base_jobs}, permit_gaps=True),
            sample_metrics({"weeks": elapsed_weeks, "orders": pilot_jobs}, permit_gaps=True), report, complete)


def evaluate(data):
    """Compare exact ratios. Round only for display in the CLI."""
    if data["source"] not in ("synthetic", "observed"):
        raise ValueError("Specify synthetic or observed source")
    extension = flag(data, "extension_used")
    baseline, pilot, matching, matches_complete = _workload(data, extension)
    if "count_cycles" in data:
        if "counts" in data:
            raise ValueError("Use either count cycles or the synthetic paired-count example, not both")
        variance, count_coverage = compare_count_cycles(data["count_cycles"])
    else:
        # A pair of totals does not establish that every scheduled count was verified.
        paired = data.get("counts", [])
        variance = variances(paired) if paired and data["source"] == "synthetic" else None
        count_coverage = None
    comparable = flag(data, "comparable_evidence")
    missing = []
    timing_period = baseline["weeks"] >= 2 and pilot["weeks"] >= (6 if extension else 4)
    timing_sample = all(baseline["orders"][k] >= n and pilot["orders"][k] >= 2 * n
                        for k, n in (("stocked", 50), ("build", 5)))
    measurements_ready = timing_period and timing_sample and comparable and matches_complete
    benefits = None
    if "benefit_evidence" in data:
        evidence = data["benefit_evidence"]
        cutover_problem = (benefit_cutover_problem(data.get("operational_cutover"), evidence.get("switch_date"),
                                                  data["baseline"], data["pilot"], extension=extension)
                           if data["source"] == "observed" and isinstance(evidence, dict) else None)
        benefits = derive_benefits(evidence, baseline, pilot,
                                   matched_evidence_ready=measurements_ready and matching is not None,
                                   cutover_problem=cutover_problem)
    money = financials(data.get("costs", {}), synthetic=data["source"] == "synthetic", derived_benefits=benefits)
    if not timing_period:
        missing.append("observation_period")
    if not timing_sample:
        missing.append("order_sample")
    if not matches_complete:
        missing.append("matched_job_coverage")
    if any(phase["missing_timing_by_workflow"][kind] for phase in (baseline, pilot) for kind in WORKFLOWS):
        missing.append("picking_timing")
    if any(phase["missing_accuracy_by_workflow"][kind] for phase in (baseline, pilot) for kind in WORKFLOWS):
        missing.append("picking_corrections")
    if variance is None or not comparable:
        missing.append("comparable_counts_and_workload")

    failures = []
    for check in CHECKS:
        if data["checks"][check] is None:
            missing.append(check)
        elif not flag(data["checks"], check):
            failures.append(check)
    if money["missing_fields"]:
        missing.append("financial_evidence")
    if money["currency"] is not None:
        savings, subscription = money["monthly_savings_cents"], money["monthly_subscription_cents"]
        if None not in (savings, subscription) and savings < 3 * subscription:
            failures.append("monthly_savings")
        net, payback = money["monthly_net_cents"], money["payback_months"]
        if (net is not None and net <= 0) or (payback is not None and payback > 6):
            failures.append("setup_payback")

    speed_by_workflow = {
        k: reduction(baseline["median_seconds"][k], pilot["median_seconds"][k]) for k in WORKFLOWS
    }
    speed = min(speed_by_workflow.values()) if None not in speed_by_workflow.values() else None
    stock = reduction(variance["baseline"], variance["pilot"]) if variance is not None else None
    accuracy_regressions = []
    error_reductions = {}
    for kind in WORKFLOWS:
        before, after = (period["accuracy_by_workflow"][kind]["errors_per_100"] for period in (baseline, pilot))
        error_reductions[kind] = reduction(before, after)
        if before is not None and after is not None and after > before:
            accuracy_regressions.append(kind)

    if measurements_ready and accuracy_regressions:
        failures.append("picking_accuracy")
    if variance is not None and comparable and variance["pilot"] > variance["baseline"]:
        failures.append("inventory_accuracy")
    if measurements_ready and any(value is not None and value < (30 if extension else 25)
                                  for value in speed_by_workflow.values()):
        failures.append("picking_speed")

    if failures:
        recommendation = "reject"
    elif missing:
        recommendation = "collect_evidence"
    elif speed < 30:
        recommendation = "extend_two_weeks"
    else:
        recommendation = "eligible"

    owner = data["owner"]
    if owner["decision"] not in ("pending", "purchase", "reject", "extend"):
        raise ValueError("Unknown owner decision")
    from smartstock.pilot_retention import evaluate_retention

    # Old scorecards may still carry these, but new evidence does not require or trust them.
    if "subscription_paid" in owner:
        flag(owner, "subscription_paid")
    if "continued_days" in owner:
        integer(owner, "continued_days")
    retention = evaluate_retention(data.get("retention_evidence"))
    if data["source"] == "synthetic":
        outcome = "rehearsal_only"
    elif owner["decision"] == "reject" or retention["written_buyer_decision"] == "declined":
        outcome = "declined"
    elif retention["status"] == "failed":
        outcome = "not_retained"
    elif recommendation == "eligible" and owner["decision"] == "purchase" and retention["status"] == "verified":
        outcome = "retained"
    else:
        outcome = "pending"

    return {
        "source": data["source"], "baseline": baseline, "pilot": pilot,
        "variance_cents": variance, "count_round_coverage": count_coverage, "job_matching": matching,
        "benefit_evidence_result": benefits, "financials": money,
        "reduction_percent": {"picking": speed, "picking_by_workflow": speed_by_workflow,
                              "errors_by_workflow": error_reductions, "variance": stock},
        "accuracy_regressions_by_workflow": accuracy_regressions if measurements_ready else None,
        "targets_met": {"errors": (all(value >= 50 for value in error_reductions.values())
                                    if None not in error_reductions.values() else None),
                        "variance": stock >= 40 if stock is not None else None},
        "missing_evidence": missing, "failed_checks": failures,
        "recommendation": recommendation, "commercial_outcome": outcome, "retention_evidence_result": retention,
    }


MAX_EVIDENCE_BYTES = 10 * 1024 * 1024


def _unique_evidence_fields(pairs):
    fields = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError("Repeated JSON field.")
        fields[key] = value
    return fields


def _invalid_evidence_constant(_token):
    raise ValueError("Non-finite JSON value.")


def _finite_evidence_float(token):
    value = float(token)
    if not math.isfinite(value):
        _invalid_evidence_constant(token)
    return value


def _read_evidence(path):
    try:
        with path.open("rb") as source:
            raw = source.read(MAX_EVIDENCE_BYTES + 1)
    except OSError:
        raise ValueError("Could not read the evidence file.") from None
    if len(raw) > MAX_EVIDENCE_BYTES:
        raise ValueError("Evidence exceeds 10 MiB.")
    try:
        data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_evidence_fields,
                          parse_constant=_invalid_evidence_constant, parse_float=_finite_evidence_float)
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise ValueError("Expected a UTF-8 pilot evidence JSON object.") from None
    if not isinstance(data, dict):
        raise ValueError("Expected a UTF-8 pilot evidence JSON object.")
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--example", action="store_true", help="print a synthetic input file")
    source.add_argument("--rounds-example", action="store_true", help="print synthetic matched-job registers and count rounds")
    source.add_argument("evidence", nargs="?", type=Path, help="anonymized pilot JSON file")
    args = parser.parse_args()
    try:
        if args.example:
            result = example()
        elif args.rounds_example:
            result = example_with_rounds()
        else:
            result = evaluate(_read_evidence(args.evidence))
    except ValueError as exc:
        parser.error(f"Invalid pilot evidence: {exc}")
    except (KeyError, TypeError, AttributeError):
        parser.error("Invalid pilot evidence: missing or incorrectly typed fields.")
    print(json.dumps(result, indent=2, default=lambda value: round(float(value), 4)))


if __name__ == "__main__":
    main()
