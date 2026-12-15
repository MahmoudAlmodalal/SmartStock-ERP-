"""Offline comparison for batch-only opening rehearsal evidence; never posts stock."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
import re
import unicodedata


@dataclass(frozen=True)
class BatchOpeningRow:
    company_id: str
    product_id: str
    location_id: str
    batch: str
    expiry: date | None
    quantity: int
    currency: str
    unit_value: Decimal


def _identifier(value):
    return isinstance(value, str) and 0 < len(value) <= 140 and value.isprintable() and value.strip() == value


def _valid(row):
    return (isinstance(row, BatchOpeningRow)
            and all(_identifier(k) for k in (row.company_id, row.product_id, row.location_id, row.batch))
            and (row.expiry is None or type(row.expiry) is date)
            and type(row.quantity) is int and 0 < row.quantity < 1_000_000_000
            and isinstance(row.currency, str) and re.fullmatch(r"[A-Z]{3}", row.currency) is not None
            and isinstance(row.unit_value, Decimal) and row.unit_value.is_finite()
            and 0 < row.unit_value < 1_000_000_000
            and row.unit_value == row.unit_value.quantize(Decimal("0.01")))


def _index(rows):
    indexed = {}
    lot_metadata = {}
    invalid = duplicate = 0
    inconsistent_lots = set()
    for row in rows:
        if not _valid(row):
            invalid += 1
            continue
        lot = (row.company_id, row.product_id, unicodedata.normalize("NFC", row.batch.casefold()))
        metadata = (row.batch, row.expiry, row.currency)
        if lot_metadata.setdefault(lot, metadata) != metadata:
            inconsistent_lots.add(lot)
        key = (*lot, row.location_id)
        if key in indexed:
            duplicate += 1
        else:
            indexed[key] = row
    return indexed, invalid, duplicate, len(inconsistent_lots)


def compare_batch_opening(expected: list[BatchOpeningRow], observed: list[BatchOpeningRow]) -> dict:
    """A lot may span shelves. Each exact shelf allocation and its expiry must match."""
    if not isinstance(expected, list) or not isinstance(observed, list):
        raise TypeError("Supply two explicit batch-only rehearsal row lists.")
    source, bad_a, dup_a, conflict_a = _index(expected)
    target, bad_b, dup_b, conflict_b = _index(observed)
    issues = {
        "empty_approved_manifest": int(not expected), "invalid_expected": bad_a, "invalid_observed": bad_b,
        "duplicate_expected": dup_a, "duplicate_observed": dup_b, "inconsistent_expected_lots": conflict_a,
        "inconsistent_observed_lots": conflict_b, "missing_allocations": len(source.keys() - target.keys()),
        "unexpected_allocations": len(target.keys() - source.keys()), "batch_spelling_changed": 0,
        "quantity_changed": 0, "expiry_changed": 0, "value_or_currency_changed": 0,
    }
    for key in source.keys() & target.keys():
        a, b = source[key], target[key]
        issues["batch_spelling_changed"] += int(a.batch != b.batch)
        issues["quantity_changed"] += int(a.quantity != b.quantity)
        issues["expiry_changed"] += int(a.expiry != b.expiry)
        issues["value_or_currency_changed"] += int((a.currency, a.unit_value) != (b.currency, b.unit_value))
    return {"match": not any(issues.values()), "expected_rows": len(expected), "observed_rows": len(observed), "issues": issues}
