"""SS-07 (#43) customers, quotes, sales orders and amendments policy.

Pure, fail-closed decisions with no Frappe dependency, following the
``catalog_policy`` pattern. Persistence lives elsewhere; this module answers
the sales questions callers must not re-derive:

- individual vs business customers, multiple delivery addresses,
  suspended membership, credit limits;
- expiring, versioned quotes whose approved price is preserved on the
  sales order even if the catalog price later changes;
- one intake workflow for store / phone / messaging channels;
- seller-file imports: malformed structure is rejected before any write,
  invalid orders are isolated as exceptions, duplicate imports rejected;
- partial availability: reserved / staged / shipped are distinct buckets
  and whatever is not in them (or cancelled) is backordered;
- substitutions always need customer consent, even at zero price diff;
- amendments after a deposit produce an advance-payment difference for
  Finance; partial cancellation after partial delivery stops fulfilment
  of the cancelled quantity only.
"""

from dataclasses import dataclass, replace
from datetime import date

CUSTOMER_KINDS = ("individual", "business")
MEMBERSHIP_STATUSES = ("active", "suspended")
CHANNELS = ("store", "phone", "messaging")
QUOTE_STATUSES = ("draft", "approved", "superseded", "expired")


class SalesError(ValueError):
    """Invalid sales input or a policy refusal with a stable reason."""


def _text(value, field_name, limit=140):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise SalesError(f"invalid_{field_name}")
    return value.strip()


def _qty(value, field_name="quantity", *, allow_zero=False):
    if type(value) is not int or value < (0 if allow_zero else 1):
        raise SalesError(f"invalid_{field_name}")
    return value


def _cents(value, field_name="amount"):
    if type(value) is not int or value < 0:
        raise SalesError(f"invalid_{field_name}")
    return value


def _sku(value):
    return _text(value, "sku", 64).upper()


# ---------------------------------------------------------------- customers

@dataclass(frozen=True)
class DeliveryAddress:
    address_id: str
    label: str
    line: str
    city: str

    def __post_init__(self):
        object.__setattr__(self, "address_id", _text(self.address_id, "address_id", 64))
        object.__setattr__(self, "label", _text(self.label, "label", 64))
        object.__setattr__(self, "line", _text(self.line, "address_line"))
        object.__setattr__(self, "city", _text(self.city, "city", 64))


@dataclass(frozen=True)
class Customer:
    customer_id: str
    kind: str  # individual | business
    name: str
    addresses: tuple = ()
    tax_id: str | None = None
    membership_status: str = "active"
    credit_limit_cents: int = 0  # 0 = prepaid only

    def __post_init__(self):
        object.__setattr__(self, "customer_id", _text(self.customer_id, "customer_id", 64))
        if self.kind not in CUSTOMER_KINDS:
            raise SalesError("invalid_customer_kind")
        object.__setattr__(self, "name", _text(self.name, "name"))
        if self.kind == "business":
            object.__setattr__(self, "tax_id", _text(self.tax_id, "tax_id", 64))
        elif self.tax_id is not None:
            object.__setattr__(self, "tax_id", _text(self.tax_id, "tax_id", 64))
        if self.membership_status not in MEMBERSHIP_STATUSES:
            raise SalesError("invalid_membership_status")
        _cents(self.credit_limit_cents, "credit_limit")
        addresses = tuple(self.addresses or ())
        for address in addresses:
            if not isinstance(address, DeliveryAddress):
                raise SalesError("invalid_address")
        ids = [a.address_id for a in addresses]
        if len(set(ids)) != len(ids):
            raise SalesError("duplicate_address_id")
        object.__setattr__(self, "addresses", addresses)

    @property
    def suspended(self):
        return self.membership_status == "suspended"

    def address(self, address_id):
        for address in self.addresses:
            if address.address_id == address_id:
                return address
        raise SalesError("unknown_delivery_address")


def require_active(customer):
    if not isinstance(customer, Customer):
        raise SalesError("invalid_customer")
    if customer.suspended:
        raise SalesError("membership_suspended")
    return customer


@dataclass(frozen=True)
class CreditDecision:
    allowed: bool
    reason: str
    exposure_cents: int  # outstanding + new total - deposit
    credit_limit_cents: int


def check_credit(customer, *, outstanding_cents, order_total_cents, deposit_cents=0):
    """Exposure after the deposit must fit the limit; suspended never passes."""
    require_active(customer)
    _cents(outstanding_cents, "outstanding")
    _cents(order_total_cents, "order_total")
    _cents(deposit_cents, "deposit")
    if deposit_cents > order_total_cents:
        raise SalesError("deposit_exceeds_total")
    exposure = outstanding_cents + order_total_cents - deposit_cents
    if exposure <= customer.credit_limit_cents:
        return CreditDecision(True, "within_credit_limit", exposure,
                              customer.credit_limit_cents)
    return CreditDecision(False, "credit_limit_exceeded", exposure,
                          customer.credit_limit_cents)


