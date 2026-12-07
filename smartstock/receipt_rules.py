"""Pure validation and canonical-form rules for receipts. No database access."""

import hashlib
import json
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
MAX_QUANTITY = Decimal("999999")
DEFAULT_PAGE_SIZE = 25
MAX_PAGE_SIZE = 100


def _invalid(field: str, reason: str) -> AccessError:
    return AccessError("validation_error", 400, "Invalid request.", {field: reason})


def check_receipt_fields(payload: dict) -> None:
    """Reject a caller-supplied rate and any field the contract does not define."""
    for key in payload:
        if key not in RECEIPT_FIELDS:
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


def canonical_request(payload: dict) -> dict[str, str]:
    check_receipt_fields(payload)
    unit = parse_unit(payload["expected_unit_code"])
    return {
        "company_id": public_uuid(payload["company_id"], "company_id"),
        "product_id": public_uuid(payload["product_id"], "product_id"),
        "warehouse_id": public_uuid(payload["warehouse_id"], "warehouse_id"),
        "location_id": public_uuid(payload["location_id"], "location_id"),
        "operation_ref": public_uuid(payload["operation_ref"], "operation_ref"),
        "quantity": format_quantity(parse_quantity(payload["quantity"], unit)),
        "expected_unit_code": unit,
    }


def request_hash(canonical: dict[str, str]) -> str:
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
