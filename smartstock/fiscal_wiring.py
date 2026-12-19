"""SS-14 wiring (#50): fiscal_policy against request rows and site config.

Persistence/API layer following the ``pos_wiring`` pattern (#49).
Fiscal transaction, register-export, DATEV and e-invoice rows arrive
as request dicts and are parsed strictly (amounts as integer cents
only, ints or digit strings, bools/floats never pass as numbers,
explicit bool flags, known kind/status enums only, ISO dates only)
before the pure policy module decides; policy refusals surface as
409 conflicts with the stable policy reason. The qualification gate
is read from site config ``smartstock_fiscal_qualification`` (one
mapping of evidence flags, or a per-company mapping with an optional
``*`` default) and fails closed: any missing, malformed or
non-boolean flag counts as unproven, so commercial mode and paid
provider activation are never authorised on invented evidence, and
no preview here ever claims regulatory certification. No dedicated
fiscal capability exists yet, so previews require the existing
``manage_orders`` capability. Nothing here writes: fiscal provider
calls, evidence/receipt persistence, register/DATEV file generation
and transfer, and e-invoice payload storage stay with the existing
modules — these are the decision previews only, and an unknown
provider state quarantines instead of retrying, never duplicating a
fiscal transaction.
"""

from datetime import date

import frappe

from smartstock.access import AccessError, require_company_access
from smartstock.fiscal_policy import (
    DatevBatch, DatevDocument, EInvoice, FiscalError, FiscalTransaction,
    QualificationGate, TaxLine, complete_fiscal, correct_einvoice,
    export_datev_batch, issue_einvoice, mark_interrupted,
    match_incoming_einvoice, payload_fingerprint, prepare_register_export,
    reconcile_datev, record_datev_import, recover_fiscal,
    require_mode_allowed, require_paid_activation, require_receipt_evidence,
    resolve_quarantine, start_fiscal, validate_einvoice, verify_export_file,
)

MAX_ROWS = 500
GATE_FLAGS = ("provider_approved", "tax_profile_approved",
              "test_import_evidence", "specialist_acceptance_recorded",
              "paid_activation_approved")


def _invalid(field, message="Invalid."):
    return AccessError("validation_error", 400, "Invalid request.",
                       {field: message})


def _conflict(reason):
    return AccessError("conflict", 409, "Fiscal action refused by policy.",
                       {"reason": reason})


def _int(value):
    """Strict int from an int or digit string; bools/floats never pass."""
    if type(value) is int:
        return value
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None


def _text(value):
    if isinstance(value, str) and value.strip() \
            and len(value.strip()) <= 140:
        return value.strip()
    return None


def _bool(row, field, default=False):
    value = row.get(field, default)
    if type(value) is not bool:
        raise _invalid(field, "Must be true or false.")
    return value


def _cents(row, field):
    """Integer cents only; floats/sub-cent never pass."""
    value = _int(row.get(field))
    if value is None:
        raise _invalid(field, "Must be integer cents.")
    return value


def _rows(body, field):
    value = body.get(field)
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_ROWS \
            or any(not isinstance(row, dict) for row in value):
        raise _invalid(field, "Must be a list of rows.")
    return value


def _row(body, field):
    value = body.get(field)
    if not isinstance(value, dict):
        raise _invalid(field, "Must be a row.")
    return value


def _texts(row, field):
    value = row.get(field)
    if value is None:
        return ()
    if not isinstance(value, list) or any(_text(v) is None for v in value):
        raise _invalid(field, "Must be a list of ids.")
    return tuple(v.strip() for v in value)


def _date(row, field):
    value = row.get(field)
    if not isinstance(value, str):
        raise _invalid(field, "Must be an ISO date.")
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        raise _invalid(field, "Must be an ISO date.") from None


def _access(body, capability="manage_orders"):
    if not isinstance(body, dict):
        raise AccessError("validation_error", 400, "Invalid request.")
    access = require_company_access(body.get("company_id") or "")
    if capability not in access.capabilities:
        raise AccessError("permission_denied", 403,
                          "This fiscal action is not allowed.")
    return access


