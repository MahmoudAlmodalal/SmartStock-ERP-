"""Company-scoped, immutable DATEV batches of posted ERPNext invoices and credits."""

import base64
import hashlib
from datetime import date, datetime, timezone

import frappe

from smartstock.access import COMPANY, AccessError, public_uuid
from smartstock.datev_format import DatevFormatError, postings, render
from smartstock.invoice import TRANSFER, _finance
from smartstock.members import _record_audit
from smartstock.orders import ORDER, _invalid
from smartstock.shipment_returns import credit_notes
from smartstock.shipments import financial_rows
from smartstock.repairs import financial_rows as repair_financial_rows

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
        "file_sha256": batch.file_sha256,
    }


def _batch(access, batch_id):
    batch_id = public_uuid(batch_id, "batch_id")
    if not frappe.db.exists(BATCH, {"name": batch_id, "company": access.company_id}):
        raise AccessError("datev_batch_not_found", 404, "The DATEV batch was not found in this company.")
    return frappe.get_doc(BATCH, batch_id)


def list_batches(company_id, batch_id=None):
    access = _finance(public_uuid(company_id, "company_id"))
    if batch_id is not None:
        return {"batches": [_view(_batch(access, batch_id))]}
    batches = frappe.get_all(
        BATCH, filters={"company": access.company_id},
        fields=["name", "period_start", "period_end", "status", "decision_reference", "row_count", "file_sha256"],
        order_by="creation desc, name asc", limit_page_length=100,
    )
    return {"batches": [_view(batch) for batch in batches]}


def download_batch(company_id, batch_id):
    access = _finance(public_uuid(company_id, "company_id"))
    batch = _batch(access, batch_id)
    if batch.status == "voided":
        raise _invalid("batch_id", "This batch was released. Create a fresh batch for import.")
    return {"filename": f"EXTF_SmartStock_{batch.name}.csv", "file_base64": batch.file_base64, "file_sha256": batch.file_sha256}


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
    orders = frappe.get_all(ORDER, filters={"company": access.company_id}, fields=["name", "sales_invoice", "credit_note", "billing_snapshot"])
    sources = orders + financial_rows(access.company_id) + repair_financial_rows(access.company_id)
    refs = {ref for source in sources for ref in (source.sales_invoice, source.credit_note) if ref}
    approved_refs = {ref for source in sources if source.billing_snapshot for ref in (source.sales_invoice, source.credit_note) if ref}
    approved_sources = {source.name for source in sources if source.billing_snapshot}
    for row in credit_notes(access.company_id):
        refs.add(row.credit_note)
        if (row.shipment or row.order) in approved_sources:
            approved_refs.add(row.credit_note)
    approved_refs.update(profile.get("approved_legacy_documents") or [])
    batches = frappe.get_all(BATCH, filters={"company": access.company_id, "status": ["!=", "voided"]}, fields=["name", "documents"])
    reserved = {ref for batch in batches for ref in frappe.parse_json(batch.documents)}
    refs -= reserved
    if refs:
        refs -= set(frappe.get_all(TRANSFER, filters={"company": access.company_id, "invoice": ["in", sorted(refs)], "status": ["in", ["confirmed", "in_flight", "needs_reconciliation"]]}, pluck="invoice"))
    docs = frappe.get_all(
        "Sales Invoice", filters={"name": ["in", sorted(refs)], "company": access.erpnext_company, "docstatus": 1, "posting_date": ["between", [start, end]]},
        fields=["name", "currency", "debit_to", "posting_date"], order_by="posting_date asc, name asc",
    ) if refs else []
    if not docs:
        raise AccessError("datev_empty", 409, "There are no unassigned posted invoices or credit notes in this period.")
    rows = []
    try:
        for doc in docs:
            if doc.name not in approved_refs:
                raise DatevFormatError(f"{doc.name} was posted before the approved billing setup. Finance must review this document before export.")
            if doc.currency != "EUR":
                raise DatevFormatError(f"{doc.name} is not denominated in EUR.")
            ledger = frappe.get_all(
                "GL Entry", filters={"voucher_type": "Sales Invoice", "voucher_no": doc.name, "company": access.erpnext_company, "is_cancelled": 0},
                fields=["account", "account_currency", "debit", "credit"], order_by="name asc",
            )
            rows.extend(postings(ledger, profile["accounts"], doc.debit_to, doc.name, frappe.utils.getdate(doc.posting_date)))
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S%f")[:17]
        content = render(profile.get("header"), profile.get("columns"), rows, start, end, timestamp)
    except DatevFormatError as error:
        raise AccessError("datev_configuration", 409, str(error)) from error
    batch = frappe.get_doc({
        "doctype": BATCH, "company": access.company_id, "period_start": start, "period_end": end,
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
    batch = _batch(access, payload.get("batch_id"))
    if (batch.status, batch.decision_reference) == (status, reference.strip()):
        return _view(batch)
    if batch.status in ("accepted", "voided"):
        raise AccessError("idempotency_conflict", 409, "The DATEV batch already has a final decision.")
    if status == "voided" and batch.status != "rejected":
        raise _invalid("status", "Record the rejection before releasing the documents for export again.")
    previous = batch.status
    batch.status, batch.decision_reference = status, reference.strip()
    batch.save(ignore_permissions=True)
    _record_audit(access.company_id, batch.name, batch.name, access.actor, "datev_batch_decided", {"status": previous}, {"status": status, "reference": batch.decision_reference})
    return _view(batch)
