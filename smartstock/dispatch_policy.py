"""SS-08 (#44) picking, staging, dispatch and carrier policy.

Pure, fail-closed decisions with no Frappe dependency, following the
``catalog_policy`` pattern. Persistence / carrier APIs live elsewhere; this
module answers the warehouse questions callers must not re-derive:

- location pick instructions, barcode/serial verification that rejects the
  wrong unit, missing-unit reporting, reassignment of unfinished picking;
- partial dispatch of approved staged quantity only, multiple parcels,
  per-parcel tracking;
- label purchase is separate from carrier handoff, and exactly one
  Delivery Note is created at handoff;
- an uncertain label purchase recovers idempotently — never a duplicate
  charge for the same idempotency key;
- carrier rejection and label cancellation are independent operations
  that touch neither the order nor other parcels;
- incomplete bundles/builds are ineligible for dispatch;
- cancelling the remainder keeps physical return controls for staged
  units (they are not restocked until scanned back).

Mandatory scenario: order 5, reserve 4, stage 3, dispatch 2 leaves
2 dispatched / 1 staged / 1 reserved on shelf / 1 backordered.
"""

from dataclasses import dataclass, replace

PICK_STATUSES = ("pending", "in_progress", "completed", "missing_reported")
PARCEL_STATUSES = ("label_created", "handed_off", "in_transit",
                   "out_for_delivery", "delivered", "rejected_by_carrier")
LABEL_STATUSES = ("purchased", "uncertain", "cancelled", "rejected")
# Forward-only tracking progression (rejection is handled separately).
_TRACKING_ORDER = ("label_created", "handed_off", "in_transit",
                   "out_for_delivery", "delivered")


class DispatchError(ValueError):
    """Invalid dispatch input or a policy refusal with a stable reason."""


def _text(value, field_name, limit=140):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise DispatchError(f"invalid_{field_name}")
    return value.strip()


def _qty(value, field_name="quantity", *, allow_zero=False):
    if type(value) is not int or value < (0 if allow_zero else 1):
        raise DispatchError(f"invalid_{field_name}")
    return value


def _cents(value, field_name="amount"):
    if type(value) is not int or value < 0:
        raise DispatchError(f"invalid_{field_name}")
    return value


def _sku(value):
    return _text(value, "sku", 64).upper()


# ------------------------------------------------------------------ picking

@dataclass(frozen=True)
class PickInstruction:
    sku: str
    quantity: int
    location: str
    expected_barcode: str
    expected_serials: tuple = ()

    def __post_init__(self):
        object.__setattr__(self, "sku", _sku(self.sku))
        _qty(self.quantity)
        object.__setattr__(self, "location", _text(self.location, "location", 64))
        object.__setattr__(self, "expected_barcode",
                           _text(self.expected_barcode, "barcode", 64))
        serials = tuple(_text(s, "serial", 140) for s in (self.expected_serials or ()))
        if serials and len(serials) != self.quantity:
            raise DispatchError("serial_count_mismatch")
        if len(set(serials)) != len(serials):
            raise DispatchError("duplicate_serial")
        object.__setattr__(self, "expected_serials", serials)


def pick_instructions(allocations):
    """Location-ordered pick list from (sku, qty, location, barcode[, serials])."""
    instructions = []
    for allocation in allocations or ():
        if isinstance(allocation, PickInstruction):
            instructions.append(allocation)
        elif isinstance(allocation, dict):
            instructions.append(PickInstruction(
                allocation.get("sku"), allocation.get("quantity"),
                allocation.get("location"), allocation.get("expected_barcode"),
                tuple(allocation.get("expected_serials") or ())))
        else:
            raise DispatchError("invalid_allocation")
    if not instructions:
        raise DispatchError("no_pick_instructions")
    return tuple(sorted(instructions, key=lambda i: (i.location, i.sku)))


