"""Read-only, redacted comparison of exported synthetic tracked-opening evidence."""

import argparse
from datetime import date
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re

from smartstock.batch_opening_rehearsal import BatchOpeningRow, compare_batch_opening
from smartstock.serialized_opening_rehearsal import SerialOpeningRow, compare_serial_opening

MAX_BYTES = 4 * 1024 * 1024
VALUE = re.compile(r"[0-9]{1,9}(?:\.[0-9]{1,2})?")
DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate field")
        result[key] = value
    return result


def _reject_constant(_):
    raise ValueError("nonfinite input")


def _rows(raw: bytes):
    if len(raw) > MAX_BYTES:
        raise ValueError("manifest too large")
    data = json.loads(raw, object_pairs_hook=_unique, parse_constant=_reject_constant)
    if not isinstance(data, dict) or set(data) != {"serial", "batch"} or not all(isinstance(rows, list) for rows in data.values()):
        raise ValueError("invalid manifest shape")
    normalized = {"serial": [], "batch": []}
    common = {"company_id", "product_id", "location_id", "currency", "unit_value"}
    for category, rows in data.items():
        required = common | ({"serial"} if category == "serial" else {"batch", "expiry", "quantity"})
        for row in rows:
            if not isinstance(row, dict) or set(row) != required:
                raise ValueError("invalid row shape")
            values = dict(row)
            value = values["unit_value"]
            if not isinstance(value, str) or not VALUE.fullmatch(value):
                raise ValueError("require an exact decimal string")
            values["unit_value"] = Decimal(value)
            if category == "serial":
                normalized[category].append(SerialOpeningRow(**values))
            else:
                expiry = values["expiry"]
                if expiry is not None:
                    if not isinstance(expiry, str) or not DAY.fullmatch(expiry):
                        raise ValueError("require ISO date or null")
                    values["expiry"] = date.fromisoformat(expiry)
                normalized[category].append(BatchOpeningRow(**values))
    return normalized


def compare_exports(expected: bytes, observed: bytes) -> dict:
    try:
        source = _rows(expected)
    except (ValueError, UnicodeError, RecursionError, InvalidOperation):
        return {"match": False, "error": "invalid_expected_export"}
    try:
        target = _rows(observed)
    except (ValueError, UnicodeError, RecursionError, InvalidOperation):
        return {"match": False, "error": "invalid_observed_export"}

    # A mixed-tracking product needs separate evidence linking each serial to its batch.
    # Independent lists could count the same units twice, even when both exports agree.
    for side, rows in (("expected", source), ("observed", target)):
        serial_products = {(r.company_id, r.product_id) for r in rows["serial"]
                           if isinstance(r.company_id, str) and isinstance(r.product_id, str)}
        batch_products = {(r.company_id, r.product_id) for r in rows["batch"]
                          if isinstance(r.company_id, str) and isinstance(r.product_id, str)}
        if serial_products & batch_products:
            return {"match": False, "error": f"mixed_tracking_{side}_unsupported"}

    results = {}
    for kind, compare in (("serial", compare_serial_opening), ("batch", compare_batch_opening)):
        if source[kind] or target[kind]:
            results[kind] = compare(source[kind], target[kind])
    if not results:
        return {"match": False, "error": "empty_manifest"}
    return {"match": all(row["match"] for row in results.values()), "checks": results}


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only, redacted comparison of tracked-opening fixture evidence.")
    parser.add_argument("expected", type=Path)
    parser.add_argument("observed", type=Path)
    args = parser.parse_args()
    try:
        with args.expected.open("rb") as original, args.observed.open("rb") as rehearsal:
            report = compare_exports(original.read(MAX_BYTES + 1), rehearsal.read(MAX_BYTES + 1))
    except OSError:
        report = {"match": False, "error": "export_not_readable"}
    print(json.dumps(report, sort_keys=True))
    return 0 if report["match"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
