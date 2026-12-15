"""Summarize an offline synthetic SmartStock pilot latency capture."""

import argparse
import json
import re
from bisect import bisect_right
from pathlib import Path

BUDGET_MS = {
    "barcode": 300, "search": 500, "availability": 500, "screen": 2000,
    "receipt_submit": 3000, "pick_confirm": 3000, "shipment_submit": 3000, "report": 5000,
}
FIRST_POST_ACTIONS = {"receipt_submit", "pick_confirm", "shipment_submit"}
WORKLOAD = {
    "skus": 5000, "orders_per_day": 100, "active_users": 10,
    "historical_movements": 50000, "warehouses": 1, "companies": 2,
}
MIN_SAMPLES = 20
MAX_BYTES = 5 * 1024 * 1024
MAX_ATTEMPTS = 10000


class InvalidCapture(ValueError):
    pass


def _fields(value, fields):
    if not isinstance(value, dict) or value.keys() != set(fields):
        raise InvalidCapture


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InvalidCapture
        result[key] = value
    return result


def _invalid_number(_value):
    raise InvalidCapture


def _candidate_format(commit, image):
    return (isinstance(commit, str) and re.fullmatch(r"[0-9a-f]{40}", commit)
            and isinstance(image, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", image))


def _p95(values):
    if not values:
        return None
    return sorted(values)[(95 * len(values) + 99) // 100 - 1]


def _activity_ranges(windows):
    """Join adjacent windows with sufficient observed fixture activity."""
    if not isinstance(windows, list) or len(windows) > 10000:
        raise InvalidCapture
    distinct_minimum = WORKLOAD["active_users"]
    prior_end = 0
    ranges = []
    for window in windows:
        _fields(window, ("from_us", "to_us", "actors"))
        start, stop, actors = window["from_us"], window["to_us"], window["actors"]
        if type(start) is not int or type(stop) is not int or not prior_end <= start < stop:
            raise InvalidCapture
        if not isinstance(actors, list) or len(actors) > 100 or any(
            not isinstance(actor, str) or not re.fullmatch(r"[0-9a-f]{32}", actor) for actor in actors
        ):
            raise InvalidCapture
        if len(set(actors)) != len(actors):
            raise InvalidCapture
        prior_end = stop
        if len(actors) < distinct_minimum:
            continue
        if ranges and ranges[-1][1] == start:
            ranges[-1] = (ranges[-1][0], stop)
        else:
            ranges.append((start, stop))
    return [item[0] for item in ranges], [item[1] for item in ranges]


def assess(capture, commit, image):
    if not _candidate_format(commit, image):
        raise InvalidCapture
    core_fields = ("commit", "image", "workload", "sessions")
    if isinstance(capture, dict) and "activity_windows" in capture:
        _fields(capture, (*core_fields, "activity_windows"))
    else:
        _fields(capture, core_fields)
    activity_from, activity_to = _activity_ranges(capture.get("activity_windows", []))
    if not _candidate_format(capture["commit"], capture["image"]):
        raise InvalidCapture
    _fields(capture["workload"], WORKLOAD)
    if any(type(value) is not int or value < 0 for value in capture["workload"].values()):
        raise InvalidCapture
    sessions = capture["sessions"]
    if not isinstance(sessions, list) or not 0 < len(sessions) <= 10:
        raise InvalidCapture

    gaps = []
    if capture["commit"] != commit or capture["image"] != image:
        gaps.append("candidate_mismatch")
    if any(capture["workload"][key] < minimum for key, minimum in WORKLOAD.items()):
        gaps.append("insufficient_workload")
    if len(sessions) < 3:
        gaps.append("insufficient_independent_sessions")

    summaries = []
    session_ids = set()
    unclassified_writes = 0
    attempts_without_load = 0
    unverified_first_posts = 0
    for session in sessions:
        _fields(session, ("session_id", "attempts"))
        key, attempts = session["session_id"], session["attempts"]
        if not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", key) or key in session_ids:
            raise InvalidCapture
        if not isinstance(attempts, list) or len(attempts) > MAX_ATTEMPTS:
            raise InvalidCapture
        session_ids.add(key)
        samples = {name: {"warm": [], "cold": [], "failures": 0} for name in BUDGET_MS}
        for attempt in attempts:
            attempt_fields = ("action", "start", "elapsed_us", "ok")
            extras = tuple(key for key in ("started_us", "first_post") if isinstance(attempt, dict) and key in attempt)
            _fields(attempt, (*attempt_fields, *extras))
            started = attempt.get("started_us")
            if "started_us" in extras and (type(started) is not int or started < 0):
                raise InvalidCapture
            if "first_post" in extras and (not isinstance(attempt["action"], str)
                                                 or attempt["action"] not in FIRST_POST_ACTIONS
                                                 or type(attempt["first_post"]) is not bool):
                raise InvalidCapture
            action, start, elapsed, ok = (attempt[k] for k in ("action", "start", "elapsed_us", "ok"))
            if not isinstance(action, str) or (action != "write" and action not in BUDGET_MS) or start not in ("warm", "cold"):
                raise InvalidCapture
            if type(elapsed) is not int or elapsed < 1 or type(ok) is not bool:
                raise InvalidCapture
            if action == "write":
                unclassified_writes += 1
                continue
            interval = bisect_right(activity_from, started) - 1 if started is not None else -1
            if interval < 0 or started + elapsed > activity_to[interval]:
                attempts_without_load += 1
            if action in FIRST_POST_ACTIONS and attempt.get("first_post") is not True:
                unverified_first_posts += 1
                # Keep failed attempts in the diagnostics; never pool a successful replay into first-post p95.
                if ok:
                    continue
            samples[action][start].append(elapsed)
            samples[action]["failures"] += not ok

        summary = {}
        for action, budget in BUDGET_MS.items():
            group = samples[action]
            cold, warm = group["cold"], group["warm"]
            observed = cold + warm
            p95 = _p95(observed)
            enough = len(observed) >= MIN_SAMPLES and bool(cold and warm)
            if not enough:
                if "insufficient_samples_or_start_mix" not in gaps:
                    gaps.append("insufficient_samples_or_start_mix")
            summary[action] = {
                "budget_ms": budget, "attempts": len(observed), "failures": group["failures"],
                "cold_attempts": len(cold), "warm_attempts": len(warm),
                "p95_us": p95, "over_budget": p95 is not None and p95 > budget * 1000,
            }
        summaries.append(summary)
    if unclassified_writes:
        gaps.append("unclassified_write_attempts")
    if unverified_first_posts:
        gaps.append("unverified_first_post_attempts")
    if not activity_from or attempts_without_load:
        gaps.append("unverified_concurrent_load")
    measured_failure = any(
        action["over_budget"] or action["failures"]
        for summary in summaries for action in summary.values()
    )
    status = "unverified" if gaps else "targets_missed" if measured_failure else "targets_met"
    return {"status": status, "gaps": gaps, "sessions": summaries,
            "unclassified_write_attempts": unclassified_writes, "attempts_without_load": attempts_without_load,
            "unverified_first_post_attempts": unverified_first_posts}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--image", required=True)
    args = parser.parse_args()
    try:
        with args.capture.open("rb") as source:
            raw = source.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise InvalidCapture
        capture = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs, parse_constant=_invalid_number)
        result = assess(capture, args.commit, args.image)
    except (OSError, UnicodeError, ValueError, RecursionError):
        print(json.dumps({"status": "invalid_capture"}))
        return 2
    print(json.dumps(result, indent=2))
    return 0 if result["status"] == "targets_met" else 1


if __name__ == "__main__":
    raise SystemExit(main())
