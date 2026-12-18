"""SS-10 wiring (#46): repair_policy against request rows and site config.

Persistence/API layer following the ``assembly_wiring`` pattern (#45).
Custody, estimate, labor/part/trial, warranty and handover rows arrive
as request dicts and are parsed strictly (ints or digit strings only,
bools/floats never pass as numbers, ISO dates only, explicit bool
flags) before the pure policy module decides; policy refusals surface
as 409 conflicts with the stable policy reason. The overdue-custody
threshold comes from site config
(``smartstock_repair_overdue_days``) and fails closed to 1 day when
unconfigured or malformed, so uncollected devices surface early rather
than never. No dedicated repair capability exists yet, so previews
require the existing ``manage_orders`` capability; a dedicated
service-desk capability remains open work. Nothing here writes:
custody records, photo storage, estimate versions, invoice posting
and handover persistence stay with the existing modules — these are
the decision previews only. Automatic disposal is never offered.
"""

from datetime import date

import frappe

from smartstock.access import AccessError, require_company_access
from smartstock.repair_policy import (
    CoverageChange, CustodyRecord, Estimate, EstimateLine,
    InstalledPart, RepairError, RepairJob, ServiceReport,
    TrialComponent, WarrantyCoverage,
    apply_coverage_change, approve_estimate, check_warranty,
    declined_charge_cents, handover, overdue_custody, record_diagnosis,
    record_warranty_replacement, reject_estimate,
    require_financial_posting_permission, require_work_authorized,
    revise_estimate, transition,
)

MAX_ROWS = 500


def _invalid(field, message="Invalid."):
    return AccessError("validation_error", 400, "Invalid request.", {field: message})


def _int(value):
    """Strict int from an int or digit string; bools and floats never pass."""
    if type(value) is int:
        return value
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None


def _text(value):
    if isinstance(value, str) and value.strip() and len(value.strip()) <= 140:
        return value.strip()
    return None


def _bool(row, field, default=False):
    value = row.get(field, default)
    if type(value) is not bool:
        raise _invalid(field, "Must be true or false.")
    return value


def _date(value, field):
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            pass
    raise _invalid(field, "Must be an ISO date (YYYY-MM-DD).")


def _texts(row, field):
    value = row.get(field)
    if value is None:
        return ()
    if not isinstance(value, list) or any(_text(v) is None for v in value):
        raise _invalid(field, "Must be a list of ids.")
    return tuple(v.strip() for v in value)


def _access(body, capability="manage_orders"):
    if not isinstance(body, dict):
        raise AccessError("validation_error", 400, "Invalid request.")
    access = require_company_access(body.get("company_id") or "")
    if capability not in access.capabilities:
        raise AccessError("permission_denied", 403,
                          "This repair action is not allowed.")
    return access


def parse_overdue_threshold_days(config, company_id):
    """Configured overdue threshold; fail closed to 1 day if unset/bad."""
    value = config.get(company_id, config.get("*")) \
        if isinstance(config, dict) else config
    days = _int(value)
    return days if days is not None and days >= 1 else 1


def _rows(body, field, required=True):
    rows = body.get(field)
    if rows is None and not required:
        return []
    if not isinstance(rows, list) or not rows or len(rows) > MAX_ROWS:
        raise _invalid(field, f"Send 1 to {MAX_ROWS} rows.")
    if any(not isinstance(row, dict) for row in rows):
        raise _invalid(field, "Rows must be objects.")
    return rows


def _quantity(row, field, minimum=0, default=None):
    if row.get(field) is None and default is not None:
        return default
    value = _int(row.get(field))
    if value is None or value < minimum:
        raise _invalid(field, "Quantity must be a non-negative integer.")
    return value


def _conflict(error):
    return AccessError("conflict", 409, "Repair refused.",
                       {"reason": str(error)})


def _custody(row):
    if not isinstance(row, dict):
        raise _invalid("custody", "Send the custody object.")
    return CustodyRecord(
        custody_id=_text(row.get("custody_id")) or "",
        customer_id=_text(row.get("customer_id")) or "",
        device_id=_text(row.get("device_id")) or "",
        serial=_text(row.get("serial")) or "",
        branch_id=_text(row.get("branch_id")) or "",
        received_by=_text(row.get("received_by")) or "",
        received_on=_date(row.get("received_on"), "received_on"),
        reported_fault=_text(row.get("reported_fault")) or "",
        condition_notes=_text(row.get("condition_notes")) or "",
        accessories=_texts(row, "accessories"),
        photo_refs=_texts(row, "photo_refs"),
        diagnosis_authorized=_bool(row, "diagnosis_authorized"),
        diagnostic_fee_cents=_quantity(row, "diagnostic_fee_cents", default=0),
        data_access_authorized=_bool(row, "data_access_authorized"),
        destructive_authorized=_bool(row, "destructive_authorized"),
        status=_text(row.get("status")) or "intake",
        ready_since=_date(row["ready_since"], "ready_since")
        if row.get("ready_since") is not None else None)


