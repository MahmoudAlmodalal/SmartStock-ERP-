"""Offline warehouse pilot assessment. Run with python3 -m smartstock.pilot --help."""

import argparse
import json
from fractions import Fraction
from pathlib import Path
from statistics import median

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
    lines = corrections = 0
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
        lines += count
        corrections += errors

    seconds["all"] = seconds["stocked"] + seconds["build"]
    return {
        "weeks": integer(sample, "weeks"),
        "orders": {k: len(times) for k, times in seconds.items()},
        "median_seconds": {k: median(times) if times else None for k, times in seconds.items()},
        "confirmed_lines": lines,
        "errors_per_100": Fraction(100 * corrections, lines) if lines else None,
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
    variance = variances(data["counts"])
    money = financials(data["costs"])
    extension = flag(data, "extension_used")
    comparable = flag(data, "comparable_evidence")
    missing = []
    if baseline["weeks"] < 2 or pilot["weeks"] < (6 if extension else 4):
        missing.append("observation_period")
    if not all(baseline["orders"].values()) or pilot["orders"]["stocked"] < 100 or pilot["orders"]["build"] < 10:
        missing.append("order_sample")
    if not data["counts"] or not comparable:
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

    speed = reduction(baseline["median_seconds"]["all"], pilot["median_seconds"]["all"])
    errors = reduction(baseline["errors_per_100"], pilot["errors_per_100"])
    stock = reduction(variance["baseline"], variance["pilot"])
    if (None not in (baseline["errors_per_100"], pilot["errors_per_100"])
            and pilot["errors_per_100"] > baseline["errors_per_100"]):
        failures.append("picking_accuracy")
    if variance["pilot"] > variance["baseline"]:
        failures.append("inventory_accuracy")

    if missing:
        recommendation = "collect_evidence"
    elif failures or speed < 25 or (extension and speed < 30):
        recommendation = "reject"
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
        "variance_cents": variance, "financials": money,
        "reduction_percent": {"picking": speed, "errors": errors, "variance": stock},
        "targets_met": {"errors": errors >= 50 if errors is not None else None,
                        "variance": stock >= 40 if stock is not None else None},
        "missing_evidence": missing, "failed_checks": failures,
        "recommendation": recommendation, "commercial_outcome": outcome,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--example", action="store_true", help="print a synthetic input file")
    source.add_argument("evidence", nargs="?", type=Path, help="anonymized pilot JSON file")
    args = parser.parse_args()
    try:
        result = example() if args.example else evaluate(json.loads(args.evidence.read_text(encoding="utf-8")))
    except (KeyError, ValueError, TypeError, OSError) as exc:
        parser.error(f"Invalid pilot evidence: {exc}")
    print(json.dumps(result, indent=2, default=lambda value: round(float(value), 4)))


if __name__ == "__main__":
    main()
