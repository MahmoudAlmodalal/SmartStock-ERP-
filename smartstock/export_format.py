"""Render the same typed invoice rows to spreadsheets or UTF-8 CSV."""

import csv
from io import BytesIO, StringIO
from decimal import Decimal
from collections import defaultdict


def reconcile(rows, base_currency):
    totals = defaultdict(lambda: dict.fromkeys(("net", "tax", "total"), Decimal(0)))
    base = Decimal(0)
    credits = 0
    for row in rows:
        credits += int(row["type"] == "credit")
        base += row["base_total"]
        group = totals[row["currency"]]
        for field in group:
            group[field] += row[field]
    return dict(
        invoice_count=len(rows) - credits,
        credit_count=credits,
        base_currency=base_currency,
        base_total=str(base),
        totals=[
            dict(currency=currency, **{k: str(v) for k, v in group.items()})
            for currency, group in sorted(totals.items())
        ],
    )


def render(rows, config, file_format):
    columns = [col for col in config["columns"] if col["enabled"]]
    table = [[c["title"] for c in columns]]
    table.extend([row[c["key"]] for c in columns] for row in rows)
    if file_format == "csv":
        stream = StringIO(newline="")
        writer = csv.writer(stream, delimiter=config["delimiter"])
        for row in table:
            writer.writerow(
                "'" + v if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")) else v
                for v in row
            )
        return stream.getvalue().encode("utf-8-sig")

    from openpyxl import Workbook
    from openpyxl.utils import get_column_letter

    book = Workbook()
    sheet = book.active
    sheet.freeze_panes = "A2"
    sheet.sheet_view.rightToLeft = True
    for i, col in enumerate(columns, 1):
        sheet.column_dimensions[get_column_letter(i)].width = max(20, min(50, len(col["title"]) + 6))
    for i, row in enumerate(table, 1):
        for j, value in enumerate(row, 1):
            cell = sheet.cell(i, j, value)
            if isinstance(value, str):
                cell.data_type = "s"
            elif isinstance(value, Decimal):
                cell.number_format = "0.00#######"
    output = BytesIO()
    book.save(output)
    return output.getvalue()
