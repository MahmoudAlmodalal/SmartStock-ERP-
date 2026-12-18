"""Run or preview multiple exact pilot seed segments within a local time budget."""

import argparse
import json
import re
import subprocess
import time

from smartstock.pilot_workload_driver import _steps, run_segment
from smartstock.pilot_workload_posting import FIXTURE_SITE

MIN_SECONDS = 60
MAX_SECONDS = 2400
SEGMENT_SIZE = 10


def campaign(site, order_day, offset, seconds, *, stop_offset=None, apply=False, now=time.monotonic, run=subprocess.run):
    if not isinstance(site, str) or not re.fullmatch(FIXTURE_SITE, site):
        raise ValueError("Use a dedicated local performance fixture site.")
    if type(seconds) is not int or not MIN_SECONDS <= seconds <= MAX_SECONDS:
        raise ValueError("Set a campaign budget of 60 to 2400 seconds.")
    total = len(_steps(order_day))
    if type(offset) is not int or not 0 <= offset < total:
        raise ValueError("Use a valid restart offset in the pinned fixture plan.")
    stop = total if stop_offset is None else stop_offset
    if type(stop) is not int or not offset < stop <= total:
        raise ValueError("Use a stop offset after the start and within the pinned fixture plan.")
    if not apply:
        return {"mode": "preview_only", "start_offset": offset, "stop_offset": stop, "total_steps": total,
                "max_seconds": seconds, "segment_size": SEGMENT_SIZE}
    start = now()
    deadline = start + seconds

    def bounded(command, *, check):
        remaining = deadline - now()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(command, 0)
        return run(command, check=check, timeout=remaining)

    while offset < stop:
        try:
            result = run_segment(site, order_day, offset, min(SEGMENT_SIZE, stop - offset), apply=True, run=bounded)
        except subprocess.TimeoutExpired:
            return {"mode": "budget_exhausted", "safe_retry_offset": offset, "total_steps": total}
        except (subprocess.CalledProcessError, OSError, ValueError):
            return {"mode": "step_failed", "safe_retry_offset": offset, "total_steps": total}
        # Advance only after every operation in the segment finished successfully.
        # After an uncertain acknowledgement, resume from the previous segment's first step.
        offset = result["next_offset"]
        print(f"Fixture campaign checkpoint: next_offset={offset}/{total}", flush=True)
    if stop < total:
        return {"mode": "synthetic_seed_phase_completed", "next_offset": stop, "total_steps": total,
                "provisioning_seconds": round(now() - start, 3), "performance_measured": False}
    return {"mode": "synthetic_seed_completed", "confirmed_steps": total,
            "provisioning_seconds": round(now() - start, 3), "performance_measured": False}


def verify_after_reads(order_day):
    """Bench-only: recheck exact stock and orders after the guarded browser read smoke."""
    import frappe
    from smartstock.pilot_workload_fixture import require_complete
    from smartstock.pilot_workload_orders import _verify_seeded_orders
    from smartstock.pilot_workload_plan import order_rows
    from smartstock.pilot_workload_driver import _day
    from smartstock.pilot_workload_reconcile import reconcile

    reconcile(order_day)
    try:
        _verify_seeded_orders(frappe, order_rows(_day(order_day)))
        actual = require_complete(order_day)["workload_counts"]
        expected = {"skus": 5001, "orders_per_day": 100, "historical_movements": 50_000,
                    "warehouses": 2, "companies": 2}
        if actual != expected:
            raise ValueError("Synthetic fixture totals changed after the read-only browser smoke.")
        print("PASS complete fixture remained unchanged after operator searches: exact stock and order readback")
    finally:
        frappe.db.rollback()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", required=True)
    parser.add_argument("--order-day", required=True)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--stop-offset", type=int)
    parser.add_argument("--seconds", type=int, default=600)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        report = campaign(args.site, args.order_day, args.offset, args.seconds, stop_offset=args.stop_offset, apply=args.apply)
    except ValueError as exc:
        print(str(exc))
        return 1
    print(json.dumps(report))
    return 0 if report["mode"] in ("preview_only", "synthetic_seed_phase_completed", "synthetic_seed_completed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