def parse_qualification_gate(config, company_id):
    """Configured qualification evidence; fail closed if unset/bad.

    ``smartstock_fiscal_qualification`` is either one mapping of
    evidence flags or a mapping company_id -> flag mapping with an
    optional ``*`` default. Only an explicit ``True`` proves a flag;
    anything missing or malformed leaves the gate unqualified.
    """
    value = config
    if isinstance(value, dict) and not any(
            flag in value for flag in GATE_FLAGS):
        value = value.get(company_id, value.get("*"))
    if not isinstance(value, dict):
        return QualificationGate()
    return QualificationGate(**{
        flag: value.get(flag) is True for flag in GATE_FLAGS})


def _gate(body):
    return parse_qualification_gate(
        frappe.conf.get("smartstock_fiscal_qualification"),
        body.get("company_id") or "")


def _tax_line(row):
    rate = _int(row.get("rate_bps"))
    if rate is None:
        raise _invalid("rate_bps", "Must be an integer.")
    return TaxLine(rate, _cents(row, "net_cents"), _cents(row, "tax_cents"))


def _transaction(row):
    attempts = _int(row.get("attempts", 1))
    if attempts is None:
        raise _invalid("attempts", "Must be an integer.")
    return FiscalTransaction(
        row.get("business_ref"), row.get("kind"),
        tuple(_tax_line(line) for line in _rows(row, "tax_lines")),
        mode=row.get("mode") or "test",
        status=row.get("status") or "pending",
        provider_ref=row.get("provider_ref"),
        evidence_ref=row.get("evidence_ref"),
        original_business_ref=row.get("original_business_ref"),
        attempts=attempts)


def _datev_document(row):
    return DatevDocument(
        row.get("document_id"), row.get("kind"), row.get("account"),
        _cents(row, "amount_cents"),
        _cents(row, "tax_cents") if "tax_cents" in row else 0)


def _datev_batch(row):
    return DatevBatch(
        row.get("batch_id"),
        tuple(_datev_document(doc) for doc in _rows(row, "documents")),
        row.get("file_hash"), status=row.get("status") or "prepared")


def _einvoice(row):
    return EInvoice(
        row.get("invoice_number"), row.get("format"),
        row.get("direction"), row.get("seller_tax_id"),
        row.get("buyer_tax_id"), _cents(row, "net_cents"),
        _cents(row, "tax_cents"), _cents(row, "total_cents"),
        row.get("original_payload_hash"),
        status=row.get("status") or "draft",
        validation_ref=row.get("validation_ref"),
        correction_of=row.get("correction_of"),
        zugferd_profile=row.get("zugferd_profile"))


def _gate_view(gate):
    return {"qualified_for_commercial": gate.qualified_for_commercial,
            "missing": list(gate.missing),
            "paid_activation_approved": gate.paid_activation_approved,
            "certification_claimed": False}


def _transaction_view(tx):
    return {"business_ref": tx.business_ref, "kind": tx.kind,
            "mode": tx.mode, "status": tx.status,
            "total_cents": tx.total_cents,
            "idempotency_key": tx.idempotency_key,
            "provider_ref": tx.provider_ref,
            "evidence_ref": tx.evidence_ref,
            "original_business_ref": tx.original_business_ref,
            "attempts": tx.attempts,
            "tax_lines": [{"rate_bps": line.rate_bps,
                           "net_cents": line.net_cents,
                           "tax_cents": line.tax_cents,
                           "gross_cents": line.gross_cents}
                          for line in tx.tax_lines]}


def _batch_view(batch):
    return {"batch_id": batch.batch_id, "status": batch.status,
            "file_hash": batch.file_hash,
            "total_cents": batch.total_cents,
            "tax_total_cents": batch.tax_total_cents,
            "documents": [{"document_id": doc.document_id,
                           "kind": doc.kind, "account": doc.account,
                           "amount_cents": doc.amount_cents,
                           "tax_cents": doc.tax_cents}
                          for doc in batch.documents]}


def _outcome_view(outcome):
    return {"batch": _batch_view(outcome.batch),
            "accepted_ids": list(outcome.accepted_ids),
            "quarantined_ids": list(outcome.quarantined_ids),
            "unknown_ids": list(outcome.unknown_ids)}


