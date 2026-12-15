"""Plan or submit a bounded segment of a pinned disposable performance seed."""

import argparse
import json
import re
import subprocess
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from smartstock.pilot_workload_plan import MAX_BATCH, SKU_COUNT, stock_batches
from smartstock.pilot_workload_posting import FIXTURE_SITE, _guard, _lock_fixture_company, _seal_plan

RUNTIME = Path(__file__).resolve().parents[1] / "runtime"


@dataclass(frozen=True)
class Step:
    method: str
    kwargs: dict


def _day(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("Provide the pinned synthetic order day.")
    return date.fromisoformat(value)


def _steps(order_day):
    parsed = _day(order_day)
    steps = [
        Step("smartstock.pilot_workload_catalog.seed_catalog", {"start": start, "count": min(MAX_BATCH, SKU_COUNT - start)})
        for start in range(0, SKU_COUNT, MAX_BATCH)
    ]
    steps.extend(Step("smartstock.pilot_workload_posting.post_batch", {"order_day": order_day, "batch_index": index, "batch_size": MAX_BATCH})
                 for index, _ in enumerate(stock_batches(parsed)))
    steps.extend((Step("smartstock.pilot_workload_orders.seed_orders", {"order_day": order_day}),
                  Step("smartstock.pilot_workload_reconcile.reconcile", {"order_day": order_day}),
                  Step("smartstock.pilot_workload_fixture.require_complete", {"order_day": order_day})))
    return steps


def check_plan(order_day):
    """Bench-only check before applying any segment; a different day requires a new fixture."""
    import frappe

    _guard(frappe.local.site, frappe.conf.get("allow_tests"), frappe.conf.get("smartstock_perf_fixture"))
    expected = frappe.conf.get("smartstock_perf_order_day")
    if _day(order_day) != _day(expected):
        raise ValueError("This performance fixture was assigned a different order day.")
    try:
        company = _lock_fixture_company(frappe.db)
        _seal_plan(frappe, company, order_day, MAX_BATCH)
        frappe.db.commit()
    except Exception:
        frappe.db.rollback()
        raise
    print("PASS pinned disposable pilot fixture plan")


def run_segment(site, order_day, offset, limit, *, apply=False, run=subprocess.run):
    if not isinstance(site, str) or not re.fullmatch(FIXTURE_SITE, site):
        raise ValueError("Use a dedicated local performance fixture site.")
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 10:
        raise ValueError("Provide a nonnegative offset and one to ten steps.")
    steps = _steps(order_day)
    if offset >= len(steps):
        raise ValueError("The requested step offset is outside the plan.")
    selected = steps[offset : offset + limit]
    if apply:
        def bench(step):
            run([str(RUNTIME / "compose"), "exec", "-T", "backend", "bench", "--site", site,
                 "execute", step.method, "--kwargs", json.dumps(step.kwargs)], check=True)
        bench(Step("smartstock.pilot_workload_driver.check_plan", {"order_day": order_day}))
        for index, step in enumerate(selected, start=offset):
            # The last native operation may commit before the CLI returns. Re-run this exact
            # offset after interruption; the individual data writers verify replays.
            print(f"Applying fixture step {index}", flush=True)
            bench(step)
    return {"apply": apply, "offset": offset, "steps": [step.method for step in selected],
            "next_offset": offset + len(selected), "total_steps": len(steps)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", required=True)
    parser.add_argument("--order-day", required=True)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--limit", type=int, default=1)
    parser.add_argument("--apply", action="store_true", help="Apply the selected segment to the opted-in disposable site.")
    args = parser.parse_args()
    try:
        result = run_segment(args.site, args.order_day, args.offset, args.limit, apply=args.apply)
    except (ValueError, subprocess.CalledProcessError, OSError):
        print("Fixture segment stopped; check the last step and use the identical pinned plan if retrying.")
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
