"""SS-06 (#42) blind stock counts, recounts and correction policy.

Pure, fail-closed state machine with no Frappe dependency. Native stock
reconciliation keeps ERPNext posting; this module owns the rules:

- the expected quantity/serials are hidden from the counter (and the
  first count is hidden from the recount counter): counter views never
  carry expected, on-hand, reserved or variance figures,
- cycle counts cover a shelf subset, full counts every shelf in scope,
- any discrepancy (quantity or serials) makes a blind recount by a
  different counter mandatory; missing and unexpected serials are kept
  separate (expected A/B/C, counted A/B/D -> missing C, unexpected D),
- conflicting counts need a corrected/final count with an investigation
  reference; original, recount and corrected evidence are all preserved,
  never overwritten,
- approval is independent: an authorized reviewer who took no part in
  the counting approves; self-approval is denied. A variance whose
  financial value exceeds the configured threshold additionally needs a
  finance/senior approver,
- affected reservations are listed when physical stock cannot support
  them, and correction is atomic: on-hand, the reviewer's release of
  exactly the unsupported reserved quantity, serial baseline and hold
  clearing happen together or not at all. Post-correction replay of the
  approval operation is idempotent,
- scoped locks warn after 10 idle minutes and expire after 15; expiry
  frees the lock but never clears a discrepancy hold, which is preserved
  until an approved correction.

Acceptance sketch (#42): on-hand 10, reserved 8, physical 6, reviewer
releases the 2 unsupported -> on-hand 6, reserved 6, available 0.
"""

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

WARN_AFTER = timedelta(minutes=10)
EXPIRE_AFTER = timedelta(minutes=15)
COUNT_TYPES = ("cycle", "full")
FINANCE_ROLES = ("finance", "senior_manager")


class CountError(ValueError):
    """Invalid count input or a policy refusal with a stable reason."""


def _text(value, field_name, limit=140):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise CountError(f"invalid_{field_name}")
    return value.strip()


def _qty(value, field_name="quantity", allow_zero=False):
    if type(value) is not int or value < (0 if allow_zero else 1):
        raise CountError(f"invalid_{field_name}")
    return value


def _serials(values):
    cleaned = tuple(_text(s, "serial") for s in (values or ()))
    if len(set(cleaned)) != len(cleaned):
        raise CountError("duplicate_serial")
    return tuple(sorted(cleaned))


def _moment(value):
    if not isinstance(value, datetime):
        raise CountError("invalid_timestamp")
    return value


@dataclass
class ScopeState:
    """One (company, warehouse, sku) stock scope under count control."""

    company_id: str
    warehouse_id: str
    sku: str
    on_hand: int
    shelf_quantities: dict = field(default_factory=dict)
    shelf_serials: dict = field(default_factory=dict)  # shelf -> tuple
    unit_value_cents: int = 0
    reservations: list = field(default_factory=list)  # [(id, qty)] in order
    discrepancy_hold: bool = False
    lock_count_id: str = None
    lock_owner: str = None
    lock_last_activity: datetime = None

    @property
    def reserved(self):
        return sum(qty for _rid, qty in self.reservations)

    @property
    def available(self):
        return self.on_hand - self.reserved

    @property
    def expected_serials(self):
        return tuple(sorted(s for serials in self.shelf_serials.values()
                            for s in serials))


@dataclass(frozen=True)
class Evidence:
    phase: str  # original | recount | corrected
    actor: str
    quantity: int
    serials: tuple = ()
    reference: str = None