def _custody_dict(record):
    return {
        "custody_id": record.custody_id, "customer_id": record.customer_id,
        "device_id": record.device_id, "serial": record.serial,
        "status": record.status,
        "is_saleable_inventory": record.is_saleable_inventory,
        "available_for_sale": record.available_for_sale,
        "accessories": list(record.accessories),
        "photo_refs": list(record.photo_refs),
        "diagnosis_authorized": record.diagnosis_authorized,
        "diagnostic_fee_cents": record.diagnostic_fee_cents,
        "data_access_authorized": record.data_access_authorized,
        "destructive_authorized": record.destructive_authorized,
    }


def preview_intake(body):
    """Intake custody preview: condition/photos/accessories or refusal.

    A customer device is never saleable inventory. ``next_status``
    optionally previews one state transition (e.g. intake -> diagnosis).
    """
    _access(body)
    try:
        record = _custody(body.get("custody"))
        next_status = _text(body.get("next_status"))
        if next_status:
            record = transition(
                record, next_status,
                on=_date(body["on"], "on") if body.get("on") else None)
    except RepairError as error:
        raise _conflict(error) from error
    return _custody_dict(record)


def preview_diagnosis(body):
    """Diagnosis preview: technician/service-manager, authorized, no posting.

    ``financial_posting_role`` optionally checks who may post money —
    a technician is always refused (separation of responsibilities).
    """
    _access(body)
    try:
        record = _custody(body.get("custody"))
        diagnosis = record_diagnosis(
            record,
            actor_id=_text(body.get("actor_id")) or "",
            actor_role=_text(body.get("actor_role")) or "",
            findings=_text(body.get("findings")) or "",
            recommended_work=_text(body.get("recommended_work")) or "")
        posting_role = _text(body.get("financial_posting_role"))
        if posting_role:
            require_financial_posting_permission(posting_role)
    except RepairError as error:
        raise _conflict(error) from error
    return {"custody_id": diagnosis.custody_id,
            "technician": diagnosis.technician,
            "findings": diagnosis.findings,
            "recommended_work": diagnosis.recommended_work,
            "financial_posting": diagnosis.financial_posting}


def _estimate(row):
    if not isinstance(row, dict):
        raise _invalid("estimate", "Send the estimate object.")
    return Estimate(
        estimate_id=_text(row.get("estimate_id")) or "",
        custody_id=_text(row.get("custody_id")) or "",
        customer_id=_text(row.get("customer_id")) or "",
        version=_quantity(row, "version", minimum=1, default=1),
        lines=tuple(EstimateLine(
            description=_text(line.get("description")) or "",
            amount_cents=_quantity(line, "amount_cents"),
            kind=_text(line.get("kind")) or "labor")
            for line in _rows(row, "lines")),
        status=_text(row.get("status")) or "pending",
        approved_limit_cents=_quantity(row, "approved_limit_cents")
        if row.get("approved_limit_cents") is not None else None)


def _estimate_dict(estimate):
    return {"estimate_id": estimate.estimate_id,
            "custody_id": estimate.custody_id,
            "customer_id": estimate.customer_id,
            "version": estimate.version, "status": estimate.status,
            "total_cents": estimate.total_cents,
            "approved_limit_cents": estimate.approved_limit_cents,
            "lines": [{"description": line.description,
                       "amount_cents": line.amount_cents,
                       "kind": line.kind} for line in estimate.lines]}


