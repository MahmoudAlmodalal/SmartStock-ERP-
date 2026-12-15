"""Compare linked serial-and-batch opening evidence, without posting stock."""

from dataclasses import dataclass
from datetime import date
import unicodedata

from smartstock.serialized_opening_rehearsal import SerialOpeningRow, _identifier, _valid, compare_serial_opening


@dataclass(frozen=True)
class CombinedOpeningRow(SerialOpeningRow):
    batch: str
    expiry: date | None


def _combined_valid(row):
    return (isinstance(row, CombinedOpeningRow) and _valid(row) and _identifier(row.batch)
            and (row.expiry is None or type(row.expiry) is date))


def _index(rows):
    serials = {}
    lots = {}
    inconsistent = set()
    for row in rows:
        if not _combined_valid(row):
            continue
        serials.setdefault((row.company_id, unicodedata.normalize("NFC", row.serial.casefold())), row)
        lot = (row.company_id, row.product_id, unicodedata.normalize("NFC", row.batch.casefold()))
        evidence = (row.batch, row.expiry, row.currency)
        if lots.setdefault(lot, evidence) != evidence:
            inconsistent.add(lot)
    return serials, len(inconsistent)


def compare_combined_opening(expected: list[CombinedOpeningRow], observed: list[CombinedOpeningRow]) -> dict:
    """Compare per-unit serial/product/shelf and its assigned lot, not independent totals."""
    if not isinstance(expected, list) or not isinstance(observed, list):
        raise TypeError("Supply two explicit combined tracking rehearsal row lists.")
    report = compare_serial_opening(
        [row if _combined_valid(row) else None for row in expected],
        [row if _combined_valid(row) else None for row in observed],
    )
    source, a_conflicts = _index(expected)
    target, b_conflicts = _index(observed)
    issues = report["issues"]
    issues.update(inconsistent_expected_lots=a_conflicts, inconsistent_observed_lots=b_conflicts,
                  assigned_batch_changed=0, expiry_changed=0)
    for key in source.keys() & target.keys():
        a, b = source[key], target[key]
        issues["assigned_batch_changed"] += int(a.batch != b.batch)
        issues["expiry_changed"] += int(a.expiry != b.expiry)
    report["match"] = not any(issues.values())
    return report
