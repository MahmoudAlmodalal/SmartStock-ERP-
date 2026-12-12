"""Offline shape check for a redacted seller sample. Does not load Frappe or write data."""

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import BinaryIO, TextIO

from smartstock.order_import_rules import MAX_BYTES, FileError, parse


def check_sample(source: BinaryIO) -> dict:
    try:
        raw = source.read(MAX_BYTES + 1)
    except OSError:
        return {"compatible": False, "file_error": "Could not read the sample."}
    if len(raw) > MAX_BYTES:
        return {"compatible": False, "file_error": "The file is larger than 1 MB."}
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return {"compatible": False, "file_error": "Save the sample as UTF-8."}
    try:
        parsed = parse(text)
    except FileError as problem:
        # The parser emits fixed size/header messages and required column names only.
        return {"compatible": False, "file_error": str(problem)}
    except csv.Error:
        return {"compatible": False, "file_error": "The sample could not be read as CSV or TSV."}

    if not parsed.rows:
        return {"compatible": False, "file_error": "Include at least one sample row after the header.", "rows": 0}
    # Do not include values, order identifiers, paths, SKUs, or addresses in this report.
    return {
        "compatible": not parsed.malformed,
        "rows": parsed.rows,
        "valid_rows": parsed.rows - len(parsed.malformed),
        "parsed_orders": len(parsed.orders),
        "orders_blocked_by_malformed_rows": len({order_id for _, order_id, _ in parsed.malformed if order_id}),
        "row_errors": [{"data_row": number, "reason": reason} for number, _, reason in parsed.malformed],
    }


def main(argv: list[str] | None = None, *, stdin: BinaryIO | None = None, stdout: TextIO | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sample", help="UTF-8 CSV/TSV sample path, or - for stdin.")
    args = parser.parse_args(argv)
    if args.sample == "-":
        result = check_sample(stdin if stdin is not None else sys.stdin.buffer)
    else:
        try:
            with Path(args.sample).open("rb") as source:
                result = check_sample(source)
        except OSError:
            result = {"compatible": False, "file_error": "Could not read the sample."}
    print(json.dumps(result, indent=2), file=stdout if stdout is not None else sys.stdout)
    return 0 if result["compatible"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