# ------------------------------------------------------------------- quotes

@dataclass(frozen=True)
class SalesLine:
    sku: str
    quantity: int
    unit_price_cents: int

    def __post_init__(self):
        object.__setattr__(self, "sku", _sku(self.sku))
        _qty(self.quantity)
        _cents(self.unit_price_cents, "unit_price")

    @property
    def total_cents(self):
        return self.quantity * self.unit_price_cents


def _lines(lines):
    lines = tuple(lines or ())
    if not lines or not all(isinstance(line, SalesLine) for line in lines):
        raise SalesError("invalid_lines")
    return lines


@dataclass(frozen=True)
class Quote:
    quote_id: str
    customer_id: str
    lines: tuple
    issued_on: date
    expires_on: date
    version: int = 1
    status: str = "draft"

    def __post_init__(self):
        object.__setattr__(self, "quote_id", _text(self.quote_id, "quote_id", 64))
        object.__setattr__(self, "customer_id", _text(self.customer_id, "customer_id", 64))
        object.__setattr__(self, "lines", _lines(self.lines))
        if not isinstance(self.issued_on, date) or not isinstance(self.expires_on, date) \
                or self.expires_on < self.issued_on:
            raise SalesError("invalid_quote_validity")
        _qty(self.version, "version")
        if self.status not in QUOTE_STATUSES:
            raise SalesError("invalid_quote_status")

    @property
    def total_cents(self):
        return sum(line.total_cents for line in self.lines)

    def is_expired(self, on):
        return on > self.expires_on


def approve_quote(quote, customer, *, on):
    require_active(customer)
    if customer.customer_id != quote.customer_id:
        raise SalesError("customer_mismatch")
    if quote.status != "draft":
        raise SalesError("quote_not_draft")
    if quote.is_expired(on):
        raise SalesError("quote_expired")
    return replace(quote, status="approved")


def revise_quote(quote, *, lines, expires_on, on):
    """A revision is a new version; the old version is superseded, not edited."""
    if quote.status in ("superseded", "expired"):
        raise SalesError("quote_not_revisable")
    if expires_on < on:
        raise SalesError("invalid_quote_validity")
    superseded = replace(quote, status="superseded")
    revised = replace(quote, lines=_lines(lines), issued_on=on,
                      expires_on=expires_on, version=quote.version + 1,
                      status="draft")
    return superseded, revised


# ------------------------------------------------------------------- orders

@dataclass(frozen=True)
class SalesOrder:
    order_id: str
    customer_id: str
    channel: str
    delivery_address_id: str
    lines: tuple
    version: int = 1
    deposit_cents: int = 0
    status: str = "confirmed"  # confirmed | amended_pending_finance | cancelled

    def __post_init__(self):
        object.__setattr__(self, "order_id", _text(self.order_id, "order_id", 64))
        object.__setattr__(self, "customer_id", _text(self.customer_id, "customer_id", 64))
        if self.channel not in CHANNELS:
            raise SalesError("invalid_channel")
        object.__setattr__(self, "delivery_address_id",
                           _text(self.delivery_address_id, "address_id", 64))
        object.__setattr__(self, "lines", _lines(self.lines))
        _qty(self.version, "version")
        _cents(self.deposit_cents, "deposit")
        if self.deposit_cents > self.total_cents:
            raise SalesError("deposit_exceeds_total")

    @property
    def total_cents(self):
        return sum(line.total_cents for line in self.lines)


def create_sales_order(*, order_id, customer, channel, delivery_address_id, lines,
                       outstanding_cents=0, deposit_cents=0):
    """The single intake workflow: store, phone and messaging all land here."""
    require_active(customer)
    customer.address(delivery_address_id)  # must be one of the customer's own
    order = SalesOrder(order_id, customer.customer_id, channel,
                       delivery_address_id, _lines(lines),
                       deposit_cents=deposit_cents)
    decision = check_credit(customer, outstanding_cents=outstanding_cents,
                            order_total_cents=order.total_cents,
                            deposit_cents=deposit_cents)
    if not decision.allowed:
        raise SalesError(decision.reason)
    return order


