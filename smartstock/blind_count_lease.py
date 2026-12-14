"""Ephemeral counter ownership for an unsubmitted rehearsal count.

This coordinates rehearsal counters only. It is not a stock movement lock.
A discrepancy is separate persistent evidence; the lease clock cannot clear it.
"""

import json
from datetime import UTC, datetime, timedelta
from typing import Literal

import frappe
from frappe.utils import get_datetime

from smartstock.access import AccessError, public_uuid
from smartstock.blind_count_baseline import BASELINE, _snapshot, baseline_has_successor
from smartstock.blind_count_capture import _assigned_shelf, _rehearsal_access
from smartstock.blind_count_discrepancies import ATTEMPT, require_no_open_discrepancy

LEASE = "SmartStock Blind Count Lease"
WARN_AFTER = timedelta(minutes=10)
EXPIRE_AFTER = timedelta(minutes=15)


def _utc_now():
    # Internal lease timestamps are stored as timezone-independent UTC wall time.
    return datetime.now(UTC).replace(tzinfo=None)


def lease_state(last_activity: datetime, now: datetime) -> Literal["active", "idle_warning", "expired"]:
    idle = now - last_activity
    if idle < timedelta(0):
        raise AccessError("count_lease_clock", 409, "Count timing could not be verified. Try again.")
    if idle >= EXPIRE_AFTER:
        return "expired"
    return "idle_warning" if idle >= WARN_AFTER else "active"


def _load_owned_baseline(company_id, baseline_id):
    access = _rehearsal_access(public_uuid(company_id, "company_id"))
    baseline_id = public_uuid(baseline_id, "baseline_id")
    baseline = frappe.db.get_value(
        BASELINE, {"name": baseline_id, "company": access.company_id, "opened_by": access.actor},
        ["name", "product", "location", "snapshot_json", "investigation_root"], as_dict=True, for_update=True,
    )
    if not baseline:
        raise AccessError("permission_denied", 403, "This count baseline is not available to the signed-in counter.")
    shelf = _assigned_shelf(access, baseline.location)
    return access, baseline, shelf


def _lease_key(access, baseline):
    return f"{access.company_id}:{baseline.location}:{baseline.product}"


def _first_submitted(company_id, baseline_id):
    return frappe.db.exists(ATTEMPT, {"company": company_id, "baseline": baseline_id, "phase": "first"})


def quantity_count_lease_status(company_id: str, baseline_id: str) -> dict:
    """Read the caller's lease state without extending it or exposing another counter."""
    access, baseline, _shelf = _load_owned_baseline(company_id, baseline_id)
    if baseline_has_successor(access.company_id, baseline.name) or _first_submitted(access.company_id, baseline.name):
        return {"state": "closed"}
    saved = frappe.db.get_value(
        LEASE, {"scope_key": _lease_key(access, baseline), "baseline": baseline.name, "counter": access.actor},
        "last_activity",
    )
    return {"state": lease_state(get_datetime(saved), _utc_now()) if saved else "not_acquired"}


def refresh_quantity_count_lease(company_id: str, baseline_id: str) -> dict:
    """Acquire or refresh after checking the private baseline; never force takeover."""
    access, baseline, shelf = _load_owned_baseline(company_id, baseline_id)
    if baseline_has_successor(access.company_id, baseline.name) or _first_submitted(access.company_id, baseline.name):
        raise AccessError("count_lease_closed", 409, "This first count is no longer editable.")
    require_no_open_discrepancy(access.company_id, baseline.location, baseline.product,
                                investigation_root=baseline.investigation_root or None)
    scope = _lease_key(access, baseline)
    saved = frappe.db.get_value(
        LEASE, {"scope_key": scope}, ["name", "baseline", "counter", "last_activity"],
        as_dict=True, for_update=True,
    )
    now = _utc_now()
    if (saved and (saved.baseline, saved.counter) != (baseline.name, access.actor)
        and lease_state(get_datetime(saved.last_activity), now) != "expired"
        and not _first_submitted(access.company_id, saved.baseline)
        and not baseline_has_successor(access.company_id, saved.baseline)):
        raise AccessError("count_lease_busy", 409, "Another count is in progress for this shelf and product.")
    if json.loads(baseline.snapshot_json) != _snapshot(access, shelf, baseline.product):
        raise AccessError("count_baseline_changed", 409, "Stock changed. This baseline must not be used to resume the count.")
    values = {"baseline": baseline.name, "counter": access.actor, "last_activity": now}
    if saved:
        frappe.db.set_value(LEASE, saved.name, values)
    else:
        frappe.get_doc({"doctype": LEASE, "scope_key": scope, **values}).insert(ignore_permissions=True)
    return {"state": "active"}


def require_owned_active_lease(access, baseline_id: str, location: str, product: str, *, required: bool) -> None:
    """Workspace submissions require a live lease; internal captures respect any existing lease."""
    scope = f"{access.company_id}:{location}:{product}"
    saved = frappe.db.get_value(
        LEASE, {"scope_key": scope}, ["baseline", "counter", "last_activity"], as_dict=True, for_update=True,
    )
    if not saved or _first_submitted(access.company_id, saved.baseline) or baseline_has_successor(access.company_id, saved.baseline):
        if required:
            raise AccessError("count_lease_required", 409, "Revalidate the count before submitting without an active lease.")
        return
    if lease_state(get_datetime(saved.last_activity), _utc_now()) == "expired":
        raise AccessError("count_lease_expired", 409, "Revalidate the count before submitting after an idle lease expired.")
    if (saved.baseline, saved.counter) != (baseline_id, access.actor):
        raise AccessError("count_lease_busy", 409, "Another count is in progress for this shelf and product.")
