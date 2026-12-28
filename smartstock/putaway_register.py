"""Private, read-only lookup for committed put-away rehearsal records."""

import frappe

from smartstock.access import AccessError, public_uuid
from smartstock.putaway_movement import verified_putaway_movement
from smartstock.putaway_route import PutAwayRoute

DOCTYPE = "SmartStock Putaway Rehearsal Record"
FIELDS = ("company", "operation_ref", "operation_key", "product", "warehouse", "location", "incoming_hold", "shelf",
          "source_receipt", "source_detail", "quantity", "stock_entry", "stock_entry_detail")


def operation_key(company, reference):
    company = public_uuid(company, "company_id")
    reference = public_uuid(reference, "operation_reference")
    return f"{company}:{reference}"


def recover_registered_putaway(route: PutAwayRoute, reference, receipt: str, receipt_detail: str, quantity: int, *, for_update=False, doctype=DOCTYPE):
    """Never post; None means this key is absent, not approval to create a move."""
    if (not isinstance(route, PutAwayRoute) or not isinstance(receipt, str) or not receipt
        or not isinstance(receipt_detail, str) or not receipt_detail or type(quantity) is not int or quantity < 1):
        raise AccessError("putaway_movement_unverified", 409, "The original stock transfer could not be verified.")
    key = operation_key(route.access.company_id, reference)
    normalized_reference = key.split(":", 1)[1]
    lock = {"for_update": True} if for_update else {}
    row = frappe.db.get_value(doctype, {"company": route.access.company_id, "operation_key": key}, list(FIELDS), as_dict=True, **lock)
    if not row:
        return None
    exact = (
        row.company == route.access.company_id and row.operation_ref == normalized_reference and row.operation_key == key
        and row.product == route.access.product.product_id and row.warehouse == route.access.warehouse_id
        and row.location == route.location_id and row.incoming_hold == route.incoming_hold and row.shelf == route.shelf
        and row.source_receipt == receipt and row.source_detail == receipt_detail and row.quantity == quantity
    )
    if not exact:
        raise AccessError("idempotency_conflict", 409, "This operation reference belongs to a different put-away.")
    move = verified_putaway_movement(route, row.stock_entry, quantity, **lock)
    if move.child != row.stock_entry_detail:
        raise AccessError("putaway_movement_unverified", 409, "The original stock transfer could not be verified.")
    return move
