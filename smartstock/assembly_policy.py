"""SS-09 (#45) custom PC assembly and QC policy.

Pure, fail-closed decisions with no Frappe dependency. Existing assembly /
inspection modules keep persistence and posting; this module owns the rules
callers must not re-derive:

- a build is exactly the eight component types (cpu, motherboard, memory,
  storage, gpu, psu, case, cooler), one of each;
- compatibility is checked on socket, memory type, power (PSU capacity with
  25% headroom over total draw) and dimensions (GPU length / cooler height
  against case clearances); missing specs fail closed, never pass silently;
- availability and cost are quoted per component, and work may not start
  until every required component is reserved (a missing GPU blocks the
  build, reservations are all-or-nothing);
- every installed component's serial is recorded, unique and matching the
  configured SKU; failed parts are quarantined and never return to stock
  or get reused;
- substitutions need explicit customer approval and carry the exact price
  difference; a rejected (or merely pending) substitution blocks;
- a cancelled build's parts are inspected serial by serial before anything
  returns to stock, and failed parts go to quarantine instead;
- QC is the seven mandatory tests (POST, hardware detection, memory,
  storage, temperatures, stability, visual); after a correction the whole
  suite must be re-run, earlier passes no longer count;
- a finished device keeps one permanent identity for life: its original
  configuration and serials stay reconstructable next to the current ones,
  with technician, labor and replacement history; disassembly needs a
  supervisor other than the technician, and replacement events replay
  idempotently under their event id.
"""

from dataclasses import dataclass, replace

COMPONENT_TYPES = (
    "cpu", "motherboard", "memory", "storage",
    "gpu", "psu", "case", "cooler",
)

REQUIRED_TESTS = (
    "power_on_self_test",
    "hardware_detection",
    "memory",
    "storage",
    "temperatures",
    "stability",
    "visual",
)

PSU_HEADROOM_NUMERATOR = 5  # capacity must cover draw * 5/4 (25% headroom)
PSU_HEADROOM_DENOMINATOR = 4


class AssemblyError(ValueError):
    """Invalid assembly input or a policy refusal with a stable reason."""


def _text(value, field_name, limit=140):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise AssemblyError(f"invalid_{field_name}")
    return value.strip()


def _int(value, field_name, minimum=0):
    if type(value) is not int or value < minimum:
        raise AssemblyError(f"invalid_{field_name}")
    return value


def _spec(value, field_name):
    """Optional compatibility spec, normalised; None stays None (fail-closed later)."""
    if value is None:
        return None
    return _text(value, field_name, 64).upper()


@dataclass(frozen=True)
class ComponentSpec:
    component_type: str
    sku: str
    unit_cost_cents: int
    socket: str = None            # cpu / motherboard
    memory_type: str = None       # memory / motherboard, e.g. DDR5
    power_draw_w: int = 0         # every powered part
    psu_capacity_w: int = 0       # psu only
    length_mm: int = 0            # gpu length
    height_mm: int = 0            # cooler height
    max_gpu_length_mm: int = 0    # case clearance
    max_cooler_height_mm: int = 0  # case clearance

    def __post_init__(self):
        if self.component_type not in COMPONENT_TYPES:
            raise AssemblyError("invalid_component_type")
        object.__setattr__(self, "sku", _text(self.sku, "sku", 64).upper())
        _int(self.unit_cost_cents, "unit_cost")
        object.__setattr__(self, "socket", _spec(self.socket, "socket"))
        object.__setattr__(self, "memory_type", _spec(self.memory_type, "memory_type"))
        for name in ("power_draw_w", "psu_capacity_w", "length_mm", "height_mm",
                     "max_gpu_length_mm", "max_cooler_height_mm"):
            _int(getattr(self, name), name)


