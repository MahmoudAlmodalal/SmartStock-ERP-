"""Pure validation and canonical-form rules for receipts. No database access."""

import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from re import fullmatch

from smartstock.access import AccessError, public_uuid

RECEIPT_FIELDS = (
    "company_id",
    "product_id",
    "warehouse_id",
    "location_id",
    "operation_ref",
    "quantity",
    "expected_unit_code",
)
WHOLE_UNITS = ("pcs",)
MAX_QUANTITY = Decimal(999999)
DEFAULT_PAGE_SIZE = 25
MAX_PAGE_SIZE = 100
IDENTITY_FIELDS = ("serial_numbers", "batch_number")


def _invalid(field: str, reason: str) -> AccessError:
    return AccessError("validation_error", 400, "Invalid request.", {field: reason})


def check_receipt_fields(payload: dict) -> None:
    """Reject a caller-supplied rate and any field the contract does not define."""
    for key in payload:
        if key not in (*RECEIPT_FIELDS, *IDENTITY_FIELDS, "unit_cost", "purchase_currency", "purchase_order", "purchase_order_item", "confirm_zero_cost"):
            raise _invalid(str(key), "Not accepted. The server sets the rate.")
    for key in RECEIPT_FIELDS:
        if payload.get(key) in (None, ""):
            raise _invalid(key, "Required.")


def parse_quantity(value: object, unit_code: str) -> Decimal:
    """Accept an exact positive decimal string, whole for whole-piece units."""
    if not isinstance(value, str) or not fullmatch(r"\d{1,9}(\.\d{1,6})?", value):
        raise _invalid("quantity", "Send an exact decimal string.")
    try:
        quantity = Decimal(value)
    except InvalidOperation:
        raise _invalid("quantity", "Send an exact decimal string.") from None
    if quantity <= 0 or quantity > MAX_QUANTITY:
        raise _invalid("quantity", "Must be positive and at most 999999.")
    if unit_code in WHOLE_UNITS and quantity != quantity.to_integral_value():
        raise _invalid("quantity", "This unit takes whole quantities.")
    return quantity


def format_quantity(quantity: Decimal) -> str:
    text = format(quantity.normalize(), "f")
    return text if "." not in text else text.rstrip("0").rstrip(".")


def parse_unit(value: object) -> str:
    if not isinstance(value, str) or not fullmatch(r"[A-Za-z0-9._-]{1,16}", value):
        raise _invalid("expected_unit_code", "Invalid unit code.")
    return value


def parse_rate(value: object) -> Decimal | None:
    """Return the approved rate, or None when it is missing or nonpositive."""
    try:
        rate = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return rate if rate.is_finite() and rate > 0 else None


def stock_identity(value: object, field: str) -> str:
    if not isinstance(value, str) or not fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,79}", value.strip()):
        raise _invalid(field, "Use 1 to 80 letters, digits or . _ / -.")
    return value.strip()


def batch_name(item: str, batch: str) -> str:
    # ERPNext batches are site-wide, so namespace each supplier lot by the native item.
    prefix = hashlib.sha256(item.encode()).hexdigest()[:20]
    return f"SS-{prefix}-{batch}"


def serial_numbers(raw):
    if not isinstance(raw, list) or not 1 <= len(raw) <= 1000:
        raise _invalid("serial_numbers", "Supply a serial number per unit, up to 1000.")
    serials = [stock_identity(value, "serial_numbers") for value in raw]
    if len({value.casefold() for value in serials}) != len(serials):
        raise _invalid("serial_numbers", "Each serial number must be unique.")
    return sorted(serials)