@dataclass
class CountState:
    count_id: str
    company_id: str
    warehouse_id: str
    sku: str
    count_type: str
    shelves: tuple
    counter: str
    expected_qty: int  # hidden from counters; reviewer evidence only
    expected_serials: tuple = ()
    serial_tracked: bool = False
    status: str = "counting"  # counting|recount_required|investigation_required
    #                          |ready_for_review|corrected|rejected
    evidence: list = field(default_factory=list)
    affected_reservations: tuple = ()  # tuple[(reservation_id, qty)]
    approved_by: str = None
    released_qty: int = 0

    @property
    def final_evidence(self):
        return self.evidence[-1] if self.evidence else None

    @property
    def missing_serials(self):
        final = self.final_evidence
        if final is None or not self.serial_tracked:
            return ()
        return tuple(sorted(set(self.expected_serials) - set(final.serials)))

    @property
    def unexpected_serials(self):
        final = self.final_evidence
        if final is None or not self.serial_tracked:
            return ()
        return tuple(sorted(set(final.serials) - set(self.expected_serials)))


@dataclass(frozen=True)
class CountOutcome:
    operation_id: str
    count_id: str
    status: str
    physical_qty: int = None
    missing_serials: tuple = ()
    unexpected_serials: tuple = ()
    affected_reservations: tuple = ()
    on_hand: int = None
    reserved: int = None
    available: int = None
    released_qty: int = 0
    discrepancy_hold: bool = False
    replayed: bool = False


