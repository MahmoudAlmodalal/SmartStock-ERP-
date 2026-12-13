"""Pure approval checks for supported repair work, independent of posting."""

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class RepairScope:
    company_id: str
    repair_id: str
    customer_id: str


@dataclass(frozen=True)
class ApprovedPart:
    product_id: str
    quantity: int


@dataclass(frozen=True)
class RepairApproval:
    scope: RepairScope
    parts: tuple[ApprovedPart, ...]
    currency: str
    max_gross: Decimal


def _matches(approval: RepairApproval | None, scope: RepairScope) -> bool:
    return approval is not None and approval.scope == scope and all((
        scope.company_id, scope.repair_id, scope.customer_id,
    ))


def allows_replacement(
    approval: RepairApproval | None,
    scope: RepairScope,
    product_id: str,
    quantity: int,
    already_issued: int,
) -> bool:
    """Check the exact part and the cumulative quantity on this visit."""
    if approval is None or not _matches(approval, scope) or not product_id:
        return False
    if type(quantity) is not int or quantity <= 0 or type(already_issued) is not int or already_issued < 0:
        return False
    matches = [line.quantity for line in approval.parts if line.product_id == product_id]
    # Duplicate approval lines are ambiguous, not an increased allowance.
    return len(matches) == 1 and type(matches[0]) is int and already_issued + quantity <= matches[0]


def allows_charge(
    approval: RepairApproval | None,
    scope: RepairScope,
    currency: str,
    gross_total: Decimal,
) -> bool:
    """Compare the customer-facing total after taxes in the approved currency."""
    if approval is None or not _matches(approval, scope) or not currency or approval.currency != currency:
        return False
    limit = approval.max_gross
    return (
        isinstance(gross_total, Decimal) and gross_total.is_finite() and gross_total > 0
        and isinstance(limit, Decimal) and limit.is_finite() and gross_total <= limit
    )
