"""Offline, anonymized retention evidence following the accepted pilot protocol."""

import re

INTERVALS = ((1, 7), (8, 14), (15, 21), (22, 30), (24, 30))
WORKFLOWS = ("stocked", "build")


def _fact(data, key):
    value = data.get(key)
    if value is not None and type(value) is not bool:
        raise ValueError(f"Retention {key} must be true, false or absent.")
    return value


def _nonnegative(data, key):
    value = data.get(key)
    if value is not None and (type(value) is not int or value < 0):
        raise ValueError(f"Retention {key} must be a nonnegative integer or absent.")
    return value


def _payment(evidence):
    if not isinstance(evidence, dict):
        raise ValueError("Retention payment evidence must be an object.")
    verified = _fact(evidence, "ledger_and_receipt_verified")
    first_positive = _fact(evidence, "first_positive_recurring_period_matched")
    on_time = _fact(evidence, "cleared_within_due_window")
    missed = _fact(evidence, "verified_unpaid_at_cutoff")
    nonrenewal = _fact(evidence, "credit_only_nonrenewal_confirmed")
    gross, credit, new = (_nonnegative(evidence, k) for k in ("recurring_cents", "applied_credit_cents", "cleared_new_funds_cents"))
    if gross is not None and credit is not None and credit > gross:
        raise ValueError("Applied credit cannot exceed the recurring charge.")
    balance = gross - credit if gross is not None and credit is not None else None
    qualifies = (balance is not None and balance > 0 and verified is True and first_positive is True
                 and new is not None and new >= balance)
    if missed is True or nonrenewal is True or (qualifies and on_time is False):
        status = "failed"
    elif qualifies and on_time is True:
        status = "verified"
    else:
        status = "pending"
    return {"status": status, "credit_only": gross > 0 and balance == 0 if balance is not None else None,
            "later_recovery": bool(qualifies and (missed is True or on_time is False))}


def _use(evidence, anchor):
    through = _nonnegative(evidence, "observed_through_day")
    if through is not None and through > 30:
        raise ValueError("Use evidence ends on day 30 of the original conversion window.")
    complete = _fact(evidence, "register_complete_through_day")
    reproduced = _fact(evidence, "independent_counts_reproduced")
    jobs = evidence.get("jobs", [])
    if not isinstance(jobs, list):
        raise ValueError("The retention work register must be a list.")
    first = {}
    for row in jobs:
        if not isinstance(row, dict) or set(row) != {"job_key", "day", "workflow", "qualifying"}:
            raise ValueError("Each retention row needs an anonymous key, relative day, workflow and qualifying flag.")
        key, day, workflow = row["job_key"], row["day"], row["workflow"]
        if (not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", key) or type(day) is not int
            or workflow not in WORKFLOWS or type(row["qualifying"]) is not bool):
            raise ValueError("Invalid anonymized work-register row.")
        if not row["qualifying"]:
            continue
        previous = first.get(key)
        if previous and workflow != previous[1]:
            raise ValueError("A distinct job cannot be classified as both a stocked order and a PC build.")
        if not previous or day < previous[0]:
            first[key] = (day, workflow)
    within = [(d, wk) for d, wk in first.values() if through is not None and 1 <= d <= through]
    counts = {f"{start}-{end}": {wk: sum(d >= start and d <= end and kind == wk for d, kind in within) for wk in WORKFLOWS}
              for start, end in INTERVALS}
    gaps = [f"{start}-{end}" for start, end in INTERVALS if through is not None and end <= through
            and not sum(counts[f"{start}-{end}"].values())]
    represented = {wk for _, wk in within}
    checked = anchor and complete is True and reproduced is True
    if checked and (gaps or through == 30 and represented != set(WORKFLOWS)):
        status = "failed"
    elif checked and through == 30:
        status = "verified"
    else:
        status = "pending"
    return {"status": status, "interval_counts": counts, "verified_empty_intervals": gaps if checked else [],
            "both_workflows_observed": represented == set(WORKFLOWS)}


def evaluate_retention(evidence):
    """The verified anchor's relative days are input; never disclose actual dates or identifiers."""
    if evidence is None:
        evidence = {}
    if not isinstance(evidence, dict):
        raise ValueError("Retention evidence must be an object.")
    acceptance = evidence.get("written_buyer_decision", "pending")
    if acceptance not in ("pending", "accepted", "declined"):
        raise ValueError("Unknown written buyer decision.")
    anchor = _fact(evidence, "conversion_anchor_verified") is True
    exit_notice = _fact(evidence, "exit_notice_before_window_end")
    coverage = _fact(evidence, "continuous_coverage_verified")
    stop = _fact(evidence, "service_stopped_inside_window")
    continuity = "failed" if exit_notice is True or stop is True or coverage is False else (
        "verified" if anchor and exit_notice is False and stop is False and coverage is True else "pending")
    payment = _payment(evidence.get("payment", {}))
    use_input = evidence.get("use", {})
    if not isinstance(use_input, dict):
        raise ValueError("Retention use evidence must be an object.")
    use = _use(use_input, anchor)
    if acceptance == "declined" and not anchor:
        return {"status": "failed", "written_buyer_decision": acceptance, "conversion_anchor_verified": False,
                "payment": {**payment, "status": "not_applicable"}, "continued_use": {**use, "status": "not_applicable"},
                "continuity": "not_applicable", "failures": ["buyer_declined"]}
    failures = (["buyer_declined"] if acceptance == "declined" else []) + [
        key for key, status in (("payment", payment["status"]), ("use", use["status"]), ("continuity", continuity)) if status == "failed"]
    status = ("failed" if failures else "verified" if acceptance == "accepted" and anchor
              and payment["status"] == use["status"] == continuity == "verified" else "pending")
    return {"status": status, "written_buyer_decision": acceptance, "conversion_anchor_verified": anchor,
            "payment": payment, "continued_use": use, "continuity": continuity, "failures": failures}
