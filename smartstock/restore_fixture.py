"""Synthetic data and assertions for the backup and restore rehearsal."""

import hashlib
import json
import re
from decimal import Decimal

import frappe
from frappe.utils.background_jobs import get_jobs
from frappe.utils.file_manager import get_content_hash, save_file

from smartstock.fixture_data import COMPANY_A
from smartstock.restore_putaway_fixture import putaway_race_snapshot, putaway_snapshot
from smartstock.restore_supplier_evidence import fingerprint_rows, supplier_evidence_snapshot
from smartstock.restore_tracked_fixture import tracked_purchase_order_snapshot, tracked_snapshot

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


def post_browser_supplier_unused_credit(invoice_id, supplier_id):
    """Seed an independent debit note for one exact disposable browser invoice."""
    from erpnext.accounts.doctype.purchase_invoice.purchase_invoice import make_debit_note

    from smartstock.access import public_uuid
    from smartstock.operations_report import _payables_cutoff_rehearsal_enabled
    from smartstock.orders import _as_erpnext
    from smartstock.suppliers import SUPPLIER

    if not re.fullmatch(FIXTURE_SITE, frappe.local.site) or not _payables_cutoff_rehearsal_enabled(COMPANY_A, frappe.local.site):
        raise ValueError("Supplier credit rehearsal requires the enabled disposable fixture site.")
    supplier_id = public_uuid(supplier_id, "supplier_id")
    supplier_name = frappe.db.get_value(SUPPLIER, {"name": supplier_id, "company": COMPANY_A, "active": 1}, "supplier_name")
    company = frappe.db.get_value("SmartStock Company", COMPANY_A, "company")
    mapping = frappe.conf.get("smartstock_supplier_payables", {}).get(COMPANY_A, {}).get("suppliers", {})
    native = mapping.get(supplier_id)
    if (company != "Fixture Company A" or supplier_name != "Restore Check Supplier" or not native
            or not isinstance(invoice_id, str) or not invoice_id):
        raise ValueError("Exact synthetic supplier and original bill are required.")
    original = frappe.get_doc("Purchase Invoice", invoice_id)
    if (original.company != company or original.supplier != native or original.docstatus != 1
            or original.is_return or original.update_stock or original.currency != "EUR"
            or original.bill_no != "RESTORE-NATIVE-LOT-1" or Decimal(str(original.outstanding_amount)) != Decimal("10")
            or not original.posting_date or frappe.db.exists("Purchase Invoice", {"company": company,
               "supplier": native, "is_return": 1, "return_against": invoice_id, "docstatus": 1})):
        raise ValueError("Original fixture bill differs or has already been used for this credit.")
    ledger_types = ("Stock Entry", "Stock Ledger Entry")
    stock_before = tuple(frappe.db.count(kind, {"company": company}) for kind in ledger_types)
    day = str(original.posting_date)
    with _as_erpnext():
        credit = make_debit_note(invoice_id)
        if not credit.items or credit.items[0].qty > -1:
            raise ValueError("One eligible synthetic return unit is required.")
        credit.set("items", [credit.items[0]])
        credit.items[0].qty = -1
        credit.items[0].rate = credit.items[0].price_list_rate = 2
        credit.update({"posting_date": day, "bill_date": day, "bill_no": "RESTORE-UNUSED-CREDIT-2",
                       "due_date": day, "set_posting_time": 1, "update_stock": 0,
                       "update_outstanding_for_self": 1, "ignore_pricing_rule": 1})
        credit.flags.ignore_permissions = True
        credit.insert()
        credit.submit()
    if ((credit.docstatus, credit.update_stock, credit.return_against) != (1, 0, invoice_id)
            or Decimal(str(credit.grand_total)) != Decimal("-2")
            or Decimal(str(frappe.db.get_value("Purchase Invoice", invoice_id, "outstanding_amount"))) != Decimal("10")
            or tuple(frappe.db.count(kind, {"company": company}) for kind in ledger_types) != stock_before):
        raise ValueError("Synthetic credit did not preserve the invoice and stock evidence.")
    frappe.db.commit()
    print("SMARTSTOCK_SUPPLIER_CREDIT " + json.dumps({"credit": credit.name, "invoice": invoice_id}), flush=True)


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