def preview_estimate(body):
    """Estimate decision preview: approve / reject / revise / declined.

    Approval by anyone but the owning customer, approving a rejected
    or superseded version, work above the approved limit, and charging
    unauthorized work on decline all refuse with the policy reason.
    A revision preserves the old version as superseded and the new
    version starts unapproved.
    """
    _access(body)
    decision = _text(body.get("decision")) or ""
    try:
        estimate = _estimate(body.get("estimate"))
        if decision == "approve":
            result = {"estimate": _estimate_dict(approve_estimate(
                estimate, customer_id=_text(body.get("customer_id")) or ""))}
        elif decision == "reject":
            rejected = reject_estimate(
                estimate, customer_id=_text(body.get("customer_id")) or "")
            result = {"estimate": _estimate_dict(rejected),
                      "declined_charge_cents": declined_charge_cents(
                          _custody(body.get("custody")),
                          authorized_work_cents=_quantity(
                              body, "authorized_work_cents", default=0),
                          unauthorized_work_cents=_quantity(
                              body, "unauthorized_work_cents", default=0))}
        elif decision == "revise":
            superseded, new = revise_estimate(
                estimate,
                new_estimate_id=_text(body.get("new_estimate_id")) or "",
                lines=_estimate({"estimate_id": "x", "custody_id": "x",
                                 "customer_id": "x",
                                 "lines": body.get("new_lines")}).lines)
            result = {"superseded": _estimate_dict(superseded),
                      "estimate": _estimate_dict(new)}
        elif decision == "check_work":
            require_work_authorized(
                estimate,
                actual_cost_cents=_quantity(body, "actual_cost_cents"))
            result = {"estimate": _estimate_dict(estimate),
                      "work_authorized": True}
        else:
            raise RepairError("invalid_estimate_decision")
    except RepairError as error:
        raise _conflict(error) from error
    return result


def preview_repair_job(body):
    """Labor/parts/trial preview with invoice total against the estimate.

    Repeated labor event ids never double-count (a changed payload
    under the same id conflicts), unverified installed parts block
    invoicing, and trial components need inspection before they are
    available again. Original vs current configuration both return.
    """
    _access(body)
    try:
        record = _custody(body.get("custody"))
        original = {}
        for row in _rows(body, "original_components", required=False):
            original[_text(row.get("component_type")) or ""] = (
                _text(row.get("sku")) or "", _text(row.get("serial")) or "")
        job = RepairJob(record, original_components=original)
        labor = []
        for row in _rows(body, "labor", required=False):
            entry = job.record_labor(
                _text(row.get("event_id")) or "",
                technician=_text(row.get("technician")) or "",
                minutes=_quantity(row, "minutes", minimum=1),
                description=_text(row.get("description")) or "",
                amount_cents=_quantity(row, "amount_cents", default=0))
            labor.append({"event_id": entry.event_id,
                          "minutes": entry.minutes,
                          "amount_cents": entry.amount_cents})
        for row in _rows(body, "parts", required=False):
            job.install_part(InstalledPart(
                sku=_text(row.get("sku")) or "",
                serial=_text(row.get("serial")) or "",
                amount_cents=_quantity(row, "amount_cents"),
                verified=_bool(row, "verified"),
                warranty_kind=_text(row.get("warranty_kind"))),
                component_type=_text(row.get("component_type")))
        trials = []
        for row in _rows(body, "trials", required=False):
            job.install_trial(TrialComponent(
                sku=_text(row.get("sku")) or "",
                serial=_text(row.get("serial")) or "",
                installed_by=_text(row.get("installed_by")) or ""))
            if row.get("inspection_result") is not None \
                    or _bool(row, "removed"):
                trial = job.reconcile_trial(
                    _text(row.get("serial")) or "",
                    inspection_result=_text(row.get("inspection_result")),
                    inspector=_text(row.get("inspector")))
            else:
                trial = job.unreconciled_trials[-1]
            trials.append({"sku": trial.sku, "serial": trial.serial,
                           "status": trial.status,
                           "available": trial.available})
        invoice_total = job.invoice_total_cents(_estimate(body.get("estimate"))) \
            if body.get("estimate") is not None else None
    except RepairError as error:
        raise _conflict(error) from error
    return {
        "custody_id": record.custody_id, "status": job.status,
        "labor": labor, "total_labor_minutes": job.total_labor_minutes,
        "installed_parts": [{"sku": p.sku, "serial": p.serial,
                             "amount_cents": p.amount_cents,
                             "verified": p.verified}
                            for p in job.installed_parts],
        "trials": trials,
        "unreconciled_trial_serials": [t.serial
                                       for t in job.unreconciled_trials],
        "original_configuration": {k: list(v) for k, v in
                                   job.original_configuration.items()},
        "current_configuration": {k: list(v) for k, v in
                                  job.current_configuration.items()},
        "invoice_total_cents": invoice_total,
    }


def _coverages(body):
    return tuple(WarrantyCoverage(
        coverage_id=_text(row.get("coverage_id")) or "",
        device_id=_text(row.get("device_id")) or "",
        kind=_text(row.get("kind")) or "",
        starts_on=_date(row.get("starts_on"), "starts_on"),
        ends_on=_date(row.get("ends_on"), "ends_on"),
        covered_components=_texts(row, "covered_components"))
        for row in _rows(body, "coverages"))


