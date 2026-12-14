"""Keep rehearsal count cases separate from inventory availability controls."""

import frappe

from smartstock.access import AccessError

ATTEMPT = "SmartStock Blind Count Attempt"


def rehearsal_movement_guard_enabled(company_id: str, policy: str) -> bool:
    conf = getattr(frappe, "conf", {})
    profiles = conf.get(policy)
    if not isinstance(profiles, dict) or profiles.get(company_id) is not True:
        return False
    rehearsal = conf.get("smartstock_blind_count_rehearsal")
    if not isinstance(rehearsal, dict) or rehearsal.get(company_id) is not True:
        raise AccessError("count_guard_configuration", 409, "The movement guard needs an enabled count rehearsal profile.")
    return True


def require_no_open_discrepancy(company_id: str, location_id: str, product_id: str, *, investigation_root=None) -> None:
    """Prevent a parallel count from obscuring a submitted discrepancy.

    The caller holds the company rehearsal transaction lock. An unmatched
    first count remains open through recount and investigation. There is no
    release path in this slice, and stock operations do not consult this gate.
    """
    pending = frappe.db.sql(
        """
        select a.name from `tabSmartStock Blind Count Attempt` as a
        inner join `tabSmartStock Blind Count Baseline` as b
          on b.name = a.baseline and b.company = a.company
        where b.company = %s and b.location = %s and b.product = %s
          and a.phase = 'first' and a.review_state = 'recount_required'
          and (%s is null or coalesce(nullif(b.investigation_root, ''), b.name) <> %s)
        limit 1 for update
        """,
        (company_id, location_id, product_id, investigation_root, investigation_root),
    )
    if pending:
        raise AccessError("count_discrepancy_pending", 409, "This shelf and product already have an unresolved count discrepancy.")
