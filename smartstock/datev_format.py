"""Render explicitly mapped EUR ledger postings using an approved DATEV CSV layout."""

import csv
import io
from datetime import date
from decimal import Decimal


class DatevFormatError(ValueError):
    pass


COLUMNS = {
    "Umsatz (ohne Soll/Haben-Kz)", "Soll/Haben-Kennzeichen", "WKZ Umsatz",
    "Konto", "Gegenkonto (ohne BU-Schlüssel)", "Belegdatum", "Belegfeld 1",
}
HEADER_TEXT_FIELDS = {0, 3, 7, 8, 16, 17, 21, 23, 26, 30}
POSTING_TEXT_FIELDS = {"Soll/Haben-Kennzeichen", "WKZ Umsatz", "Belegfeld 1"}


def postings(entries, accounts: dict[str, str], receivable: str, document: str, posting_date: date) -> list[dict[str, str]]:
    """Pair each non-receivable GL posting with its balancing receivable account."""
    if not document or len(document) > 36 or not document[0].isalnum() or not all(
        char.isascii() and (char.isalnum() or char in "-/_.") for char in document
    ):
        raise DatevFormatError(f"{document!r} is not a usable DATEV document reference.")
    balances: dict[str, Decimal] = {}
    for entry in entries:
        if entry.account_currency != "EUR":
            raise DatevFormatError(f"Account {entry.account} does not post in EUR.")
        balance = Decimal(str(entry.debit)) - Decimal(str(entry.credit))
        if not balance.is_finite() or balance != balance.quantize(Decimal("0.01")):
            raise DatevFormatError(f"{document} contains a posting with unsupported precision.")
        balances[entry.account] = balances.get(entry.account, Decimal(0)) + balance
    if not balances.get(receivable) or sum(balances.values()) != 0:
        raise DatevFormatError(f"{document} does not have a balanced receivable posting.")
    try:
        contra = accounts[receivable]
        output = []
        for account, amount in balances.items():
            if account == receivable or not amount:
                continue
            number = accounts[account]
            if not all(isinstance(value, str) and value.isascii() and value.isdecimal() for value in (number, contra)) or number == contra:
                raise DatevFormatError(f"Invalid DATEV account mapping for {account}.")
            output.append({
                "Umsatz (ohne Soll/Haben-Kz)": f"{abs(amount):.2f}".replace(".", ","),
                "Soll/Haben-Kennzeichen": "H" if amount < 0 else "S",
                "WKZ Umsatz": "EUR", "Konto": number,
                "Gegenkonto (ohne BU-Schlüssel)": contra,
                "Belegdatum": posting_date.strftime("%d%m"), "Belegfeld 1": document,
            })
        return output
    except KeyError as error:
        raise DatevFormatError(f"Missing DATEV account mapping for {error.args[0]}.") from error


def render(header: list[str], columns: list[str], rows: list[dict[str, str]], start: date, end: date, timestamp: str) -> bytes:
    if (
        not isinstance(header, list) or not all(isinstance(value, str) for value in header)
        or header[:4] != ["EXTF", "700", "21", "Buchungsstapel"]
        or len(header) < 22 or header[5] != "{timestamp}"
        or header[14:16] != ["{period_start}", "{period_end}"]
        or header[6] or header[9] or header[21] != "EUR"
        or not isinstance(columns, list) or not all(isinstance(value, str) for value in columns)
        or len(set(columns)) != len(columns) or not COLUMNS.issubset(columns)
    ):
        raise DatevFormatError("Configure the approved EXTF header and DATEV column layout.")
    values = {"{timestamp}": timestamp, "{period_start}": start.strftime("%Y%m%d"), "{period_end}": end.strftime("%Y%m%d")}
    target = io.StringIO(newline="")
    def field(value, is_text):
        if any(mark in value for mark in ("\r", "\n")):
            raise DatevFormatError("DATEV fields cannot contain line breaks.")
        if value and is_text:
            return '"' + value.replace('"', '""') + '"'
        if any(mark in value for mark in (';', '"')):
            raise DatevFormatError("An unquoted DATEV field cannot contain separators or quotes.")
        return value

    target.write(";".join(field(values.get(value, value), index in HEADER_TEXT_FIELDS) for index, value in enumerate(header)) + "\r\n")
    csv.writer(target, delimiter=";", lineterminator="\r\n").writerow(columns)
    for row in rows:
        target.write(";".join(field(row.get(column, ""), column in POSTING_TEXT_FIELDS) for column in columns) + "\r\n")
    try:
        return target.getvalue().encode("cp1252")
    except UnicodeEncodeError as error:
        raise DatevFormatError("The approved layout contains characters outside Windows-1252.") from error