class CountRegister:
    """Blind counts over registered stock scopes."""

    def __init__(self, *, authorized_reviewers=(),
                 financial_threshold_cents=None):
        self._reviewers = {_text(r, "reviewer") for r in authorized_reviewers}
        if financial_threshold_cents is not None:
            _qty(financial_threshold_cents, "financial_threshold_cents",
                 allow_zero=True)
        self._threshold = financial_threshold_cents
        self._scopes = {}  # (company, warehouse, sku) -> ScopeState
        self._counts = {}
        self._operations = {}

    # -- scope setup ---------------------------------------------------
    def register_scope(self, company_id, warehouse_id, sku, *, on_hand,
                       shelf_quantities=None, shelf_serials=None,
                       unit_value_cents=0, reservations=()):
        company_id = _text(company_id, "company_id", 64)
        warehouse_id = _text(warehouse_id, "warehouse_id", 64)
        sku = _text(sku, "sku", 64).upper()
        _qty(on_hand, "on_hand", allow_zero=True)
        _qty(unit_value_cents, "unit_value_cents", allow_zero=True)
        key = (company_id, warehouse_id, sku)
        if key in self._scopes:
            raise CountError("scope_already_registered")
        shelves = {}
        for shelf, qty in (shelf_quantities or {}).items():
            shelves[_text(shelf, "shelf", 64)] = _qty(qty, "shelf_qty",
                                                      allow_zero=True)
        if shelves and sum(shelves.values()) != on_hand:
            raise CountError("shelf_quantities_mismatch_on_hand")
        if not shelves:
            shelves = {"ALL": on_hand}
        serial_map = {}
        for shelf, serials in (shelf_serials or {}).items():
            shelf = _text(shelf, "shelf", 64)
            if shelf not in shelves:
                raise CountError("unknown_shelf")
            cleaned = _serials(serials)
            if len(cleaned) != shelves[shelf]:
                raise CountError("serial_count_mismatch")
            serial_map[shelf] = cleaned
        all_serials = [s for serials in serial_map.values() for s in serials]
        if len(set(all_serials)) != len(all_serials):
            raise CountError("duplicate_serial")
        scope = ScopeState(company_id, warehouse_id, sku, on_hand, shelves,
                           serial_map, unit_value_cents)
        self._scopes[key] = scope
        for reservation_id, qty in reservations:
            self.add_reservation(company_id, warehouse_id, sku,
                                 reservation_id, qty)
        return scope

    def _scope(self, company_id, warehouse_id, sku):
        scope = self._scopes.get((company_id, warehouse_id,
                                  _text(sku, "sku", 64).upper()))
        if scope is None:
            raise CountError("unknown_scope")
        return scope

    def scope_state(self, company_id, warehouse_id, sku):
        return self._scope(company_id, warehouse_id, sku)

    def add_reservation(self, company_id, warehouse_id, sku, reservation_id,
                        quantity):
        scope = self._scope(company_id, warehouse_id, sku)
        reservation_id = _text(reservation_id, "reservation_id", 64)
        _qty(quantity)
        if scope.discrepancy_hold:
            raise CountError("discrepancy_hold")
        if any(rid == reservation_id for rid, _ in scope.reservations):
            raise CountError("duplicate_reservation")
        if scope.reserved + quantity > scope.on_hand:
            raise CountError("reservation_exceeds_on_hand")
        scope.reservations.append((reservation_id, quantity))
        return scope

    def can_reserve(self, company_id, warehouse_id, sku, quantity=1):
        scope = self._scope(company_id, warehouse_id, sku)
        return not scope.discrepancy_hold and scope.available >= quantity

    # -- locks ---------------------------------------------------------
    def _lock_state(self, scope, now):
        if scope.lock_count_id is None:
            return "unlocked"
        idle = now - scope.lock_last_activity
        if idle < timedelta(0):
            raise CountError("count_lock_clock")
        if idle >= EXPIRE_AFTER:
            return "expired"
        return "idle_warning" if idle >= WARN_AFTER else "active"

    def lock_status(self, company_id, warehouse_id, sku, *, now):
        scope = self._scope(company_id, warehouse_id, sku)
        return self._lock_state(scope, _moment(now))

    def _acquire_lock(self, scope, count_id, actor, now):
        state = self._lock_state(scope, now)
        if state in ("active", "idle_warning") \
                and scope.lock_count_id != count_id:
            raise CountError("count_scope_locked")
        # An expired lock frees the scope; a discrepancy hold is separate
        # and is deliberately not cleared here.
        scope.lock_count_id = count_id
        scope.lock_owner = actor
        scope.lock_last_activity = now

    def heartbeat(self, count_id, *, actor, now):
        count = self.state(count_id)
        scope = self._scope(count.company_id, count.warehouse_id, count.sku)
        now = _moment(now)
        if scope.lock_count_id != count_id or scope.lock_owner != actor:
            raise CountError("count_lock_not_owned")
        if self._lock_state(scope, now) == "expired":
            raise CountError("count_lock_expired")
        scope.lock_last_activity = now
        return "active"

    def reacquire_lock(self, count_id, *, actor, now):
        count = self.state(count_id)
        scope = self._scope(count.company_id, count.warehouse_id, count.sku)
        self._acquire_lock(scope, count_id, _text(actor, "actor"), _moment(now))
        return "active"

    def _require_live_lock(self, count, now):
        scope = self._scope(count.company_id, count.warehouse_id, count.sku)
        if scope.lock_count_id != count.count_id:
            raise CountError("count_lock_not_owned")
        if self._lock_state(scope, now) == "expired":
            raise CountError("count_lock_expired")
        scope.lock_last_activity = now
        return scope

    # -- starting a count ---------------------------------------------
    def start_count(self, count_id, company_id, warehouse_id, sku, *,
                    counter, count_type="full", shelves=None, now):
        count_id = _text(count_id, "count_id", 64)
        counter = _text(counter, "counter")
        now = _moment(now)
        if count_type not in COUNT_TYPES:
            raise CountError("invalid_count_type")
        if count_id in self._counts:
            raise CountError("count_already_started")
        scope = self._scope(company_id, warehouse_id, sku)
        if scope.discrepancy_hold:
            raise CountError("discrepancy_hold")
        all_shelves = tuple(sorted(scope.shelf_quantities))
        if count_type == "full":
            selected = all_shelves
            if shelves is not None and tuple(sorted(shelves)) != all_shelves:
                raise CountError("full_count_must_cover_all_shelves")
        else:
            selected = tuple(sorted(_text(s, "shelf", 64)
                                    for s in (shelves or ())))
            if not selected or not set(selected) <= set(all_shelves):
                raise CountError("invalid_cycle_shelves")
            if len(set(selected)) != len(selected):
                raise CountError("duplicate_shelf")
        self._acquire_lock(scope, count_id, counter, now)
        expected_qty = sum(scope.shelf_quantities[s] for s in selected)
        expected_serials = tuple(sorted(
            s for shelf in selected
            for s in scope.shelf_serials.get(shelf, ())))
        serial_tracked = bool(scope.shelf_serials)
        count = CountState(count_id, scope.company_id, scope.warehouse_id,
                           scope.sku, count_type, selected, counter,
                           expected_qty, expected_serials, serial_tracked)
        self._counts[count_id] = count
        return self.counter_view(count_id)

    def state(self, count_id):
        count = self._counts.get(count_id)
        if count is None:
            raise CountError("unknown_count")
        return count

    def counter_view(self, count_id):
        """What a counter may see: never expected/on-hand/reserved/variance."""
        count = self.state(count_id)
        return {"count_id": count.count_id, "warehouse_id": count.warehouse_id,
                "sku": count.sku, "count_type": count.count_type,
                "shelves": count.shelves, "status": count.status,
                "serial_tracked": count.serial_tracked}

    def recount_view(self, count_id):
        """Blind recount view: the first count is hidden too."""
        count = self.state(count_id)
        if count.status != "recount_required":
            raise CountError("recount_not_required")
        return self.counter_view(count_id)

    # -- idempotency ---------------------------------------------------
    def _run(self, operation_id, payload, action):
        operation_id = _text(operation_id, "operation_id", 64)
        prior = self._operations.get(operation_id)
        if prior is not None:
            if prior[0] != payload:
                raise CountError("operation_id_conflict")
            return replace(prior[1], replayed=True)
        outcome = action(operation_id)
        self._operations[operation_id] = (payload, outcome)
        return outcome

    def _outcome(self, operation_id, count, scope):
        final = count.final_evidence
        return CountOutcome(
            operation_id, count.count_id, count.status,
            final.quantity if final else None,
            count.missing_serials, count.unexpected_serials,
            count.affected_reservations, scope.on_hand, scope.reserved,
            scope.available, count.released_qty, scope.discrepancy_hold)

    def _validate_observation(self, count, quantity, serials):
        _qty(quantity, "physical_qty", allow_zero=True)
        cleaned = _serials(serials)
        if count.serial_tracked and len(cleaned) != quantity:
            raise CountError("serial_count_mismatch")
        if not count.serial_tracked and cleaned:
            raise CountError("serials_not_expected")
        return cleaned

    def _discrepancy(self, count, evidence):
        if evidence.quantity != count.expected_qty:
            return True
        return count.serial_tracked \
            and set(evidence.serials) != set(count.expected_serials)

    def _affected(self, scope, count, physical_qty):
        """Reservations physical stock cannot support, newest first."""
        corrected_on_hand = scope.on_hand + (physical_qty - count.expected_qty)
        unsupported = scope.reserved - corrected_on_hand
        affected = []
        for reservation_id, qty in reversed(scope.reservations):
            if unsupported <= 0:
                break
            hit = min(qty, unsupported)
            affected.append((reservation_id, hit))
            unsupported -= hit
        return tuple(affected)

    # -- counting ------------------------------------------------------
    def submit_count(self, operation_id, count_id, *, actor, physical_qty,
                     serials=(), now):
        actor = _text(actor, "actor")
        now = _moment(now)
        payload = ("submit", count_id, actor, physical_qty,
                   tuple(sorted(_serials(serials))))

        def action(op_id):
            count = self.state(count_id)
            if count.status != "counting":
                raise CountError(f"invalid_transition_from_{count.status}")
            if actor != count.counter:
                raise CountError("counter_mismatch")
            scope = self._require_live_lock(count, now)
            cleaned = self._validate_observation(count, physical_qty, serials)
            evidence = Evidence("original", actor, physical_qty, cleaned)
            count.evidence.append(evidence)
            if self._discrepancy(count, evidence):
                count.status = "recount_required"
                scope.discrepancy_hold = True
                count.affected_reservations = self._affected(
                    scope, count, physical_qty)
            else:
                count.status = "ready_for_review"
            return self._outcome(op_id, count, scope)
        return self._run(operation_id, payload, action)

    def submit_recount(self, operation_id, count_id, *, actor, physical_qty,
                       serials=(), now):
        actor = _text(actor, "actor")
        now = _moment(now)
        payload = ("recount", count_id, actor, physical_qty,
                   tuple(sorted(_serials(serials))))

        def action(op_id):
            count = self.state(count_id)
            if count.status != "recount_required":
                raise CountError("recount_not_required")
            if actor == count.counter:
                raise CountError("recount_must_be_independent")
            scope = self._require_live_lock(count, now)
            cleaned = self._validate_observation(count, physical_qty, serials)
            evidence = Evidence("recount", actor, physical_qty, cleaned)
            count.evidence.append(evidence)
            first = count.evidence[0]
            if evidence.quantity == first.quantity \
                    and set(evidence.serials) == set(first.serials):
                count.status = "ready_for_review"
            else:
                count.status = "investigation_required"
            count.affected_reservations = self._affected(
                scope, count, physical_qty)
            scope.discrepancy_hold = True  # preserved until correction
            return self._outcome(op_id, count, scope)
        return self._run(operation_id, payload, action)

    def submit_corrected(self, operation_id, count_id, *, actor, physical_qty,
                         serials=(), investigation_reference, now):
        actor = _text(actor, "actor")
        reference = _text(investigation_reference, "investigation_reference", 80)
        now = _moment(now)
        payload = ("corrected", count_id, actor, physical_qty,
                   tuple(sorted(_serials(serials))), reference)

        def action(op_id):
            count = self.state(count_id)
            if count.status != "investigation_required":
                raise CountError("corrected_count_not_required")
            scope = self._require_live_lock(count, now)
            cleaned = self._validate_observation(count, physical_qty, serials)
            # Original and recount evidence stay untouched; corrected is new.
            count.evidence.append(Evidence("corrected", actor, physical_qty,
                                           cleaned, reference))
            count.status = "ready_for_review"
            count.affected_reservations = self._affected(
                scope, count, physical_qty)
            scope.discrepancy_hold = True
            return self._outcome(op_id, count, scope)
        return self._run(operation_id, payload, action)

    def evidence(self, count_id):
        """Original + recount + corrected evidence, in recorded order."""
        return tuple(self.state(count_id).evidence)

    def reviewer_view(self, count_id):
        count = self.state(count_id)
        scope = self._scope(count.company_id, count.warehouse_id, count.sku)
        final = count.final_evidence
        variance_qty = (final.quantity - count.expected_qty) if final else None
        return {"count_id": count.count_id, "status": count.status,
                "expected_qty": count.expected_qty,
                "physical_qty": final.quantity if final else None,
                "variance_qty": variance_qty,
                "variance_value_cents": abs(variance_qty) * scope.unit_value_cents
                if variance_qty is not None else None,
                "missing_serials": count.missing_serials,
                "unexpected_serials": count.unexpected_serials,
                "affected_reservations": count.affected_reservations,
                "evidence": tuple(count.evidence),
                "discrepancy_hold": scope.discrepancy_hold}

    # -- approval / atomic correction ---------------------------------
    def approve(self, operation_id, count_id, *, reviewer, reviewer_role=None,
                release_unsupported_qty=None, now=None):
        reviewer = _text(reviewer, "reviewer")
        if release_unsupported_qty is not None:
            _qty(release_unsupported_qty, "release_unsupported_qty",
                 allow_zero=True)
        payload = ("approve", count_id, reviewer, reviewer_role,
                   release_unsupported_qty)

        def action(op_id):
            count = self.state(count_id)
            scope = self._scope(count.company_id, count.warehouse_id,
                                count.sku)
            # Validate everything before mutating anything (atomicity).
            if count.status != "ready_for_review":
                raise CountError(f"invalid_transition_from_{count.status}")
            participants = {e.actor for e in count.evidence} | {count.counter}
            if reviewer in participants:
                raise CountError("self_approval_denied")
            if reviewer not in self._reviewers:
                raise CountError("reviewer_not_authorized")
            final = count.final_evidence
            delta = final.quantity - count.expected_qty
            corrected_on_hand = scope.on_hand + delta
            if corrected_on_hand < 0:
                raise CountError("correction_below_zero")
            unsupported = max(scope.reserved - corrected_on_hand, 0)
            release = release_unsupported_qty
            if unsupported and release is None:
                raise CountError("unsupported_release_required")
            release = release or 0
            if release != unsupported:
                raise CountError("unsupported_release_mismatch")
            if self._threshold is not None:
                variance_value = abs(delta) * scope.unit_value_cents
                if variance_value > self._threshold \
                        and reviewer_role not in FINANCE_ROLES:
                    raise CountError("financial_threshold_requires_finance")
            # All checks passed: apply the whole correction at once.
            remaining_release = release
            kept = []
            for reservation_id, qty in reversed(scope.reservations):
                cut = min(qty, remaining_release)
                remaining_release -= cut
                if qty - cut:
                    kept.append((reservation_id, qty - cut))
            scope.reservations = list(reversed(kept))
            scope.on_hand = corrected_on_hand
            self._apply_shelf_correction(scope, count, final)
            scope.discrepancy_hold = False
            scope.lock_count_id = None
            scope.lock_owner = None
            scope.lock_last_activity = None
            count.released_qty = release
            count.approved_by = reviewer
            count.status = "corrected"
            return self._outcome(op_id, count, scope)
        return self._run(operation_id, payload, action)

    def _apply_shelf_correction(self, scope, count, final):
        if count.count_type == "full":
            # Distribute the corrected total over the counted shelves in
            # shelf order, capped by the final serial evidence if tracked.
            if count.serial_tracked:
                scope.shelf_serials = {count.shelves[0]: final.serials} \
                    if count.shelves else {}
                for shelf in scope.shelf_quantities:
                    scope.shelf_quantities[shelf] = \
                        final.quantity if shelf == count.shelves[0] else 0
                    if shelf != count.shelves[0]:
                        scope.shelf_serials.pop(shelf, None)
            else:
                remaining = final.quantity
                for shelf in sorted(scope.shelf_quantities):
                    take = min(scope.shelf_quantities[shelf], remaining) \
                        if remaining else 0
                    # Surplus above the old shelf qty lands on the last shelf.
                    scope.shelf_quantities[shelf] = take
                    remaining -= take
                if remaining:
                    last = sorted(scope.shelf_quantities)[-1]
                    scope.shelf_quantities[last] += remaining
            return
        # Cycle count: only the counted shelves change, by their delta.
        shelf = count.shelves[0] if len(count.shelves) == 1 else None
        if shelf is not None:
            scope.shelf_quantities[shelf] = final.quantity
            if count.serial_tracked:
                scope.shelf_serials[shelf] = final.serials
        else:
            remaining = final.quantity
            for name in count.shelves:
                take = min(scope.shelf_quantities[name], remaining)
                scope.shelf_quantities[name] = take
                remaining -= take
            if remaining:
                scope.shelf_quantities[count.shelves[-1]] += remaining

    def reject(self, operation_id, count_id, *, reviewer, reason):
        reviewer = _text(reviewer, "reviewer")
        reason = _text(reason, "reason")
        payload = ("reject", count_id, reviewer, reason)

        def action(op_id):
            count = self.state(count_id)
            scope = self._scope(count.company_id, count.warehouse_id,
                                count.sku)
            if count.status != "ready_for_review":
                raise CountError(f"invalid_transition_from_{count.status}")
            participants = {e.actor for e in count.evidence} | {count.counter}
            if reviewer in participants:
                raise CountError("self_approval_denied")
            if reviewer not in self._reviewers:
                raise CountError("reviewer_not_authorized")
            count.status = "rejected"
            # Hold is preserved on rejection; stock is untouched.
            return self._outcome(op_id, count, scope)
        return self._run(operation_id, payload, action)
