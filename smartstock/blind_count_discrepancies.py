"""Keep rehearsal count cases separate from inventory availability controls."""

import frappe

from smartstock.access import AccessError


def require_no_open_discrepancy(company_id: str, location_id: str, product_id: str) -> None:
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
        limit 1 for update
        """,
        (company_id, location_id, product_id),
    )
    if pending:
        raise AccessError("count_discrepancy_pending", 409, "This shelf and product already have an unresolved count discrepancy.")
