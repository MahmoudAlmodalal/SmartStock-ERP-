"""Select comparable warehouse jobs from frozen, anonymous local registers."""

from collections import defaultdict, deque
from datetime import datetime, timezone

WORKFLOWS = ("stocked", "build")
EXCLUSIONS = {"training", "rehearsal", "reference"}
GROUP_FIELDS = ("picker_or_team", "shift_type", "workload_band", "subtype")
MAX_OBSERVATION_WEEKS = 52


def _label(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Expected an anonymous non-empty job or group identifier")
    return value.strip()


def _whole(value, minimum, label):
    if type(value) is not int or value < minimum:
        raise ValueError(f"{label} must be a whole number ≥ {minimum}")
    return value


def _timestamp(value):
    if not isinstance(value, str):
        raise ValueError("Expected an ISO timestamp with an explicit UTC offset")
    try:
        instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("Expected an ISO timestamp with an explicit UTC offset") from None
    if instant.utcoffset() is None:
        raise ValueError("Collection timestamp requires an explicit UTC offset")
    return instant


def _register(rows, weeks, ids):
    """Validate selection metadata before looking at any measured outcomes."""
    if not isinstance(rows, list):
        raise ValueError("Job register must be a list")
    kept, excluded = [], dict.fromkeys(sorted(EXCLUSIONS), 0)
    # Each retained local calendar date constrains the possible first day of week 1.
    # The intersection must not be empty; otherwise week labels cannot describe one
    # contiguous calendar. Use local dates so seasonal UTC offset shifts do not move jobs.
    earliest_anchor = latest_anchor = None
    for row in rows:
        ref = _label(row["ref"])
        if ref in ids:
            raise ValueError("Duplicate job reference across registers")
        ids.add(ref)
        exclusion = row.get("exclusion")
        if exclusion is not None:
            if exclusion not in EXCLUSIONS:
                raise ValueError("Unrecognized job exclusion")
            excluded[exclusion] += 1
            continue
        kind = row["workflow"]
        if kind not in WORKFLOWS:
            raise ValueError("Unknown workflow")
        week = _whole(row["week"], 1, "Observation week")
        if week > weeks:
            raise ValueError("Job week falls outside its observation period")
        timestamp = _timestamp(row["started_at"])
        upper = timestamp.date().toordinal() - (week - 1) * 7
        lower = upper - 6
        earliest_anchor = lower if earliest_anchor is None else max(earliest_anchor, lower)
        latest_anchor = upper if latest_anchor is None else min(latest_anchor, upper)
        if earliest_anchor > latest_anchor:
            raise ValueError("Collection dates do not fit the declared observation weeks.")
        instant = timestamp.astimezone(timezone.utc)
        key = (kind, *(_label(row[field]) for field in GROUP_FIELDS),
               _whole(row["planned_lines"], 1, "Planned lines"))
        kept.append((instant, ref, week, key, row))
    kept.sort(key=lambda job: (job[0], job[1]))
    if any(previous[2] > current[2] for previous, current in zip(kept, kept[1:])):
        raise ValueError("Collection timestamps and observed week order disagree")
    return kept, excluded


def _counts(jobs):
    return {kind: sum(job[3][0] == kind for job in jobs) for kind in WORKFLOWS}


def _coverage(jobs, weeks):
    seen = {(job[2], job[3][0]) for job in jobs}
    return {kind: [week for week in range(1, weeks + 1) if (week, kind) not in seen] for kind in WORKFLOWS}


def benefit_cutover_problem(cutover, benefit_switch_date, baseline, evaluation, *, extension):
    """Validate the recorded warehouse switch without inferring it from the registers."""
    if not isinstance(cutover, dict) or cutover.get("verified") is not True or not cutover.get("at"):
        return "benefit_cutover_unverified"
    try:
        switch = _timestamp(cutover["at"])
        if switch.date().isoformat() != benefit_switch_date:
            return "benefit_cutover_conflict"
        if extension and _timestamp(evaluation.get("comparison_started_at")) <= switch:
            return "benefit_cutover_conflict"
        for period, before in ((baseline, True), (evaluation, False)):
            for row in period.get("register", []):
                if row.get("exclusion") is None:
                    recorded = _timestamp(row["started_at"])
                    if (recorded < switch) != before:
                        return "benefit_cutover_conflict"
    except (KeyError, ValueError, TypeError):
        return "benefit_cutover_conflict"
    return None


def match_registers(baseline_rows, pilot_rows, baseline_weeks, pilot_weeks, *, correction_started_at=None):
    """Match every qualifying baseline job to its next two unused evaluation jobs.

    Both provided week ranges start at 1. A corrective retest supplies only its
    fresh register. Match selection never looks at timing, corrections or cost.
    """
    baseline_weeks = _whole(baseline_weeks, 1, "Baseline weeks")
    pilot_weeks = _whole(pilot_weeks, 1, "Evaluation weeks")
    if max(baseline_weeks, pilot_weeks) > MAX_OBSERVATION_WEEKS:
        raise ValueError(f"A pilot register can cover at most {MAX_OBSERVATION_WEEKS} observation weeks.")
    ids = set()
    baseline, baseline_excluded = _register(baseline_rows, baseline_weeks, ids)
    pilot, pilot_excluded = _register(pilot_rows, pilot_weeks, ids)
    if baseline and pilot and baseline[-1][0] >= pilot[0][0]:
        raise ValueError("Baseline and evaluation collection windows overlap")
    if correction_started_at is not None:
        cutoff = _timestamp(correction_started_at).astimezone(timezone.utc)
        if (baseline and baseline[-1][0] >= cutoff) or (pilot and pilot[0][0] < cutoff):
            raise ValueError("Corrective evaluation must use only work after correction started")
    candidates = defaultdict(deque)
    for job in pilot:
        candidates[job[3]].append(job)

    selected_baseline, selected_pilot = [], []
    for job in baseline:
        group = candidates[job[3]]
        if len(group) < 2:
            continue
        selected_baseline.append(job)
        selected_pilot.extend((group.popleft(), group.popleft()))

    # Per-workflow counts, not identifiable job/team references, belong in reports.
    return [job[4] for job in selected_baseline], [job[4] for job in selected_pilot], {
        "baseline": {"registered": _counts(baseline), "matched": _counts(selected_baseline),
                     "missing_weeks": _coverage(baseline, baseline_weeks), "excluded": baseline_excluded},
        "pilot": {"registered": _counts(pilot), "matched": _counts(selected_pilot),
                  "missing_weeks": _coverage(selected_pilot, pilot_weeks),
                  "missing_registered_weeks": _coverage(pilot, pilot_weeks), "excluded": pilot_excluded},
    }