def _supplier_credit_evidence():
    """Verify the exact synthetic purchase bill, credit and payable links."""
    from smartstock.operations_report import PAYABLES_CUTOFF_REHEARSAL_PROFILE

    if frappe.conf.get(PAYABLES_CUTOFF_REHEARSAL_PROFILE):
        raise ValueError("Supplier payables preview must be disabled during backup and restore verification.")
    company = frappe.db.get_value("SmartStock Company", COMPANY_A, "company")
    if company != "Fixture Company A":
        raise ValueError("Supplier credit restore requires the exact synthetic fixture company.")
    invoices = frappe.get_all("Purchase Invoice", filters={
        "company": company, "currency": "EUR", "docstatus": 1, "update_stock": 0,
        "bill_no": ["in", ["RESTORE-NATIVE-LOT-1", "RESTORE-UNUSED-CREDIT-2"]],
    }, fields=["name", "supplier", "currency", "credit_to", "posting_date", "bill_no", "is_return", "return_against",
               "update_outstanding_for_self", "grand_total", "outstanding_amount"])
    by_ref = {row.bill_no: row for row in invoices}
    if len(invoices) != 2 or set(by_ref) != {"RESTORE-NATIVE-LOT-1", "RESTORE-UNUSED-CREDIT-2"}:
        raise ValueError("Missing exact synthetic supplier bill or independent credit.")
    bill, credit = by_ref["RESTORE-NATIVE-LOT-1"], by_ref["RESTORE-UNUSED-CREDIT-2"]
    vendor = frappe.db.get_value("Supplier", bill.supplier, "supplier_name")
    if (vendor != "SmartStock restore rehearsal native supplier" or not bill.credit_to or bill.is_return
            or not credit.is_return or not credit.update_outstanding_for_self or credit.return_against != bill.name
            or (credit.supplier, credit.credit_to, credit.posting_date) != (bill.supplier, bill.credit_to, bill.posting_date)
            or tuple(Decimal(str(value)) for value in (bill.grand_total, bill.outstanding_amount,
                                                       credit.grand_total, credit.outstanding_amount))
            != (Decimal("10"), Decimal("10"), Decimal("-2"), Decimal("-2"))):
        raise ValueError("Supplier credit does not preserve the exact original outstanding, date and scope.")

    ledger = frappe.get_all("Payment Ledger Entry", filters={
        "company": company, "party_type": "Supplier", "party": bill.supplier, "delinked": 0,
        "voucher_type": "Purchase Invoice", "voucher_no": ["in", [bill.name, credit.name]],
    }, fields=["voucher_type", "voucher_no", "against_voucher_type", "against_voucher_no", "posting_date",
               "account", "account_currency", "amount_in_account_currency"])
    balances = {}
    for row in ledger:
        if (row.against_voucher_type != "Purchase Invoice" or row.against_voucher_no != row.voucher_no
                or row.posting_date != bill.posting_date or row.account != bill.credit_to or row.account_currency != "EUR"):
            raise ValueError("Supplier credit ledger must point to its exact own voucher and date.")
        balances[row.voucher_no] = balances.get(row.voucher_no, Decimal(0)) + Decimal(str(row.amount_in_account_currency))
    if (set(balances) != {bill.name, credit.name} or abs(balances[bill.name]) != Decimal("10")
            or abs(balances[credit.name]) != Decimal("2") or balances[bill.name] * balances[credit.name] >= 0):
        raise ValueError("The original supplier payable and independent credit amounts do not match.")
    return {"invoices": fingerprint_rows(invoices), "ledger": fingerprint_rows(ledger), "preview_disabled": True}


def verify_profitability_preview_disabled():
    """Check merged site settings without loading or printing any ledger claims."""
    if not re.fullmatch(f"{FIXTURE_SITE}|{RESTORE_SITE}", frappe.local.site):
        raise ValueError("Restore checks require a disposable site.")
    from smartstock.operations_report import ORDER_COST_SCOPE_REHEARSAL_PROFILE, ORDER_PROFITABILITY_REHEARSAL_PROFILE

    if any(key in frappe.conf for key in (ORDER_COST_SCOPE_REHEARSAL_PROFILE, ORDER_PROFITABILITY_REHEARSAL_PROFILE)):
        raise ValueError("Remove both profitability rehearsal settings before verifying backup and restore.")


def snapshot(include_receivables=False, include_supplier_credit=False):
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
        "tracked_purchase_order_evidence": tracked_purchase_order_snapshot(),
    }
    if include_receivables is True:
        receivables = _receivables_evidence()
        if receivables is None:
            raise ValueError("Missing required native receivables restore evidence.")
        snapshot["receivable_evidence"] = receivables
    if include_supplier_credit is True:
        snapshot["supplier_credit_evidence"] = _supplier_credit_evidence()
    race = putaway_race_snapshot()
    if race is not None:
        snapshot["putaway_race_evidence"] = race
    return snapshot
