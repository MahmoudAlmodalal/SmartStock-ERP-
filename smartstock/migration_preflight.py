"""Check an opening-stock migration export locally. No Frappe, network or writes."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys
from typing import BinaryIO, TextIO

from smartstock.migration_rules import LISTS, ExportFileError, decode_export, preflight

MAX_BYTES = 5_000_000
MAX_ROW_ERRORS = 100


def _failure(reason):
    return {"compatible": False, "file_error": reason}


def check_opening_export(source: BinaryIO) -> dict:
    try:
        raw = source.read(MAX_BYTES + 1)
    except OSError:
        return _failure("Could not read the export.")
    if len(raw) > MAX_BYTES:
        return _failure("The export is larger than 5 MB.")
    try:
        export = decode_export(raw)
    except ExportFileError as error:
        return _failure(str(error))
    if not isinstance(export, dict):
        return _failure("The export must be one JSON object.")
    if not isinstance(export.get("opening_stock"), list) or not export["opening_stock"]:
        return _failure("Include at least one opening_stock row.")
    try:
        report = preflight(export)
    except (TypeError, ValueError, RecursionError):
        return _failure("The export contains an unsupported field value.")
    # The full rehearsal report can contain source IDs or raw SKUs. Share counts, fixed codes and positions only.
    groups = Counter((item["entity"], item["code"]) for item in report["errors"])
    opening_errors = [item for item in report["errors"] if item["entity"] == "opening_stock" and "row" in item]
    row_errors = [{key: item[key] for key in ("row", "code", "first_row") if key in item}
                  for item in opening_errors[:MAX_ROW_ERRORS]]
    return {
        "compatible": report["ok"],
        "records": {name: len(rows) if isinstance(rows := export.get(name), list) else 0 for name in (*LISTS, "opening_stock")},
        "error_groups": [{"entity": entity, "code": code, "count": count} for (entity, code), count in sorted(groups.items())],
        "opening_stock_row_errors": row_errors,
        "opening_stock_row_errors_omitted": len(opening_errors) - len(row_errors),
    }


def main(argv: list[str] | None = None, *, stdin: BinaryIO | None = None, stdout: TextIO | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", help="UTF-8 migration JSON path, or - for stdin.")
    args = parser.parse_args(argv)
    if args.export == "-":
        result = check_opening_export(stdin if stdin is not None else sys.stdin.buffer)
    else:
        try:
            with Path(args.export).open("rb") as source:
                result = check_opening_export(source)
        except OSError:
            result = _failure("Could not read the export.")
    print(json.dumps(result, indent=2), file=stdout if stdout is not None else sys.stdout)
    return 0 if result["compatible"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