@dataclass(frozen=True)
class Configuration:
    build_id: str
    customer_id: str
    components: tuple  # exactly one ComponentSpec per COMPONENT_TYPES entry
    labor_cents: int = 0

    def __post_init__(self):
        object.__setattr__(self, "build_id", _text(self.build_id, "build_id", 64))
        object.__setattr__(self, "customer_id", _text(self.customer_id, "customer_id", 64))
        _int(self.labor_cents, "labor")
        components = tuple(self.components)
        seen = {}
        for component in components:
            if not isinstance(component, ComponentSpec):
                raise AssemblyError("invalid_component")
            if component.component_type in seen:
                raise AssemblyError(f"duplicate_component:{component.component_type}")
            seen[component.component_type] = component
        for component_type in COMPONENT_TYPES:
            if component_type not in seen:
                raise AssemblyError(f"missing_component:{component_type}")
        # Canonical order regardless of input order.
        object.__setattr__(self, "components",
                           tuple(seen[t] for t in COMPONENT_TYPES))

    def component(self, component_type):
        for component in self.components:
            if component.component_type == component_type:
                return component
        raise AssemblyError("invalid_component_type")

    @property
    def components_total_cents(self):
        return sum(c.unit_cost_cents for c in self.components)

    def with_component(self, alternative):
        return replace(self, components=tuple(
            alternative if c.component_type == alternative.component_type else c
            for c in self.components))


@dataclass(frozen=True)
class CompatibilityReport:
    compatible: bool
    issues: tuple
    total_power_draw_w: int
    required_psu_w: int
    psu_capacity_w: int