def order_from_quote(quote, *, order_id, customer, channel, delivery_address_id,
                     on, catalog_prices_cents=None, outstanding_cents=0,
                     deposit_cents=0):
    """Approved quote prices are frozen onto the order.

    ``catalog_prices_cents`` is accepted only to prove it is ignored: a later
    catalog change never reprices an approved quote.
    """
    if quote.status != "approved":
        raise SalesError("quote_not_approved")
    if quote.is_expired(on):
        raise SalesError("quote_expired")
    if customer.customer_id != quote.customer_id:
        raise SalesError("customer_mismatch")
    return create_sales_order(
        order_id=order_id, customer=customer, channel=channel,
        delivery_address_id=delivery_address_id, lines=quote.lines,
        outstanding_cents=outstanding_cents, deposit_cents=deposit_cents)


# ------------------------------------------------- availability / fulfilment

@dataclass(frozen=True)
class FulfillmentState:
    """Distinct buckets per line; the remainder is backordered.

    ``reserved`` = allocated on shelf, ``staged`` = picked to staging,
    ``shipped`` = handed off. They never merge into one another implicitly.
    """

    ordered: int
    reserved: int = 0
    staged: int = 0
    shipped: int = 0
    cancelled: int = 0

    def __post_init__(self):
        _qty(self.ordered, "ordered")
        for field in ("reserved", "staged", "shipped", "cancelled"):
            _qty(getattr(self, field), field, allow_zero=True)
        if self.reserved + self.staged + self.shipped + self.cancelled > self.ordered:
            raise SalesError("fulfillment_exceeds_ordered")

    @property
    def backordered(self):
        return self.ordered - self.reserved - self.staged - self.shipped - self.cancelled

    @property
    def open_quantity(self):
        """Still to fulfil (excludes shipped and cancelled)."""
        return self.backordered + self.reserved + self.staged


def plan_allocation(ordered, available):
    """Partial availability: reserve what exists, backorder the rest."""
    _qty(ordered, "ordered")
    _qty(available, "available", allow_zero=True)
    reserved = min(ordered, available)
    return FulfillmentState(ordered=ordered, reserved=reserved)


def reserve(state, quantity, *, available):
    _qty(quantity)
    _qty(available, "available", allow_zero=True)
    if quantity > state.backordered:
        raise SalesError("reserve_exceeds_backordered")
    if quantity > available:
        raise SalesError("insufficient_availability")
    return replace(state, reserved=state.reserved + quantity)


def stage(state, quantity):
    _qty(quantity)
    if quantity > state.reserved:
        raise SalesError("stage_exceeds_reserved")
    return replace(state, reserved=state.reserved - quantity,
                   staged=state.staged + quantity)


def ship(state, quantity):
    _qty(quantity)
    if quantity > state.staged:
        raise SalesError("ship_exceeds_staged")
    return replace(state, staged=state.staged - quantity,
                   shipped=state.shipped + quantity)


@dataclass(frozen=True)
class CancellationResult:
    state: FulfillmentState
    cancelled_quantity: int
    released_reserved: int   # back to available stock
    return_to_shelf: int     # staged units needing physical return control


def cancel_quantity(state, quantity):
    """Cancel open quantity only; shipped units are never cancelled.

    Cancelling after a partial delivery stops fulfilment of the cancelled
    quantity alone — shipped stays shipped, the rest stays open. Backordered
    quantity cancels first, then reserved, then staged (which must be
    physically returned to the shelf under control).
    """
    _qty(quantity)
    if quantity > state.open_quantity:
        raise SalesError("cancel_exceeds_open_quantity")
    remaining = quantity
    from_backordered = min(remaining, state.backordered)
    remaining -= from_backordered
    from_reserved = min(remaining, state.reserved)
    remaining -= from_reserved
    from_staged = remaining
    new_state = replace(state,
                        reserved=state.reserved - from_reserved,
                        staged=state.staged - from_staged,
                        cancelled=state.cancelled + quantity)
    return CancellationResult(new_state, quantity, from_reserved, from_staged)


# ------------------------------------------------------------- substitutions

@dataclass(frozen=True)
class Substitution:
    original_sku: str
    substitute_sku: str
    quantity: int
    price_difference_cents: int  # per unit, substitute - original (may be 0)
    consent_reference: str


def propose_substitution(*, original_sku, substitute_sku, quantity,
                         original_unit_price_cents, substitute_unit_price_cents,
                         customer_consent=False, consent_reference=None):
    """Consent is mandatory even when the price difference is zero."""
    _qty(quantity)
    _cents(original_unit_price_cents, "unit_price")
    _cents(substitute_unit_price_cents, "unit_price")
    if _sku(original_sku) == _sku(substitute_sku):
        raise SalesError("substitute_same_as_original")
    if customer_consent is not True or not (isinstance(consent_reference, str)
                                            and consent_reference.strip()):
        raise SalesError("substitution_consent_required")
    return Substitution(_sku(original_sku), _sku(substitute_sku), quantity,
                        substitute_unit_price_cents - original_unit_price_cents,
                        consent_reference.strip())