def preview_warranty(body):
    """Warranty preview: customer/supplier coverage checked independently.

    Optionally records a replacement linked to existing history (the
    device warranty end never restarts automatically, unaffected
    coverage is preserved) and/or applies an explicit coverage change.
    """
    _access(body)
    try:
        coverages = _coverages(body)
        on = _date(body.get("on"), "on")
        component_type = _text(body.get("component_type"))
        result = {
            "customer_covered": check_warranty(
                coverages, kind="customer", on=on,
                component_type=component_type),
            "supplier_covered": check_warranty(
                coverages, kind="supplier", on=on,
                component_type=component_type),
        }
        replacement = body.get("replacement")
        if replacement is not None:
            if not isinstance(replacement, dict):
                raise _invalid("replacement", "Send the replacement object.")
            record = record_warranty_replacement(
                coverages,
                device_id=_text(replacement.get("device_id")) or "",
                component_type=_text(replacement.get("component_type")) or "",
                old_serial=_text(replacement.get("old_serial")) or "",
                new_serial=_text(replacement.get("new_serial")) or "",
                on=on)
            result["replacement"] = {
                "device_id": record.device_id,
                "component_type": record.component_type,
                "old_serial": record.old_serial,
                "new_serial": record.new_serial,
                "linked_coverage_ids": list(record.linked_coverage_ids),
                "device_warranty_ends_on":
                    record.device_warranty_ends_on.isoformat(),
                "preserved_coverage_ids":
                    list(record.preserved_coverage_ids)}
        change = body.get("coverage_change")
        if change is not None:
            if not isinstance(change, dict):
                raise _invalid("coverage_change",
                               "Send the coverage change object.")
            coverage_id = _text(change.get("coverage_id")) or ""
            target = next((c for c in coverages
                           if c.coverage_id == coverage_id), None)
            if target is None:
                raise RepairError("coverage_change_mismatch")
            updated = apply_coverage_change(target, CoverageChange(
                coverage_id=coverage_id,
                reason=_text(change.get("reason")) or "",
                approved_by=_text(change.get("approved_by")) or "",
                new_ends_on=_date(change.get("new_ends_on"), "new_ends_on")))
            result["coverage_change"] = {
                "coverage_id": updated.coverage_id, "kind": updated.kind,
                "starts_on": updated.starts_on.isoformat(),
                "ends_on": updated.ends_on.isoformat()}
    except RepairError as error:
        raise _conflict(error) from error
    return result


def preview_handover(body):
    """Handover + overdue-custody preview.

    Pickup needs ready state, the owner (or a named authorized
    collector), a matching service report and every intake accessory
    back. ``custody_rows`` + ``today`` additionally list uncollected
    devices past the configured threshold (fail closed to 1 day);
    disposal is never offered.
    """
    access = _access(body)
    try:
        record = _custody(body.get("custody"))
        report_row = body.get("report")
        report = None
        if isinstance(report_row, dict):
            if not _text(report_row.get("work_summary")):
                raise RepairError("service_report_required")
            report = ServiceReport(
                custody_id=_text(report_row.get("custody_id")) or "",
                device_id=_text(report_row.get("device_id")) or "",
                serial=_text(report_row.get("serial")) or "",
                work_summary=_text(report_row.get("work_summary")) or "",
                parts_serials=_texts(report_row, "parts_serials"),
                total_cents=_quantity(report_row, "total_cents", default=0))
        receipt = handover(
            record,
            collected_by=_text(body.get("collected_by")) or "",
            collected_on=_date(body.get("collected_on"), "collected_on"),
            accessories_returned=_texts(body, "accessories_returned"),
            report=report,
            authorized_collector=_text(body.get("authorized_collector")))
        result = {
            "custody_id": receipt.custody_id,
            "customer_id": receipt.customer_id,
            "collected_by": receipt.collected_by,
            "collected_on": receipt.collected_on.isoformat(),
            "accessories_returned": list(receipt.accessories_returned),
            "report_total_cents": receipt.report.total_cents,
        }
        if body.get("custody_rows") is not None:
            threshold = parse_overdue_threshold_days(
                frappe.conf.get("smartstock_repair_overdue_days"),
                access.company_id)
            overdue = overdue_custody(
                tuple(_custody(row)
                      for row in _rows(body, "custody_rows")),
                today=_date(body.get("today"), "today"),
                threshold_days=threshold)
            result["overdue_threshold_days"] = threshold
            result["overdue_custody_ids"] = [r.custody_id for r in overdue]
    except RepairError as error:
        raise _conflict(error) from error
    return result
