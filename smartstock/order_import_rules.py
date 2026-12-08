"""Seller-file parsing for the order importer. No Frappe here, so the rules run in plain unit tests.

Layout (synthetic, to be confirmed against the pilot seller's real file before live import):
a header row with `order-id`, `order-item-id`, `purchase-date`, `sku` and `quantity-purchased`,
separated by tabs or commas. Extra columns are ignored and never stored.
"""

import csv
import hashlib
import io
import re
from dataclasses import dataclass, field

REQUIRED = ("order-id", "order-item-id", "purchase-date", "sku", "quantity-purchased")
MAX_BYTES = 1_000_000
MAX_ROWS = 2000
ORDER_ID = re.compile(r"^[0-9A-Za-z][0-9A-Za-z\-_.]{0,59}$")
ITEM_ID = re.compile(r"^[0-9A-Za-z][0-9A-Za-z\-_.]{0,59}$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2})?(Z|[+-]\d{2}:?\d{2})?)?$")
CHANNEL = "amazon"
MARKETPLACE = re.compile(r"^[A-Z0-9]{2,20}$")
SELLER = re.compile(r"^[0-9A-Za-z][0-9A-Za-z\-_. ]{0,59}$")


class FileError(ValueError):
    """The whole file cannot be read."""


@dataclass
class OrderRow:
    row: int
    order_id: str
    item_id: str
    purchased_at: str
    sku: str
    quantity: int


@dataclass
class ParsedFile:
    orders: dict[str, list[OrderRow]] = field(default_factory=dict)
    malformed: list[tuple[int, str, str]] = field(default_factory=list)  # row, order id or "", detail
    rows: int = 0


def dedupe_key(company: str, seller_account: str, marketplace: str, order_id: str) -> str:
    parts = (company, CHANNEL, seller_account.strip().upper(), marketplace, order_id)
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()


def parse(text: str) -> ParsedFile:
    if len(text.encode()) > MAX_BYTES:
        raise FileError("The file is larger than 1 MB.")
    text = text.lstrip("\ufeff")
    first = text.split("\n", 1)[0]
    reader = csv.reader(io.StringIO(text), delimiter="\t" if "\t" in first else ",")
    try:
        header = [h.strip().lower() for h in next(reader)]
    except StopIteration:
        raise FileError("The file is empty.") from None
    missing = [c for c in REQUIRED if c not in header]
    if missing:
        raise FileError("Missing columns: " + ", ".join(missing))
    index = {c: header.index(c) for c in REQUIRED}
    parsed = ParsedFile()
    for number, cells in enumerate(reader, start=1):
        if not any(c.strip() for c in cells):
            continue
        parsed.rows += 1
        if parsed.rows > MAX_ROWS:
            raise FileError(f"The file has more than {MAX_ROWS} rows.")
        if len(cells) < len(header):
            parsed.malformed.append((number, "", "The row has too few columns."))
            continue
        value = {c: cells[i].strip() for c, i in index.items()}
        order_id = value["order-id"]
        problem = None
        if not ORDER_ID.match(order_id):
            problem, order_id = "The order ID is missing or not valid.", ""
        elif not ITEM_ID.match(value["order-item-id"]):
            problem = "The order item ID is missing or not valid."
        elif not DATE.match(value["purchase-date"]):
            problem = "The purchase date is not an ISO date."
        elif not value["sku"] or len(value["sku"]) > 64:
            problem = "The SKU is missing or longer than 64 characters."
        elif not re.fullmatch(r"[1-9]\d{0,5}", value["quantity-purchased"]):
            problem = "The quantity must be a whole number greater than zero."
        if problem:
            parsed.malformed.append((number, order_id, problem))
            continue
        parsed.orders.setdefault(order_id, []).append(
            OrderRow(number, order_id, value["order-item-id"], value["purchase-date"], value["sku"], int(value["quantity-purchased"]))
        )
    return parsed