def _einvoice_view(invoice):
    return {"invoice_number": invoice.invoice_number,
            "format": invoice.format, "direction": invoice.direction,
            "seller_tax_id": invoice.seller_tax_id,
            "buyer_tax_id": invoice.buyer_tax_id,
            "net_cents": invoice.net_cents, "tax_cents": invoice.tax_cents,
            "total_cents": invoice.total_cents,
            "original_payload_hash": invoice.original_payload_hash,
            "status": invoice.status,
            "validation_ref": invoice.validation_ref,
            "correction_of": invoice.correction_of,
            "zugferd_profile": invoice.zugferd_profile}


def _run(func):
    try:
        return func()
    except FiscalError as error:
        raise _conflict(str(error)) from None


def preview_qualification(body):
    _access(body)
    gate = _gate(body)
    mode = body.get("mode") or "test"
    _run(lambda: require_mode_allowed(gate, mode))
    return {"mode": mode, "gate": _gate_view(gate)}


def preview_paid_activation(body):
    _access(body)
    gate = _gate(body)
    _run(lambda: require_paid_activation(gate))
    return {"paid_activation_allowed": True, "gate": _gate_view(gate)}


def preview_start_fiscal(body):
    _access(body)
    gate = _gate(body)
    original = None
    if isinstance(body.get("original"), dict):
        original = _run(lambda: _transaction(_row(body, "original")))
    tx = _run(lambda: start_fiscal(
        gate=gate, business_ref=body.get("business_ref"),
        kind=body.get("kind"),
        tax_lines=tuple(_tax_line(line) for line in _rows(body, "tax_lines")),
        mode=body.get("mode") or "test", original=original))
    return {"transaction": _transaction_view(tx)}


def preview_complete_fiscal(body):
    _access(body)
    tx = _run(lambda: _transaction(_row(body, "transaction")))
    done = _run(lambda: complete_fiscal(
        tx, provider_ref=body.get("provider_ref"),
        evidence_ref=body.get("evidence_ref")))
    return {"transaction": _transaction_view(done)}


def preview_interrupt_fiscal(body):
    _access(body)
    tx = _run(lambda: _transaction(_row(body, "transaction")))
    held = _run(lambda: mark_interrupted(
        tx, lost_acknowledgement=_bool(body, "lost_acknowledgement")))
    return {"transaction": _transaction_view(held)}


def preview_recover_fiscal(body):
    _access(body)
    tx = _run(lambda: _transaction(_row(body, "transaction")))
    decision = _run(lambda: recover_fiscal(
        tx, provider_state=body.get("provider_state"),
        provider_ref=body.get("provider_ref"),
        evidence_ref=body.get("evidence_ref")))
    return {"action": decision.action,
            "idempotency_key": decision.idempotency_key,
            "transaction": _transaction_view(decision.transaction)}


def preview_receipt_evidence(body):
    _access(body)
    tx = _run(lambda: _transaction(_row(body, "transaction")))
    evidence_ref = _run(lambda: require_receipt_evidence(tx))
    return {"business_ref": tx.business_ref, "evidence_ref": evidence_ref}


def preview_register_export(body):
    _access(body)
    export = _run(lambda: prepare_register_export(
        export_id=body.get("export_id"),
        transactions=tuple(_transaction(row)
                           for row in _rows(body, "transactions")),
        period_start=_date(body, "period_start"),
        period_end=_date(body, "period_end"),
        file_hash=body.get("file_hash"),
        format=body.get("format") or "dsfinv-k",
        seen_export_ids=_texts(body, "seen_export_ids")))
    return {"export_id": export.export_id, "format": export.format,
            "period_start": export.period_start.isoformat(),
            "period_end": export.period_end.isoformat(),
            "business_refs": list(export.business_refs),
            "total_cents": export.total_cents,
            "file_hash": export.file_hash}


def preview_verify_export_file(body):
    _access(body)
    export = _run(lambda: prepare_register_export(
        export_id=body.get("export_id"),
        transactions=tuple(_transaction(row)
                           for row in _rows(body, "transactions")),
        period_start=_date(body, "period_start"),
        period_end=_date(body, "period_end"),
        file_hash=body.get("file_hash"),
        format=body.get("format") or "dsfinv-k"))
    _run(lambda: verify_export_file(
        export, actual_file_hash=body.get("actual_file_hash")))
    return {"export_id": export.export_id, "file_unchanged": True}


