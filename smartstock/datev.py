"""Company-scoped, immutable DATEV batches of posted ERPNext invoices and credits."""

import base64
import binascii
import hashlib
from collections import defaultdict
from datetime import UTC, date, datetime

import frappe

from smartstock.access import COMPANY, AccessError, public_uuid
from smartstock.datev_format import DatevFormatError, eur_amount, postings, render
from smartstock.invoice import _finance
from smartstock.members import _record_audit
from smartstock.orders import ORDER, _invalid
from smartstock.repairs import financial_rows as repair_financial_rows
from smartstock.shipment_returns import credit_notes
from smartstock.shipments import financial_rows

BATCH = "SmartStock DATEV Batch"


def _date(value, field):
    if isinstance(value, str):
        try:
            parsed = date.fromisoformat(value)
            if parsed.isoformat() == value:
                return parsed
        except ValueError:
            pass
    raise _invalid(field, "Use a date in YYYY-MM-DD format.")


def _view(batch):
    return {
        "batch_id": batch.name, "period_start": str(batch.period_start), "period_end": str(batch.period_end),
        "status": batch.status, "decision_reference": batch.decision_reference, "row_count": batch.row_count,
        "file_sha256": batch.file_sha256, "provider": "datev", "file_format": "csv",
        "summary": frappe.parse_json(batch.reconciliation or "null"),
    }


def _batch(access, batch_id, *, for_update=False):
    batch_id = public_uuid(batch_id, "batch_id")
    if not frappe.db.exists(BATCH, {"name": batch_id, "company": access.company_id}):
        raise AccessError("datev_batch_not_found", 404, "The DATEV batch was not found in this company.")
    return frappe.get_doc(BATCH, batch_id, for_update=for_update)


def _verify_file(batch):
    try:
        content = base64.b64decode(batch.file_base64, validate=True)
    except (binascii.Error, ValueError, TypeError):
        content = None
    if not content or hashlib.sha256(content).hexdigest() != batch.file_sha256:
        raise AccessError("datev_file_integrity", 409, "The saved DATEV file failed its integrity check. Contact Finance.")


def list_batches(company_id, batch_id=None):
    access = _finance(public_uuid(company_id, "company_id"))
    if batch_id is not None:
        return {"batches": [_view(_batch(access, batch_id))]}
    batches = frappe.get_all(
        BATCH, filters={"company": access.company_id},
        fields=["name", "period_start", "period_end", "status", "decision_reference", "row_count", "file_sha256", "reconciliation"],
        order_by="creation desc, name asc", limit_page_length=100,
    )
    return {"batches": [_view(batch) for batch in batches]}


def download_batch(company_id, batch_id):
    access = _finance(public_uuid(company_id, "company_id"))
    batch = _batch(access, batch_id)
    if batch.status == "voided":
        raise _invalid("batch_id", "This batch was released. Create a fresh batch for import.")
    _verify_file(batch)
    return {"filename": f"EXTF_SmartStock_{batch.name}.csv", "file_base64": batch.file_base64, "file_sha256": batch.file_sha256}


def _posting_rows(company, docs, approved_refs, accounts):
    rows = []
    for offset in range(0, len(docs), 200):
        chunk = docs[offset:offset + 200]
        ledgers = defaultdict(list)
        for entry in frappe.get_all(
            "GL Entry",
            filters={"voucher_type": "Sales Invoice", "company": company, "is_cancelled": 0,
                     "voucher_no": ["in", [doc.name for doc in chunk]]},
            fields=["voucher_no", "account", "account_currency", "debit", "credit"], order_by="name asc",
        ):
            ledgers[entry.voucher_no].append(entry)
        for doc in chunk:
            if doc.name not in approved_refs:
                raise DatevFormatError(f"{doc.name} was posted before the approved billing setup. Finance must review this document before export.")
            total = eur_amount(doc.grand_total, doc.name)
            if doc.currency != "EUR" or eur_amount(doc.base_grand_total, doc.name) != total:
                raise DatevFormatError(f"{doc.name} requires matching EUR company and document totals.")
            if not total or (total < 0) != bool(doc.is_return):
                raise DatevFormatError(f"{doc.name} has an invalid invoice or credit amount.")
            rows.extend(postings(
                ledgers[doc.name], accounts, doc.debit_to, doc.name, frappe.utils.getdate(doc.posting_date),
                expected_total=total,
            ))
    return rows


