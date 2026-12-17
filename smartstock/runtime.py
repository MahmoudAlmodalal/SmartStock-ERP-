import re
import time
from typing import cast

import frappe
from frappe.core.doctype.scheduled_job_type.scheduled_job_type import ScheduledJobType
from frappe.utils.background_jobs import create_job_id, get_job
from rq import get_current_job


@frappe.whitelist(allow_guest=True, methods=["GET"])
def ready() -> str:
    return frappe.local.site


def _check_database(expected_site: str) -> None:
    if frappe.local.site != expected_site or frappe.db.sql("SELECT 1")[0][0] != 1:
        raise RuntimeError("Database probe failed for the selected site")


def verify_dependencies() -> dict[str, bool]:
    """Bench only. Exercise each configured queue without touching business records."""
    site = frappe.local.site
    _check_database(site)
    deadline = time.monotonic() + 30
    jobs = {
        queue: frappe.enqueue(_check_database, queue=queue, timeout=15, expected_site=site)
        for queue in ("short", "default", "long")
    }
    for queue, job in jobs.items():
        while True:
            status = job.get_status(refresh=True)
            if status == "finished":
                break
            if status in {"failed", "stopped", "canceled"}:
                raise RuntimeError(f"Worker probe failed on the {queue} queue")
            if time.monotonic() >= deadline:
                raise RuntimeError(f"Worker probe timed out on the {queue} queue")
            time.sleep(0.5)
    return {"database": True, **dict.fromkeys(jobs, True)}


PROBE_METHOD = "smartstock.runtime.complete_probe"


def request_probe() -> str:
    """Register a due job for the scheduler on a fresh disposable smoke site."""
    if not re.fullmatch(r"smoke-[a-f0-9]{32}\.smartstock\.localhost", frappe.local.site):
        raise ValueError("The worker probe requires a disposable smoke site")
    scheduled = frappe.new_doc(
        "Scheduled Job Type",
        method=PROBE_METHOD,
        frequency="Cron",
        cron_format="* * * * *",
    ).insert()
    return create_job_id(cast(ScheduledJobType, scheduled).rq_job_id)


def complete_probe() -> None:
    """Store the worker's observation on the RQ job that executed it."""
    job = get_current_job()
    if job is None:
        raise RuntimeError("The scheduled probe must run in an RQ worker")
    frappe.db.set_value("Scheduled Job Type", {"method": PROBE_METHOD}, "stopped", 1)
    job.meta["smartstock_probe"] = {"site": frappe.local.site, "job_id": job.id, "result": "complete"}
    job.save_meta()


def read_probe() -> dict | None:
    scheduled = frappe.get_last_doc("Scheduled Job Type", filters={"method": PROBE_METHOD})
    job = get_job(scheduled.rq_job_id)
    if job and job.is_finished:
        return job.meta.get("smartstock_probe")
    return None