@dataclass(frozen=True)
class PickTask:
    task_id: str
    order_id: str
    instruction: PickInstruction
    assignee: str
    status: str = "pending"
    picked_quantity: int = 0
    missing_quantity: int = 0

    def __post_init__(self):
        object.__setattr__(self, "task_id", _text(self.task_id, "task_id", 64))
        object.__setattr__(self, "order_id", _text(self.order_id, "order_id", 64))
        if not isinstance(self.instruction, PickInstruction):
            raise DispatchError("invalid_instruction")
        object.__setattr__(self, "assignee", _text(self.assignee, "assignee", 140))
        if self.status not in PICK_STATUSES:
            raise DispatchError("invalid_pick_status")
        _qty(self.picked_quantity, "picked_quantity", allow_zero=True)
        _qty(self.missing_quantity, "missing_quantity", allow_zero=True)
        if self.picked_quantity + self.missing_quantity > self.instruction.quantity:
            raise DispatchError("picked_exceeds_instruction")

    @property
    def remaining(self):
        return self.instruction.quantity - self.picked_quantity - self.missing_quantity

    @property
    def finished(self):
        return self.status == "completed" or self.remaining == 0


def verify_pick(task, *, scanned_barcode, quantity, scanned_serials=()):
    """Wrong barcode or serial is rejected outright; nothing is picked."""
    if task.finished:
        raise DispatchError("pick_already_finished")
    _qty(quantity)
    if quantity > task.remaining:
        raise DispatchError("pick_exceeds_remaining")
    if _text(scanned_barcode, "barcode", 64) != task.instruction.expected_barcode:
        raise DispatchError("wrong_barcode")
    serials = tuple(_text(s, "serial", 140) for s in (scanned_serials or ()))
    if task.instruction.expected_serials:
        if len(serials) != quantity or len(set(serials)) != len(serials):
            raise DispatchError("serial_count_mismatch")
        if not set(serials) <= set(task.instruction.expected_serials):
            raise DispatchError("wrong_serial")
    elif serials:
        raise DispatchError("serials_not_expected")
    picked = task.picked_quantity + quantity
    status = "completed" if picked + task.missing_quantity == task.instruction.quantity \
        else "in_progress"
    return replace(task, picked_quantity=picked, status=status)


@dataclass(frozen=True)
class MissingUnitReport:
    task: PickTask
    missing_quantity: int
    # Missing units fall back to backorder / replenishment; they cannot stage.
    backorder_quantity: int
    stageable_quantity: int


def report_missing(task, *, found_quantity):
    """Units not at the location are reported, never silently short-picked."""
    _qty(found_quantity, "found_quantity", allow_zero=True)
    if task.finished:
        raise DispatchError("pick_already_finished")
    if found_quantity > task.remaining:
        raise DispatchError("found_exceeds_remaining")
    missing = task.remaining - found_quantity
    if missing == 0:
        raise DispatchError("nothing_missing")
    updated = replace(task, picked_quantity=task.picked_quantity + found_quantity,
                      missing_quantity=task.missing_quantity + missing,
                      status="missing_reported")
    return MissingUnitReport(updated, missing, missing, updated.picked_quantity)


def reassign_pick(task, *, new_assignee):
    """Only unfinished picking moves; picked quantity is preserved."""
    if task.finished:
        raise DispatchError("pick_already_finished")
    assignee = _text(new_assignee, "assignee", 140)
    if assignee == task.assignee:
        raise DispatchError("same_assignee")
    return replace(task, assignee=assignee)


# ------------------------------------------------------- fulfilment buckets

@dataclass(frozen=True)
class DispatchState:
    """Ordered split into dispatched / staged / reserved / backordered."""

    ordered: int
    reserved: int = 0    # allocated, still on shelf
    staged: int = 0      # picked to staging, not yet dispatched
    dispatched: int = 0  # handed to carrier
    cancelled: int = 0

    def __post_init__(self):
        _qty(self.ordered, "ordered")
        for field in ("reserved", "staged", "dispatched", "cancelled"):
            _qty(getattr(self, field), field, allow_zero=True)
        if self.reserved + self.staged + self.dispatched + self.cancelled > self.ordered:
            raise DispatchError("dispatch_exceeds_ordered")

    @property
    def backordered(self):
        return (self.ordered - self.reserved - self.staged
                - self.dispatched - self.cancelled)

    @property
    def open_quantity(self):
        return self.backordered + self.reserved + self.staged


