"""Seller-file parsing for the order importer. No Frappe here, so the rules run in plain unit tests.

Layout (synthetic, to be confirmed against the pilot seller's real file before live import):
a header row with `order-id`, `order-item-id`, `purchase-date`, `sku` and `quantity-purchased`,
separated by tabs or commas. When the file also carries Amazon address columns, they are read by
header name: `buyer-name` or `recipient-name`, `ship-address-1` to `ship-address-3`, `ship-city`,
`ship-state`, `ship-postal-code` and `ship-country`. Other columns are ignored.
"""

import csv
import hashlib
import io
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, time

REQUIRED = ("order-id", "order-item-id", "purchase-date", "sku", "quantity-purchased")
ADDRESS = {
    "name": ("buyer-name", "recipient-name"),
    "address1": ("ship-address-1",),
    "address2": ("ship-address-2",),
    "address3": ("ship-address-3",),
    "city": ("ship-city",),
    "state": ("ship-state",),
    "postal_code": ("ship-postal-code",),
    "country": ("ship-country",),
}
ADDRESS_LIMITS = {"name": 140, "address1": 140, "address2": 140, "address3": 140, "city": 100, "state": 100, "postal_code": 20, "country": 60}
ADDRESS_LABELS = {
    "name": "recipient name",
    "address1": "address line 1",
    "address2": "address line 2",
    "address3": "address line 3",
    "city": "city",
    "state": "state",
    "postal_code": "postal code",
    "country": "country",
}
MAX_BYTES = 1_000_000
MAX_ROWS = 2000
ORDER_ID = re.compile(r"^[0-9A-Za-z][0-9A-Za-z\-_.]{0,59}$")
ITEM_ID = re.compile(r"^[0-9A-Za-z][0-9A-Za-z\-_.]{0,59}$")
DATE = re.compile(
    r"(?P<date>[0-9]{4}-[0-9]{2}-[0-9]{2})"
    r"(?:T(?P<time>(?:[01][0-9]|2[0-3]):[0-9]{2}(?::[0-9]{2})?)(?:Z|[+-](?:[01][0-9]|2[0-3]):?[0-5][0-9])?)?"
)
CHANNEL = "amazon"
MARKETPLACE = re.compile(r"^[A-Z0-9]{2,20}$")
SELLER = re.compile(r"^[0-9A-Za-z][0-9A-Za-z\-_. ]{0,59}$")


class FileError(ValueError):
    """The whole file cannot be read."""


@dataclass(frozen=True)
class Recipient:
    name: str
    address1: str = ""
    address2: str = ""
    address3: str = ""
    city: str = ""
    state: str = ""
    postal_code: str = ""
    country: str = ""

    def lines(self) -> list[str]:
        """The address as printable lines. Every value is kept, only whitespace is normalized."""
        city_line = " ".join(part for part in (self.postal_code, self.city) if part)
        values = (self.name, self.address1, self.address2, self.address3, city_line, self.state, self.country)
        return [" ".join(value.split()) for value in values if value.strip()]

    def as_text(self) -> str:
        return "\n".join(self.lines())


@dataclass
class OrderRow:
    row: int
    order_id: str
    item_id: str
    purchased_at: str
    sku: str
    quantity: int
    recipient: Recipient | None = None


@dataclass
class ParsedFile:
    orders: dict[str, list[OrderRow]] = field(default_factory=dict)
    malformed: list[tuple[int, str, str]] = field(default_factory=list)  # row, order id or "", detail
    rows: int = 0


def dedupe_key(company: str, seller_account: str, marketplace: str, order_id: str) -> str:
    parts = (company, CHANNEL, seller_account.strip().upper(), marketplace, order_id)
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()


def order_fingerprint(rows: list[OrderRow]) -> str:
    """Compare seller intent independently of file order and later fulfillment edits."""
    lines = sorted((r.item_id, r.purchased_at, r.sku.upper(), r.quantity) for r in rows)
    address = next((r.recipient.as_text() for r in rows if r.recipient), None)
    return hashlib.sha256(json.dumps([lines, address]).encode()).hexdigest()


def _address_index(header: list[str]) -> dict[str, list[tuple[str, int]]]:
    """The address columns of this file by their canonical field, in header order."""
    found: dict[str, list[tuple[str, int]]] = {}
    for position, column in enumerate(header):
        for canonical, aliases in ADDRESS.items():
            if column in aliases:
                found.setdefault(canonical, []).append((column, position))
    return found


