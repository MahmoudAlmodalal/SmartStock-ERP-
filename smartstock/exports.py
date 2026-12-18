"""Manual accounting exports share a company lock and document claims."""

import base64
import hashlib
from decimal import Decimal

import frappe

from smartstock import commerce, datev, export_format
from smartstock.access import COMPANY, AccessError, public_uuid
from smartstock.invoice import TRANSFER, _finance
from smartstock.members import _record_audit
from smartstock.orders import _invalid

BATCH = "SmartStock Accounting Export Batch"


def _claims(company, doctype):
    return frappe.db.get_values(
        doctype,
        {"company": company, "status": ["!=", "voided"]},
        ["name", "documents", "status", "decision_reference"],
        as_dict=True,
        for_update=True,
    )


def manual_status(company, invoice):
    for batch in frappe.get_all(
        BATCH,
        filters={"company": company, "status": ["!=", "voided"]},
        fields=["name", "documents", "status", "decision_reference"],
    ):
        if invoice in frappe.parse_json(batch.documents):
            accepted = batch.status == "accepted"
            return dict(
                destination="generic",
                status="confirmed" if accepted else batch.status,
                external_reference=batch.decision_reference if accepted else batch.name,
            )
    regional = datev.sync_status(company, invoice)
    if regional["status"] != "pending":
        return regional
    return None


def select_documents(access, start, end):
    refs, approved = datev.source_references(access)
    if not refs:
        return [], approved, []
    docs = frappe.get_all(
        "Sales Invoice",
        filters={
            "name": ["in", sorted(refs)],
            "company": access.erpnext_company,
            "docstatus": 1,
            "posting_date": ["between", [start, end]],
        },
        fields=[
            "name",
            "currency",
            "debit_to",
            "posting_date",
            "customer_name",
            "net_total",
            "grand_total",
            "total_taxes_and_charges",
            "base_grand_total",
            "conversion_rate",
            "is_return",
        ],
        order_by="posting_date asc, name asc",
    )
    # Use the same lock order as the connector, then check existing batch claims.
    reserved = {
        r.invoice
        for r in frappe.db.get_values(
            TRANSFER,
            {
                "company": access.company_id,
                "invoice": ["in", sorted(refs)],
                "status": ["in", ["confirmed", "in_flight", "needs_reconciliation"]],
            },
            ["invoice"],
            as_dict=True,
            for_update=True,
        )
    }
    reserved.update(
        ref
        for table in (BATCH, datev.BATCH)
        for batch in _claims(access.company_id, table)
        for ref in frappe.parse_json(batch.documents)
    )
    return [d for d in docs if d.name not in reserved], approved, [d.name for d in docs if d.name in reserved]


def _row(doc, base):
    return dict(
        invoice=doc.name,
        date=frappe.utils.getdate(doc.posting_date),
        customer=doc.customer_name,
        tax=Decimal(str(doc.total_taxes_and_charges)),
        net=Decimal(str(doc.net_total)),
        total=Decimal(str(doc.grand_total)),
        currency=doc.currency,
        base_currency=base,
        rate=Decimal(str(doc.conversion_rate)),
        base_total=Decimal(str(doc.base_grand_total)),
        type="credit" if doc.is_return else "invoice",
    )


def summary(access, docs, skipped):
    base = frappe.db.get_value("Company", access.erpnext_company, "default_currency")
    return {
        **export_format.reconcile([_row(doc, base) for doc in docs], base),
        "skipped": skipped,
        "issues": [],
    }


def _dimensions(doc, row, resolutions, issues):
    items = frappe.get_all(
        "Sales Invoice Item",
        filters={"parent": doc.name, "parenttype": "Sales Invoice"},
        fields=["income_account", "cost_center"],
    )
    for key, field in (("account", "income_account"), ("cost_center", "cost_center")):
        options = sorted({item[field] or "" for item in items})
        value = options[0] if len(options) == 1 else resolutions.get(doc.name, {}).get(key)
        if value not in options:
            issues.append(dict(invoice=doc.name, field=key, options=options))
            value = ""
        if key == "account" and value:
            value = frappe.db.get_value("Account", value, "account_number") or value
        row[key] = value


