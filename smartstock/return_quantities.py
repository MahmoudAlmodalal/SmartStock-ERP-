"""Verify delivery and return quantities without allowing a negative balance to disappear."""

from collections import Counter
from decimal import Decimal, InvalidOperation


class ReturnQuantityConflict(ValueError):
    """Posted shipment and return amounts cannot be reconciled."""


def _quantity(value):
    try:
        quantity = Decimal(str(value))
    except InvalidOperation as error:
        raise ReturnQuantityConflict from error
    if not quantity.is_finite():
        raise ReturnQuantityConflict
    return quantity


def remaining_by_item(delivered, returned):
    """Use positive submitted delivery quantities and negative submitted return quantities."""
    counts = Counter()
    for item, value in delivered:
        quantity = _quantity(value)
        if not isinstance(item, str) or not item.strip() or quantity <= 0:
            raise ReturnQuantityConflict
        counts[item] += quantity
    if not counts:
        raise ReturnQuantityConflict
    for item, value in returned:
        quantity = _quantity(value)
        if not isinstance(item, str) or item not in counts or quantity >= 0:
            raise ReturnQuantityConflict
        counts[item] += quantity
        if counts[item] < 0:
            raise ReturnQuantityConflict
    return {item: quantity for item, quantity in counts.items() if quantity > 0}


def remaining_by_delivery_detail(delivered, returned):
    """Keep each native delivery line separate, even if it has the same SKU as another."""
    quantities = {}
    items = {}
    for detail, item, value in delivered:
        quantity = _quantity(value)
        if (not isinstance(detail, str) or not detail.strip() or detail in quantities or
                not isinstance(item, str) or not item.strip() or quantity <= 0):
            raise ReturnQuantityConflict
        quantities[detail] = quantity
        items[detail] = item
    if not quantities:
        raise ReturnQuantityConflict
    for detail, item, value in returned:
        quantity = _quantity(value)
        if not isinstance(detail, str) or detail not in quantities or items[detail] != item or quantity >= 0:
            raise ReturnQuantityConflict
        quantities[detail] += quantity
        if quantities[detail] < 0:
            raise ReturnQuantityConflict
    return {detail: quantity for detail, quantity in quantities.items() if quantity > 0}


def require_identity_totals(remaining, tracked):
    """Do not offer a selection when its available serials or lots cover a different quantity."""
    for item, quantity in remaining.items():
        if item not in tracked:
            continue
        choice = tracked[item]
        if choice["kind"] == "serial":
            if len(choice["serial_numbers"]) != quantity:
                raise ReturnQuantityConflict
        elif choice["kind"] == "batch":
            amounts = [_quantity(value) for value in choice["batches"].values()]
            if any(value <= 0 or value != value.to_integral_value() for value in amounts) or sum(amounts) != quantity:
                raise ReturnQuantityConflict
        else:
            raise ReturnQuantityConflict
