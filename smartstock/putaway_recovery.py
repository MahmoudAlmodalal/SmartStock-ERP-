"""Offline decision for moving whole untracked units out of incoming hold.

No caller may treat a decision as permission to transfer stock. A write path
must authorize warehouse access, verify native vouchers and make reference
lookup, balance revalidation and posting atomic.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class PutAwayIntent:
    company: str
    reference: str
    receipt: str
    receipt_line: str
    item: str
    hold: str
    shelf: str
    quantity: int


@dataclass(frozen=True)
class PutAwayHistory:
    intent: PutAwayIntent
    voucher: str | None  # None means the prior submission is unresolved.


@dataclass(frozen=True)
class PutAwayReview:
    state: str
    voucher: str | None = None


def _identity(value):
    return isinstance(value, str) and 0 < len(value) <= 140 and value.strip() == value and value.isprintable()


def _valid(intent):
    return (isinstance(intent, PutAwayIntent)
            and all(_identity(getattr(intent, k)) for k in (
                "company", "reference", "receipt", "receipt_line", "item", "hold", "shelf",
            ))
            and intent.hold != intent.shelf and type(intent.quantity) is int and intent.quantity > 0)


def review_putaway(intent, history, *, accepted_quantity, verified_history, verified_route):
    """Use an already scoped, complete register and verified original accepted quantity."""
    if not _valid(intent) or type(accepted_quantity) is not int or accepted_quantity < 1:
        raise ValueError("Use one exact receipt line and a positive whole quantity.")
    if verified_route is not True:
        return PutAwayReview("route_unverified")
    if verified_history is not True or not isinstance(history, (list, tuple)):
        return PutAwayReview("history_unverified")

    seen_refs, seen_vouchers, related = set(), set(), []
    existing = None
    for row in history:
        if not isinstance(row, PutAwayHistory) or not _valid(row.intent):
            return PutAwayReview("history_unverified")
        old = row.intent
        if old.company != intent.company:
            continue
        if old.reference in seen_refs or (row.voucher is not None and (
            not _identity(row.voucher) or row.voucher in seen_vouchers
        )):
            return PutAwayReview("history_unverified")
        seen_refs.add(old.reference)
        if row.voucher is not None:
            seen_vouchers.add(row.voucher)
        if old.reference == intent.reference:
            if old != intent:
                return PutAwayReview("reference_conflict")
            existing = row
        if (old.receipt, old.receipt_line) == (intent.receipt, intent.receipt_line):
            if (old.item, old.hold) != (intent.item, intent.hold):
                return PutAwayReview("history_unverified")
            related.append(row)

    committed = sum(row.intent.quantity for row in related if row.voucher is not None)
    if committed > accepted_quantity:
        return PutAwayReview("history_unverified")
    if existing:
        if existing.voucher is not None:
            return PutAwayReview("already_posted", existing.voucher)
        return PutAwayReview("recover_existing")
    if any(row.voucher is None for row in related):
        return PutAwayReview("recover_existing")
    if intent.quantity > accepted_quantity - committed:
        return PutAwayReview("quantity_exceeds_accepted_remainder")
    return PutAwayReview("new_review_only")
