import re
from typing import cast

import frappe
from frappe.core.doctype.scheduled_job_type.scheduled_job_type import ScheduledJobType
from frappe.utils.background_jobs import create_job_id, get_job
from rq import get_current_job


@frappe.whitelist(allow_guest=True, methods=["GET"])
def ready() -> str:
    return frappe.local.site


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
