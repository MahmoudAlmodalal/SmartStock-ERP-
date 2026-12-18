"""Verify one saved native put-away transfer without posting anything."""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

import frappe

from smartstock.access import AccessError
from smartstock.putaway_route import PutAwayRoute


@dataclass(frozen=True)
class PutAwayMovement:
    voucher: str
    child: str
    quantity: int


def _unverified():
    return AccessError("putaway_movement_unverified", 409, "The original stock transfer could not be verified.")


def _equal_quantity(raw, expected):
    try:
        value = Decimal(str(raw))
    except (InvalidOperation, ValueError):
        return False
    return value.is_finite() and value == expected


def _voucher_rows(doctype, filters, fields, for_update):
    if for_update:
        # Match the operation-register locking read. A consistent read could
        # miss a voucher that another transaction committed while we waited.
        return frappe.qb.get_query(
            doctype, filters=filters, fields=fields, for_update=True, ignore_permissions=True, order_by="name",
        ).run(as_dict=True)
    return frappe.get_all(doctype, filters, fields)


def verified_putaway_movement(route: PutAwayRoute, voucher: str, quantity: int, *, for_update=False) -> PutAwayMovement:
    """Read an exact voucher from a verified route and saved company operation.

    The operation register must supply the voucher reference. This check does not
    establish which receipt sourced the goods or search for a voucher by quantity.
    """
    if (not isinstance(route, PutAwayRoute) or not isinstance(voucher, str) or not voucher
        or voucher.strip() != voucher or type(quantity) is not int or quantity < 1
        or not route.incoming_hold or not route.shelf or route.incoming_hold == route.shelf):
        raise _unverified()
    company = route.access.erpnext_company
    item = route.access.product.erpnext_item
    entry = frappe.db.get_value(
        "Stock Entry", {"name": voucher, "company": company},
        ["name", "docstatus", "stock_entry_type", "purpose"], as_dict=True,
        **({"for_update": True} if for_update else {}),
    )
    if (not entry or entry.name != voucher or entry.docstatus != 1 or entry.stock_entry_type != "Material Transfer"
        or entry.purpose != "Material Transfer"):
        raise _unverified()
    lines = _voucher_rows(
        "Stock Entry Detail", {"parent": voucher, "parenttype": "Stock Entry", "parentfield": "items"},
        ["name", "item_code", "s_warehouse", "t_warehouse", "qty", "transfer_qty", "conversion_factor"], for_update,
    )
    if len(lines) != 1:
        raise _unverified()
    line = lines[0]
    if (not line.name or line.item_code != item or line.s_warehouse != route.incoming_hold or line.t_warehouse != route.shelf
        or not _equal_quantity(line.qty, quantity) or not _equal_quantity(line.transfer_qty, quantity)
        or not _equal_quantity(line.conversion_factor, 1)):
        raise _unverified()

    destination = {route.incoming_hold: -quantity, route.shelf: quantity}
    movements = _voucher_rows(
        "Stock Ledger Entry", {"voucher_no": voucher, "voucher_type": "Stock Entry", "is_cancelled": 0},
        ["company", "voucher_detail_no", "item_code", "warehouse", "actual_qty"], for_update,
    )
    for movement in movements:
        units = destination.pop(movement.warehouse, None)
        if (units is None or movement.company != company or movement.voucher_detail_no != line.name
            or movement.item_code != item or not _equal_quantity(movement.actual_qty, units)):
            raise _unverified()
    if destination:
        raise _unverified()
    return PutAwayMovement(voucher, line.name, quantity)