def reserve(state, quantity, *, available):
    _qty(quantity)
    _qty(available, "available", allow_zero=True)
    if quantity > state.backordered:
        raise DispatchError("reserve_exceeds_backordered")
    if quantity > available:
        raise DispatchError("insufficient_availability")
    return replace(state, reserved=state.reserved + quantity)


def stage(state, quantity):
    _qty(quantity)
    if quantity > state.reserved:
        raise DispatchError("stage_exceeds_reserved")
    return replace(state, reserved=state.reserved - quantity,
                    staged=state.staged + quantity)


def dispatch(state, quantity, *, approved_quantity):
    """Partial dispatch: only approved, staged quantity may leave."""
    _qty(quantity)
    _qty(approved_quantity, "approved_quantity", allow_zero=True)
    if quantity > state.staged:
        raise DispatchError("dispatch_exceeds_staged")
    if quantity > approved_quantity:
        raise DispatchError("dispatch_exceeds_approved")
    return replace(state, staged=state.staged - quantity,
                    dispatched=state.dispatched + quantity)


@dataclass(frozen=True)
class RemainderCancellation:
    state: DispatchState
    cancelled_quantity: int
    released_reserved: int      # reservation released back to available
    backordered_cancelled: int
    physical_return_quantity: int  # staged units to scan back to shelf
    restock_allowed: bool = False  # only after physical return is confirmed


def cancel_remainder(state):
    """Cancel everything not dispatched, with physical return controls.

    Dispatched units are untouched. Staged units are not restocked by the
    cancellation itself — they must be scanned back (``confirm_return``).
    """
    if state.open_quantity == 0:
        raise DispatchError("nothing_to_cancel")
    cancelled = state.open_quantity
    new_state = replace(state, reserved=0, staged=0,
                        cancelled=state.cancelled + cancelled)
    return RemainderCancellation(
        state=new_state, cancelled_quantity=cancelled,
        released_reserved=state.reserved,
        backordered_cancelled=state.backordered,
        physical_return_quantity=state.staged)


def confirm_physical_return(cancellation, *, scanned_quantity):
    """Restock is allowed only when every staged unit is scanned back."""
    _qty(scanned_quantity, "scanned_quantity", allow_zero=True)
    if scanned_quantity != cancellation.physical_return_quantity:
        raise DispatchError("physical_return_incomplete")
    return replace(cancellation, restock_allowed=True)


# ------------------------------------------------------------ bundle/builds

@dataclass(frozen=True)
class DispatchLine:
    sku: str
    quantity: int
    kind: str = "ordinary"  # ordinary | bundle | build
    components_required: int = 0
    components_picked: int = 0

    def __post_init__(self):
        object.__setattr__(self, "sku", _sku(self.sku))
        _qty(self.quantity)
        if self.kind not in ("ordinary", "bundle", "build"):
            raise DispatchError("invalid_line_kind")
        _qty(self.components_required, "components_required", allow_zero=True)
        _qty(self.components_picked, "components_picked", allow_zero=True)
        if self.kind in ("bundle", "build") and self.components_required == 0:
            raise DispatchError("components_required_missing")

    @property
    def complete(self):
        return self.kind == "ordinary" or \
            self.components_picked >= self.components_required


@dataclass(frozen=True)
class EligibilityDecision:
    eligible: bool
    ineligible_skus: tuple
    reason: str


def check_dispatch_eligibility(lines):
    lines = tuple(lines or ())
    if not lines or not all(isinstance(line, DispatchLine) for line in lines):
        raise DispatchError("invalid_lines")
    incomplete = tuple(line.sku for line in lines if not line.complete)
    if incomplete:
        return EligibilityDecision(False, incomplete, "incomplete_bundle_or_build")
    return EligibilityDecision(True, (), "eligible")


