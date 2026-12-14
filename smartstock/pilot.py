"""Offline warehouse pilot assessment. Run with python3 -m smartstock.pilot --help."""

import argparse
import json
from fractions import Fraction
from pathlib import Path
from statistics import median

from smartstock.pilot_counts import compare_count_cycles

WORKFLOWS = ("stocked", "build")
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
                  "hardware_cents": 9800, "pilot_fee_cents": 4900, "credit_cents": 4900},
        "owner": {"decision": "pending", "subscription_paid": False, "continued_days": 0},
    }


def example_with_rounds():
    """Show the scheduled count-cycle structure using only fictional records."""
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


def sample_metrics(sample):
    seconds = {kind: [] for kind in WORKFLOWS}
    seen = set()
    lines = dict.fromkeys(WORKFLOWS, 0)
    corrections = dict.fromkeys(WORKFLOWS, 0)
    for order in sample["orders"]:
        ref = identifier(order, "ref")
        kind = order["workflow"]
        if ref in seen or kind not in WORKFLOWS:
            raise ValueError(f"Duplicate order or unknown workflow at {ref}")
        seen.add(ref)
        seconds[kind].append(Fraction(integer(order, "seconds", 1)))
        count = integer(order, "lines", 1)
        errors = integer(order, "corrected")
        if errors > count:
            raise ValueError(f"Too many corrected lines at {ref}")
        lines[kind] += count
        corrections[kind] += errors

    return {
        "weeks": integer(sample, "weeks"),
        "orders": {**{k: len(times) for k, times in seconds.items()}, "all": sum(map(len, seconds.values()))},
        "median_seconds": {k: median(times) if times else None for k, times in seconds.items()},
        "accuracy_by_workflow": {
            kind: {"confirmed_lines": lines[kind], "corrected_lines": corrections[kind],
                   "errors_per_100": Fraction(100 * corrections[kind], lines[kind]) if lines[kind] else None}
            for kind in WORKFLOWS
        },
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


def financials(costs):
    monthly = integer(costs, "subscription_cents", 1) + integer(costs, "extra_seats_cents")
    savings = integer(costs, "labor_saved_cents") + integer(costs, "errors_saved_cents")
    setup = integer(costs, "onboarding_cents") + integer(costs, "hardware_cents")
    fee = integer(costs, "pilot_fee_cents")
    credit = integer(costs, "credit_cents")
    if credit > min(fee, monthly):
        raise ValueError("Pilot credit exceeds the fee or first subscription payment")
    annual_cost = 12 * monthly + setup + fee - credit
    net = savings - monthly
    return {
        "currency": identifier(costs, "currency"),
        "monthly_subscription_cents": monthly,
        "monthly_savings_cents": savings,
        "payback_months": Fraction(setup, net) if net > 0 else None,
        "year_one_cost_cents": annual_cost,
        "year_one_roi_percent": Fraction(100 * (12 * savings - annual_cost), annual_cost),
    }


def reduction(before, after):
    return 100 * (1 - Fraction(after, before)) if before and after is not None else None


def evaluate(data):
    """Compare exact ratios. Round only for display in the CLI."""
    if data["source"] not in ("synthetic", "observed"):
        raise ValueError("Specify synthetic or observed source")
    baseline, pilot = (sample_metrics(data[k]) for k in ("baseline", "pilot"))
    if "count_cycles" in data:
        if "counts" in data:
            raise ValueError("Use either count cycles or the synthetic paired-count example, not both")
        variance, count_coverage = compare_count_cycles(data["count_cycles"])
    else:
        # A pair of totals does not establish that every scheduled count was verified.
        paired = data.get("counts", [])
        variance = variances(paired) if paired and data["source"] == "synthetic" else None
        count_coverage = None
    money = financials(data["costs"])
    extension = flag(data, "extension_used")
    comparable = flag(data, "comparable_evidence")
    missing = []
    timing_period = baseline["weeks"] >= 2 and pilot["weeks"] >= (6 if extension else 4)
    timing_sample = all(baseline["orders"][k] >= n and pilot["orders"][k] >= 2 * n
                        for k, n in (("stocked", 50), ("build", 5)))
    if not timing_period:
        missing.append("observation_period")
    if not timing_sample:
        missing.append("order_sample")
    if variance is None or not comparable:
        missing.append("comparable_counts_and_workload")

    failures = []
    for check in CHECKS:
        if data["checks"][check] is None:
            missing.append(check)
        elif not flag(data["checks"], check):
            failures.append(check)
    if money["monthly_savings_cents"] < 3 * money["monthly_subscription_cents"]:
        failures.append("monthly_savings")
    if money["payback_months"] is None or money["payback_months"] > 6:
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

    measurements_ready = timing_period and timing_sample and comparable
    if measurements_ready and accuracy_regressions:
        failures.append("picking_accuracy")
    if variance is not None and comparable and variance["pilot"] > variance["baseline"]:
        failures.append("inventory_accuracy")
    if measurements_ready and speed is not None and speed < (30 if extension else 25):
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
    paid = flag(owner, "subscription_paid")
    days = integer(owner, "continued_days")
    if data["source"] == "synthetic":
        outcome = "rehearsal_only"
    elif owner["decision"] == "reject":
        outcome = "declined"
    elif recommendation == "eligible" and owner["decision"] == "purchase" and paid and days >= 30:
        outcome = "retained"
    else:
        outcome = "pending"

    return {
        "source": data["source"], "baseline": baseline, "pilot": pilot,
        "variance_cents": variance, "count_round_coverage": count_coverage, "financials": money,
        "reduction_percent": {"picking": speed, "picking_by_workflow": speed_by_workflow,
                              "errors_by_workflow": error_reductions, "variance": stock},
        "accuracy_regressions_by_workflow": accuracy_regressions if measurements_ready else None,
        "targets_met": {"errors": (all(value >= 50 for value in error_reductions.values())
                                    if None not in error_reductions.values() else None),
                        "variance": stock >= 40 if stock is not None else None},
        "missing_evidence": missing, "failed_checks": failures,
        "recommendation": recommendation, "commercial_outcome": outcome,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--example", action="store_true", help="print a synthetic input file")
    source.add_argument("--rounds-example", action="store_true", help="print a synthetic input file with count rounds")
    source.add_argument("evidence", nargs="?", type=Path, help="anonymized pilot JSON file")
    args = parser.parse_args()
    try:
        if args.example:
            result = example()
        elif args.rounds_example:
            result = example_with_rounds()
        else:
            result = evaluate(json.loads(args.evidence.read_text(encoding="utf-8")))
    except (KeyError, ValueError, TypeError, OSError) as exc:
        parser.error(f"Invalid pilot evidence: {exc}")
    print(json.dumps(result, indent=2, default=lambda value: round(float(value), 4)))


if __name__ == "__main__":
    main()
