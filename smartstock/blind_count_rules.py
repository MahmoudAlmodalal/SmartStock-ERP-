"""Isolated rules for blind-count evidence; no holds, permissions, or stock posting.

A future workflow must freeze an authoritative shelf snapshot, preserve each count,
check warehouse access and approval authority, and commit a correction plus audit
before clearing a hold. This module does not replace the legacy count endpoint.
"""

from dataclasses import dataclass
from re import fullmatch
from typing import Literal

from smartstock.access import AccessError
from smartstock.receipt_rules import stock_identity


CountState = Literal["matched", "recount_required", "investigation_required", "independent_review"]


@dataclass(frozen=True)
class Observation:
    quantity: int
    # None means ordinary stock. An empty tuple means serialized stock with zero units.
    serials: tuple[str, ...] | None = None

    def __post_init__(self):
        if type(self.quantity) is not int or not 0 <= self.quantity <= 1_000_000:
            raise ValueError("Count quantity must be a whole number between zero and one million.")
        if self.serials is None:
            return
        if not isinstance(self.serials, tuple) or len(self.serials) != self.quantity or len(self.serials) > 1000:
            raise ValueError("Record one serial per unit, up to 1000 units in a single observation.")
        try:
            labels = tuple(stock_identity(serial, "serials") for serial in self.serials)
        except AccessError as error:
            raise ValueError("Each counted serial must have a valid stock label.") from error
        if len({serial.casefold() for serial in labels}) != len(labels):
            raise ValueError("A serialized count must not contain duplicate labels.")
        object.__setattr__(self, "serials", tuple(sorted(labels)))


@dataclass(frozen=True)
class Difference:
    quantity_delta: int
    missing_serials: tuple[str, ...]
    unexpected_serials: tuple[str, ...]

    @property
    def exists(self) -> bool:
        return bool(self.quantity_delta or self.missing_serials or self.unexpected_serials)


def compare(expected: Observation, observed: Observation) -> Difference:
    if (expected.serials is None) != (observed.serials is None):
        raise ValueError("Use the same tracking mode in every observation.")
    expected_labels = set(expected.serials or ())
    observed_labels = set(observed.serials or ())
    return Difference(
        observed.quantity - expected.quantity,
        tuple(sorted(expected_labels - observed_labels)),
        tuple(sorted(observed_labels - expected_labels)),
    )


@dataclass(frozen=True)
class CountAttempt:
    actor: str
    observation: Observation

    def __post_init__(self):
        if not isinstance(self.actor, str) or not self.actor.strip() or self.actor != self.actor.strip():
            raise ValueError("A count requires an authenticated actor identifier.")


def validate_investigation_reference(reference: object) -> str:
    if not isinstance(reference, str) or not fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", reference):
        raise ValueError("A final verified count needs an opaque investigation reference.")
    return reference


def review_state(
    expected: Observation,
    first: CountAttempt,
    *,
    recount: CountAttempt | None = None,
    final: CountAttempt | None = None,
    investigation_reference: str | None = None,
    linked_discrepancy: bool = False,
) -> CountState:
    """Evaluate immutable attempts in their recorded order without authorizing any write."""
    first_difference = compare(expected, first.observation)
    if not first_difference.exists and not linked_discrepancy:
        if recount is not None or final is not None or investigation_reference is not None:
            raise ValueError("A matched first count does not enter discrepancy review.")
        return "matched"
    if recount is None:
        if final is not None or investigation_reference is not None:
            raise ValueError("Record the mandatory blind recount before investigation.")
        return "recount_required"
    if not compare(first.observation, recount.observation).exists:
        if final is not None or investigation_reference is not None:
            raise ValueError("Only conflicting counts enter final investigation.")
        return "independent_review"
    if final is None:
        return "investigation_required"
    compare(expected, final.observation)
    validate_investigation_reference(investigation_reference)
    return "independent_review"


def independent_of_evidence(
    reviewer: str, *, discrepancy_reporter: str, attempts: tuple[CountAttempt, ...],
) -> bool:
    """Participant exclusion only. A separate access check must authorize the reviewer."""
    if not isinstance(reviewer, str) or not isinstance(discrepancy_reporter, str) or not attempts:
        return False
    normalized = reviewer.strip().casefold()
    if not normalized or not discrepancy_reporter.strip():
        return False
    participants = {discrepancy_reporter.strip().casefold(), *(attempt.actor.casefold() for attempt in attempts)}
    return normalized not in participants
