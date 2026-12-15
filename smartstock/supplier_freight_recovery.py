"""Offline review of a single supplier freight charge across retries.

This does not reserve or submit a voucher. A future write path must enforce both
company-scoped keys atomically and recover the native voucher before any retry.
"""

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class FreightIntent:
    company: str
    reference: str
    expense_doc: str
    expense_line: str
    currency: str
    amount_minor: int
    lots: tuple[tuple[str, int], ...]


@dataclass(frozen=True)
class FreightHistory:
    intent: FreightIntent
    state: str
    native_voucher: str | None = None


@dataclass(frozen=True)
class FreightRecovery:
    state: str
    native_voucher: str | None = None


def _id(value):
    return isinstance(value, str) and 0 < len(value) <= 140 and value.strip() == value and value.isprintable()


def _payload(intent: FreightIntent):
    if not isinstance(intent, FreightIntent) or not all(_id(getattr(intent, field)) for field in
                                                         ("company", "reference", "expense_doc", "expense_line")):
        raise ValueError("A company, reference and exact source document and line are required.")
    if not isinstance(intent.currency, str) or not re.fullmatch(r"[A-Z]{3}", intent.currency):
        raise ValueError("Use the verified source currency.")
    if type(intent.amount_minor) is not int or intent.amount_minor <= 0 or not isinstance(intent.lots, tuple) or not intent.lots:
        raise ValueError("Use positive minor units for the verified eligible charge.")
    values = {}
    for row in intent.lots:
        if not isinstance(row, tuple) or len(row) != 2:
            raise ValueError("Each allocation needs one exact receipt line and amount.")
        lot, amount = row
        if not _id(lot) or lot in values or type(amount) is not int or amount <= 0:
            raise ValueError("Each receipt line must be unique with positive allocated cost.")
        values[lot] = amount
    if sum(values.values()) != intent.amount_minor:
        raise ValueError("Allocated amounts must equal the eligible source charge.")
    return intent.expense_doc, intent.expense_line, intent.currency, intent.amount_minor, tuple(sorted(values.items()))


def review_freight_recovery(intent: FreightIntent, history, *, verified_complete: bool) -> FreightRecovery:
    """Decide whether to review a new request or recover an existing one without a write."""
    payload = _payload(intent)
    if verified_complete is not True:
        return FreightRecovery("history_unverified")
    if not isinstance(history, (tuple, list)):
        raise ValueError("Provide the verified company operation register.")
    if any(not isinstance(row, FreightHistory) or not isinstance(row.intent, FreightIntent) for row in history):
        return FreightRecovery("history_unverified")
    matching = []
    for row in history:
        old = row.intent
        if old.company != intent.company:
            continue
        same_ref = old.reference == intent.reference
        same_source = (old.expense_doc, old.expense_line) == (intent.expense_doc, intent.expense_line)
        if same_ref or same_source:
            matching.append(row)
    if not matching:
        return FreightRecovery("new_review_only")
    if len(matching) != 1:
        return FreightRecovery("history_unverified")
    row = matching[0]
    try:
        source = _payload(row.intent)
    except ValueError:
        return FreightRecovery("history_unverified")
    if source != payload:
        return FreightRecovery("reference_conflict" if row.intent.reference == intent.reference else "source_conflict")
    if row.state == "unresolved" and row.native_voucher is None:
        return FreightRecovery("recover_existing")
    if not _id(row.native_voucher) or not isinstance(row.state, str):
        return FreightRecovery("history_unverified")
    status = {"unresolved": "recover_existing", "repost_pending": "reconcile_existing",
              "repost_failed": "review_failed_repost", "complete": "already_applied"}.get(row.state)
    return FreightRecovery(status, row.native_voucher) if status else FreightRecovery("history_unverified")
