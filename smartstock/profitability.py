"""Read-only order margin arithmetic over independently verified source totals."""

import re
from decimal import Decimal, ROUND_HALF_UP, localcontext

_MONEY = re.compile(r"(?:0|[1-9][0-9]{0,23})(?:\.[0-9]{1,8})?")
_COST_FIELDS = ("shipped_cogs", "returned_cogs", "outbound_carrier", "return_carrier", "carrier_credits")


def _amount(value):
    if not isinstance(value, str) or _MONEY.fullmatch(value) is None:
        raise ValueError("Provide a nonnegative fixed-point amount in the selected currency.")
    return Decimal(value)


def _percentage(profit, revenue):
    if profit is None or revenue <= 0:
        return None
    return (profit * 100 / revenue).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def order_profitability(
    currency, *, billed_goods, billed_freight, issued_credits, shipped_cogs=None, returned_cogs=None,
    outbound_carrier=None, return_carrier=None, carrier_credits=None,
):
    """Compute one order's single-currency margin without touching its ledger.

    Goods are after sale discounts and all revenue values exclude tax.
    Inputs are already scoped and reconciled by the caller; this is not that
    reconciliation. Only the posted COGS is counted, including capitalized
    inbound freight once. Pass an explicit zero after verifying there was no
    cost, return or carrier credit; None means the evidence is missing.
    """
    if not isinstance(currency, str) or re.fullmatch(r"[A-Z]{3}", currency) is None:
        raise ValueError("One three-letter currency is required.")
    values = {field: None if value is None else _amount(value) for field, value in zip(
        _COST_FIELDS, (shipped_cogs, returned_cogs, outbound_carrier, return_carrier, carrier_credits), strict=True,
    )}
    missing = tuple(field for field in _COST_FIELDS if values[field] is None)
    shipped, returned, outbound, returns, carrier_offset = values.values()
    with localcontext() as ctx:
        ctx.prec = 80
        revenue = _amount(billed_goods) + _amount(billed_freight) - _amount(issued_credits)
        cogs = None if shipped is None or returned is None else shipped - returned
        freight = None if outbound is None or returns is None or carrier_offset is None else outbound + returns - carrier_offset
        gross = None if cogs is None else revenue - cogs
        contribution = None if gross is None or freight is None else gross - freight
        return {
            "currency": currency, "net_revenue": revenue, "net_cogs": cogs, "net_carrier_cost": freight,
            "gross_profit": gross, "gross_profit_pct": _percentage(gross, revenue),
            "contribution_after_freight": contribution, "contribution_pct": _percentage(contribution, revenue),
            "provisional": bool(missing), "missing_cost_evidence": missing,
        }