# ------------------------------------------------------------------ parcels

@dataclass(frozen=True)
class Parcel:
    parcel_id: str
    shipment_id: str
    quantity: int
    status: str = "label_created"
    tracking_number: str | None = None

    def __post_init__(self):
        object.__setattr__(self, "parcel_id", _text(self.parcel_id, "parcel_id", 64))
        object.__setattr__(self, "shipment_id", _text(self.shipment_id, "shipment_id", 64))
        _qty(self.quantity)
        if self.status not in PARCEL_STATUSES:
            raise DispatchError("invalid_parcel_status")
        if self.tracking_number is not None:
            object.__setattr__(self, "tracking_number",
                               _text(self.tracking_number, "tracking_number", 140))


def split_into_parcels(*, shipment_id, dispatch_quantity, parcel_quantities):
    """Multiple parcels must account for exactly the dispatched quantity."""
    _qty(dispatch_quantity, "dispatch_quantity")
    quantities = tuple(parcel_quantities or ())
    if not quantities:
        raise DispatchError("no_parcels")
    for quantity in quantities:
        _qty(quantity, "parcel_quantity")
    if sum(quantities) != dispatch_quantity:
        raise DispatchError("parcel_quantities_mismatch")
    shipment_id = _text(shipment_id, "shipment_id", 64)
    return tuple(Parcel(f"{shipment_id}-P{index}", shipment_id, quantity)
                 for index, quantity in enumerate(quantities, start=1))


def update_tracking(parcel, *, status):
    """Per-parcel tracking moves forward only; parcels are independent."""
    if status not in PARCEL_STATUSES:
        raise DispatchError("invalid_parcel_status")
    if parcel.status == "rejected_by_carrier":
        raise DispatchError("parcel_rejected")
    if status == "rejected_by_carrier":
        if parcel.status == "delivered":
            raise DispatchError("parcel_already_delivered")
        return replace(parcel, status=status)
    if _TRACKING_ORDER.index(status) < _TRACKING_ORDER.index(parcel.status):
        raise DispatchError("tracking_cannot_go_backwards")
    return replace(parcel, status=status)


# ------------------------------------------------------------- labels/handoff

@dataclass(frozen=True)
class CarrierLabel:
    label_id: str
    parcel_id: str
    carrier: str
    idempotency_key: str
    charge_cents: int
    status: str = "purchased"  # purchased | uncertain | cancelled | rejected
    tracking_number: str | None = None

    def __post_init__(self):
        object.__setattr__(self, "label_id", _text(self.label_id, "label_id", 64))
        object.__setattr__(self, "parcel_id", _text(self.parcel_id, "parcel_id", 64))
        object.__setattr__(self, "carrier", _text(self.carrier, "carrier", 64))
        object.__setattr__(self, "idempotency_key",
                           _text(self.idempotency_key, "idempotency_key", 140))
        _cents(self.charge_cents, "charge")
        if self.status not in LABEL_STATUSES:
            raise DispatchError("invalid_label_status")


