"""Synthetic data and assertions for the backup and restore rehearsal."""

import hashlib
import re
from decimal import Decimal

import frappe
from frappe.utils.background_jobs import get_jobs
from frappe.utils.file_manager import get_content_hash, save_file

from smartstock.fixture_data import COMPANY_A
from smartstock.restore_putaway_fixture import putaway_race_snapshot, putaway_snapshot
from smartstock.restore_supplier_evidence import fingerprint_rows, supplier_evidence_snapshot
from smartstock.restore_tracked_fixture import tracked_snapshot

ATTACHMENTS = {
    "smartstock-restore-public.txt": (0, b"SmartStock public restore fixture\n"),
    "smartstock-restore-private.txt": (1, b"SmartStock private restore fixture\n"),
}
TRANSFER_KEY = "smartstock-restore:accounting"
NOTIFICATION_KEY = "smartstock-restore:notification"
FIXTURE_SITE = r"fixture-[a-z0-9-]+-a\.smartstock\.localhost"
RESTORE_SITE = r"restore-[a-z0-9-]+\.smartstock\.localhost"


def seed():
    if not re.fullmatch(FIXTURE_SITE, frappe.local.site) or not frappe.db.exists("SmartStock Company", COMPANY_A):
        raise ValueError("Restore data requires a synthetic company fixture site.")
    for name, (private, content) in ATTACHMENTS.items():
        if not frappe.db.exists("File", _attachment_filter(private, content)):
            save_file(name, content, "SmartStock Company", COMPANY_A, is_private=private)

    from smartstock.notifications import queue_message

    queue_message(COMPANY_A, "restore_rehearsal", NOTIFICATION_KEY, "restore@example.invalid", "Synthetic notification.")
    if not frappe.db.exists("SmartStock Accounting Transfer", TRANSFER_KEY):
        frappe.get_doc({
            "doctype": "SmartStock Accounting Transfer", "company": COMPANY_A, "invoice": "RESTORE-FIXTURE",
            "transfer_key": TRANSFER_KEY, "destination": "restore_fixture", "status": "pending",
            "payload": frappe.as_json({"fixture": True}),
        }).insert(ignore_permissions=True)
    frappe.db.commit()


def native_payables_profile(supplier_id):
    """Provision a native supplier only for the browser-created backup rehearsal."""
    from smartstock.access import public_uuid
    from smartstock.suppliers import SUPPLIER

    if not re.fullmatch(FIXTURE_SITE, frappe.local.site):
        raise ValueError("Native backup rehearsal is restricted to a disposable fixture site.")
    supplier_id = public_uuid(supplier_id, "supplier_id")
    supplier = frappe.db.get_value(SUPPLIER, {"name": supplier_id, "company": COMPANY_A, "active": 1}, "supplier_name")
    company = frappe.db.get_value("SmartStock Company", COMPANY_A, "company")
    if supplier != "Restore Check Supplier" or company != "Fixture Company A":
        raise ValueError("The exact synthetic restore supplier and company are required.")
    accounts = frappe.db.get_value("Company", company, ["stock_adjustment_account", "default_payable_account", "default_currency", "default_cash_account"], as_dict=True)
    if (not accounts or not accounts.stock_adjustment_account or not accounts.default_payable_account
            or not accounts.default_cash_account or accounts.default_currency != "EUR"):
        raise ValueError("The synthetic payable, clearing, or cash account is missing.")
    native_name = "SmartStock restore rehearsal native supplier"
    native = frappe.db.get_value("Supplier", {"supplier_name": native_name, "disabled": 0}, "name")
    if not native:
        supplier_group = frappe.db.get_value("Supplier Group", {"is_group": 0}, "name")
        native = frappe.get_doc({"doctype": "Supplier", "supplier_name": native_name, "supplier_type": "Company",
                                  "supplier_group": supplier_group}).insert(ignore_permissions=True).name
        frappe.db.commit()
    return {COMPANY_A: {"suppliers": {supplier_id: native}, "receipt_clearing_account": accounts.stock_adjustment_account,
                        "payable_account": accounts.default_payable_account, "payment_account": accounts.default_cash_account}}