def check_compatibility(configuration):
    """Socket, memory, power and dimension rules; missing specs are issues."""
    cpu = configuration.component("cpu")
    board = configuration.component("motherboard")
    memory = configuration.component("memory")
    gpu = configuration.component("gpu")
    psu = configuration.component("psu")
    case = configuration.component("case")
    cooler = configuration.component("cooler")
    issues = []

    if not cpu.socket or not board.socket:
        issues.append("missing_socket_spec")
    elif cpu.socket != board.socket:
        issues.append("socket_mismatch")

    if not memory.memory_type or not board.memory_type:
        issues.append("missing_memory_type_spec")
    elif memory.memory_type != board.memory_type:
        issues.append("memory_type_mismatch")

    total_draw = sum(c.power_draw_w for c in configuration.components
                     if c.component_type != "psu")
    required_psu = -(-total_draw * PSU_HEADROOM_NUMERATOR
                     // PSU_HEADROOM_DENOMINATOR)
    if total_draw == 0:
        issues.append("missing_power_draw_spec")
    if psu.psu_capacity_w == 0:
        issues.append("missing_psu_capacity_spec")
    elif psu.psu_capacity_w < required_psu:
        issues.append("psu_capacity_insufficient")

    if gpu.length_mm == 0 or case.max_gpu_length_mm == 0:
        issues.append("missing_gpu_dimension_spec")
    elif gpu.length_mm > case.max_gpu_length_mm:
        issues.append("gpu_too_long_for_case")

    if cooler.height_mm == 0 or case.max_cooler_height_mm == 0:
        issues.append("missing_cooler_dimension_spec")
    elif cooler.height_mm > case.max_cooler_height_mm:
        issues.append("cooler_too_tall_for_case")

    return CompatibilityReport(not issues, tuple(issues), total_draw,
                               required_psu, psu.psu_capacity_w)


def require_compatible(configuration):
    report = check_compatibility(configuration)
    if not report.compatible:
        raise AssemblyError("incompatible_configuration:" + ",".join(report.issues))
    return report


def _stock_map(stock):
    """{sku: available_qty}; SKUs normalised, quantities strict ints."""
    if not isinstance(stock, dict):
        raise AssemblyError("invalid_stock")
    result = {}
    for sku, qty in stock.items():
        result[_text(sku, "sku", 64).upper()] = _int(qty, "available_qty")
    return result


@dataclass(frozen=True)
class QuoteLine:
    component_type: str
    sku: str
    unit_cost_cents: int
    available_qty: int
    in_stock: bool


@dataclass(frozen=True)
class BuildQuote:
    build_id: str
    lines: tuple
    components_total_cents: int
    labor_cents: int
    total_cents: int
    all_available: bool
    unavailable_types: tuple


def quote_build(configuration, stock):
    """Per-component availability and cost; incompatible builds are not quoted."""
    require_compatible(configuration)
    available = _stock_map(stock)
    lines = tuple(QuoteLine(
        c.component_type, c.sku, c.unit_cost_cents,
        available.get(c.sku, 0), available.get(c.sku, 0) >= 1,
    ) for c in configuration.components)
    unavailable = tuple(line.component_type for line in lines if not line.in_stock)
    return BuildQuote(
        configuration.build_id, lines, configuration.components_total_cents,
        configuration.labor_cents,
        configuration.components_total_cents + configuration.labor_cents,
        not unavailable, unavailable)


@dataclass(frozen=True)
class Reservation:
    build_id: str
    component_type: str
    sku: str
    quantity: int = 1
    status: str = "reserved"


def reserve_all(configuration, stock):
    """Reserve every required component or none; a missing GPU blocks all."""
    quote = quote_build(configuration, stock)
    if not quote.all_available:
        raise AssemblyError("component_unavailable:"
                            + ",".join(quote.unavailable_types))
    return tuple(Reservation(configuration.build_id, line.component_type, line.sku)
                 for line in quote.lines)


def require_reserved_before_work(configuration, reservations):
    """Work starts only with all eight types reserved for this exact build/SKU."""
    reserved = {}
    for reservation in reservations:
        if reservation.build_id != configuration.build_id:
            raise AssemblyError("reservation_for_other_build")
        if reservation.status != "reserved" or reservation.quantity < 1:
            raise AssemblyError("reservation_not_active")
        if reservation.component_type in reserved:
            raise AssemblyError(f"duplicate_reservation:{reservation.component_type}")
        reserved[reservation.component_type] = reservation
    for component in configuration.components:
        reservation = reserved.get(component.component_type)
        if reservation is None:
            raise AssemblyError(f"component_not_reserved:{component.component_type}")
        if reservation.sku != component.sku:
            raise AssemblyError(f"reserved_sku_mismatch:{component.component_type}")
    return True


@dataclass(frozen=True)
class SerialRecord:
    component_type: str
    sku: str
    serial: str

    def __post_init__(self):
        if self.component_type not in COMPONENT_TYPES:
            raise AssemblyError("invalid_component_type")
        object.__setattr__(self, "sku", _text(self.sku, "sku", 64).upper())
        object.__setattr__(self, "serial", _text(self.serial, "serial", 80))


def validate_serials(configuration, serial_records):
    """One recorded, unique serial per component, matching the configured SKU."""
    by_type, serials = {}, set()
    for record in serial_records:
        if record.component_type in by_type:
            raise AssemblyError(f"duplicate_serial_record:{record.component_type}")
        if record.serial in serials:
            raise AssemblyError("duplicate_serial")
        by_type[record.component_type] = record
        serials.add(record.serial)
    for component in configuration.components:
        record = by_type.get(component.component_type)
        if record is None:
            raise AssemblyError(f"serial_not_recorded:{component.component_type}")
        if record.sku != component.sku:
            raise AssemblyError(f"serial_sku_mismatch:{component.component_type}")
    return tuple(by_type[t] for t in COMPONENT_TYPES)


@dataclass(frozen=True)
class QuarantineRecord:
    component_type: str
    sku: str
    serial: str
    reason: str
    technician: str
    status: str = "quarantined"
    return_to_stock_allowed: bool = False


def quarantine_failed_part(record, *, reason, technician):
    """A failed part is quarantined: never back to stock, never reused."""
    return QuarantineRecord(
        record.component_type, record.sku, record.serial,
        _text(reason, "reason"), _text(technician, "technician", 64))


def require_not_quarantined(serial, quarantine_records):
    serial = _text(serial, "serial", 80)
    if any(q.serial == serial for q in quarantine_records):
        raise AssemblyError("quarantined_part_must_not_be_used")
    return True


@dataclass(frozen=True)
class Substitution:
    component_type: str
    original_sku: str
    alternative: ComponentSpec
    price_diff_cents: int  # alternative - original; may be negative
    customer_id: str
    decision: str  # approved | rejected | pending


def propose_substitution(configuration, alternative, *, customer_id, decision):
    if decision not in ("approved", "rejected", "pending"):
        raise AssemblyError("invalid_customer_decision")
    if _text(customer_id, "customer_id", 64) != configuration.customer_id:
        raise AssemblyError("substitution_customer_mismatch")
    original = configuration.component(alternative.component_type)
    if alternative.sku == original.sku:
        raise AssemblyError("substitution_same_sku")
    return Substitution(
        alternative.component_type, original.sku, alternative,
        alternative.unit_cost_cents - original.unit_cost_cents,
        configuration.customer_id, decision)


@dataclass(frozen=True)
class AppliedSubstitution:
    configuration: Configuration
    price_diff_cents: int
    new_total_cents: int


def apply_substitution(configuration, substitution):
    """Only a customer-approved, still-compatible alternative may be fitted."""
    if substitution.decision == "rejected":
        raise AssemblyError("rejected_substitution_blocks")
    if substitution.decision != "approved":
        raise AssemblyError("substitution_not_approved")
    original = configuration.component(substitution.component_type)
    if original.sku != substitution.original_sku:
        raise AssemblyError("substitution_original_mismatch")
    new_configuration = configuration.with_component(substitution.alternative)
    require_compatible(new_configuration)
    return AppliedSubstitution(
        new_configuration, substitution.price_diff_cents,
        new_configuration.components_total_cents + new_configuration.labor_cents)


@dataclass(frozen=True)
class InspectionRecord:
    serial: str
    result: str  # pass | fail
    inspector: str
    evidence_reference: str

    def __post_init__(self):
        object.__setattr__(self, "serial", _text(self.serial, "serial", 80))
        if self.result not in ("pass", "fail"):
            raise AssemblyError("invalid_inspection_result")
        object.__setattr__(self, "inspector", _text(self.inspector, "inspector", 64))
        object.__setattr__(self, "evidence_reference",
                           _text(self.evidence_reference, "evidence_reference", 80))


@dataclass(frozen=True)
class CancelledReturnPlan:
    build_id: str
    return_to_stock: tuple   # SerialRecords that passed inspection
    quarantine: tuple        # QuarantineRecords for parts that failed


def plan_cancelled_return(configuration, serial_records, inspections, *,
                          reason="cancelled_build"):
    """Every part of a cancelled build is inspected before any return to stock."""
    records = validate_serials(configuration, serial_records)
    by_serial = {}
    for inspection in inspections:
        if inspection.serial in by_serial:
            raise AssemblyError("duplicate_inspection")
        by_serial[inspection.serial] = inspection
    known = {r.serial for r in records}
    if set(by_serial) - known:
        raise AssemblyError("inspection_for_unknown_serial")
    return_to_stock, quarantine = [], []
    for record in records:
        inspection = by_serial.get(record.serial)
        if inspection is None:
            raise AssemblyError(
                f"cancelled_inspection_required:{record.component_type}")
        if inspection.result == "pass":
            return_to_stock.append(record)
        else:
            quarantine.append(quarantine_failed_part(
                record, reason=reason, technician=inspection.inspector))
    return CancelledReturnPlan(configuration.build_id, tuple(return_to_stock),
                               tuple(quarantine))


@dataclass(frozen=True)
class TestResult:
    check: str
    result: str  # pass | fail
    evidence_reference: str
    technician: str
    sequence: int

    def __post_init__(self):
        if self.check not in REQUIRED_TESTS:
            raise AssemblyError("invalid_test_check")
        if self.result not in ("pass", "fail"):
            raise AssemblyError("invalid_test_result")
        object.__setattr__(self, "evidence_reference",
                           _text(self.evidence_reference, "evidence_reference", 80))
        object.__setattr__(self, "technician", _text(self.technician, "technician", 64))
        _int(self.sequence, "sequence", minimum=1)


@dataclass(frozen=True)
class QcDecision:
    passed: bool
    missing_tests: tuple
    failed_tests: tuple
    retest_required: bool


def evaluate_qc(test_results, *, correction_sequence=None):
    """All seven tests must pass; after a correction only a full retest counts.

    Results at or before ``correction_sequence`` are stale: passes recorded
    before the fix prove nothing about the corrected machine.
    """
    if correction_sequence is not None:
        _int(correction_sequence, "correction_sequence", minimum=1)
    latest = {}
    for result in test_results:
        if correction_sequence is not None and result.sequence <= correction_sequence:
            continue
        previous = latest.get(result.check)
        if previous is not None and previous.sequence == result.sequence:
            raise AssemblyError("duplicate_test_sequence")
        if previous is None or result.sequence > previous.sequence:
            latest[result.check] = result
    missing = tuple(t for t in REQUIRED_TESTS if t not in latest)
    failed = tuple(t for t in REQUIRED_TESTS
                   if t in latest and latest[t].result == "fail")
    passed = not missing and not failed
    return QcDecision(passed, missing, failed,
                      bool(failed) or (correction_sequence is not None and not passed))


def require_qc_passed(test_results, *, correction_sequence=None):
    decision = evaluate_qc(test_results, correction_sequence=correction_sequence)
    if not decision.passed:
        raise AssemblyError("qc_not_passed:missing=" + ",".join(decision.missing_tests)
                            + ";failed=" + ",".join(decision.failed_tests))
    return decision


@dataclass(frozen=True)
class HistoryEvent:
    event_id: str
    kind: str  # labor | replacement | disassembly | correction | qc
    technician: str
    detail: str
    labor_minutes: int = 0


@dataclass(frozen=True)
class ReplacementOutcome:
    event_id: str
    device_id: str
    component_type: str
    old_sku: str
    old_serial: str
    new_sku: str
    new_serial: str
    price_diff_cents: int
    replayed: bool = False


@dataclass(frozen=True)
class Reconstruction:
    device_id: str
    original_components: tuple
    current_components: tuple
    changed_types: tuple
    original_serials: tuple
    current_serials: tuple


class DeviceLedger:
    """One finished device: permanent identity, original vs current config.

    The device id never changes across replacements or disassembly. The
    original configuration/serials are frozen at finish time; replacements
    move only the current configuration and append history. Every mutating
    event carries an id: replaying the same event returns the recorded
    outcome without duplicating history or labor, and reusing an id for a
    different payload is a conflict.
    """

    def __init__(self, device_id, configuration, serial_records):
        self._device_id = _text(device_id, "device_id", 64)
        require_compatible(configuration)
        self._original_configuration = configuration
        self._current_configuration = configuration
        self._original_serials = validate_serials(configuration, serial_records)
        self._current_serials = {r.component_type: r for r in self._original_serials}
        self._history = []
        self._events = {}       # event_id -> (payload fingerprint, outcome)
        self._quarantine = []

    @property
    def device_id(self):
        return self._device_id

    def change_device_id(self, _new_id):
        raise AssemblyError("permanent_identity_immutable")

    @property
    def original_configuration(self):
        return self._original_configuration

    @property
    def current_configuration(self):
        return self._current_configuration

    @property
    def history(self):
        return tuple(self._history)

    @property
    def quarantine(self):
        return tuple(self._quarantine)

    @property
    def technicians(self):
        return tuple(dict.fromkeys(e.technician for e in self._history))

    @property
    def total_labor_minutes(self):
        return sum(e.labor_minutes for e in self._history)

    @property
    def replacement_history(self):
        return tuple(e for e in self._history if e.kind == "replacement")

    def reconstruct(self):
        original = self._original_configuration.components
        current = self._current_configuration.components
        changed = tuple(o.component_type for o, c in zip(original, current)
                        if o.sku != c.sku)
        return Reconstruction(
            self._device_id, original, current, changed, self._original_serials,
            tuple(self._current_serials[t] for t in COMPONENT_TYPES))

    def _replay(self, event_id, fingerprint):
        recorded = self._events.get(event_id)
        if recorded is None:
            return None
        if recorded[0] != fingerprint:
            raise AssemblyError("idempotency_conflict")
        return recorded[1]

    def record_labor(self, event_id, *, technician, minutes, detail):
        event_id = _text(event_id, "event_id", 80)
        technician = _text(technician, "technician", 64)
        _int(minutes, "labor_minutes", minimum=1)
        detail = _text(detail, "detail")
        fingerprint = ("labor", technician, minutes, detail)
        replayed = self._replay(event_id, fingerprint)
        if replayed is not None:
            return replayed
        event = HistoryEvent(event_id, "labor", technician, detail, minutes)
        self._history.append(event)
        self._events[event_id] = (fingerprint, event)
        return event

    def replace_component(self, event_id, alternative, *, new_serial, technician,
                          labor_minutes=0, reason, quarantine_old=False):
        event_id = _text(event_id, "event_id", 80)
        technician = _text(technician, "technician", 64)
        _int(labor_minutes, "labor_minutes")
        reason = _text(reason, "reason")
        new_serial = _text(new_serial, "serial", 80)
        fingerprint = ("replacement", alternative.component_type, alternative.sku,
                       new_serial, technician, labor_minutes, reason, quarantine_old)
        replayed = self._replay(event_id, fingerprint)
        if replayed is not None:
            return replace(replayed, replayed=True)
        old = self._current_configuration.component(alternative.component_type)
        old_record = self._current_serials[alternative.component_type]
        if new_serial == old_record.serial or new_serial in {
                r.serial for r in self._current_serials.values()}:
            raise AssemblyError("duplicate_serial")
        require_not_quarantined(new_serial, self._quarantine)
        new_configuration = self._current_configuration.with_component(alternative)
        require_compatible(new_configuration)
        outcome = ReplacementOutcome(
            event_id, self._device_id, alternative.component_type, old.sku,
            old_record.serial, alternative.sku, new_serial,
            alternative.unit_cost_cents - old.unit_cost_cents)
        self._current_configuration = new_configuration
        self._current_serials[alternative.component_type] = SerialRecord(
            alternative.component_type, alternative.sku, new_serial)
        if quarantine_old:
            self._quarantine.append(quarantine_failed_part(
                old_record, reason=reason, technician=technician))
        self._history.append(HistoryEvent(
            event_id, "replacement", technician,
            f"{alternative.component_type}:{old.sku}/{old_record.serial}"
            f"->{alternative.sku}/{new_serial} ({reason})", labor_minutes))
        self._events[event_id] = (fingerprint, outcome)
        return outcome

    def disassemble(self, event_id, *, technician, supervisor=None, reason):
        """Disassembly only with a supervisor's approval, never self-approved."""
        event_id = _text(event_id, "event_id", 80)
        technician = _text(technician, "technician", 64)
        reason = _text(reason, "reason")
        if supervisor is None or not str(supervisor).strip():
            raise AssemblyError("supervisor_approval_required")
        supervisor = _text(supervisor, "supervisor", 64)
        if supervisor == technician:
            raise AssemblyError("self_approval_forbidden")
        fingerprint = ("disassembly", technician, supervisor, reason)
        replayed = self._replay(event_id, fingerprint)
        if replayed is not None:
            return replayed
        event = HistoryEvent(event_id, "disassembly", technician,
                             f"approved_by:{supervisor} ({reason})")
        self._history.append(event)
        self._events[event_id] = (fingerprint, event)
        return event


def finish_build(device_id, configuration, *, reservations, serial_records,
                 test_results, correction_sequence=None, technician,
                 labor_minutes):
    """Gate to a finished device: reserved, serialised and QC-passed, or nothing."""
    require_reserved_before_work(configuration, reservations)
    require_qc_passed(test_results, correction_sequence=correction_sequence)
    ledger = DeviceLedger(device_id, configuration, serial_records)
    ledger.record_labor(f"{configuration.build_id}:assembly", technician=technician,
                        minutes=labor_minutes, detail="assembly_and_qc")
    return ledger