def canonical_request(payload: dict) -> dict:
    check_receipt_fields(payload)
    unit = parse_unit(payload["expected_unit_code"])
    request = {
        "company_id": public_uuid(payload["company_id"], "company_id"),
        "product_id": public_uuid(payload["product_id"], "product_id"),
        "warehouse_id": public_uuid(payload["warehouse_id"], "warehouse_id"),
        "location_id": public_uuid(payload["location_id"], "location_id"),
        "operation_ref": public_uuid(payload["operation_ref"], "operation_ref"),
        "quantity": format_quantity(parse_quantity(payload["quantity"], unit)),
        "expected_unit_code": unit,
    }
    if "serial_numbers" in payload:
        request["serial_numbers"] = serial_numbers(payload["serial_numbers"])
    if "batch_number" in payload:
        request["batch_number"] = stock_identity(payload["batch_number"], "batch_number")
    if "purchase_order" in payload or "purchase_order_item" in payload:
        for key in ("purchase_order", "purchase_order_item"):
            value = payload.get(key)
            if not isinstance(value, str) or not 1 <= len(value.strip()) <= 140:
                raise _invalid(key, "Select an open purchase order row.")
            request[key] = value.strip()
    if "unit_cost" in payload or "purchase_currency" in payload:
        cost, currency = payload.get("unit_cost"), payload.get("purchase_currency")
        if "purchase_order" in request or not isinstance(cost, str) or not fullmatch(r"[0-9]{1,12}(\.[0-9]{1,9})?", cost):
            raise _invalid("unit_cost", "Enter a non-negative decimal cost for ad-hoc receipts only.")
        if not isinstance(currency, str) or not fullmatch("[A-Z]{3}", currency):
            raise _invalid("purchase_currency", "Select a currency.")
        request.update(unit_cost=format_quantity(Decimal(cost)), purchase_currency=currency)
    if "confirm_zero_cost" in payload:
        if payload["confirm_zero_cost"] is not True:
            raise _invalid("confirm_zero_cost", "Explicit confirmation required.")
        request["confirm_zero_cost"] = True
    return request


def request_hash(canonical: dict) -> str:
    """Hash the input that identifies a receipt. The operation reference is the key."""
    body = {k: v for k, v in canonical.items() if k != "operation_ref"}
    return hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def page_window(page: object, page_size: object) -> tuple[int, int, int]:
    """Return page, page size and row offset for the shared pagination contract."""
    page = _int(page, "page", 1)
    size = _int(page_size, "page_size", DEFAULT_PAGE_SIZE)
    if page < 1:
        raise _invalid("page", "Must be at least 1.")
    if not 1 <= size <= MAX_PAGE_SIZE:
        raise _invalid("page_size", f"Must be 1 to {MAX_PAGE_SIZE}.")
    return page, size, (page - 1) * size


def _int(value: object, field: str, default: int) -> int:
    if value in (None, ""):
        return default
    try:
        return int(str(value))
    except ValueError:
        raise _invalid(field, "Expected an integer.") from None


@dataclass(frozen=True)
class SerialReceivingCounts:
    remaining_on_order: int
    physically_missing: int
    unidentified_on_hold: int
    identified_unposted: int


def review_serial_receiving_counts(
    ordered: int, physically_seen: int, verified: tuple[str, ...], posted: tuple[str, ...],
) -> SerialReceivingCounts:
    """Separate physical observation and posted receipts for one trusted order line.

    The caller supplies verified identities and already-posted native evidence in
    the same scope. This does not save a supervisor exception, infer an identity,
    authorize stocking or change any purchase order.
    """
    if (type(ordered) is not int or type(physically_seen) is not int
        or not 0 <= physically_seen <= ordered <= MAX_QUANTITY):
        raise _invalid("physically_seen", "Review the received quantity against the order.")
    if type(verified) is not tuple or type(posted) is not tuple or not 0 <= len(posted) <= len(verified) <= physically_seen:
        raise _invalid("serial_numbers", "Review the identified and posted serial counts.")

    def exact_serials(values: tuple[str, ...]) -> set[str]:
        if not values:
            return set()
        validated = serial_numbers(list(values))
        if set(validated) != set(values):
            raise _invalid("serial_numbers", "Use the verified serial exactly as recorded.")
        return set(validated)

    verified_set = exact_serials(verified)
    posted_set = exact_serials(posted)
    if not posted_set <= verified_set:
        raise _invalid("serial_numbers", "A posted serial does not match this receiving review.")
    return SerialReceivingCounts(
        remaining_on_order=ordered - len(posted_set),
        physically_missing=ordered - physically_seen,
        unidentified_on_hold=physically_seen - len(verified_set),
        identified_unposted=len(verified_set - posted_set),
    )
