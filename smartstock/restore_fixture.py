"""Synthetic data and assertions for the backup and restore rehearsal."""

import hashlib
import re

import frappe
from frappe.utils.background_jobs import get_jobs
from frappe.utils.file_manager import get_content_hash, save_file

from smartstock.fixture_data import COMPANY_A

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

    return {
        "memberships": memberships,
        "companies": frappe.db.count("SmartStock Company"),
        "ledger": frappe.db.count("Stock Ledger Entry"),
        "audit": frappe.db.count("SmartStock Membership Audit"),
        "bin_qty": str(frappe.db.sql("select coalesce(sum(actual_qty), 0) from tabBin")[0][0]),
        "attachments": attachments,
        "transfer": transfer,
        "notification": notification,
    }
