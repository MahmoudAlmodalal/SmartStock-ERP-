"""Link blind first and recount evidence to one private ERPNext baseline.

Internal rehearsal only. These review states neither authorize a correction
nor impose a stock hold. No expected quantity is returned to the caller.
"""

import json
from typing import Literal

import frappe

from smartstock.access import AccessError, MEMBERSHIP, public_uuid
from smartstock.blind_count_baseline import BASELINE, _snapshot, baseline_has_successor, linked_discrepancy_root
from smartstock.blind_count_capture import _assigned_shelf, _rehearsal_access
from smartstock.blind_count_discrepancies import ATTEMPT, require_no_open_discrepancy
from smartstock.blind_count_lease import require_owned_active_lease
from smartstock.blind_count_rules import CountAttempt, Observation, review_state, validate_investigation_reference
from smartstock.members import _record_audit
from smartstock.orders import _invalid


def _submit_quantity(payload: dict, phase: Literal["first", "recount", "final"], *, require_lease: bool = False) -> dict:
    fields = {"company_id", "baseline_id", "operation_reference", "quantity"}
    if phase == "final":
        fields |= {"investigation_reference", "physically_verified"}
    if not isinstance(payload, dict) or set(payload) != fields:
        raise _invalid("count", "Submit an observed quantity, baseline and operation reference; the final count also needs investigation evidence.")
    access = _rehearsal_access(public_uuid(payload["company_id"], "company_id"))
    investigation = None
    if phase == "final":
        if frappe.db.get_value(MEMBERSHIP, access.membership, "role") not in {"Owner", "Administrator"}:
            raise AccessError("permission_denied", 403, "The final count must be verified by an assigned supervisor.")
        if payload["physically_verified"] is not True:
            raise _invalid("physically_verified", "Confirm the final physical count.")
        try:
            investigation = validate_investigation_reference(payload["investigation_reference"])
        except ValueError as error:
            raise _invalid("investigation_reference", str(error)) from None
    baseline_id = public_uuid(payload["baseline_id"], "baseline_id")
    reference = public_uuid(payload["operation_reference"], "operation_reference")
    try:
        seen = Observation(payload["quantity"])
    except ValueError as error:
        raise _invalid("quantity", str(error)) from None
    baseline = frappe.db.get_value(
        BASELINE, {"name": baseline_id, "company": access.company_id},
        ["opened_by", "location", "product", "snapshot_json", "investigation_root", "recaptured_from"], as_dict=True, for_update=True,
    )
    if not baseline or (phase == "first" and baseline.opened_by != access.actor):
        raise AccessError("permission_denied", 403, "This count baseline is not available for this submission.")
    shelf = _assigned_shelf(access, baseline.location)

    operation_key = f"{access.company_id}:{reference}"
    saved = frappe.db.get_value(
        ATTEMPT, {"operation_key": operation_key},
        ["name", "baseline", "phase", "counted_by", "observed_quantity", "investigation_reference"],
        as_dict=True, for_update=True,
    )
    if saved:
        if (saved.baseline, saved.phase, saved.counted_by, saved.observed_quantity, saved.investigation_reference or None) != (
            baseline_id, phase, access.actor, seen.quantity, investigation,
        ):
            raise AccessError("idempotency_conflict", 409, "This reference belongs to different count evidence.")
        return {"attempt_id": saved.name}
    if baseline_has_successor(access.company_id, baseline_id):
        raise AccessError("count_baseline_superseded", 409, "Use the linked recapture for any new count evidence.")
    stage_key = f"{baseline_id}:{phase}"
    if frappe.db.exists(ATTEMPT, {"stage_key": stage_key}):
        raise AccessError("count_attempt_exists", 409, "This count stage already has recorded evidence.")

    snapshot = json.loads(baseline.snapshot_json)
    if snapshot != _snapshot(access, shelf, baseline.product):
        raise AccessError("count_baseline_changed", 409, "Stock changed. Ask for a supervised recapture if a discrepancy is open; otherwise start a new count.")
    root = linked_discrepancy_root(access, baseline_id, baseline)
    expected = Observation(snapshot["quantity"])
    current = CountAttempt(access.actor, seen)
    if phase == "first":
        require_no_open_discrepancy(access.company_id, baseline.location, baseline.product,
                                    investigation_root=root)
        require_owned_active_lease(access, baseline_id, baseline.location, baseline.product, required=require_lease)
        state = review_state(expected, current, linked_discrepancy=bool(root))
    else:
        first = frappe.db.get_value(
            ATTEMPT, {"company": access.company_id, "baseline": baseline_id, "phase": "first"},
            ["counted_by", "observed_quantity", "review_state"], as_dict=True, for_update=True,
        )
        if not first or (first.review_state != "recount_required" and not (root and first.review_state == "matched")):
            raise AccessError("count_recount_unavailable", 409, "A first count discrepancy must be recorded before a recount.")
        first_attempt = CountAttempt(first.counted_by, Observation(first.observed_quantity))
        if phase == "recount":
            state = review_state(expected, first_attempt, recount=current, linked_discrepancy=bool(root))
        else:
            recount = frappe.db.get_value(
                ATTEMPT, {"company": access.company_id, "baseline": baseline_id, "phase": "recount"},
                ["counted_by", "observed_quantity", "review_state"], as_dict=True, for_update=True,
            )
            if not recount or recount.review_state != "investigation_required":
                raise AccessError("count_investigation_unavailable", 409, "First count and recount must disagree before a final count.")
            state = review_state(expected, first_attempt, recount=CountAttempt(recount.counted_by, Observation(recount.observed_quantity)),
                                 final=current, investigation_reference=investigation, linked_discrepancy=bool(root))

    saved = frappe.get_doc({
        "doctype": ATTEMPT, "company": access.company_id, "baseline": baseline_id, "operation_key": operation_key,
        "stage_key": stage_key, "phase": phase, "counted_by": access.actor, "observed_quantity": seen.quantity,
        "review_state": state, "investigation_reference": investigation,
    }).insert(ignore_permissions=True)
    _record_audit(access.company_id, access.membership, access.actor, access.actor, "blind_count_attempt_recorded", {},
                  {"baseline_id": baseline_id, "attempt_id": saved.name, "phase": phase})
    return {"attempt_id": saved.name}


def submit_first_count(payload: dict, *, require_lease: bool = False) -> dict:
    return _submit_quantity(payload, "first", require_lease=require_lease)


def submit_recount(payload: dict) -> dict:
    return _submit_quantity(payload, "recount")


def submit_final_count(payload: dict) -> dict:
    return _submit_quantity(payload, "final")
