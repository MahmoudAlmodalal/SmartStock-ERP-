"""Read-only rehearsal evidence for an eligible independent count reviewer."""

import json
from decimal import Decimal, InvalidOperation

import frappe

from smartstock.access import AccessError, MEMBERSHIP, public_uuid
from smartstock.blind_count_attempts import ATTEMPT
from smartstock.blind_count_baseline import BASELINE, _snapshot, baseline_has_successor, linked_discrepancy_root
from smartstock.blind_count_capture import _assigned_shelf, _rehearsal_access
from smartstock.blind_count_profiles import REVIEWER_ROLES, enabled_for_company
from smartstock.blind_count_rules import CountAttempt, Observation, independent_of_evidence, review_state


def _exclude_investigation_participants(access, baseline_id: str, baseline, denied: AccessError) -> str | None:
    """Exclude actual counters across the investigation; recapture metadata is not evidence."""
    linked_root = linked_discrepancy_root(access, baseline_id, baseline)
    root = linked_root or baseline_id

    participants = frappe.db.sql(
        """
        select a.counted_by from `tabSmartStock Blind Count Attempt` a
        inner join `tabSmartStock Blind Count Baseline` b on b.name = a.baseline and b.company = a.company
        where b.company = %s and b.location = %s and b.product = %s
          and (b.name = %s or b.investigation_root = %s)
        for update
        """,
        (access.company_id, baseline.location, baseline.product, root, root),
    )
    participants = [row[0] for row in participants]
    actor = access.actor.strip().casefold()
    if any(not isinstance(name, str) or not name.strip() for name in participants):
        raise AccessError("count_evidence_invalid", 409, "The investigation participants could not be verified.")
    if any(name.strip().casefold() == actor for name in participants):
        raise denied
    return linked_root


def _authorize_review(access, baseline_id: str):
    """Check whether this member can see the case before reading its quantities."""
    role = frappe.db.get_value(MEMBERSHIP, access.membership, "role")
    denied = AccessError("permission_denied", 403, "Independent review is not available to this member.")
    if role not in REVIEWER_ROLES:
        raise denied
    baseline_id = public_uuid(baseline_id, "baseline_id")
    baseline = frappe.db.get_value(
        BASELINE, {"name": baseline_id, "company": access.company_id},
        ["opened_by", "product", "location", "snapshot_json", "investigation_root", "recaptured_from"],
        as_dict=True, for_update=True,
    )
    if not baseline or baseline.opened_by.casefold() == access.actor.casefold():
        raise denied
    shelf = _assigned_shelf(access, baseline.location)
    linked = _exclude_investigation_participants(access, baseline_id, baseline, denied)
    return baseline, shelf, denied, linked


RESERVATION_CONTEXT_PROFILE = "smartstock_blind_count_reservation_context"


def _reservation_context(snapshot, first, recount, final):
    value = frappe.db.get_value("Bin", {"item_code": snapshot["item"], "warehouse": snapshot["warehouse"]},
                                "reserved_stock", for_update=True)
    try:
        reserved = Decimal(str(0 if value is None else value))
        if not reserved.is_finite() or reserved != reserved.to_integral_value() or not 0 <= reserved <= 1_000_000:
            raise ValueError("Unsupported reserved quantity")
    except (InvalidOperation, ValueError) as error:
        raise AccessError("count_evidence_invalid", 409, "Current reservations could not be verified.") from error
    result = {"reserved_quantity": int(reserved)}
    observed = final.observation.quantity if final else (
        first.observation.quantity if first.observation.quantity == recount.observation.quantity else None
    )
    if observed is not None:
        result["shortfall_quantity"] = max(0, int(reserved) - observed)
    return result


def preview_quantity_review(company_id: str, baseline_id: str) -> dict:
    """Preview paired evidence without approving, posting, or releasing anything."""
    access = _rehearsal_access(public_uuid(company_id, "company_id"))
    baseline_id = public_uuid(baseline_id, "baseline_id")
    baseline, shelf, denied, linked = _authorize_review(access, baseline_id)
    rows = frappe.get_all(
        ATTEMPT, {"company": access.company_id, "baseline": baseline_id},
        ["name", "phase", "counted_by", "observed_quantity", "investigation_reference"], limit_page_length=4,
    )
    by_phase = {row.phase: row for row in rows}
    if len(by_phase) != len(rows) or set(by_phase) - {"first", "recount", "final"}:
        raise AccessError("count_evidence_invalid", 409, "The count stages could not be verified.")
    first_row = by_phase.get("first")
    recount_row = by_phase.get("recount")
    final_row = by_phase.get("final")
    if not first_row:
        if recount_row or final_row:
            raise AccessError("count_evidence_invalid", 409, "The first count could not be verified.")
        return {"state": "first_count_required"}
    # The opener submitted the original evidence in this rehearsal workflow.
    first = CountAttempt(first_row.counted_by, Observation(first_row.observed_quantity))
    recount = CountAttempt(recount_row.counted_by, Observation(recount_row.observed_quantity)) if recount_row else None
    final = CountAttempt(final_row.counted_by, Observation(final_row.observed_quantity)) if final_row else None
    participants = tuple(attempt for attempt in (first, recount, final) if attempt is not None)
    if not independent_of_evidence(access.actor, discrepancy_reporter=baseline.opened_by, attempts=participants):
        raise denied

    snapshot = json.loads(baseline.snapshot_json)
    if baseline_has_successor(access.company_id, baseline_id) or snapshot != _snapshot(access, shelf, baseline.product):
        return {"state": "baseline_changed"}
    expected = Observation(snapshot["quantity"])
    try:
        state = review_state(expected, first, recount=recount, final=final,
                             investigation_reference=final_row.investigation_reference if final_row else None, linked_discrepancy=bool(linked))
    except ValueError as error:
        raise AccessError("count_evidence_invalid", 409, "The count stages could not be verified.") from error
    if not recount or state not in {"independent_review", "investigation_required"}:
        return {"state": state}
    proof = {
        "state": state, "location_id": baseline.location, "product_id": baseline.product,
        "expected_quantity": expected.quantity,
        "first": {"attempt_id": first_row.name, "counted_by": first.actor, "quantity": first.observation.quantity},
        "recount": {"attempt_id": recount_row.name, "counted_by": recount.actor, "quantity": recount.observation.quantity},
    }
    if final:
        proof["final"] = {"attempt_id": final_row.name, "counted_by": final.actor, "quantity": final.observation.quantity,
                          "investigation_reference": final_row.investigation_reference}
    if enabled_for_company(RESERVATION_CONTEXT_PROFILE, access.company_id):
        proof["reservation_context"] = _reservation_context(snapshot, first, recount, final)
    return proof
