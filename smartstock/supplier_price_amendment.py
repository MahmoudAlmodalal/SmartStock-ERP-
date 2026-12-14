"""Offline decision rules for repricing only the verified outstanding units.

Callers must establish company scope, order authorization, and actor identities
from the server. This module neither persists decisions nor prices a receipt.
"""

from dataclasses import dataclass
from decimal import Decimal


class AmendmentError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class OpenPrice:
    order_line_id: str
    revision: int
    currency: str
    open_units: int
    unit_rate: Decimal


@dataclass(frozen=True)
class PriceProposal:
    expected: OpenPrice
    new_unit_rate: Decimal
    proposed_by: str
    reason: str


@dataclass(frozen=True)
class ApprovedPrice:
    original: OpenPrice
    amended: OpenPrice
    proposed_by: str
    approved_by: str
    reason: str


def _positive_rate(value: object) -> bool:
    if not isinstance(value, Decimal) or not value.is_finite() or not 0 < value < 1_000_000_000:
        return False
    return value == value.quantize(Decimal("0.0001"))


def _actor(value: object) -> bool:
    return isinstance(value, str) and 1 <= len(value) <= 140 and value == value.strip()


def approve_outstanding_price(current: OpenPrice, proposal: PriceProposal, *, reviewer: str) -> ApprovedPrice:
    """Return auditable before/after values, without touching earlier lots or bills."""
    for evidence in (current, proposal.expected):
        if (not _actor(evidence.order_line_id) or type(evidence.revision) is not int or evidence.revision < 1
            or type(evidence.open_units) is not int or evidence.open_units < 0
            or not isinstance(evidence.currency, str) or len(evidence.currency) != 3
            or not evidence.currency.isascii() or not evidence.currency.isalpha() or not evidence.currency.isupper()
            or not _positive_rate(evidence.unit_rate)):
            raise AmendmentError("invalid_agreement", "Verify the current pricing revision, currency and open units.")
    if not _actor(reviewer) or not _actor(proposal.proposed_by) or reviewer.casefold() == proposal.proposed_by.casefold():
        raise AmendmentError("independent_approval_required", "A different authorized person must approve the price.")
    if current != proposal.expected:
        raise AmendmentError("stale_price_proposal", "The open quantity or approved price changed; review a new proposal.")
    if not current.open_units:
        raise AmendmentError("no_open_units", "A price change cannot reprice received units.")
    if not isinstance(proposal.reason, str) or not 1 <= len(proposal.reason.strip()) <= 280:
        raise AmendmentError("price_reason_required", "Record why the open units need a new price.")
    if not _positive_rate(proposal.new_unit_rate) or proposal.new_unit_rate == current.unit_rate:
        raise AmendmentError("invalid_new_price", "Enter a different, positive decimal price without rounding.")
    return ApprovedPrice(
        original=current,
        amended=OpenPrice(current.order_line_id, current.revision + 1, current.currency, current.open_units, proposal.new_unit_rate),
        proposed_by=proposal.proposed_by, approved_by=reviewer, reason=proposal.reason.strip(),
    )
