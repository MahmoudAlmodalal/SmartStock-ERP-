"""Offline allocation of approved eligible costs to verified receipt lines.

Amounts use a single currency's minor unit. This does not approve expenses,
create a landed-cost voucher, or change ERPNext inventory or payables.
"""

from dataclasses import dataclass
from fractions import Fraction


@dataclass(frozen=True)
class LandedCostLot:
    receipt_line_id: str
    units: int
    goods_minor: int


@dataclass(frozen=True)
class LandedCostCharge:
    source_line_id: str
    kind: str
    amount_minor: int


@dataclass(frozen=True)
class LotCost:
    receipt_line_id: str
    goods_minor: int
    allocated_minor: int

    @property
    def inventory_minor(self) -> int:
        return self.goods_minor + self.allocated_minor


def landed_cost_route(source_type, *, submitted, same_company, purpose=None, updates_stock=None) -> str:
    """Conservative route triage for pinned ERPNext v16.62.0, never a posting approval."""
    if not isinstance(source_type, str) or source_type not in {"Purchase Receipt", "Subcontracting Receipt", "Stock Entry", "Purchase Invoice"}:
        return "unsupported_document"
    if submitted is not True or same_company is not True:
        return "unverified_document"
    if source_type == "Stock Entry":
        if not isinstance(purpose, str) or not purpose:
            return "unverified_document"
        if purpose not in {"Manufacture", "Repack"}:
            return "requires_native_purchase_receipt_route"
    if source_type == "Purchase Invoice":
        if updates_stock is False:
            return "requires_native_purchase_receipt_route"
        if updates_stock is not True:
            return "unverified_document"
    return "candidate_needs_native_validation"


def eligible_cost_minor(charges: list[LandedCostCharge]) -> int:
    """Sum distinct, preclassified expense lines; never capitalize recoverable tax."""
    eligible = {"freight", "customs", "eligible_other"}
    seen = set()
    total = 0
    for charge in charges:
        key = charge.source_line_id
        if not isinstance(key, str) or not key or key != key.strip() or len(key) > 140 or key in seen:
            raise ValueError("Each exact source charge line may occur only once.")
        if type(charge.amount_minor) is not int or charge.amount_minor < 0:
            raise ValueError("Supply nonnegative charge amounts in minor units.")
        if not isinstance(charge.kind, str):
            raise ValueError("Unclassified charges cannot be allocated to inventory.")
        if charge.kind in eligible:
            total += charge.amount_minor
        elif charge.kind != "recoverable_tax":
            raise ValueError("Unclassified charges cannot be allocated to inventory.")
        seen.add(key)
    return total


def allocate_landed_cost(
    lots: list[LandedCostLot],
    eligible_minor: int,
    *,
    basis: str,
    explicit: dict[str, int] | None = None,
) -> tuple[LotCost, ...]:
    """Reconcile the exact amount; resolve residual cents by remainder then stable ID.

    Only pass verified goods values and the eligible portion of the expense.
    Recoverable taxes must be excluded before calling this calculator.
    """
    if type(eligible_minor) is not int or eligible_minor < 0 or not lots:
        raise ValueError("Use a nonnegative cost in minor units and at least one posted lot.")
    ordered = {}
    for lot in lots:
        key = lot.receipt_line_id
        if not isinstance(key, str) or not key or key != key.strip() or len(key) > 140 or key in ordered:
            raise ValueError("Each exact posted lot may occur only once.")
        if type(lot.units) is not int or lot.units <= 0 or type(lot.goods_minor) is not int or lot.goods_minor < 0:
            raise ValueError("Supply positive whole units and nonnegative goods values in minor units.")
        ordered[key] = lot

    if basis == "explicit":
        if not isinstance(explicit, dict) or set(explicit) != set(ordered):
            raise ValueError("Supply an explicit cost for every posted lot and no others.")
        if any(type(value) is not int or value < 0 for value in explicit.values()) or sum(explicit.values()) != eligible_minor:
            raise ValueError("Explicit lot costs must sum to the eligible expense.")
        allocated = explicit.copy()
    else:
        if basis not in {"quantity", "value"} or explicit is not None:
            raise ValueError("Select quantity, value, or a complete explicit allocation.")
        weights = {key: lot.units if basis == "quantity" else lot.goods_minor for key, lot in ordered.items()}
        denominator = sum(weights.values())
        if not denominator and eligible_minor:
            raise ValueError("A value-based cost requires a positive goods value.")
        exact = {key: Fraction(eligible_minor * weight, denominator or 1) for key, weight in weights.items()}
        allocated = {key: int(share) for key, share in exact.items()}
        remaining = eligible_minor - sum(allocated.values())
        rank = sorted(exact, key=lambda key: (allocated[key] - exact[key], key))
        for key in rank[:remaining]:
            allocated[key] += 1

    return tuple(LotCost(key, ordered[key].goods_minor, allocated[key]) for key in sorted(ordered))
