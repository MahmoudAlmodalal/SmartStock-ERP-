"""Render explicitly mapped EUR ledger postings using an approved DATEV CSV layout."""

import csv
import io
import re
from datetime import date
from decimal import Decimal, InvalidOperation


class DatevFormatError(ValueError):
    pass


BOOKING_PREFIX = [
    "Umsatz (ohne Soll/Haben-Kz)", "Soll/Haben-Kennzeichen", "WKZ Umsatz", "Kurs",
    "Basis-Umsatz", "WKZ Basis-Umsatz", "Konto", "Gegenkonto (ohne BU-Schlüssel)",
    "BU-Schlüssel", "Belegdatum", "Belegfeld 1",
]
COMPACT_COLUMNS = BOOKING_PREFIX[:3] + BOOKING_PREFIX[6:8] + BOOKING_PREFIX[9:11]
HEADER_TEXT_FIELDS = {0, 3, 7, 8, 9, 16, 17, 21, 23, 26, 29, 30}
POSTING_TEXT_FIELDS = {"Soll/Haben-Kennzeichen", "WKZ Umsatz", "Belegfeld 1"}


def eur_amount(value, document):
    try:
        amount = Decimal(str(value))
        if amount.is_finite() and amount == amount.quantize(Decimal("0.01")):
            return amount
    except InvalidOperation:
        pass
    raise DatevFormatError(f"{document} contains a posting with unsupported precision.")


def _account_number(number):
    return isinstance(number, str) and bool(re.fullmatch(r"[0-9]{1,9}", number)) and int(number) > 0


def postings(entries, accounts: dict[str, str], receivable: str, document: str, posting_date: date,
             *, expected_total=None) -> list[dict[str, str]]:
    """Pair each non-receivable GL posting with its balancing receivable account."""
    if not document or len(document) > 36 or not document[0].isalnum() or not all(
        char.isascii() and (char.isalnum() or char in "-/_$&%*+") for char in document
    ):
        raise DatevFormatError(f"{document!r} is not a usable DATEV document reference.")
    balances: dict[str, Decimal] = {}
    for entry in entries:
        if entry.account_currency != "EUR":
            raise DatevFormatError(f"Account {entry.account} does not post in EUR.")
        balance = eur_amount(entry.debit, document) - eur_amount(entry.credit, document)
        balances[entry.account] = balances.get(entry.account, Decimal(0)) + balance
    if not balances.get(receivable) or sum(balances.values()) != 0:
        raise DatevFormatError(f"{document} does not have a balanced receivable posting.")
    if expected_total is not None and balances[receivable] != expected_total:
        raise DatevFormatError(f"{document} receivable does not match the signed invoice total.")
    try:
        contra = accounts[receivable]
        output = []
        for account, amount in balances.items():
            if account == receivable or not amount:
                continue
            number = accounts[account]
            if not _account_number(number) or not _account_number(contra) or int(number) == int(contra):
                raise DatevFormatError(f"Invalid DATEV account mapping for {account}.")
            if abs(amount) >= 10_000_000_000:
                raise DatevFormatError(f"{document} exceeds the DATEV posting amount limit.")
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


def _booking_columns(columns):
    # Even the original seven-field fixtures need blank currency conversion
    # and tax key slots, otherwise DATEV reads the account as an exchange rate.
    if columns == COMPACT_COLUMNS:
        return BOOKING_PREFIX
    if (not isinstance(columns, list)
            or not all(isinstance(value, str) and not any(c in value for c in "\r\n") for value in columns)
            or len(set(columns)) != len(columns)
            or columns[:4] != BOOKING_PREFIX[:4]
            or columns[4:6] not in (BOOKING_PREFIX[4:6], ["Basisumsatz", "WKZ Basisumsatz"])
            or columns[6:11] != BOOKING_PREFIX[6:11]):
        raise DatevFormatError("Configure the approved DATEV column order.")
    return columns


def _validate_period(fiscal_start, start, end):
    try:
        if not re.fullmatch(r"20[0-9]{6}", fiscal_start):
            raise ValueError
        first = date(int(fiscal_start[:4]), int(fiscal_start[4:6]), int(fiscal_start[6:]))
    except ValueError as error:
        raise DatevFormatError("Configure a valid DATEV fiscal year start.") from error
    # Booking dates contain only day and month. Do not attribute them to a
    # different year by using an obsolete profile.
    if start < first or end < start or (end.year, end.month, end.day) >= (first.year + 1, first.month, first.day):
        raise DatevFormatError("The export period is outside the configured DATEV fiscal year.")


def render(header: list[str], columns: list[str], rows: list[dict[str, str]], start: date, end: date, timestamp: str) -> bytes:
    if (
        not isinstance(header, list) or not all(isinstance(value, str) for value in header)
        or header[:4] != ["EXTF", "700", "21", "Buchungsstapel"]
        or len(header) < 22 or header[5] != "{timestamp}"
        or header[14:16] != ["{period_start}", "{period_end}"]
        or header[6] or header[9] or header[21] != "EUR"
        or not re.fullmatch(r"[4-8]", header[13])
    ):
        raise DatevFormatError("Configure the approved EXTF header and DATEV column layout.")
    _validate_period(header[12], start, end)
    columns = _booking_columns(columns)
    max_digits = int(header[13]) + 1
    values = {"{timestamp}": timestamp, "{period_start}": start.strftime("%Y%m%d"), "{period_end}": end.strftime("%Y%m%d")}
    target = io.StringIO(newline="")
    def field(value, is_text):
        if any(mark in value for mark in ("\r", "\n")):
            raise DatevFormatError("DATEV fields cannot contain line breaks.")
        if is_text:
            return '"' + value.replace('"', '""') + '"'
        if any(mark in value for mark in (';', '"')):
            raise DatevFormatError("An unquoted DATEV field cannot contain separators or quotes.")
        return value

    target.write(";".join(field(values.get(value, value), index in HEADER_TEXT_FIELDS) for index, value in enumerate(header)) + "\r\n")
    csv.writer(target, delimiter=";", lineterminator="\r\n").writerow(columns)
    for row in rows:
        if max(len(row["Konto"]), len(row["Gegenkonto (ohne BU-Schlüssel)"])) > max_digits:
            raise DatevFormatError("An account exceeds the configured DATEV account length.")
        target.write(";".join(field(row.get(column, ""), column in POSTING_TEXT_FIELDS) for column in columns) + "\r\n")
    try:
        return target.getvalue().encode("cp1252")
    except UnicodeEncodeError as error:
        raise DatevFormatError("The approved layout contains characters outside Windows-1252.") from error