def _attachment_filter(private, content):
    return {
        "content_hash": get_content_hash(content), "is_private": private,
        "attached_to_doctype": "SmartStock Company", "attached_to_name": COMPANY_A,
    }


def _receivables_evidence():
    """Match only the known synthetic browser receivable and do not log voucher IDs."""
    from smartstock.operations_report import RECEIVABLES_REHEARSAL_PROFILE
    from smartstock.quotes import CUSTOMER

    if frappe.conf.get(RECEIVABLES_REHEARSAL_PROFILE):
        raise ValueError("The experimental receivables preview must be disabled for backup and restore verification.")
    company = frappe.db.get_value("SmartStock Company", COMPANY_A, "company")
    if company != "Fixture Company A":
        raise ValueError("Receivables restore evidence requires the exact synthetic fixture company.")
    invoices = frappe.get_all("Sales Invoice", filters={
        "company": company, "remarks": "Synthetic HTTPS receivables rehearsal invoice",
        "docstatus": 1, "is_return": 0, "update_stock": 0,
    }, fields=["name", "customer", "currency", "posting_date", "due_date", "grand_total", "outstanding_amount"])
    if not invoices:
        # A dedicated restore run for stock-only evidence does not seed this browser invoice.
        return None
    if len(invoices) != 1:
        raise ValueError("Expected one exact synthetic receivable in the mapped fixture company.")
    invoice = invoices[0]
    label = frappe.db.get_value(CUSTOMER, {"company": COMPANY_A, "erp_customer": invoice.customer}, "display_name")
    if (not isinstance(label, str) or not label.startswith("Synthetic HTTPS receivables ")
            or Decimal(str(invoice.grand_total)) != Decimal("80")
            or Decimal(str(invoice.outstanding_amount)) != Decimal("45")):
        raise ValueError("Unexpected customer, original amount, or remaining balance for the synthetic restore invoice.")

    payments = frappe.get_all("Payment Entry", filters={
        "company": company, "party_type": "Customer", "party": invoice.customer, "docstatus": 1,
        "payment_type": "Receive", "reference_no": ["in", [
            "SYNTH-HTTPS-RECEIVABLES-35", "SYNTH-HTTPS-RECEIVABLES-ADVANCE-25",
        ]],
    }, fields=["name", "reference_no", "posting_date"])
    by_ref = {row.reference_no: row for row in payments}
    if len(payments) != 2 or set(by_ref) != {"SYNTH-HTTPS-RECEIVABLES-35", "SYNTH-HTTPS-RECEIVABLES-ADVANCE-25"}:
        raise ValueError("Both exact synthetic payment identities must remain after restore.")
    payment, advance = (by_ref["SYNTH-HTTPS-RECEIVABLES-35"], by_ref["SYNTH-HTTPS-RECEIVABLES-ADVANCE-25"])
    credits = frappe.get_all("Sales Invoice", filters={
        "company": company, "customer": invoice.customer, "docstatus": 1, "is_return": 1,
        "return_against": invoice.name, "update_stock": 0, "update_outstanding_for_self": 1,
    }, fields=["name", "posting_date", "grand_total", "outstanding_amount"])
    if (len(credits) != 1 or Decimal(str(credits[0].grand_total)) != Decimal("-20")
            or Decimal(str(credits[0].outstanding_amount)) != Decimal("-20")):
        raise ValueError("The exact independent unused credit must remain linked to the restore invoice.")
    credit = credits[0]
    if not all(str(row.posting_date) > str(invoice.posting_date) for row in (payment, advance, credit)):
        raise ValueError("The synthetic payment, advance and credit must follow the original invoice date.")

    # Keep the amounts, references, and dates per native voucher rather than netting the customer account.
    expected = {
        ("Sales Invoice", invoice.name, "Sales Invoice", invoice.name): (str(invoice.posting_date), Decimal("80")),
        ("Payment Entry", payment.name, "Sales Invoice", invoice.name): (str(payment.posting_date), Decimal("-35")),
        ("Payment Entry", advance.name, "Payment Entry", advance.name): (str(advance.posting_date), Decimal("-25")),
        ("Sales Invoice", credit.name, "Sales Invoice", credit.name): (str(credit.posting_date), Decimal("-20")),
    }
    journals = frappe.get_all("Journal Entry", filters={
        "company": company, "docstatus": 1, "user_remark": f"Synthetic receivables review only for {invoice.name}",
    }, fields=["name", "posting_date"])
    if len(journals) > 1:
        raise ValueError("The synthetic review journal must not be duplicated.")
    if journals:
        entry = journals[0]
        expected[("Journal Entry", entry.name, "Journal Entry", entry.name)] = (str(entry.posting_date), Decimal("5"))

    ledger = frappe.get_all("Payment Ledger Entry", filters={
        "company": company, "account_type": "Receivable", "party_type": "Customer", "party": invoice.customer,
        "delinked": 0,
    }, fields=["voucher_type", "voucher_no", "against_voucher_type", "against_voucher_no", "posting_date",
               "account", "account_currency", "amount_in_account_currency"])
    actual = {}
    for row in ledger:
        key = (row.voucher_type, row.voucher_no, row.against_voucher_type, row.against_voucher_no)
        if key in actual or row.account_currency != invoice.currency:
            raise ValueError("Duplicate or mixed-currency receivable in the isolated restore fixture.")
        actual[key] = (str(row.posting_date), Decimal(str(row.amount_in_account_currency)))
    if actual != expected:
        raise ValueError("Restored receivable evidence differs in amount, date, or source allocation.")
    return {"invoice": fingerprint_rows(invoices), "ledger": fingerprint_rows(ledger), "preview_disabled": True}


