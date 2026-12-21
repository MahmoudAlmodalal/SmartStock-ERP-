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
