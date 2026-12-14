"""Order-independent fingerprints of durable procurement evidence in a restore fixture."""

import hashlib
import json

import frappe

from smartstock.payables import SUPPLIER_BILL_LOT
from smartstock.supplier_order_pricing import SUPPLIER_PRICE_PROPOSAL

LOT_FIELDS = ("name", "supplier_order", "purchase_invoice", "invoice_line_id", "stock_entry", "receipt_line_id",
              "billed_quantity", "unit_rate", "currency")
PRICE_FIELDS = ("name", "supplier_order", "order_line_id", "product", "currency", "open_units", "old_unit_rate",
                "new_unit_rate", "price_revision", "reason", "proposed_by", "operation_reference", "review_status",
                "reviewed_by", "reviewed_at", "review_reason", "approved_revision")


def fingerprint_rows(rows) -> dict[str, str | int]:
    """Hashes preserve every projected value, including duplicate or lost rows."""
    normalized = sorted(json.dumps(row, sort_keys=True, separators=(",", ":"), default=str) for row in rows)
    payload = json.dumps(normalized, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return {"count": len(normalized), "sha256": hashlib.sha256(payload).hexdigest()}


def supplier_evidence_snapshot(company_id):
    """Do not expose native invoice/receipt identifiers or staff reasons in restore logs."""
    filters = {"company": company_id}
    links = frappe.get_all(SUPPLIER_BILL_LOT, filters=filters, fields=list(LOT_FIELDS))
    proposals = frappe.get_all(SUPPLIER_PRICE_PROPOSAL, filters=filters, fields=list(PRICE_FIELDS))
    return {"native_bill_lots": fingerprint_rows(links), "price_proposals": fingerprint_rows(proposals)}
