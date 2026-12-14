"""Precisely scoped movement guard for ordinary-stock count rehearsals."""

import frappe
from frappe.utils import get_datetime

from smartstock.access import AccessError
from smartstock import blind_count_lease as lease
from smartstock.blind_count_baseline import baseline_has_successor
from smartstock.blind_count_discrepancies import ATTEMPT, require_no_open_discrepancy


def require_stock_scope_clear(company_id: str, location_id: str, product_id: str) -> None:
    """Check the exact scope while the caller holds the rehearsal company lock."""
    require_no_open_discrepancy(company_id, location_id, product_id)
    saved = frappe.db.get_value(
        lease.LEASE, {"scope_key": f"{company_id}:{location_id}:{product_id}"},
        ["baseline", "last_activity"], as_dict=True, for_update=True,
    )
    if not saved:
        return
    if frappe.db.exists(ATTEMPT, {"company": company_id, "baseline": saved.baseline, "phase": "first"}):
        return
    if baseline_has_successor(company_id, saved.baseline):
        return
    if lease.lease_state(get_datetime(saved.last_activity), lease._utc_now()) != "expired":
        raise AccessError("count_lease_busy", 409, "A blind count is active for this shelf and product. No stock movement was posted.")