def create_batch(payload):
    unknown = sorted(set(payload) - {"company_id", "period_start", "period_end"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = _finance(public_uuid(payload.get("company_id"), "company_id"))
    start = _date(payload.get("period_start"), "period_start")
    end = _date(payload.get("period_end"), "period_end")
    if start > end or start.year != end.year:
        raise _invalid("period_end", "Choose an ordered period within one calendar year.")
    profiles = frappe.conf.get("smartstock_datev") or {}
    profile = profiles.get(access.company_id) if isinstance(profiles, dict) else None
    if not isinstance(profile, dict) or not isinstance(profile.get("accounts"), dict) or profile.get("explicit_tax_postings_approved") is not True:
        raise AccessError("datev_configuration", 409, "Configure the company's approved DATEV layout and account mapping.")
    if frappe.conf.get("smartstock_accounting_destination"):
        raise AccessError("datev_configuration", 409, "Disable automatic accounting delivery before using DATEV batches on this site.")
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    from smartstock.exports import select_documents, summary
    docs, approved_refs, skipped = select_documents(access, start, end)
    approved_refs.update(profile.get("approved_legacy_documents") or [])
    if not docs:
        raise AccessError("datev_empty", 409, "There are no unassigned posted invoices or credit notes in this period.")
    reconciliation = summary(access, docs, skipped)
    try:
        if reconciliation["base_currency"] != "EUR":
            raise DatevFormatError("DATEV sales export requires a company with EUR as its base currency.")
        rows = _posting_rows(access.erpnext_company, docs, approved_refs, profile["accounts"])
        timestamp = datetime.now(UTC).strftime("%Y%m%d%H%M%S%f")[:17]
        content = render(profile.get("header"), profile.get("columns"), rows, start, end, timestamp)
    except DatevFormatError as error:
        raise AccessError("datev_configuration", 409, str(error)) from error
    batch = frappe.get_doc({
        "doctype": BATCH, "reconciliation": frappe.as_json(reconciliation), "company": access.company_id, "period_start": start, "period_end": end,
        "status": "prepared", "documents": frappe.as_json([doc.name for doc in docs]), "row_count": len(rows),
        "file_base64": base64.b64encode(content).decode("ascii"), "file_sha256": hashlib.sha256(content).hexdigest(),
    }).insert(ignore_permissions=True)
    _record_audit(access.company_id, batch.name, batch.name, access.actor, "datev_batch_prepared", {}, {"file_sha256": batch.file_sha256, "document_count": len(docs)})
    return _view(batch)


def sync_status(company_id, invoice_name):
    batches = frappe.get_all(BATCH, filters={"company": company_id, "status": ["!=", "voided"]}, fields=["name", "documents", "status", "decision_reference"])
    for batch in batches:
        if invoice_name in frappe.parse_json(batch.documents):
            return {
                "destination": "DATEV", "status": "confirmed" if batch.status == "accepted" else batch.status,
                "external_reference": batch.decision_reference if batch.status == "accepted" else batch.name,
            }
    return {"destination": "DATEV", "status": "pending", "external_reference": None}


def decide_batch(payload):
    unknown = sorted(set(payload) - {"company_id", "batch_id", "status", "reference"})
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    access = _finance(public_uuid(payload.get("company_id"), "company_id"))
    status, reference = payload.get("status"), payload.get("reference")
    if status not in ("accepted", "rejected", "voided"):
        raise _invalid("status", "Record acceptance, rejection, or release of a rejected batch.")
    if not isinstance(reference, str) or not 1 <= len(reference.strip()) <= 250:
        raise _invalid("reference", "Enter the import reference or a rejection reason.")
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    batch = _batch(access, payload.get("batch_id"), for_update=True)
    if (batch.status, batch.decision_reference) == (status, reference.strip()):
        return _view(batch)
    if batch.status in ("accepted", "voided"):
        raise AccessError("idempotency_conflict", 409, "The DATEV batch already has a final decision.")
    if status == "voided" and batch.status != "rejected":
        raise _invalid("status", "Record the rejection before releasing the documents for export again.")
    if status == "accepted":
        _verify_file(batch)
    previous = batch.status
    batch.status, batch.decision_reference = status, reference.strip()
    batch.save(ignore_permissions=True)
    _record_audit(access.company_id, batch.name, batch.name, access.actor, "datev_batch_decided", {"status": previous}, {"status": status, "reference": batch.decision_reference})
    return _view(batch)


def source_references(access):
    orders = frappe.get_all(ORDER, filters={"company": access.company_id}, fields=["name", "sales_invoice", "credit_note", "billing_snapshot"])
    sources = orders + financial_rows(access.company_id) + repair_financial_rows(access.company_id)
    refs = {ref for source in sources for ref in (source.sales_invoice, source.credit_note) if ref}
    approved_refs = {ref for source in sources if source.billing_snapshot for ref in (source.sales_invoice, source.credit_note) if ref}
    approved_sources = {source.name for source in sources if source.billing_snapshot}
    for row in credit_notes(access.company_id):
        refs.add(row.credit_note)
        if (row.shipment or row.order) in approved_sources:
            approved_refs.add(row.credit_note)
    return refs, approved_refs
