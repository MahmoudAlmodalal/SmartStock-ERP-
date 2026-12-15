"""Compare an approved serial-only opening manifest to isolated readback.

This does not load source files or post any movement. The current migration
path still refuses tracked opening balances. No raw identifiers are returned.
"""

from dataclasses import dataclass
from decimal import Decimal
import re
import unicodedata


@dataclass(frozen=True)
class SerialOpeningRow:
    company_id: str
    product_id: str
    location_id: str
    serial: str
    currency: str
    unit_value: Decimal


def _identifier(value):
    return (isinstance(value, str) and 0 < len(value) <= 140
            and value.isprintable() and value.strip() == value)


def _valid(row):
    return (isinstance(row, SerialOpeningRow)
            and all(_identifier(k) for k in (row.company_id, row.product_id, row.location_id, row.serial))
            and isinstance(row.currency, str) and re.fullmatch(r"[A-Z]{3}", row.currency) is not None
            and isinstance(row.unit_value, Decimal) and row.unit_value.is_finite()
            and 0 < row.unit_value < 1_000_000_000
            and row.unit_value == row.unit_value.quantize(Decimal("0.01")))


def _rows(source):
    indexed = {}
    invalid = duplicates = 0
    for row in source:
        if not _valid(row):
            invalid += 1
            continue
        # Detect repeated copies conservatively across shelves and products within a company.
        # Compare exact originals at readback; case-only changes are not matches.
        key = (row.company_id, unicodedata.normalize("NFC", row.serial.casefold()))
        if key in indexed:
            duplicates += 1
        else:
            indexed[key] = row
    return indexed, invalid, duplicates


def compare_serial_opening(expected: list[SerialOpeningRow], observed: list[SerialOpeningRow]) -> dict:
    """Compare exact identifiers, product, shelf and original per-unit value without printing them."""
    if not isinstance(expected, list) or not isinstance(observed, list):
        raise TypeError("Supply two explicit serial-only rehearsal row lists.")
    source, invalid_expected, duplicate_expected = _rows(expected)
    target, invalid_observed, duplicate_observed = _rows(observed)
    issues = {
        "empty_approved_manifest": int(not expected),
        "invalid_expected": invalid_expected,
        "invalid_observed": invalid_observed,
        "duplicate_expected": duplicate_expected,
        "duplicate_observed": duplicate_observed,
        "missing": len(source.keys() - target.keys()),
        "unexpected": len(target.keys() - source.keys()),
        "serial_changed": 0,
        "product_changed": 0,
        "shelf_changed": 0,
        "value_or_currency_changed": 0,
    }
    for key in source.keys() & target.keys():
        a, b = source[key], target[key]
        issues["serial_changed"] += int(a.serial != b.serial)
        issues["product_changed"] += int(a.product_id != b.product_id)
        issues["shelf_changed"] += int(a.location_id != b.location_id)
        issues["value_or_currency_changed"] += int((a.currency, a.unit_value) != (b.currency, b.unit_value))
    return {"match": not any(issues.values()), "expected_rows": len(expected), "observed_rows": len(observed), "issues": issues}
