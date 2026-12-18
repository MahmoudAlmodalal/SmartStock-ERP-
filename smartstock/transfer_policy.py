"""SS-05 (#41) reservations and inter-warehouse transfers policy.

Pure, fail-closed state machine with no Frappe dependency. Native stock
entries keep ERPNext posting; this module owns the operator-workflow rules:

- lifecycle ``requested -> reserved -> prepared -> in_transit -> received
  -> closed`` (plus ``cancelled`` before departure only),
- local-first reservation: a sufficient local warehouse is chosen before
  the requested/remote source; when no warehouse can cover the quantity,
  alternative warehouses are suggested instead of over-reserving,
- only an authorized approver (never the requester) can approve, and
  reservation is impossible before that approval,
- a picking list is derived from the single allocation; shelf movements
  before dispatch are reflected in it, and scanned serials must match the
  allocated serials exactly (a wrong serial is rejected),
- dispatch moves stock to a transit location that is excluded from
  allocation: the reservation is preserved in transit (a competing sale
  fails, company on-hand is unchanged, there is still exactly one
  allocation), it is not released and re-created,
- destination receipt may be partial; damaged/missing units open an
  investigation that blocks closing, received units stay reserved until
  close, and after departure a transfer can be redirected or returned
  instead of cancelled,
- cross-company transfers are prevented and every mutating operation is
  idempotent per operation id (same id + different payload conflicts).
"""

from dataclasses import dataclass, field, replace

STATUSES = ("requested", "reserved", "prepared", "in_transit", "received",
            "closed", "cancelled")
TRANSIT_SHELF = "IN-TRANSIT"
QUARANTINE_SHELF = "QUARANTINE"


class TransferError(ValueError):
    """Invalid transfer input or a policy refusal with a stable reason."""

    def __init__(self, reason, suggestions=()):
        super().__init__(reason)
        self.reason = reason
        self.suggestions = tuple(suggestions)


def _text(value, field_name, limit=140):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise TransferError(f"invalid_{field_name}")
    return value.strip()


def _qty(value, field_name="quantity", allow_zero=False):
    if type(value) is not int or value < (0 if allow_zero else 1):
        raise TransferError(f"invalid_{field_name}")
    return value


def _serials(values):
    cleaned = tuple(_text(s, "serial") for s in (values or ()))
    if len(set(cleaned)) != len(cleaned):
        raise TransferError("duplicate_serial")
    return cleaned


@dataclass
class Warehouse:
    warehouse_id: str
    company_id: str
    is_transit: bool = False


@dataclass
class PickLine:
    warehouse_id: str
    shelf: str
    sku: str
    quantity: int
    serials: tuple = ()


@dataclass
class TransferState:
    transfer_id: str
    company_id: str
    sku: str
    quantity: int
    source_warehouse: str  # requested source; chosen_source may differ
    destination_warehouse: str
    requested_by: str
    local_warehouse: str = None
    requested_serials: tuple = ()
    status: str = "requested"
    approved_by: str = None
    chosen_source: str = None
    allocation_id: str = None  # one allocation, preserved across dispatch
    allocations: list = field(default_factory=list)  # list[PickLine]
    dispatched_qty: int = 0
    received_qty: int = 0  # good units at destination, reserved until close
    damaged_qty: int = 0
    missing_qty: int = 0
    investigation_required: bool = False
    investigation_resolution: str = None
    returning: bool = False
    received_serials: tuple = ()
    damaged_serials: tuple = ()

    @property
    def accounted_qty(self):
        return self.received_qty + self.damaged_qty + self.missing_qty

    @property
    def in_transit_qty(self):
        return self.dispatched_qty - self.accounted_qty

    @property
    def reserved_qty(self):
        if self.status in ("reserved", "prepared", "in_transit", "received"):
            return sum(line.quantity for line in self.allocations) \
                + self.received_qty
        return 0


@dataclass(frozen=True)
class TransferOutcome:
    operation_id: str
    transfer_id: str
    status: str
    quantity: int
    reserved_qty: int
    in_transit_qty: int
    received_qty: int
    damaged_qty: int = 0
    missing_qty: int = 0
    investigation_required: bool = False
    chosen_source: str = None
    destination_warehouse: str = None
    replayed: bool = False


