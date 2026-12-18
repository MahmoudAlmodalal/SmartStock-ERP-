"""SS-04 (#40) receiving, inspection, quarantine and put-away policy.

Pure, fail-closed state machine with no Frappe dependency. Native Purchase
Receipts / put-away rehearsals keep ERPNext posting; this module owns the
operator-workflow rules on top of the existing put-away preview:

- zones are separate: incoming hold, saleable storage, quarantine and
  outgoing staging; only saleable storage can be sold,
- actual delivered quantities are recorded (shortages stay open), damaged
  units are isolated in quarantine, unexpected products are flagged for
  procurement investigation instead of becoming stock,
- serials are scanned individually; unreadable serials go to supervisor
  review and employees never invent product identities,
- ``preview_putaway`` never mutates; ``confirm_putaway`` is idempotent per
  operation id, so a lost response can be replayed safely, and movements
  exceeding the receipt line's remaining held quantity are rejected (the
  second of two racing requests loses),
- one receipt can be distributed across multiple shelves, interrupted
  put-away resumes from preserved placements, and every movement stays
  tied to its exact receipt line (one receipt cannot consume another's),
- put-away never creates a second purchase receipt or supplier invoice.

Acceptance sketch (#40): four held units, move two, replay the operation
after a simulated lost response -> two held and two available.
"""

from dataclasses import dataclass, field

ZONES = ("incoming_hold", "saleable", "quarantine", "outgoing_staging")


class ReceivingError(ValueError):
    """Invalid receiving input or a policy refusal with a stable reason."""


def _text(value, field_name, limit=140):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise ReceivingError(f"invalid_{field_name}")
    return value.strip()


def _qty(value, field_name="quantity", allow_zero=False):
    if type(value) is not int or value < (0 if allow_zero else 1):
        raise ReceivingError(f"invalid_{field_name}")
    return value


def zone_can_sell(zone):
    return zone == "saleable"


@dataclass
class ReceiptLineState:
    receipt_id: str
    line_id: str
    sku: str
    expected_qty: int
    actual_qty: int = 0
    held_qty: int = 0  # incoming hold, awaiting put-away
    available_qty: int = 0  # saleable storage
    quarantine_qty: int = 0  # damaged / unreadable, cannot be sold
    unexpected_qty: int = 0  # not on the order; procurement investigates
    shortage_qty: int = 0  # expected but not delivered; stays open
    serials: tuple = ()
    unreadable_serials: int = 0  # units awaiting supervisor review
    placements: dict = field(default_factory=dict)  # shelf -> quantity
    on_hold: bool = False  # active hold blocks put-away movements

    @property
    def remaining_putaway_qty(self):
        return self.held_qty


@dataclass(frozen=True)
class ReceiptOutcome:
    state: ReceiptLineState
    investigation_required: bool  # unexpected product or unreadable serials
    creates_purchase_receipt: bool = False  # recording never re-creates one
    creates_supplier_invoice: bool = False


@dataclass(frozen=True)
class PutawayPreview:
    receipt_id: str
    line_id: str
    quantity: int
    allocations: tuple  # tuple[tuple[shelf, quantity], ...]
    held_before: int
    held_after: int
    destination_zone: str


@dataclass(frozen=True)
class PutawayOutcome:
    operation_id: str
    receipt_id: str
    line_id: str
    quantity: int
    allocations: tuple
    held_qty: int
    available_qty: int
    quarantine_qty: int
    replayed: bool = False
    creates_purchase_receipt: bool = False
    creates_supplier_invoice: bool = False


