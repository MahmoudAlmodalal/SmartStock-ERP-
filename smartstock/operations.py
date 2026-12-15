"""Queue a daily reminder for each active operations alert on a configured site."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

import frappe
from frappe.utils import add_to_date, get_site_path, now_datetime
from frappe.utils.background_jobs import get_queue_args, get_queues

from smartstock.access import COMPANY
from smartstock.datev import BATCH
from smartstock.invoice import TRANSFER
from smartstock.notifications import NOTIFICATION, queue_message


def _late_queue(now, minutes):
    cutoff = (now - timedelta(minutes=minutes)).replace(tzinfo=None)
    for queue in get_queues():
        for job in queue.jobs:
            queued_at = job.enqueued_at
            if not queued_at or get_queue_args(job).get("site") != frappe.local.site:
                continue
            utc = queued_at.astimezone(timezone.utc).replace(tzinfo=None) if queued_at.tzinfo else queued_at
            if utc <= cutoff:
                return True
    return False


def scan():
    if frappe.conf.get("smartstock_migration_target"):
        return {"queued": 0}
    settings = frappe.conf.get("smartstock_operations_email")
    if not settings or not frappe.conf.get("smartstock_notification_channel"):
        return {"queued": 0}
    company, recipient = settings["company_id"], settings["recipient"]
    frappe.utils.validate_email_address(recipient, throw=True)
    if not frappe.db.get_value(COMPANY, {"name": company, "active": 1}, "name", for_update=True):
        return {"queued": 0}
    now = datetime.now(timezone.utc)
    backup_hours = settings.get("backup_max_hours", 24)
    backup_cutoff = (now - timedelta(hours=backup_hours)).timestamp()
    backups = Path(get_site_path("private", "backups")).glob("*-database.sql.gz")
    backups_current = any(path.is_file() and path.stat().st_mtime >= backup_cutoff for path in backups)
    accounting_cutoff = add_to_date(now_datetime(), minutes=-15)
    waiting = frappe.db.exists(TRANSFER, {"company": company, "status": ["in", ["pending", "in_flight"]], "modified": ["<", accounting_cutoff]})
    from smartstock.exports import BATCH as GENERIC_BATCH
    review = frappe.db.exists(TRANSFER, {"company": company, "status": "needs_reconciliation"})
    for table in (BATCH, GENERIC_BATCH):
        waiting = waiting or frappe.db.exists(table, {"company": company, "status": "prepared", "modified": ["<", add_to_date(now_datetime(), hours=-48)]})
        review = review or frappe.db.exists(table, {"company": company, "status": "rejected"})
    notification_review = frappe.db.exists(NOTIFICATION, {"company": company, "status": "needs_check"})
    alerts = {
        "backup_stale": (not backups_current, "The latest local database backup is missing or old."),
        "queue_delayed": (_late_queue(now, settings.get("queue_max_minutes", 10)), "A background job on this site is past its queue age limit."),
        "accounting_review": (waiting or review, "Accounting has transfers or export batches awaiting review."),
        "notification_review": (notification_review, "A notification needs review before retrying delivery."),
    }
    total = 0
    for event, (active, message) in alerts.items():
        if active and queue_message(company, event, f"{company}:{event}:{now.date()}", recipient, message):
            total += 1
    return {"queued": total}