@dataclass(frozen=True)
class Alternative:
    warehouse_id: str
    available_qty: int
    covers_quantity: bool
    is_local: bool = False


class TransferRegister:
    """Company-scoped stock, reservations and transfers."""

    def __init__(self, *, authorized_approvers=(), transit_warehouse=None):
        self._approvers = {_text(a, "approver") for a in authorized_approvers}
        self._transit_warehouse = transit_warehouse
        self._warehouses = {}  # id -> Warehouse
        self._stock = {}  # (warehouse, sku, shelf) -> qty
        self._serial_at = {}  # serial -> (warehouse, sku, shelf)
        self._transfers = {}
        self._operations = {}  # operation_id -> (payload, TransferOutcome)

    # -- setup ---------------------------------------------------------
    def add_warehouse(self, warehouse_id, company_id, *, is_transit=False):
        warehouse_id = _text(warehouse_id, "warehouse_id", 64)
        company_id = _text(company_id, "company_id", 64)
        if warehouse_id in self._warehouses:
            raise TransferError("warehouse_already_registered")
        warehouse = Warehouse(warehouse_id, company_id, bool(is_transit))
        self._warehouses[warehouse_id] = warehouse
        return warehouse

    def _warehouse(self, warehouse_id, company_id=None):
        warehouse = self._warehouses.get(warehouse_id)
        if warehouse is None:
            raise TransferError("unknown_warehouse")
        if company_id is not None and warehouse.company_id != company_id:
            raise TransferError("cross_company_transfer")
        return warehouse

    def add_stock(self, warehouse_id, sku, shelf, quantity, *, serials=()):
        warehouse = self._warehouse(_text(warehouse_id, "warehouse_id", 64))
        sku = _text(sku, "sku", 64).upper()
        shelf = _text(shelf, "shelf", 64)
        _qty(quantity)
        serials = _serials(serials)
        if serials and len(serials) != quantity:
            raise TransferError("serial_count_mismatch")
        if any(s in self._serial_at for s in serials):
            raise TransferError("duplicate_serial")
        key = (warehouse.warehouse_id, sku, shelf)
        self._stock[key] = self._stock.get(key, 0) + quantity
        for serial in serials:
            self._serial_at[serial] = key
        return self._stock[key]

    # -- stock views ---------------------------------------------------
    def on_hand(self, company_id, sku):
        """Company-wide on-hand, transit included; dispatch never changes it."""
        sku = _text(sku, "sku", 64).upper()
        return sum(qty for (wh, item, _shelf), qty in self._stock.items()
                   if item == sku
                   and self._warehouses[wh].company_id == company_id)

    def warehouse_on_hand(self, warehouse_id, sku):
        sku = _text(sku, "sku", 64).upper()
        return sum(qty for (wh, item, _shelf), qty in self._stock.items()
                   if wh == warehouse_id and item == sku)

    def _reserved_at(self, warehouse_id, sku):
        total = 0
        for transfer in self._transfers.values():
            if transfer.sku != sku or transfer.status in ("closed", "cancelled"):
                continue
            total += sum(line.quantity for line in transfer.allocations
                         if line.warehouse_id == warehouse_id)
            if transfer.destination_warehouse == warehouse_id:
                total += transfer.received_qty  # reserved until close
        return total

    def available(self, warehouse_id, sku):
        """Allocatable quantity; transit and quarantine are never allocatable."""
        warehouse = self._warehouse(warehouse_id)
        if warehouse.is_transit:
            return 0
        sku = _text(sku, "sku", 64).upper()
        saleable = sum(qty for (wh, item, shelf), qty in self._stock.items()
                       if wh == warehouse_id and item == sku
                       and shelf != QUARANTINE_SHELF)
        return saleable - self._reserved_at(warehouse_id, sku)

    def allocation_count(self, transfer_id):
        """Exactly one allocation exists from reservation through transit."""
        return 1 if self.state(transfer_id).allocation_id else 0

    def state(self, transfer_id):
        transfer = self._transfers.get(transfer_id)
        if transfer is None:
            raise TransferError("unknown_transfer")
        return transfer

    # -- request / alternatives ---------------------------------------
    def alternative_suggestions(self, company_id, sku, quantity, *,
                                local_warehouse=None, exclude=()):
        """Same-company warehouses that could supply, local first."""
        _qty(quantity)
        sku = _text(sku, "sku", 64).upper()
        suggestions = []
        for warehouse in self._warehouses.values():
            if warehouse.company_id != company_id or warehouse.is_transit:
                continue
            if warehouse.warehouse_id in exclude:
                continue
            available = self.available(warehouse.warehouse_id, sku)
            if available > 0:
                suggestions.append(Alternative(
                    warehouse.warehouse_id, available,
                    available >= quantity,
                    warehouse.warehouse_id == local_warehouse))
        suggestions.sort(key=lambda a: (not a.is_local, not a.covers_quantity,
                                        -a.available_qty, a.warehouse_id))
        return tuple(suggestions)

    def request_transfer(self, transfer_id, company_id, sku, quantity, *,
                         source_warehouse, destination_warehouse,
                         requested_by, local_warehouse=None, serials=()):
        transfer_id = _text(transfer_id, "transfer_id", 64)
        company_id = _text(company_id, "company_id", 64)
        sku = _text(sku, "sku", 64).upper()
        _qty(quantity)
        requested_by = _text(requested_by, "requested_by")
        if transfer_id in self._transfers:
            raise TransferError("transfer_already_requested")
        source = self._warehouse(_text(source_warehouse, "source_warehouse", 64),
                                  company_id)
        destination = self._warehouse(
            _text(destination_warehouse, "destination_warehouse", 64), company_id)
        if source.warehouse_id == destination.warehouse_id:
            raise TransferError("source_equals_destination")
        if source.is_transit or destination.is_transit:
            raise TransferError("transit_warehouse_not_endpoint")
        local_id = None
        if local_warehouse is not None:
            local = self._warehouse(_text(local_warehouse, "local_warehouse", 64),
                                     company_id)
            if local.is_transit or local.warehouse_id == destination.warehouse_id:
                raise TransferError("invalid_local_warehouse")
            local_id = local.warehouse_id
        serials = _serials(serials)
        if serials and len(serials) != quantity:
            raise TransferError("serial_count_mismatch")
        transfer = TransferState(
            transfer_id, company_id, sku, quantity, source.warehouse_id,
            destination.warehouse_id, requested_by, local_id, serials)
        self._transfers[transfer_id] = transfer
        return transfer

    # -- idempotency ---------------------------------------------------
    def _run(self, operation_id, payload, action):
        operation_id = _text(operation_id, "operation_id", 64)
        prior = self._operations.get(operation_id)
        if prior is not None:
            if prior[0] != payload:
                raise TransferError("operation_id_conflict")
            return replace(prior[1], replayed=True)
        outcome = action(operation_id)
        self._operations[operation_id] = (payload, outcome)
        return outcome

    def _outcome(self, operation_id, transfer):
        return TransferOutcome(
            operation_id, transfer.transfer_id, transfer.status,
            transfer.quantity, transfer.reserved_qty, transfer.in_transit_qty,
            transfer.received_qty, transfer.damaged_qty, transfer.missing_qty,
            transfer.investigation_required, transfer.chosen_source,
            transfer.destination_warehouse)

    def _require_status(self, transfer, *statuses):
        if transfer.status not in statuses:
            raise TransferError(f"invalid_transition_from_{transfer.status}")

    # -- approval / reservation ---------------------------------------
    def approve(self, operation_id, transfer_id, *, approver):
        approver = _text(approver, "approver")
        payload = ("approve", transfer_id, approver)

        def action(op_id):
            transfer = self.state(transfer_id)
            self._require_status(transfer, "requested")
            if approver not in self._approvers:
                raise TransferError("approver_not_authorized")
            if approver == transfer.requested_by:
                raise TransferError("self_approval_denied")
            transfer.approved_by = approver
            return self._outcome(op_id, transfer)
        return self._run(operation_id, payload, action)

    def _source_candidates(self, transfer):
        ordered = []
        for warehouse_id in (transfer.local_warehouse,
                             transfer.source_warehouse):
            if warehouse_id and warehouse_id not in ordered:
                ordered.append(warehouse_id)
        others = [a.warehouse_id for a in self.alternative_suggestions(
            transfer.company_id, transfer.sku, transfer.quantity,
            local_warehouse=transfer.local_warehouse,
            exclude=(transfer.destination_warehouse,))]
        return ordered + [w for w in others if w not in ordered]

    def _can_supply(self, transfer, warehouse_id):
        if self.available(warehouse_id, transfer.sku) < transfer.quantity:
            return False
        if transfer.requested_serials:
            return all(self._serial_at.get(s, (None,))[0] == warehouse_id
                       and self._serial_at[s][1] == transfer.sku
                       for s in transfer.requested_serials)
        return True

    def reserve(self, operation_id, transfer_id, *, actor):
        actor = _text(actor, "actor")
        payload = ("reserve", transfer_id, actor)

        def action(op_id):
            transfer = self.state(transfer_id)
            self._require_status(transfer, "requested")
            if not transfer.approved_by:
                raise TransferError("approval_required")
            chosen = next((w for w in self._source_candidates(transfer)
                           if self._can_supply(transfer, w)), None)
            if chosen is None:
                raise TransferError(
                    "insufficient_stock",
                    suggestions=self.alternative_suggestions(
                        transfer.company_id, transfer.sku, transfer.quantity,
                        local_warehouse=transfer.local_warehouse,
                        exclude=(transfer.destination_warehouse,)))
            transfer.chosen_source = chosen
            transfer.allocation_id = f"alloc:{transfer.transfer_id}"
            transfer.allocations = self._build_pick_lines(transfer, chosen)
            transfer.status = "reserved"
            return self._outcome(op_id, transfer)
        return self._run(operation_id, payload, action)

    def _build_pick_lines(self, transfer, warehouse_id):
        if transfer.requested_serials:
            by_shelf = {}
            for serial in transfer.requested_serials:
                shelf = self._serial_at[serial][2]
                by_shelf.setdefault(shelf, []).append(serial)
            return [PickLine(warehouse_id, shelf, transfer.sku,
                             len(serials), tuple(sorted(serials)))
                    for shelf, serials in sorted(by_shelf.items())]
        # Serial-tracked shelves first is wrong for plain qty: take plain
        # shelves, then serialized units with their serials recorded.
        lines, remaining = [], transfer.quantity
        shelves = sorted(shelf for (wh, sku, shelf) in self._stock
                         if wh == warehouse_id and sku == transfer.sku
                         and shelf != QUARANTINE_SHELF)
        reserved_by_shelf = {}
        for other in self._transfers.values():
            for line in other.allocations:
                if line.warehouse_id == warehouse_id and line.sku == transfer.sku:
                    reserved_by_shelf[line.shelf] = \
                        reserved_by_shelf.get(line.shelf, 0) + line.quantity
        for shelf in shelves:
            if remaining == 0:
                break
            free = self._stock[(warehouse_id, transfer.sku, shelf)] \
                - reserved_by_shelf.get(shelf, 0)
            take = min(free, remaining)
            if take <= 0:
                continue
            serials = tuple(sorted(
                s for s, at in self._serial_at.items()
                if at == (warehouse_id, transfer.sku, shelf)
                and not self._serial_reserved(s)))[:take]
            # A shelf holding serials must allocate named units, not bare qty.
            if serials or any(at == (warehouse_id, transfer.sku, shelf)
                              for at in self._serial_at.values()):
                take = min(take, len(serials))
                if take == 0:
                    continue
                serials = serials[:take]
            lines.append(PickLine(warehouse_id, shelf, transfer.sku, take,
                                  serials))
            remaining -= take
        if remaining:
            raise TransferError("insufficient_stock")
        return lines

    def _serial_reserved(self, serial):
        return any(serial in line.serials
                   for transfer in self._transfers.values()
                   if transfer.status not in ("closed", "cancelled")
                   for line in transfer.allocations)

    def picking_list(self, transfer_id):
        transfer = self.state(transfer_id)
        self._require_status(transfer, "reserved", "prepared", "in_transit",
                             "received")
        return tuple(PickLine(line.warehouse_id, line.shelf, line.sku,
                              line.quantity, tuple(line.serials))
                     for line in transfer.allocations)

    def move_shelf(self, warehouse_id, sku, from_shelf, to_shelf, quantity,
                   *, serials=()):
        """Intra-warehouse shelf movement; the picking list reflects it."""
        warehouse = self._warehouse(_text(warehouse_id, "warehouse_id", 64))
        sku = _text(sku, "sku", 64).upper()
        from_shelf = _text(from_shelf, "from_shelf", 64)
        to_shelf = _text(to_shelf, "to_shelf", 64)
        _qty(quantity)
        serials = _serials(serials)
        if serials and len(serials) != quantity:
            raise TransferError("serial_count_mismatch")
        source_key = (warehouse.warehouse_id, sku, from_shelf)
        if self._stock.get(source_key, 0) < quantity:
            raise TransferError("insufficient_stock_on_shelf")
        for serial in serials:
            if self._serial_at.get(serial) != source_key:
                raise TransferError("wrong_serial")
        self._stock[source_key] -= quantity
        dest_key = (warehouse.warehouse_id, sku, to_shelf)
        self._stock[dest_key] = self._stock.get(dest_key, 0) + quantity
        for serial in serials:
            self._serial_at[serial] = dest_key
        # Reflect the reserved part of the move in any live picking list.
        still_to_move = quantity
        for transfer in self._transfers.values():
            if transfer.status not in ("reserved", "prepared") \
                    or transfer.sku != sku:
                continue
            for line in list(transfer.allocations):
                if still_to_move == 0:
                    break
                if line.warehouse_id != warehouse.warehouse_id \
                        or line.shelf != from_shelf:
                    continue
                if serials:
                    moving = tuple(s for s in line.serials if s in serials)
                    if not moving:
                        continue
                    move_qty = len(moving)
                    line.serials = tuple(s for s in line.serials
                                         if s not in moving)
                else:
                    move_qty = min(line.quantity, still_to_move)
                    moving = line.serials[:move_qty]
                    line.serials = line.serials[move_qty:]
                line.quantity -= move_qty
                still_to_move -= move_qty
                existing = next((l for l in transfer.allocations
                                 if l.warehouse_id == warehouse.warehouse_id
                                 and l.shelf == to_shelf), None)
                if existing is None:
                    transfer.allocations.append(PickLine(
                        warehouse.warehouse_id, to_shelf, sku, move_qty, moving))
                else:
                    existing.quantity += move_qty
                    existing.serials = tuple(sorted(existing.serials + moving))
            transfer.allocations = [l for l in transfer.allocations
                                    if l.quantity > 0]
        return self._stock[dest_key]

    # -- prepare / dispatch -------------------------------------------
    def prepare(self, operation_id, transfer_id, *, actor, scanned_serials=()):
        actor = _text(actor, "actor")
        scanned = _serials(scanned_serials)
        payload = ("prepare", transfer_id, actor, tuple(sorted(scanned)))

        def action(op_id):
            transfer = self.state(transfer_id)
            self._require_status(transfer, "reserved")
            allocated = tuple(sorted(s for line in transfer.allocations
                                     for s in line.serials))
            if allocated and tuple(sorted(scanned)) != allocated:
                raise TransferError("wrong_serial")
            if scanned and not allocated:
                raise TransferError("wrong_serial")
            transfer.status = "prepared"
            return self._outcome(op_id, transfer)
        return self._run(operation_id, payload, action)

    def _transit_for(self, transfer):
        if self._transit_warehouse:
            transit = self._warehouse(self._transit_warehouse,
                                      transfer.company_id)
            if not transit.is_transit:
                raise TransferError("transit_warehouse_not_marked")
            return transit
        candidates = [w for w in self._warehouses.values()
                       if w.is_transit and w.company_id == transfer.company_id]
        if len(candidates) != 1:
            raise TransferError("transit_warehouse_unavailable")
        return candidates[0]

    def dispatch(self, operation_id, transfer_id, *, actor):
        actor = _text(actor, "actor")
        payload = ("dispatch", transfer_id, actor)

        def action(op_id):
            transfer = self.state(transfer_id)
            self._require_status(transfer, "prepared")
            transit = self._transit_for(transfer)
            for line in transfer.allocations:
                key = (line.warehouse_id, transfer.sku, line.shelf)
                if self._stock.get(key, 0) < line.quantity:
                    raise TransferError("insufficient_stock_on_shelf")
            for line in transfer.allocations:
                key = (line.warehouse_id, transfer.sku, line.shelf)
                self._stock[key] -= line.quantity
                transit_key = (transit.warehouse_id, transfer.sku, TRANSIT_SHELF)
                self._stock[transit_key] = \
                    self._stock.get(transit_key, 0) + line.quantity
                for serial in line.serials:
                    self._serial_at[serial] = transit_key
                # Same allocation, new location: reservation is preserved.
                line.warehouse_id = transit.warehouse_id
                line.shelf = TRANSIT_SHELF
            transfer.dispatched_qty = transfer.quantity
            transfer.status = "in_transit"
            return self._outcome(op_id, transfer)
        return self._run(operation_id, payload, action)

    def attempt_sale(self, warehouse_id, sku, quantity, *, actor):
        """Competing sale: succeeds only from unreserved, non-transit stock."""
        _text(actor, "actor")
        _qty(quantity)
        warehouse = self._warehouse(_text(warehouse_id, "warehouse_id", 64))
        sku = _text(sku, "sku", 64).upper()
        if self.available(warehouse.warehouse_id, sku) < quantity:
            raise TransferError("insufficient_available_stock")
        remaining = quantity
        for key in sorted(k for k in self._stock
                          if k[0] == warehouse.warehouse_id and k[1] == sku
                          and k[2] != QUARANTINE_SHELF):
            reserved = sum(line.quantity
                           for t in self._transfers.values()
                           for line in t.allocations
                           if (line.warehouse_id, t.sku, line.shelf) == key)
            take = min(self._stock[key] - reserved, remaining)
            if take <= 0:
                continue
            serials_here = [s for s, at in self._serial_at.items() if at == key
                            and not self._serial_reserved(s)]
            self._stock[key] -= take
            for serial in sorted(serials_here)[:take]:
                del self._serial_at[serial]
            remaining -= take
            if remaining == 0:
                break
        return self.available(warehouse.warehouse_id, sku)

    # -- receipt / close ----------------------------------------------
    def receive(self, operation_id, transfer_id, *, actor, received_qty=None,
                damaged_qty=0, missing_qty=0, serials_received=(),
                serials_damaged=()):
        actor = _text(actor, "actor")
        _qty(damaged_qty, "damaged_qty", allow_zero=True)
        _qty(missing_qty, "missing_qty", allow_zero=True)
        if received_qty is not None:
            _qty(received_qty, "received_qty", allow_zero=True)
        good_serials = _serials(serials_received)
        bad_serials = _serials(serials_damaged)
        if set(good_serials) & set(bad_serials):
            raise TransferError("duplicate_serial")
        payload = ("receive", transfer_id, actor, received_qty, damaged_qty,
                   missing_qty, tuple(sorted(good_serials)),
                   tuple(sorted(bad_serials)))

        def action(op_id):
            transfer = self.state(transfer_id)
            self._require_status(transfer, "in_transit")
            allocated_serials = {s for line in transfer.allocations
                                 for s in line.serials}
            if allocated_serials:
                if len(good_serials) != (received_qty or 0) \
                        or len(bad_serials) != damaged_qty:
                    raise TransferError("serial_count_mismatch")
                if not (set(good_serials) | set(bad_serials)) \
                        <= allocated_serials:
                    raise TransferError("wrong_serial")
            elif good_serials or bad_serials:
                raise TransferError("wrong_serial")
            good = received_qty or 0
            accounted_now = good + damaged_qty + missing_qty
            if accounted_now == 0:
                raise TransferError("empty_receipt")
            if accounted_now > transfer.in_transit_qty:
                raise TransferError("receipt_exceeds_in_transit")
            transit = self._transit_for(transfer)
            transit_key = (transit.warehouse_id, transfer.sku, TRANSIT_SHELF)
            self._stock[transit_key] -= accounted_now
            if good:
                dest_key = (transfer.destination_warehouse, transfer.sku,
                            "RECEIVING")
                self._stock[dest_key] = self._stock.get(dest_key, 0) + good
                for serial in good_serials:
                    self._serial_at[serial] = dest_key
            if damaged_qty:
                quarantine_key = (transfer.destination_warehouse,
                                  transfer.sku, QUARANTINE_SHELF)
                self._stock[quarantine_key] = \
                    self._stock.get(quarantine_key, 0) + damaged_qty
                for serial in bad_serials:
                    self._serial_at[serial] = quarantine_key
            # Shrink the preserved allocation by what was accounted for;
            # missing serials stay allocated until investigation resolves.
            self._shrink_allocation(transfer, good_serials + bad_serials,
                                    good + damaged_qty)
            transfer.received_qty += good
            transfer.damaged_qty += damaged_qty
            transfer.missing_qty += missing_qty
            transfer.received_serials += good_serials
            transfer.damaged_serials += bad_serials
            if damaged_qty or missing_qty:
                transfer.investigation_required = True
            if transfer.accounted_qty == transfer.quantity:
                transfer.status = "received"
            return self._outcome(op_id, transfer)
        return self._run(operation_id, payload, action)

    def _shrink_allocation(self, transfer, serials, quantity):
        remaining = quantity
        for line in transfer.allocations:
            if serials:
                keep = tuple(s for s in line.serials if s not in serials)
                removed = len(line.serials) - len(keep)
                line.serials = keep
                line.quantity -= removed
                remaining -= removed
            elif remaining:
                take = min(line.quantity, remaining)
                line.quantity -= take
                remaining -= take
        transfer.allocations = [l for l in transfer.allocations
                                if l.quantity > 0]

    def resolve_investigation(self, transfer_id, *, investigator, resolution):
        _text(investigator, "investigator")
        resolution = _text(resolution, "resolution")
        transfer = self.state(transfer_id)
        if not transfer.investigation_required:
            raise TransferError("no_open_investigation")
        transfer.investigation_required = False
        transfer.investigation_resolution = resolution
        # Missing units are written off from the allocation on resolution.
        if transfer.missing_qty and transfer.status == "received":
            transfer.allocations = []
        return transfer

    def close(self, operation_id, transfer_id, *, actor):
        actor = _text(actor, "actor")
        payload = ("close", transfer_id, actor)

        def action(op_id):
            transfer = self.state(transfer_id)
            self._require_status(transfer, "received")
            if transfer.investigation_required:
                raise TransferError("investigation_open")
            transfer.allocations = []
            transfer.status = "closed"  # received stock becomes available
            outcome = self._outcome(op_id, transfer)
            return outcome
        return self._run(operation_id, payload, action)

    # -- cancel / redirect / return -----------------------------------
    def cancel(self, operation_id, transfer_id, *, actor, reason):
        actor = _text(actor, "actor")
        reason = _text(reason, "reason")
        payload = ("cancel", transfer_id, actor, reason)

        def action(op_id):
            transfer = self.state(transfer_id)
            if transfer.status in ("in_transit", "received"):
                raise TransferError("cannot_cancel_after_departure")
            self._require_status(transfer, "requested", "reserved", "prepared")
            transfer.allocations = []
            transfer.allocation_id = None
            transfer.status = "cancelled"
            return self._outcome(op_id, transfer)
        return self._run(operation_id, payload, action)

    def redirect(self, operation_id, transfer_id, *, actor,
                 new_destination_warehouse):
        actor = _text(actor, "actor")
        payload = ("redirect", transfer_id, actor, new_destination_warehouse)

        def action(op_id):
            transfer = self.state(transfer_id)
            self._require_status(transfer, "in_transit")
            destination = self._warehouse(
                _text(new_destination_warehouse, "destination_warehouse", 64),
                transfer.company_id)
            if destination.is_transit:
                raise TransferError("transit_warehouse_not_endpoint")
            transfer.destination_warehouse = destination.warehouse_id
            transfer.returning = False
            return self._outcome(op_id, transfer)
        return self._run(operation_id, payload, action)

    def return_to_source(self, operation_id, transfer_id, *, actor):
        actor = _text(actor, "actor")
        payload = ("return", transfer_id, actor)

        def action(op_id):
            transfer = self.state(transfer_id)
            self._require_status(transfer, "in_transit")
            transfer.destination_warehouse = transfer.chosen_source
            transfer.returning = True
            return self._outcome(op_id, transfer)
        return self._run(operation_id, payload, action)