# --------------------------------------------------------------- amendments

@dataclass(frozen=True)
class AmendmentResult:
    order: SalesOrder
    previous_version: int
    total_difference_cents: int
    # Signed amount Finance must settle against the advance payment:
    # positive = additional advance due, negative = refund/credit due.
    advance_payment_difference_cents: int
    finance_action_required: bool


def amend_order(order, *, lines, delivered_quantity=0):
    """Versioned amendment; a deposit turns the diff into a Finance item."""
    if order.status == "cancelled":
        raise SalesError("order_cancelled")
    _qty(delivered_quantity, "delivered_quantity", allow_zero=True)
    new_lines = _lines(lines)
    if sum(line.quantity for line in new_lines) < delivered_quantity:
        raise SalesError("amendment_below_delivered_quantity")
    difference = sum(line.total_cents for line in new_lines) - order.total_cents
    finance = order.deposit_cents > 0 and difference != 0
    # The deposit cannot exceed the amended total; excess is Finance's refund.
    amended = replace(order, lines=new_lines, version=order.version + 1,
                      deposit_cents=min(order.deposit_cents,
                                        sum(line.total_cents for line in new_lines)),
                      status="amended_pending_finance" if finance else "confirmed")
    return AmendmentResult(
        order=amended, previous_version=order.version,
        total_difference_cents=difference,
        advance_payment_difference_cents=difference if order.deposit_cents else 0,
        finance_action_required=finance)


# ------------------------------------------------------------ seller import

@dataclass(frozen=True)
class ImportException:
    external_ref: str | None
    errors: tuple


@dataclass(frozen=True)
class SellerImportResult:
    import_id: str | None
    structure_valid: bool
    duplicate: bool
    accepted: tuple      # tuple[dict, ...] normalised orders safe to write
    exceptions: tuple    # tuple[ImportException, ...] isolated invalid orders

    @property
    def writes_allowed(self):
        """Malformed structure / duplicate import: nothing may be written."""
        return self.structure_valid and not self.duplicate


def _validate_import_order(raw):
    errors = []
    if not isinstance(raw, dict):
        return None, ("order_not_object",)
    ref = raw.get("external_ref")
    if not isinstance(ref, str) or not ref.strip():
        errors.append("invalid_external_ref")
    customer_id = raw.get("customer_id")
    if not isinstance(customer_id, str) or not customer_id.strip():
        errors.append("invalid_customer_id")
    if raw.get("channel") not in CHANNELS:
        errors.append("invalid_channel")
    lines = raw.get("lines")
    normalised_lines = []
    if not isinstance(lines, list) or not lines:
        errors.append("invalid_lines")
    else:
        for line in lines:
            if not isinstance(line, dict):
                errors.append("line_not_object")
                continue
            try:
                normalised_lines.append(SalesLine(
                    line.get("sku"), line.get("quantity"),
                    line.get("unit_price_cents")))
            except SalesError as exc:
                errors.append(str(exc))
    if errors:
        return None, tuple(errors)
    return {"external_ref": ref.strip(), "customer_id": customer_id.strip(),
            "channel": raw["channel"], "lines": tuple(normalised_lines)}, ()


def validate_seller_import(payload, *, seen_import_ids=(), seen_external_refs=()):
    """Structure first (no writes on malformation), then isolate bad orders."""
    if not isinstance(payload, dict) \
            or not isinstance(payload.get("import_id"), str) \
            or not payload["import_id"].strip() \
            or not isinstance(payload.get("orders"), list):
        return SellerImportResult(None, False, False, (),
                                  (ImportException(None, ("malformed_structure",)),))
    import_id = payload["import_id"].strip()
    if import_id in {str(i).strip() for i in seen_import_ids}:
        return SellerImportResult(import_id, True, True, (),
                                  (ImportException(None, ("duplicate_import",)),))
    accepted, exceptions = [], []
    seen_refs = {str(r).strip() for r in seen_external_refs}
    for raw in payload["orders"]:
        order, errors = _validate_import_order(raw)
        ref = raw.get("external_ref") if isinstance(raw, dict) else None
        ref = ref.strip() if isinstance(ref, str) and ref.strip() else None
        if order is not None and order["external_ref"] in seen_refs:
            order, errors = None, ("duplicate_external_ref",)
        if order is None:
            exceptions.append(ImportException(ref, errors))
        else:
            seen_refs.add(order["external_ref"])
            accepted.append(order)
    return SellerImportResult(import_id, True, False,
                              tuple(accepted), tuple(exceptions))
