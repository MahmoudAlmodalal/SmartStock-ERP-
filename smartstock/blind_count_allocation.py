"""Exclude only the affected shelf/product pairs from new rehearsal reservations."""

from smartstock.access import AccessError
from smartstock.blind_count_receipt_guard import require_stock_scope_clear


def available_reservation_shelves(company_id: str, product_id: str, shelves: dict) -> dict:
    """Caller holds the company lock. Preserve native reservation and stock balances."""
    eligible = {}
    for warehouse, shelf in sorted(shelves.items()):
        try:
            require_stock_scope_clear(company_id, shelf["location_id"], product_id)
        except AccessError as error:
            if error.code not in {"count_lease_busy", "count_discrepancy_pending"}:
                raise
        else:
            eligible[warehouse] = shelf
    return eligible