def prepare(payload, save=False):
    access = _finance(public_uuid(payload.get("company_id"), "company_id"))
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    config = commerce.settings(access)
    provider = payload.get("provider")
    if (
        provider not in ("generic", "datev")
        or provider != config["provider"]
        or frappe.conf.get("smartstock_accounting_destination")
    ):
        raise AccessError(
            "accounting_conflict", 409, "Save the manual provider and disable automatic delivery first."
        )
    start = datev._date(payload.get("period_start"), "period_start")
    end = datev._date(payload.get("period_end"), "period_end")
    if start > end or (provider == "datev" and start.year != end.year):
        raise _invalid("period_end", "Invalid accounting period.")
    if provider == "datev" and save:
        return datev.create_batch({k: payload[k] for k in ("company_id", "period_start", "period_end")})
    fmt = payload.get("file_format", "csv")
    resolutions = payload.get("resolutions", {})
    if (
        fmt not in ("csv", "xlsx")
        or not isinstance(resolutions, dict)
        or not all(isinstance(v, dict) for v in resolutions.values())
    ):
        raise _invalid("file_format", "Choose CSV or XLSX and valid mappings.")
    docs, _, skipped = select_documents(access, start, end)
    info = summary(access, docs, skipped)
    rows = []
    if provider == "generic":
        for doc in docs:
            row = _row(doc, config["base_currency"])
            _dimensions(doc, row, resolutions, info["issues"])
            rows.append(row)
    if not save:
        return info
    if not rows or info["issues"]:
        raise AccessError(
            "accounting_review", 409, "No eligible documents or unresolved accounting dimensions."
        )
    content = export_format.render(rows, config, fmt)
    batch = frappe.get_doc(
        dict(
            doctype=BATCH,
            company=access.company_id,
            provider=provider,
            file_format=fmt,
            period_start=start,
            period_end=end,
            status="prepared",
            row_count=len(rows),
            documents=frappe.as_json([d.name for d in docs]),
            reconciliation=frappe.as_json(info),
            mapping_snapshot=frappe.as_json(
                dict(columns=config["columns"], delimiter=config["delimiter"], resolutions=resolutions)
            ),
            file_base64=base64.b64encode(content).decode("ascii"),
            file_sha256=hashlib.sha256(content).hexdigest(),
        )
    ).insert(ignore_permissions=True)
    _record_audit(
        access.company_id,
        batch.name,
        batch.name,
        access.actor,
        "accounting_batch_prepared",
        {},
        {"file_sha256": batch.file_sha256, "document_count": len(rows)},
    )
    return _view(batch)


def _view(batch):
    return {**datev._view(batch), "provider": "generic", "file_format": batch.file_format}


def list_batches(company_id, batch_id=None):
    access = _finance(public_uuid(company_id, "company_id"))
    if batch_id is not None:
        # Exact readback for one batch, whichever export table holds it.
        batch = _batch(access, batch_id)
        if batch:
            return {"batches": [_view(batch)]}
        return datev.list_batches(company_id, batch_id)
    rows = frappe.get_all(
        BATCH,
        filters={"company": access.company_id},
        order_by="creation desc",
        fields=[
            "name",
            "period_start",
            "period_end",
            "status",
            "decision_reference",
            "row_count",
            "file_sha256",
            "file_format",
            "reconciliation",
        ],
        limit_page_length=100,
    )
    return {"batches": [_view(b) for b in rows] + datev.list_batches(company_id)["batches"]}


def _batch(access, batch_id):
    name = public_uuid(batch_id, "batch_id")
    if frappe.db.exists(BATCH, {"company": access.company_id, "name": name}):
        return frappe.get_doc(BATCH, name, for_update=True)


def download(company_id, batch_id):
    batch = _batch(_finance(public_uuid(company_id, "company_id")), batch_id)
    if not batch:
        return datev.download_batch(company_id, batch_id)
    if batch.status == "voided":
        raise _invalid("batch_id", "This batch was released.")
    return dict(
        filename=f"SmartStock_{batch.name}.{batch.file_format}",
        file_base64=batch.file_base64,
        file_sha256=batch.file_sha256,
    )


def decide(payload):
    access = _finance(public_uuid(payload.get("company_id"), "company_id"))
    frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    batch = _batch(access, payload.get("batch_id"))
    if not batch:
        return datev.decide_batch(payload)
    status, ref = payload.get("status"), payload.get("reference")
    if (
        status not in ("accepted", "rejected", "voided")
        or not isinstance(ref, str)
        or not 1 <= len(ref.strip()) <= 250
    ):
        raise _invalid("reference", "Enter an import reference or reason.")
    if (batch.status, batch.decision_reference) == (status, ref.strip()):
        return _view(batch)
    if batch.status in ("accepted", "voided") or (status == "voided" and batch.status != "rejected"):
        raise AccessError("idempotency_conflict", 409, "Invalid batch decision.")
    previous = batch.status
    batch.status, batch.decision_reference = status, ref.strip()
    history = frappe.parse_json(batch.decision_history or "[]")
    history.append(
        dict(status=status, reference=ref.strip(), actor=access.actor, date=str(frappe.utils.now_datetime()))
    )
    batch.decision_history = frappe.as_json(history)
    batch.save(ignore_permissions=True)
    _record_audit(
        access.company_id,
        batch.name,
        batch.name,
        access.actor,
        "accounting_batch_decided",
        {"status": previous},
        history[-1],
    )
    return _view(batch)
