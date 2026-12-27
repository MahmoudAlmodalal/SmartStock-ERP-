"""Private, offline comparison for a tracked put-away rehearsal.

Matching a physical scan to one verified source line is not evidence of the
current balance, warehouse permission, approval to post, or a stock movement.
Callers must supply the scope and the manifest from their trusted read path.
"""

from dataclasses import dataclass


MAX_ROWS = 500
MAX_UNITS = 9_007_199_254_740_991
MAX_TEXT = 140


class IdentityReviewRequired(ValueError):
    def __init__(self) -> None:
        super().__init__("The observed serial or lot does not match this receipt line. Keep it in receiving for review.")


@dataclass(frozen=True)
class ReceiptLine:
    company: str
    warehouse: str
    source_location: str
    receipt: str
    line: str
    product: str


@dataclass(frozen=True)
class Identity:
    serial: str | None
    lot: str | None
    units: int


@dataclass(frozen=True)
class ReceiptIdentityEvidence:
    scope: ReceiptLine
    mode: str
    rows: tuple[Identity, ...]


def _exact_text(value: object) -> bool:
    return (isinstance(value, str) and 0 < len(value) <= MAX_TEXT and value == value.strip()
            and not any(ord(character) < 32 or 127 <= ord(character) <= 159 for character in value))


def _index(rows: tuple[Identity, ...], mode: str) -> dict[tuple[str | None, str | None], int]:
    if type(rows) is not tuple or not 0 < len(rows) <= MAX_ROWS:
        raise IdentityReviewRequired()
    has_serial = mode in ("serial", "serial_batch")
    has_lot = mode in ("batch", "serial_batch")
    found, seen_serials = {}, set()
    for row in rows:
        if (type(row) is not Identity or type(row.units) is not int or not 0 < row.units <= MAX_UNITS
            or (not _exact_text(row.serial) if has_serial else row.serial is not None)
            or (not _exact_text(row.lot) if has_lot else row.lot is not None)):
            raise IdentityReviewRequired()
        if has_serial and (row.units != 1 or row.serial in seen_serials):
            raise IdentityReviewRequired()
        key = (row.serial, row.lot)
        if key in found:
            raise IdentityReviewRequired()
        found[key] = row.units
        if has_serial:
            seen_serials.add(row.serial)
    if sum(found.values()) > MAX_UNITS:
        raise IdentityReviewRequired()
    return found


def reviewed_quantity(scope: ReceiptLine, evidence: ReceiptIdentityEvidence, scans: tuple[Identity, ...]) -> int:
    """Count observed units only if every identity matches its exact source line.

    Serial/lot pairs are compared together. Partial observations are allowed.
    For lot-only products a scan must give one explicit quantity per distinct lot.
    No identifiers or available-to-move quantity are returned.
    """
    if (type(scope) is not ReceiptLine or type(evidence) is not ReceiptIdentityEvidence or evidence.scope != scope
        or evidence.mode not in ("serial", "batch", "serial_batch")
        or not all(_exact_text(value) for value in (scope.company, scope.warehouse, scope.source_location,
                                                   scope.receipt, scope.line, scope.product))):
        raise IdentityReviewRequired()
    source = _index(evidence.rows, evidence.mode)
    observed = _index(scans, evidence.mode)
    if any(units > source.get(key, 0) for key, units in observed.items()):
        raise IdentityReviewRequired()
    return sum(observed.values())


def reviewed_held_serial_quantity(
    scope: ReceiptLine,
    receipt: ReceiptIdentityEvidence,
    on_hold: ReceiptIdentityEvidence,
    scans: tuple[Identity, ...],
) -> int:
    """Require today's verified held serials as well as the original receipt.

    The caller must verify current hold location and active native serial state.
    Lot-only stock is intentionally excluded: a pooled lot balance does not say
    which receipt's units remain. This check is read-only and does not reserve,
    lock, authorize or commit a movement.
    """
    count = reviewed_quantity(scope, receipt, scans)
    if receipt.mode not in ("serial", "serial_batch") or type(on_hold) is not ReceiptIdentityEvidence:
        raise IdentityReviewRequired()
    if on_hold.mode != receipt.mode:
        raise IdentityReviewRequired()
    # Check that every held serial in the supplied manifest belongs to this
    # receipt, not only the subset the operator happened to scan.
    reviewed_quantity(scope, receipt, on_hold.rows)
    reviewed_quantity(scope, on_hold, scans)
    return count
