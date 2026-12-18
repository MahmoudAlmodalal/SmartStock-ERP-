"""Synthetic data and assertions for the backup and restore rehearsal."""

import hashlib
import re

import frappe
from frappe.utils.background_jobs import get_jobs
from frappe.utils.file_manager import get_content_hash, save_file

from smartstock.fixture_data import COMPANY_A
from smartstock.restore_putaway_fixture import putaway_race_snapshot, putaway_snapshot
from smartstock.restore_supplier_evidence import supplier_evidence_snapshot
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


def snapshot():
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
    race = putaway_race_snapshot()
    if race is not None:
        snapshot["putaway_race_evidence"] = race
    return snapshot