def preview_datev_export(body):
    _access(body)
    batch = _run(lambda: _datev_batch(_row(body, "batch")))
    exported = _run(lambda: export_datev_batch(
        batch, seen_batch_ids=_texts(body, "seen_batch_ids"),
        seen_document_ids=_texts(body, "seen_document_ids"),
        actual_file_hash=body.get("actual_file_hash")))
    return {"batch": _batch_view(exported)}


def preview_datev_reconciliation(body):
    _access(body)
    batch = _run(lambda: _datev_batch(_row(body, "batch")))
    result = _run(lambda: reconcile_datev(
        batch, erp_documents=tuple(
            _datev_document(row) for row in _rows(body, "erp_documents"))))
    return {"reconciled": result.reconciled,
            "batch_total_cents": result.batch_total_cents,
            "erp_total_cents": result.erp_total_cents,
            "difference_cents": result.difference_cents,
            "tax_difference_cents": result.tax_difference_cents,
            "missing_in_erp": list(result.missing_in_erp),
            "extra_in_erp": list(result.extra_in_erp),
            "amount_mismatches": list(result.amount_mismatches)}


def preview_datev_import(body):
    _access(body)
    batch = _run(lambda: _datev_batch(_row(body, "batch")))
    outcome = _run(lambda: record_datev_import(
        batch, accepted_ids=_texts(body, "accepted_ids"),
        rejected_ids=_texts(body, "rejected_ids"),
        unknown_ids=_texts(body, "unknown_ids")))
    return _outcome_view(outcome)


def preview_datev_quarantine_resolution(body):
    _access(body)
    batch = _run(lambda: _datev_batch(_row(body, "batch")))
    outcome = _run(lambda: record_datev_import(
        batch, accepted_ids=_texts(body, "accepted_ids"),
        rejected_ids=_texts(body, "rejected_ids"),
        unknown_ids=_texts(body, "unknown_ids")))
    resolved = _run(lambda: resolve_quarantine(
        outcome, investigation_ref=body.get("investigation_ref"),
        resolved_ids=_texts(body, "resolved_ids")))
    return _outcome_view(resolved)


def preview_einvoice_validation(body):
    _access(body)
    invoice = _run(lambda: _einvoice(_row(body, "invoice")))
    result = _run(lambda: validate_einvoice(
        invoice, validation_ref=body.get("validation_ref")))
    return {"valid": result.valid, "errors": list(result.errors),
            "invoice": _einvoice_view(result.invoice)}


def preview_einvoice_issue(body):
    _access(body)
    invoice = _run(lambda: _einvoice(_row(body, "invoice")))
    return {"invoice": _einvoice_view(_run(lambda: issue_einvoice(invoice)))}


def preview_einvoice_match(body):
    _access(body)
    invoice = _run(lambda: _einvoice(_row(body, "invoice")))
    matched = _run(lambda: match_incoming_einvoice(
        invoice, purchase_order_ref=body.get("purchase_order_ref")))
    return {"invoice": _einvoice_view(matched)}


def preview_einvoice_correction(body):
    _access(body)
    invoice = _run(lambda: _einvoice(_row(body, "invoice")))
    original, correction = _run(lambda: correct_einvoice(
        invoice, new_invoice_number=body.get("new_invoice_number"),
        net_cents=_cents(body, "net_cents"),
        tax_cents=_cents(body, "tax_cents"),
        total_cents=_cents(body, "total_cents"),
        original_payload_hash=body.get("original_payload_hash")))
    return {"original": _einvoice_view(original),
            "correction": _einvoice_view(correction)}


def preview_payload_fingerprint(body):
    _access(body)
    payload = body.get("payload")
    if not isinstance(payload, str) or not payload:
        raise _invalid("payload", "Must be non-empty text.")
    return {"payload_hash": _run(
        lambda: payload_fingerprint(payload.encode("utf-8")))}
