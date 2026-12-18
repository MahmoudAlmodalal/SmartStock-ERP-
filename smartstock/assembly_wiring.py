"""SS-09 wiring (#45): assembly_policy against request rows and site config.

Persistence/API layer following the ``dispatch_wiring`` pattern (#44).
Supervisors allowed to approve disassembly and cancelled-build returns
come from site config (``smartstock_assembly_supervisors``, a list or a
dict keyed by company id or ``"*"``) and fail closed — with none
configured, no cancelled part returns to stock and no finished device
is disassembled. Component, stock, reservation, serial, inspection and
test rows arrive as request dicts and are parsed strictly (ints or digit
strings only, bools/floats never pass) before the pure policy module
decides; policy refusals surface as 409 conflicts with the stable
policy reason. Nothing here writes: reservations, quarantine records,
device identity and QC evidence persistence stay with the existing
assembly modules — these are the decision previews only.
"""

import frappe

from smartstock.access import AccessError, require_company_access
from smartstock.assembly_policy import (
    AssemblyError, ComponentSpec, Configuration, DeviceLedger,
    InspectionRecord, QuarantineRecord, Reservation, SerialRecord,
    TestResult,
    apply_substitution, check_compatibility, finish_build,
    plan_cancelled_return, propose_substitution, quote_build,
    require_not_quarantined, reserve_all,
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


def _access(body, capability):
    if not isinstance(body, dict):
        raise AccessError("validation_error", 400, "Invalid request.")
    access = require_company_access(body.get("company_id") or "")
    if capability not in access.capabilities:
        raise AccessError("permission_denied", 403,
                          "This assembly action is not allowed.")
    return access


def parse_supervisors(config, company_id):
    """Configured supervisor ids for the company; empty (fail closed) if unset."""
    value = config.get(company_id, config.get("*")) \
        if isinstance(config, dict) else config
    if not isinstance(value, (list, tuple)):
        return ()
    supervisors = []
    for entry in value:
        supervisor = _text(entry)
        if supervisor and supervisor not in supervisors:
            supervisors.append(supervisor)
    return tuple(supervisors)


def _supervisors(access):
    return parse_supervisors(
        frappe.conf.get("smartstock_assembly_supervisors"), access.company_id)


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
    return AccessError("conflict", 409, "Assembly refused.",
                       {"reason": str(error)})


def _component(row):
    return ComponentSpec(
        component_type=_text(row.get("component_type")) or "",
        sku=_text(row.get("sku")) or "",
        unit_cost_cents=_quantity(row, "unit_cost_cents"),
        socket=_text(row.get("socket")),
        memory_type=_text(row.get("memory_type")),
        power_draw_w=_quantity(row, "power_draw_w", default=0),
        psu_capacity_w=_quantity(row, "psu_capacity_w", default=0),
        length_mm=_quantity(row, "length_mm", default=0),
        height_mm=_quantity(row, "height_mm", default=0),
        max_gpu_length_mm=_quantity(row, "max_gpu_length_mm", default=0),
        max_cooler_height_mm=_quantity(row, "max_cooler_height_mm", default=0))


def _configuration(body):
    return Configuration(
        build_id=_text(body.get("build_id")) or "",
        customer_id=_text(body.get("customer_id")) or "",
        components=tuple(_component(row) for row in _rows(body, "components")),
        labor_cents=_quantity(body, "labor_cents", default=0))


def _stock(body):
    stock = {}
    for row in _rows(body, "stock", required=False):
        sku = _text(row.get("sku")) or ""
        stock[sku] = _quantity(row, "available_qty")
    return stock


def _serials(body):
    return tuple(SerialRecord(
        component_type=_text(row.get("component_type")) or "",
        sku=_text(row.get("sku")) or "",
        serial=_text(row.get("serial")) or "")
        for row in _rows(body, "serials"))


def _component_dict(component):
    return {"component_type": component.component_type, "sku": component.sku,
            "unit_cost_cents": component.unit_cost_cents}


def preview_build(body):
    """Compatibility, quote and all-or-nothing reservation preview.

    ``reserve`` true additionally requires every component in stock; a
    missing GPU (or any part) refuses the whole reservation.
    """
    _access(body, "configure_pc")
    try:
        configuration = _configuration(body)
        report = check_compatibility(configuration)
        quote = quote_build(configuration, _stock(body)) \
            if report.compatible else None
        reservations = reserve_all(configuration, _stock(body)) \
            if body.get("reserve") else ()
    except AssemblyError as error:
        raise _conflict(error) from error
    return {
        "build_id": configuration.build_id,
        "compatible": report.compatible,
        "issues": list(report.issues),
        "total_power_draw_w": report.total_power_draw_w,
        "required_psu_w": report.required_psu_w,
        "psu_capacity_w": report.psu_capacity_w,
        "quote": None if quote is None else {
            "lines": [{"component_type": line.component_type, "sku": line.sku,
                       "unit_cost_cents": line.unit_cost_cents,
                       "available_qty": line.available_qty,
                       "in_stock": line.in_stock} for line in quote.lines],
            "components_total_cents": quote.components_total_cents,
            "labor_cents": quote.labor_cents,
            "total_cents": quote.total_cents,
            "all_available": quote.all_available,
            "unavailable_types": list(quote.unavailable_types),
        },
        "reservations": [
            {"component_type": r.component_type, "sku": r.sku,
             "quantity": r.quantity, "status": r.status}
            for r in reservations],
    }


def preview_substitution(body):
    """Customer-approved alternative component, with the exact price diff.

    A rejected or pending decision, another customer's approval, or an
    alternative that breaks compatibility refuses with the policy reason.
    """
    _access(body, "configure_pc")
    alternative_row = body.get("alternative")
    if not isinstance(alternative_row, dict):
        raise _invalid("alternative", "Send the alternative component object.")
    try:
        configuration = _configuration(body)
        substitution = propose_substitution(
            configuration, _component(alternative_row),
            customer_id=_text(body.get("decision_customer_id")) or "",
            decision=_text(body.get("decision")) or "")
        applied = apply_substitution(configuration, substitution)
    except AssemblyError as error:
        raise _conflict(error) from error
    return {
        "component_type": substitution.component_type,
        "original_sku": substitution.original_sku,
        "alternative_sku": substitution.alternative.sku,
        "price_diff_cents": applied.price_diff_cents,
        "new_total_cents": applied.new_total_cents,
        "components": [_component_dict(c)
                       for c in applied.configuration.components],
    }


def preview_finish(body):
    """Gate to a finished device: reserved, serialised, QC-passed, or nothing.

    Serials already quarantined (``quarantined_serials``) can never be
    fitted. After a correction, ``correction_sequence`` makes earlier
    test passes stale, so only a full retest finishes the build.
    """
    _access(body, "assemble_pc")
    try:
        configuration = _configuration(body)
        serials = _serials(body)
        quarantined = body.get("quarantined_serials") or []
        if not isinstance(quarantined, list) \
                or any(_text(s) is None for s in quarantined):
            raise _invalid("quarantined_serials",
                           "Serials must be a list of ids.")
        for record in serials:
            require_not_quarantined(
                record.serial,
                tuple(QuarantineRecord(record.component_type, record.sku,
                                       s.strip(), "quarantined", "system")
                      for s in quarantined))
        reservations = tuple(Reservation(
            build_id=_text(row.get("build_id")) or configuration.build_id,
            component_type=_text(row.get("component_type")) or "",
            sku=_text(row.get("sku")) or "",
            quantity=_quantity(row, "quantity", minimum=1, default=1),
            status=_text(row.get("status")) or "reserved")
            for row in _rows(body, "reservations"))
        tests = tuple(TestResult(
            check=_text(row.get("check")) or "",
            result=_text(row.get("result")) or "",
            evidence_reference=_text(row.get("evidence_reference")) or "",
            technician=_text(row.get("technician")) or "",
            sequence=_quantity(row, "sequence", minimum=1))
            for row in _rows(body, "tests"))
        correction = body.get("correction_sequence")
        ledger = finish_build(
            _text(body.get("device_id")) or "", configuration,
            reservations=reservations, serial_records=serials,
            test_results=tests,
            correction_sequence=None if correction is None
            else _quantity(body, "correction_sequence", minimum=1),
            technician=_text(body.get("technician")) or "",
            labor_minutes=_quantity(body, "labor_minutes", minimum=1))
    except AssemblyError as error:
        raise _conflict(error) from error
    reconstruction = ledger.reconstruct()
    return {
        "device_id": ledger.device_id,
        "original_components": [_component_dict(c) for c in
                                reconstruction.original_components],
        "current_components": [_component_dict(c) for c in
                               reconstruction.current_components],
        "changed_types": list(reconstruction.changed_types),
        "serials": [{"component_type": r.component_type, "sku": r.sku,
                     "serial": r.serial}
                    for r in reconstruction.current_serials],
        "technicians": list(ledger.technicians),
        "total_labor_minutes": ledger.total_labor_minutes,
    }


def preview_cancelled_return(body):
    """Cancelled build: inspect every serial before anything returns to stock.

    The approving supervisor must be configured in site config
    (fail closed); failed parts go to quarantine, never back to stock.
    """
    access = _access(body, "assemble_pc")
    supervisor = _text(body.get("supervisor")) or ""
    if supervisor not in _supervisors(access):
        raise _conflict(AssemblyError("supervisor_not_configured"))
    try:
        configuration = _configuration(body)
        inspections = tuple(InspectionRecord(
            serial=_text(row.get("serial")) or "",
            result=_text(row.get("result")) or "",
            inspector=_text(row.get("inspector")) or "",
            evidence_reference=_text(row.get("evidence_reference")) or "")
            for row in _rows(body, "inspections"))
        plan = plan_cancelled_return(
            configuration, _serials(body), inspections,
            reason=_text(body.get("reason")) or "cancelled_build")
    except AssemblyError as error:
        raise _conflict(error) from error
    return {
        "build_id": plan.build_id,
        "supervisor": supervisor,
        "return_to_stock": [
            {"component_type": r.component_type, "sku": r.sku,
             "serial": r.serial} for r in plan.return_to_stock],
        "quarantine": [
            {"component_type": q.component_type, "sku": q.sku,
             "serial": q.serial, "reason": q.reason, "status": q.status,
             "return_to_stock_allowed": q.return_to_stock_allowed}
            for q in plan.quarantine],
    }


def preview_replacement(body):
    """Replacement / disassembly on a finished device, replay-safe by event id.

    Rebuilds the ledger from the original configuration and serial rows,
    applies each ``events`` row in order (replacement or disassembly),
    and returns original vs current configuration plus history. A
    disassembly supervisor must be configured (fail closed) and may not
    be the technician.
    """
    access = _access(body, "assemble_pc")
    supervisors = _supervisors(access)
    try:
        configuration = _configuration(body)
        ledger = DeviceLedger(
            _text(body.get("device_id")) or "", configuration, _serials(body))
        outcomes = []
        for row in _rows(body, "events"):
            kind = _text(row.get("kind")) or ""
            if kind == "replacement":
                alternative_row = row.get("alternative")
                if not isinstance(alternative_row, dict):
                    raise _invalid("alternative",
                                   "Send the alternative component object.")
                outcome = ledger.replace_component(
                    _text(row.get("event_id")) or "",
                    _component(alternative_row),
                    new_serial=_text(row.get("new_serial")) or "",
                    technician=_text(row.get("technician")) or "",
                    labor_minutes=_quantity(row, "labor_minutes", default=0),
                    reason=_text(row.get("reason")) or "",
                    quarantine_old=bool(row.get("quarantine_old")))
                outcomes.append({
                    "event_id": outcome.event_id, "kind": kind,
                    "component_type": outcome.component_type,
                    "old_sku": outcome.old_sku, "old_serial": outcome.old_serial,
                    "new_sku": outcome.new_sku, "new_serial": outcome.new_serial,
                    "price_diff_cents": outcome.price_diff_cents,
                    "replayed": outcome.replayed})
            elif kind == "disassembly":
                supervisor = _text(row.get("supervisor")) or ""
                if supervisor not in supervisors:
                    raise AssemblyError("supervisor_not_configured")
                event = ledger.disassemble(
                    _text(row.get("event_id")) or "",
                    technician=_text(row.get("technician")) or "",
                    supervisor=supervisor,
                    reason=_text(row.get("reason")) or "")
                outcomes.append({"event_id": event.event_id, "kind": kind,
                                 "detail": event.detail})
            else:
                raise AssemblyError("invalid_event_kind")
    except AssemblyError as error:
        raise _conflict(error) from error
    reconstruction = ledger.reconstruct()
    return {
        "device_id": ledger.device_id,
        "outcomes": outcomes,
        "original_components": [_component_dict(c) for c in
                                reconstruction.original_components],
        "current_components": [_component_dict(c) for c in
                               reconstruction.current_components],
        "changed_types": list(reconstruction.changed_types),
        "quarantine": [{"component_type": q.component_type, "sku": q.sku,
                        "serial": q.serial} for q in ledger.quarantine],
        "total_labor_minutes": ledger.total_labor_minutes,
        "history": [{"event_id": e.event_id, "kind": e.kind,
                     "technician": e.technician, "detail": e.detail,
                     "labor_minutes": e.labor_minutes}
                    for e in ledger.history],
    }