def snapshot(include_receivables=False):
    if not re.fullmatch(f"{FIXTURE_SITE}|{RESTORE_SITE}", frappe.local.site):
        raise ValueError("Restore checks require a disposable site.")
    attachments = {}
    for name, (private, expected) in ATTACHMENTS.items():
        file_id = frappe.db.get_value("File", _attachment_filter(private, expected))
        if not file_id:
            raise ValueError(f"Missing attachment fixture: {name}")
        content = frappe.get_doc("File", file_id).get_content()
        if isinstance(content, str):
            content = content.encode()
        if content != expected:
            raise ValueError(f"Attachment contents differ: {name}")
        attachments[name] = hashlib.sha256(content).hexdigest()

    transfer = frappe.db.get_value("SmartStock Accounting Transfer", TRANSFER_KEY, ["status", "payload"], as_dict=True)
    notification = frappe.db.get_value("SmartStock Notification", NOTIFICATION_KEY, ["status", "recipient", "message"], as_dict=True)
    if not transfer or not notification or transfer.status != "pending" or notification.status != "pending":
        raise ValueError("Missing pending accounting or notification fixture.")
    memberships = frappe.db.count("SmartStock Company Membership")
    if not memberships:
        raise ValueError("The fixture is missing its company memberships.")
    if re.fullmatch(RESTORE_SITE, frappe.local.site) and get_jobs(site=frappe.local.site).get(frappe.local.site):
        raise ValueError("Unexpected background jobs on the restore site.")

    snapshot = {
        "memberships": memberships,
        "companies": frappe.db.count("SmartStock Company"),
        "ledger": frappe.db.count("Stock Ledger Entry"),
        "audit": frappe.db.count("SmartStock Membership Audit"),
        "bin_qty": str(frappe.db.sql("select coalesce(sum(actual_qty), 0) from tabBin")[0][0]),
        "attachments": attachments,
        "transfer": transfer,
        "notification": notification,
        "supplier_evidence": supplier_evidence_snapshot(COMPANY_A),
        "putaway_evidence": putaway_snapshot(),
        "tracked_evidence": tracked_snapshot(),
    }
    if include_receivables is True:
        receivables = _receivables_evidence()
        if receivables is None:
            raise ValueError("Missing required native receivables restore evidence.")
        snapshot["receivable_evidence"] = receivables
    race = putaway_race_snapshot()
    if race is not None:
        snapshot["putaway_race_evidence"] = race
    return snapshot