def _recipient(cells: list[str], address_index: dict[str, list[tuple[str, int]]]) -> tuple[Recipient | None, str | None]:
    """Read one row's address. Returns (recipient, problem): a value is never truncated or dropped."""
    if not address_index:
        return None, None
    values: dict[str, str] = {}
    for canonical, columns in address_index.items():
        seen: list[str] = []
        for _column, position in columns:
            value = cells[position].strip() if position < len(cells) else ""
            if value and value not in seen:
                seen.append(value)
        if len(seen) > 1:
            return None, f"The {ADDRESS_LABELS[canonical]} appears in two columns with different values."
        values[canonical] = seen[0] if seen else ""
    for canonical, value in values.items():
        if len(value) > ADDRESS_LIMITS[canonical]:
            return None, f"The {ADDRESS_LABELS[canonical]} is longer than {ADDRESS_LIMITS[canonical]} characters."
    if not any(values.values()):
        return None, None
    if not values.get("name"):
        return None, "The recipient name is missing."
    return Recipient(**values), None


def _valid_purchase_date(value: str) -> bool:
    # Preserve seller text (and its offset); validate rather than converting it.
    matched = DATE.fullmatch(value)
    if not matched:
        return False
    try:
        date.fromisoformat(matched["date"])
        if clock := matched["time"]:
            time.fromisoformat(clock)
    except ValueError:
        return False
    return True


def _records(text: str) -> Iterator[list[str]]:
    first = text.split("\n", 1)[0]
    try:
        yield from csv.reader(io.StringIO(text, newline=""), delimiter="\t" if "\t" in first else ",", strict=True)
    except csv.Error:
        raise FileError("The file could not be read as CSV or TSV.") from None


def parse(text: str) -> ParsedFile:
    if len(text.encode()) > MAX_BYTES:
        raise FileError("The file is larger than 1 MB.")
    reader = _records(text.lstrip("\ufeff"))
    try:
        header = [h.strip().lower() for h in next(reader)]
    except StopIteration:
        raise FileError("The file is empty.") from None
    missing = [c for c in REQUIRED if c not in header]
    if missing:
        raise FileError("Missing columns: " + ", ".join(missing))
    duplicates = [c for c in REQUIRED if header.count(c) > 1]
    if duplicates:
        raise FileError("Duplicate required columns: " + ", ".join(duplicates))
    index = {c: header.index(c) for c in REQUIRED}
    address_index = _address_index(header)
    parsed = ParsedFile()
    item_rows: dict[tuple[str, str], int] = {}
    for number, cells in enumerate(reader, start=1):
        if not any(c.strip() for c in cells):
            continue
        parsed.rows += 1
        if parsed.rows > MAX_ROWS:
            raise FileError(f"The file has more than {MAX_ROWS} rows.")
        if len(cells) != len(header):
            # Keep a recognizable order reference so the importer cannot save only its other lines.
            position = index["order-id"]
            order_id = cells[position].strip() if position < len(cells) else ""
            detail = "The row has too few columns." if len(cells) < len(header) else "The row has too many columns."
            parsed.malformed.append((number, order_id if ORDER_ID.fullmatch(order_id) else "", detail))
            continue
        value = {c: cells[i].strip() for c, i in index.items()}
        order_id = value["order-id"]
        problem = None
        if not ORDER_ID.match(order_id):
            problem, order_id = "The order ID is missing or not valid.", ""
        elif not ITEM_ID.match(value["order-item-id"]):
            problem = "The order item ID is missing or not valid."
        elif not _valid_purchase_date(value["purchase-date"]):
            problem = "The purchase date is not a valid ISO date or time."
        elif not value["sku"] or len(value["sku"]) > 64:
            problem = "The SKU is missing or longer than 64 characters."
        elif not re.fullmatch(r"[1-9]\d{0,5}", value["quantity-purchased"]):
            problem = "The quantity must be a whole number greater than zero."
        recipient, address_problem = _recipient(cells, address_index)
        if problem is None and address_problem:
            problem = address_problem
        if problem:
            parsed.malformed.append((number, order_id, problem))
            continue
        item_id = value["order-item-id"]
        first_item_row = item_rows.setdefault((order_id, item_id), number)
        if first_item_row != number:
            parsed.malformed.append((number, order_id, f"This order item ID repeats data row {first_item_row}."))
            continue
        rows = parsed.orders.setdefault(order_id, [])
        known = next((r.recipient for r in rows if r.recipient), None)
        if known and recipient and known != recipient:
            parsed.malformed.append((number, order_id, "The recipient address differs from another line of the same order."))
            continue
        rows.append(
            OrderRow(number, order_id, item_id, value["purchase-date"], value["sku"], int(value["quantity-purchased"]), recipient)
        )
    return parsed