class ReceivingRegister:
    """Receipt-line-scoped receiving and put-away state."""

    def __init__(self):
        self._lines = {}  # (receipt_id, line_id) -> ReceiptLineState
        self._operations = {}  # operation_id -> (payload, PutawayOutcome)
        self._serial_owner = {}  # serial -> (receipt_id, line_id)

    # -- receiving -----------------------------------------------------
    def record_receipt(self, receipt_id, line_id, sku, *, expected_qty, actual_qty,
                       damaged_qty=0, unexpected_qty=0, serials=(),
                       unreadable_serials=0, serial_tracked=False,
                       direct_to_shelf=None):
        """Record an actual delivery.

        Default is the receiving bench (incoming hold). ``direct_to_shelf``
        enables direct final-shelf receipt for the undamaged, readable part.
        Damaged and unreadable-serial units are quarantined, never saleable.
        """
        receipt_id = _text(receipt_id, "receipt_id", 64)
        line_id = _text(line_id, "line_id", 64)
        sku = _text(sku, "sku", 64).upper()
        _qty(expected_qty, "expected_qty", allow_zero=True)
        _qty(actual_qty, "actual_qty", allow_zero=True)
        _qty(damaged_qty, "damaged_qty", allow_zero=True)
        _qty(unexpected_qty, "unexpected_qty", allow_zero=True)
        _qty(unreadable_serials, "unreadable_serials", allow_zero=True)
        if damaged_qty + unreadable_serials > actual_qty:
            raise ReceivingError("damaged_exceeds_actual")
        key = (receipt_id, line_id)
        if key in self._lines:
            raise ReceivingError("receipt_line_already_recorded")
        cleaned = tuple(_text(s, "serial") for s in (serials or ()))
        if serial_tracked:
            # Readable serials cover every unit except the unreadable ones,
            # which wait for a supervisor instead of an invented identity.
            if len(cleaned) != actual_qty - unreadable_serials:
                raise ReceivingError("serial_count_mismatch")
            if len(set(cleaned)) != len(cleaned) or any(
                    s in self._serial_owner for s in cleaned):
                raise ReceivingError("duplicate_serial")
        elif cleaned:
            raise ReceivingError("serials_not_expected")
        good_qty = actual_qty - damaged_qty - unreadable_serials
        state = ReceiptLineState(
            receipt_id=receipt_id, line_id=line_id, sku=sku,
            expected_qty=expected_qty, actual_qty=actual_qty,
            held_qty=0 if direct_to_shelf else good_qty,
            available_qty=good_qty if direct_to_shelf else 0,
            quarantine_qty=damaged_qty + unreadable_serials,
            unexpected_qty=unexpected_qty,
            shortage_qty=max(expected_qty - actual_qty, 0),
            serials=cleaned, unreadable_serials=unreadable_serials,
            placements={_text(direct_to_shelf, "shelf", 64): good_qty}
            if direct_to_shelf and good_qty else {})
        self._lines[key] = state
        for serial in cleaned:
            self._serial_owner[serial] = key
        return ReceiptOutcome(state, investigation_required=bool(
            unexpected_qty or unreadable_serials))

    def state(self, receipt_id, line_id):
        state = self._lines.get((receipt_id, line_id))
        if state is None:
            raise ReceivingError("unknown_receipt_line")
        return state

    def supervisor_review_queue(self):
        """Lines with unreadable serials or unexpected products."""
        return tuple(s for s in self._lines.values()
                     if s.unreadable_serials or s.unexpected_qty)

    def resolve_unreadable(self, receipt_id, line_id, *, serial, supervisor):
        """Supervisor supplies the verified identity; unit leaves quarantine
        to incoming hold. Employees cannot invent it during receiving."""
        _text(supervisor, "supervisor")
        serial = _text(serial, "serial")
        state = self.state(receipt_id, line_id)
        if state.unreadable_serials < 1:
            raise ReceivingError("no_unreadable_serials")
        if serial in self._serial_owner:
            raise ReceivingError("duplicate_serial")
        state.unreadable_serials -= 1
        state.quarantine_qty -= 1
        state.held_qty += 1
        state.serials = state.serials + (serial,)
        self._serial_owner[serial] = (receipt_id, line_id)
        return state

    def set_hold(self, receipt_id, line_id, on_hold):
        state = self.state(receipt_id, line_id)
        state.on_hold = bool(on_hold)
        return state

    # -- put-away ------------------------------------------------------
    def _validate_allocations(self, allocations):
        cleaned = []
        for shelf, qty in allocations or ():
            cleaned.append((_text(shelf, "shelf", 64), _qty(qty, "allocation_qty")))
        if not cleaned:
            raise ReceivingError("empty_putaway")
        shelves = [s for s, _ in cleaned]
        if len(set(shelves)) != len(shelves):
            raise ReceivingError("duplicate_shelf_allocation")
        return tuple(sorted(cleaned))

    def preview_putaway(self, receipt_id, line_id, allocations,
                        destination_zone="saleable"):
        """Preview only: validates against remaining held qty, never mutates."""
        if destination_zone not in ZONES or destination_zone == "incoming_hold":
            raise ReceivingError("invalid_destination_zone")
        state = self.state(receipt_id, line_id)
        allocations = self._validate_allocations(allocations)
        quantity = sum(qty for _, qty in allocations)
        if state.on_hold:
            raise ReceivingError("receipt_line_on_hold")
        if quantity > state.remaining_putaway_qty:
            raise ReceivingError("putaway_exceeds_remaining")
        return PutawayPreview(receipt_id, line_id, quantity, allocations,
                              state.held_qty, state.held_qty - quantity,
                              destination_zone)

    def confirm_putaway(self, operation_id, receipt_id, line_id, allocations,
                        *, actor, destination_zone="saleable"):
        """Confirm a movement; replaying the same operation is a no-op.

        The same operation id with a different payload is a conflict. A
        second, distinct request racing for the remaining quantity is
        rejected once the held quantity no longer covers it.
        """
        operation_id = _text(operation_id, "operation_id", 64)
        _text(actor, "actor")
        allocations = self._validate_allocations(allocations)
        payload = (receipt_id, line_id, allocations, destination_zone)
        prior = self._operations.get(operation_id)
        if prior is not None:
            if prior[0] != payload:
                raise ReceivingError("operation_id_conflict")
            outcome = prior[1]
            return PutawayOutcome(**{**outcome.__dict__, "replayed": True})
        preview = self.preview_putaway(receipt_id, line_id, allocations,
                                       destination_zone)
        state = self.state(receipt_id, line_id)
        state.held_qty -= preview.quantity
        if destination_zone == "saleable":
            state.available_qty += preview.quantity
            for shelf, qty in allocations:
                state.placements[shelf] = state.placements.get(shelf, 0) + qty
        elif destination_zone == "quarantine":
            state.quarantine_qty += preview.quantity
        # outgoing_staging: held decreases, nothing becomes saleable here.
        outcome = PutawayOutcome(
            operation_id, receipt_id, line_id, preview.quantity, allocations,
            state.held_qty, state.available_qty, state.quarantine_qty)
        self._operations[operation_id] = (payload, outcome)
        return outcome

    def resume_state(self, receipt_id, line_id):
        """Interrupted put-away resumes: placements and remaining are kept."""
        state = self.state(receipt_id, line_id)
        return {"held_qty": state.held_qty, "available_qty": state.available_qty,
                "quarantine_qty": state.quarantine_qty,
                "placements": dict(state.placements),
                "remaining_putaway_qty": state.remaining_putaway_qty}
