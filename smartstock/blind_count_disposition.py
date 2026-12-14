"""Internal test-only documentation of a zero-adjustment decision.

This record does not post stock, change accounting, or authorize releasing a
hold. No public API or browser action creates it.
"""

import frappe

from smartstock.access import AccessError, public_uuid
from smartstock.blind_count_profiles import enabled_for_company
from smartstock.blind_count_review import _authorize_review, preview_quantity_review
from smartstock.blind_count_workspace import _reviewer_workspace_access, _scope_labels
from smartstock.members import _record_audit
from smartstock.orders import _invalid

DISPOSITION = "SmartStock Blind Count Disposition"
DISPOSITION_PROFILE = "smartstock_blind_count_disposition_rehearsal"
ZERO_REHEARSAL = "zero_adjustment_rehearsal"


def _recorded_for_current_proof(company_id: str, baseline_id: str, proof: dict) -> bool:
    """Project a status only after the assigned independent reviewer was authorized."""
    if not enabled_for_company(DISPOSITION_PROFILE, company_id):
        return False
    if proof["state"] != "independent_review" or "final" in proof:
        return False
    if not proof["expected_quantity"] == proof["first"]["quantity"] == proof["recount"]["quantity"]:
        return False
    return bool(frappe.db.get_value(DISPOSITION, {
        "company": company_id, "baseline": baseline_id, "first_attempt": proof["first"]["attempt_id"],
        "recount_attempt": proof["recount"]["attempt_id"], "decision": ZERO_REHEARSAL,
    }, "name"))


def record_zero_adjustment(payload: dict) -> dict:
    """Keep one immutable, retry-safe zero-adjustment rehearsal decision per case."""
    fields = {"company_id", "baseline_id", "first_attempt_id", "recount_attempt_id", "operation_reference"}
    if not isinstance(payload, dict) or set(payload) != fields:
        raise _invalid("disposition", "Select the baseline and both observations with one operation reference.")
    access = _reviewer_workspace_access(payload["company_id"])
    if not enabled_for_company(DISPOSITION_PROFILE, access.company_id):
        raise AccessError("permission_denied", 403, "Recording this rehearsal decision is disabled.")
    baseline_id = public_uuid(payload["baseline_id"], "baseline_id")
    first_id = public_uuid(payload["first_attempt_id"], "first_attempt_id")
    recount_id = public_uuid(payload["recount_attempt_id"], "recount_attempt_id")
    reference = public_uuid(payload["operation_reference"], "operation_reference")
    baseline, _, _, root = _authorize_review(access, baseline_id)
    _scope_labels(access, baseline.location, baseline.product)
    if not root:
        raise AccessError("count_disposition_unavailable", 409, "A linked unresolved discrepancy is required.")

    operation_key = f"{access.company_id}:{reference}"
    saved = frappe.db.get_value(
        DISPOSITION, {"company": access.company_id, "operation_key": operation_key},
        ["name", "investigation_root", "baseline", "first_attempt", "recount_attempt", "reviewed_by"],
        as_dict=True, for_update=True,
    )
    if saved:
        if (saved.investigation_root, saved.baseline, saved.first_attempt, saved.recount_attempt, saved.reviewed_by) != (
            root, baseline_id, first_id, recount_id, access.actor,
        ):
            raise AccessError("idempotency_conflict", 409, "This operation reference belongs to another rehearsal decision.")
        return {"disposition_id": saved.name}

    if frappe.db.get_value(DISPOSITION, {"company": access.company_id, "investigation_root": root}, "name", for_update=True):
        raise AccessError("count_disposition_exists", 409, "A rehearsal decision has already been recorded for this case.")

    proof = preview_quantity_review(access.company_id, baseline_id)
    if proof["state"] != "independent_review" or "final" in proof:
        raise AccessError("count_disposition_unavailable", 409, "Current matching paired observations are required.")
    if (proof["first"]["attempt_id"], proof["recount"]["attempt_id"]) != (first_id, recount_id):
        raise AccessError("count_disposition_evidence_changed", 409, "Review the current observations before recording this decision.")
    if not proof["expected_quantity"] == proof["first"]["quantity"] == proof["recount"]["quantity"]:
        raise AccessError("count_disposition_nonzero", 409, "Only zero-adjustment rehearsal decisions are supported.")

    entry = frappe.get_doc({
        "doctype": DISPOSITION, "company": access.company_id, "investigation_root": root, "baseline": baseline_id,
        "first_attempt": first_id, "recount_attempt": recount_id, "reviewed_by": access.actor,
        "operation_key": operation_key, "decision": ZERO_REHEARSAL,
    }).insert(ignore_permissions=True)
    _record_audit(access.company_id, access.membership, baseline.opened_by, access.actor,
                  "blind_count_zero_rehearsed", {}, {
                      "disposition_id": entry.name, "investigation_root": root, "baseline_id": baseline_id,
                      "first_attempt_id": first_id, "recount_attempt_id": recount_id,
                      "stock_posted": False, "hold_released": False,
                  })
    return {"disposition_id": entry.name}