class LabelLedger:
    """Idempotent label purchases: one key, at most one charge.

    An uncertain outcome (timeout after the carrier may have charged) is
    recorded, not retried blindly: recovery looks the key up and returns
    the original label, so the customer/carrier is never charged twice.
    """

    def __init__(self):
        self._by_key = {}
        self.charges = []  # (idempotency_key, charge_cents) actually charged

    def purchase(self, *, idempotency_key, parcel_id, carrier, charge_cents,
                 outcome="purchased", label_id=None, tracking_number=None):
        key = _text(idempotency_key, "idempotency_key", 140)
        existing = self._by_key.get(key)
        if existing is not None:
            if existing.parcel_id != parcel_id or existing.carrier != carrier:
                raise DispatchError("idempotency_key_conflict")
            return existing  # replay: no second charge, ever
        if outcome not in ("purchased", "uncertain"):
            raise DispatchError("invalid_purchase_outcome")
        label = CarrierLabel(label_id or f"LBL-{key}", parcel_id, carrier, key,
                             charge_cents, status=outcome,
                             tracking_number=tracking_number)
        self._by_key[key] = label
        self.charges.append((key, label.charge_cents))
        return label

    def recover_uncertain(self, *, idempotency_key, carrier_found_label=None):
        """Resolve an uncertain purchase without buying a second label.

        ``carrier_found_label`` is what the carrier lookup by idempotency
        key returned: a label means the original purchase went through
        (adopt it, no new charge); ``None`` means it never did, so the
        key is freed for one safe retry.
        """
        key = _text(idempotency_key, "idempotency_key", 140)
        existing = self._by_key.get(key)
        if existing is None:
            raise DispatchError("unknown_idempotency_key")
        if existing.status != "uncertain":
            return existing
        if carrier_found_label is None:
            # Never charged at the carrier: void our tentative charge record.
            self.charges = [c for c in self.charges if c[0] != key]
            del self._by_key[key]
            return None
        if not isinstance(carrier_found_label, CarrierLabel) \
                or carrier_found_label.idempotency_key != key:
            raise DispatchError("recovery_label_mismatch")
        adopted = replace(carrier_found_label, status="purchased")
        self._by_key[key] = adopted
        return adopted

    def get(self, idempotency_key):
        return self._by_key.get(idempotency_key)

    @property
    def total_charged_cents(self):
        return sum(charge for _, charge in self.charges)


def cancel_label(label):
    """Cancelling a label is its own operation: order/parcels untouched."""
    if label.status == "cancelled":
        return label
    if label.status != "purchased":
        raise DispatchError("label_not_cancellable")
    return replace(label, status="cancelled")


def carrier_reject_label(label):
    """Carrier rejection is independent of label purchase and of the order."""
    if label.status == "rejected":
        return label
    if label.status != "purchased":
        raise DispatchError("label_not_rejectable")
    return replace(label, status="rejected")


@dataclass(frozen=True)
class DeliveryNote:
    delivery_note_id: str
    shipment_id: str
    parcel_ids: tuple
    total_quantity: int


@dataclass(frozen=True)
class Shipment:
    shipment_id: str
    parcels: tuple
    labels: tuple = ()
    handed_off: bool = False
    delivery_note: DeliveryNote | None = None

    def __post_init__(self):
        object.__setattr__(self, "shipment_id", _text(self.shipment_id, "shipment_id", 64))
        parcels = tuple(self.parcels or ())
        if not parcels or not all(isinstance(p, Parcel) for p in parcels):
            raise DispatchError("invalid_parcels")
        if any(p.shipment_id != self.shipment_id for p in parcels):
            raise DispatchError("parcel_shipment_mismatch")
        object.__setattr__(self, "parcels", parcels)
        object.__setattr__(self, "labels", tuple(self.labels or ()))


def handoff_to_carrier(shipment):
    """Handoff is separate from label purchase and creates ONE Delivery Note.

    Every parcel needs a purchased (not cancelled/rejected/uncertain) label
    first. Repeating handoff returns the same note instead of a second one.
    """
    if shipment.handed_off and shipment.delivery_note is not None:
        return shipment, shipment.delivery_note
    purchased = {label.parcel_id for label in shipment.labels
                 if label.status == "purchased"}
    missing = [p.parcel_id for p in shipment.parcels if p.parcel_id not in purchased]
    if missing:
        raise DispatchError("label_required_before_handoff")
    note = DeliveryNote(f"DN-{shipment.shipment_id}", shipment.shipment_id,
                        tuple(p.parcel_id for p in shipment.parcels),
                        sum(p.quantity for p in shipment.parcels))
    handed = replace(
        shipment, handed_off=True, delivery_note=note,
        parcels=tuple(replace(p, status="handed_off") for p in shipment.parcels))
    return handed, note
