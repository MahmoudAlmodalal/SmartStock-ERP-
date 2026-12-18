"""SS-10 (#46) repairs, warranty and customer device custody policy.

Pure, fail-closed decisions with no Frappe dependency. Persistence, photos
storage and posting live elsewhere; this module owns the rules callers must
not re-derive:

- a customer-owned device in custody is never saleable inventory;
- intake documents condition, accessories and photographs before work, so
  disputes are resolvable from the record, not from memory;
- technicians record diagnoses but hold no financial-posting permission
  (separation of responsibilities); chargeable work, destructive actions
  and sensitive-data access each need explicit customer authorization;
- estimates are versioned: the customer approves a limit, a cost increase
  needs a revised estimate and fresh approval, and declining a repair
  charges only previously authorized diagnosis/work;
- trial components are tracked and inspected before availability is
  restored; labor/parts are recorded once (idempotent event ids) and an
  unverified installation blocks invoicing;
- original and current component configurations are both preserved;
  supplier and customer warranty coverage are independent, replacements
  link to existing history, and coverage never restarts automatically --
  changes are explicit records;
- handover needs a service report, identity/authorization check and the
  intake accessories back; uncollected devices are surfaced as overdue
  custody, never automatically disposed of (out of scope in #46).
"""

from dataclasses import dataclass, replace
from datetime import date

STATES = (
    "intake", "diagnosis", "estimate_pending", "approved", "in_repair",
    "testing", "ready_for_pickup", "declined", "handed_over",
)

TRANSITIONS = {
    "intake": ("diagnosis", "declined"),
    "diagnosis": ("estimate_pending", "declined"),
    "estimate_pending": ("approved", "declined", "diagnosis"),
    "approved": ("in_repair", "estimate_pending", "declined"),
    "in_repair": ("testing", "estimate_pending"),
    "testing": ("ready_for_pickup", "in_repair"),
    "ready_for_pickup": ("handed_over",),
    "declined": ("ready_for_pickup",),
    "handed_over": (),
}

ROLES = ("service_employee", "technician", "service_manager", "finance",
         "customer")
ESTIMATE_STATUSES = ("pending", "approved", "rejected", "superseded")
WARRANTY_KINDS = ("customer", "supplier")
TRIAL_STATUSES = ("trial_installed", "removed_pending_inspection",
                  "returned_available", "quarantined")


class RepairError(ValueError):
    """Invalid repair input or a policy refusal with a stable reason."""


def _text(value, field_name, limit=140):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise RepairError(f"invalid_{field_name}")
    return value.strip()


def _int(value, field_name, minimum=0):
    if type(value) is not int or value < minimum:
        raise RepairError(f"invalid_{field_name}")
    return value


def _date(value, field_name):
    if not isinstance(value, date):
        raise RepairError(f"invalid_{field_name}")
    return value


def _bool(value, field_name):
    if type(value) is not bool:
        raise RepairError(f"invalid_{field_name}")
    return value


def _texts(value, field_name, *, allow_empty=False):
    if isinstance(value, (str, bytes)) or value is None:
        raise RepairError(f"invalid_{field_name}")
    items = tuple(_text(v, field_name, 80) for v in value)
    if not allow_empty and not items:
        raise RepairError(f"missing_{field_name}")
    if len(set(items)) != len(items):
        raise RepairError(f"duplicate_{field_name}")
    return items


# ------------------------------------------------------------------- custody

@dataclass(frozen=True)
class CustodyRecord:
    custody_id: str
    customer_id: str
    device_id: str
    serial: str
    branch_id: str
    received_by: str
    received_on: date
    reported_fault: str
    condition_notes: str
    accessories: tuple        # explicit list; () means "none handed in"
    photo_refs: tuple         # at least one intake photograph
    diagnosis_authorized: bool = False
    diagnostic_fee_cents: int = 0
    data_access_authorized: bool = False
    destructive_authorized: bool = False
    ownership: str = "customer"
    status: str = "intake"
    ready_since: date = None

    def __post_init__(self):
        for name in ("custody_id", "customer_id", "device_id", "serial",
                     "branch_id", "received_by"):
            object.__setattr__(self, name, _text(getattr(self, name), name, 64))
        _date(self.received_on, "received_on")
        object.__setattr__(self, "reported_fault",
                           _text(self.reported_fault, "reported_fault"))
        # Condition + photographs are mandatory intake evidence (#46 story 2).
        object.__setattr__(self, "condition_notes",
                           _text(self.condition_notes, "condition_notes"))
        object.__setattr__(self, "accessories",
                           _texts(self.accessories, "accessories",
                                  allow_empty=True))
        object.__setattr__(self, "photo_refs",
                           _texts(self.photo_refs, "photo_refs"))
        for name in ("diagnosis_authorized", "data_access_authorized",
                     "destructive_authorized"):
            _bool(getattr(self, name), name)
        _int(self.diagnostic_fee_cents, "diagnostic_fee")
        if self.diagnostic_fee_cents and not self.diagnosis_authorized:
            raise RepairError("diagnostic_fee_without_authorization")
        if self.ownership != "customer":
            raise RepairError("custody_must_be_customer_owned")
        if self.status not in STATES:
            raise RepairError("invalid_status")
        if self.ready_since is not None:
            _date(self.ready_since, "ready_since")

    @property
    def is_saleable_inventory(self):
        return False

    @property
    def available_for_sale(self):
        return False


def require_not_saleable(record):
    """Custody is not inventory: it can never be sold or allocated."""
    if not isinstance(record, CustodyRecord):
        raise RepairError("invalid_custody_record")
    raise RepairError("custody_device_not_saleable_inventory")


def add_custody_to_inventory(record):
    return require_not_saleable(record)


def require_authorization(record, kind):
    """Explicit consent gates: diagnosis / data_access / destructive."""
    flags = {
        "diagnosis": record.diagnosis_authorized,
        "data_access": record.data_access_authorized,
        "destructive": record.destructive_authorized,
    }
    if kind not in flags:
        raise RepairError("invalid_authorization_kind")
    if not flags[kind]:
        raise RepairError(f"customer_authorization_required:{kind}")
    return True


def transition(record, new_status, *, on=None):
    if new_status not in STATES:
        raise RepairError("invalid_status")
    if new_status not in TRANSITIONS[record.status]:
        raise RepairError(
            f"invalid_transition:{record.status}->{new_status}")
    ready_since = record.ready_since
    if new_status == "ready_for_pickup":
        ready_since = _date(on, "ready_since") if on is not None \
            else record.received_on
    return replace(record, status=new_status, ready_since=ready_since)


# ----------------------------------------------------------------- diagnosis

@dataclass(frozen=True)
class Diagnosis:
    custody_id: str
    technician: str
    findings: str
    recommended_work: str
    financial_posting: bool = False  # diagnosis never posts money

    def __post_init__(self):
        object.__setattr__(self, "custody_id", _text(self.custody_id, "custody_id", 64))
        object.__setattr__(self, "technician", _text(self.technician, "technician", 64))
        object.__setattr__(self, "findings", _text(self.findings, "findings"))
        object.__setattr__(self, "recommended_work",
                           _text(self.recommended_work, "recommended_work"))
        if self.financial_posting:
            raise RepairError("diagnosis_must_not_post_financially")


def record_diagnosis(record, *, actor_id, actor_role, findings,
                     recommended_work):
    if actor_role not in ("technician", "service_manager"):
        raise RepairError("diagnosis_role_forbidden")
    require_authorization(record, "diagnosis")
    if record.status not in ("intake", "diagnosis", "estimate_pending"):
        raise RepairError(f"diagnosis_not_allowed_in_state:{record.status}")
    return Diagnosis(record.custody_id, _text(actor_id, "actor_id", 64),
                     findings, recommended_work)


def require_financial_posting_permission(actor_role):
    """Technicians diagnose/repair; only Finance posts money."""
    if actor_role == "technician":
        raise RepairError("technician_financial_posting_forbidden")
    if actor_role != "finance":
        raise RepairError("financial_posting_role_forbidden")
    return True


def device_history_for_technician(record, history, *, actor_role):
    """Technicians see device/component history to inform diagnosis."""
    if actor_role not in ("technician", "service_manager"):
        raise RepairError("history_access_forbidden")
    return tuple(e for e in history
                 if getattr(e, "device_id", None) == record.device_id
                 or getattr(e, "custody_id", None) == record.custody_id)


# ------------------------------------------------------------------ estimate

@dataclass(frozen=True)
class EstimateLine:
    description: str
    amount_cents: int
    kind: str = "labor"  # labor | part

    def __post_init__(self):
        object.__setattr__(self, "description",
                           _text(self.description, "description"))
        _int(self.amount_cents, "amount")
        if self.kind not in ("labor", "part"):
            raise RepairError("invalid_estimate_line_kind")


@dataclass(frozen=True)
class Estimate:
    estimate_id: str
    custody_id: str
    customer_id: str
    version: int
    lines: tuple
    status: str = "pending"
    approved_limit_cents: int = None

    def __post_init__(self):
        for name in ("estimate_id", "custody_id", "customer_id"):
            object.__setattr__(self, name, _text(getattr(self, name), name, 64))
        _int(self.version, "version", minimum=1)
        lines = tuple(self.lines)
        if not lines or not all(isinstance(l, EstimateLine) for l in lines):
            raise RepairError("invalid_estimate_lines")
        object.__setattr__(self, "lines", lines)
        if self.status not in ESTIMATE_STATUSES:
            raise RepairError("invalid_estimate_status")
        if self.approved_limit_cents is not None:
            _int(self.approved_limit_cents, "approved_limit")

    @property
    def total_cents(self):
        return sum(l.amount_cents for l in self.lines)


def approve_estimate(estimate, *, customer_id):
    """Only the owning customer approves; approval fixes the limit."""
    if _text(customer_id, "customer_id", 64) != estimate.customer_id:
        raise RepairError("estimate_customer_mismatch")
    if estimate.status == "rejected":
        raise RepairError("rejected_estimate_cannot_be_approved")
    if estimate.status == "superseded":
        raise RepairError("superseded_estimate_cannot_be_approved")
    if estimate.status == "approved":
        raise RepairError("estimate_already_approved")
    return replace(estimate, status="approved",
                   approved_limit_cents=estimate.total_cents)


def reject_estimate(estimate, *, customer_id):
    if _text(customer_id, "customer_id", 64) != estimate.customer_id:
        raise RepairError("estimate_customer_mismatch")
    if estimate.status != "pending":
        raise RepairError("only_pending_estimate_can_be_rejected")
    return replace(estimate, status="rejected", approved_limit_cents=None)


def revise_estimate(estimate, *, new_estimate_id, lines):
    """A cost change is a new version; the old version is preserved.

    Returns ``(superseded_old, new_pending)``. The new version carries no
    approval: increased costs require fresh customer authorization.
    """
    if estimate.status in ("rejected", "superseded"):
        raise RepairError("estimate_not_revisable")
    new = Estimate(new_estimate_id, estimate.custody_id,
                   estimate.customer_id, estimate.version + 1, tuple(lines))
    return replace(estimate, status="superseded"), new


def require_work_authorized(estimate, *, actual_cost_cents):
    """Chargeable work only within the customer-approved limit."""
    _int(actual_cost_cents, "actual_cost")
    if estimate is None or estimate.status == "rejected":
        raise RepairError("repair_declined_no_chargeable_work")
    if estimate.status != "approved":
        raise RepairError("estimate_not_approved")
    if actual_cost_cents > estimate.approved_limit_cents:
        raise RepairError("revised_estimate_approval_required")
    return True


def declined_charge_cents(record, *, authorized_work_cents=0,
                          unauthorized_work_cents=0):
    """Declining charges only previously authorized diagnosis/work."""
    _int(authorized_work_cents, "authorized_work")
    _int(unauthorized_work_cents, "unauthorized_work")
    if unauthorized_work_cents:
        raise RepairError("unauthorized_work_must_not_be_charged")
    fee = record.diagnostic_fee_cents if record.diagnosis_authorized else 0
    return fee + authorized_work_cents


# ------------------------------------------------------- trial / labor / parts

@dataclass(frozen=True)
class TrialComponent:
    sku: str
    serial: str
    installed_by: str
    status: str = "trial_installed"
    inspection_result: str = None

    def __post_init__(self):
        object.__setattr__(self, "sku", _text(self.sku, "sku", 64).upper())
        object.__setattr__(self, "serial", _text(self.serial, "serial", 80))
        object.__setattr__(self, "installed_by",
                           _text(self.installed_by, "installed_by", 64))
        if self.status not in TRIAL_STATUSES:
            raise RepairError("invalid_trial_status")

    @property
    def available(self):
        return self.status == "returned_available"


def remove_trial_component(trial):
    if trial.status != "trial_installed":
        raise RepairError("trial_not_installed")
    return replace(trial, status="removed_pending_inspection")


def reconcile_trial_component(trial, *, inspection_result=None,
                              inspector=None):
    """Inspect before restoring availability; fail means quarantine."""
    if trial.status == "trial_installed":
        raise RepairError("trial_still_installed")
    if inspection_result is None:
        raise RepairError("trial_inspection_required_before_availability")
    if inspection_result not in ("pass", "fail"):
        raise RepairError("invalid_inspection_result")
    _text(inspector, "inspector", 64)
    return replace(
        trial, inspection_result=inspection_result,
        status="returned_available" if inspection_result == "pass"
        else "quarantined")


@dataclass(frozen=True)
class InstalledPart:
    sku: str
    serial: str
    amount_cents: int
    verified: bool = False
    warranty_kind: str = None

    def __post_init__(self):
        object.__setattr__(self, "sku", _text(self.sku, "sku", 64).upper())
        object.__setattr__(self, "serial", _text(self.serial, "serial", 80))
        _int(self.amount_cents, "amount")
        _bool(self.verified, "verified")
        if self.warranty_kind is not None \
                and self.warranty_kind not in WARRANTY_KINDS:
            raise RepairError("invalid_warranty_kind")


@dataclass(frozen=True)
class LaborEntry:
    event_id: str
    technician: str
    minutes: int
    description: str
    amount_cents: int = 0


class RepairJob:
    """One custody repair: state, idempotent labor, parts, configuration."""

    def __init__(self, record, *, original_components=()):
        if not isinstance(record, CustodyRecord):
            raise RepairError("invalid_custody_record")
        self._record = record
        # {component_type: (sku, serial)} preserved original vs current.
        self._original = dict(original_components)
        self._current = dict(original_components)
        self._labor = []
        self._events = {}
        self._parts = []
        self._trials = {}

    @property
    def record(self):
        return self._record

    @property
    def status(self):
        return self._record.status

    @property
    def labor_entries(self):
        return tuple(self._labor)

    @property
    def total_labor_minutes(self):
        return sum(e.minutes for e in self._labor)

    @property
    def installed_parts(self):
        return tuple(self._parts)

    @property
    def original_configuration(self):
        return dict(self._original)

    @property
    def current_configuration(self):
        return dict(self._current)

    def advance(self, new_status, *, on=None):
        self._record = transition(self._record, new_status, on=on)
        return self._record

    def record_labor(self, event_id, *, technician, minutes, description,
                     amount_cents=0):
        """Repeated submission of the same event never double-counts."""
        event_id = _text(event_id, "event_id", 80)
        technician = _text(technician, "technician", 64)
        _int(minutes, "labor_minutes", minimum=1)
        description = _text(description, "description")
        _int(amount_cents, "amount")
        fingerprint = (technician, minutes, description, amount_cents)
        recorded = self._events.get(event_id)
        if recorded is not None:
            if recorded[0] != fingerprint:
                raise RepairError("idempotency_conflict")
            return recorded[1]
        entry = LaborEntry(event_id, technician, minutes, description,
                           amount_cents)
        self._labor.append(entry)
        self._events[event_id] = (fingerprint, entry)
        return entry

    def install_part(self, part, *, component_type=None):
        if not isinstance(part, InstalledPart):
            raise RepairError("invalid_installed_part")
        if any(p.serial == part.serial for p in self._parts):
            raise RepairError("duplicate_installed_serial")
        self._parts.append(part)
        if component_type:
            self._current[_text(component_type, "component_type", 64)] = \
                (part.sku, part.serial)
        return part

    def invoice_total_cents(self, estimate):
        """Invoices reflect actual authorized work; unverified parts block."""
        unverified = [p.serial for p in self._parts if not p.verified]
        if unverified:
            raise RepairError(
                "unverified_installation_blocks_invoice:"
                + ",".join(unverified))
        total = sum(e.amount_cents for e in self._labor) \
            + sum(p.amount_cents for p in self._parts)
        require_work_authorized(estimate, actual_cost_cents=total)
        return total

    def install_trial(self, trial):
        if trial.serial in self._trials:
            raise RepairError("duplicate_trial_serial")
        self._trials[trial.serial] = trial
        return trial

    def reconcile_trial(self, serial, *, inspection_result=None,
                        inspector=None):
        trial = self._trials.get(_text(serial, "serial", 80))
        if trial is None:
            raise RepairError("unknown_trial_component")
        if trial.status == "trial_installed":
            trial = remove_trial_component(trial)
        trial = reconcile_trial_component(
            trial, inspection_result=inspection_result, inspector=inspector)
        self._trials[serial] = trial
        return trial

    @property
    def unreconciled_trials(self):
        return tuple(t for t in self._trials.values()
                     if t.status in ("trial_installed",
                                     "removed_pending_inspection"))


# ------------------------------------------------------------------ warranty

@dataclass(frozen=True)
class WarrantyCoverage:
    coverage_id: str
    device_id: str
    kind: str            # customer | supplier -- kept independent
    starts_on: date
    ends_on: date
    covered_components: tuple = ()   # () = whole device

    def __post_init__(self):
        object.__setattr__(self, "coverage_id",
                           _text(self.coverage_id, "coverage_id", 64))
        object.__setattr__(self, "device_id", _text(self.device_id, "device_id", 64))
        if self.kind not in WARRANTY_KINDS:
            raise RepairError("invalid_warranty_kind")
        _date(self.starts_on, "starts_on")
        _date(self.ends_on, "ends_on")
        if self.ends_on < self.starts_on:
            raise RepairError("warranty_end_before_start")
        object.__setattr__(self, "covered_components",
                           _texts(self.covered_components,
                                  "covered_components", allow_empty=True))

    def covers(self, *, on, component_type=None):
        _date(on, "on")
        if not (self.starts_on <= on <= self.ends_on):
            return False
        return not self.covered_components \
            or component_type in self.covered_components


def check_warranty(coverages, *, kind, on, component_type=None):
    """Customer and supplier coverage are checked independently."""
    if kind not in WARRANTY_KINDS:
        raise RepairError("invalid_warranty_kind")
    return any(c.kind == kind and c.covers(on=on, component_type=component_type)
               for c in coverages)


@dataclass(frozen=True)
class CoverageChange:
    coverage_id: str
    reason: str
    approved_by: str
    new_ends_on: date


def apply_coverage_change(coverage, change):
    """Coverage changes are explicit records, never a silent restart."""
    if change.coverage_id != coverage.coverage_id:
        raise RepairError("coverage_change_mismatch")
    _text(change.reason, "reason")
    _text(change.approved_by, "approved_by", 64)
    _date(change.new_ends_on, "new_ends_on")
    if change.new_ends_on < coverage.starts_on:
        raise RepairError("warranty_end_before_start")
    return replace(coverage, ends_on=change.new_ends_on)


@dataclass(frozen=True)
class ReplacementRecord:
    device_id: str
    component_type: str
    old_serial: str
    new_serial: str
    linked_coverage_ids: tuple
    device_warranty_ends_on: date   # unchanged by the replacement itself
    preserved_coverage_ids: tuple


def record_warranty_replacement(coverages, *, device_id, component_type,
                                old_serial, new_serial, on):
    """Replacement links to history; unaffected coverage is preserved and
    the device warranty end does not restart automatically."""
    _date(on, "on")
    if _text(old_serial, "old_serial", 80) == _text(new_serial, "new_serial", 80):
        raise RepairError("replacement_serial_unchanged")
    relevant = [c for c in coverages if c.device_id == device_id]
    if not relevant:
        raise RepairError("no_warranty_history_for_device")
    customer = [c for c in relevant if c.kind == "customer"]
    ends = max((c.ends_on for c in customer), default=None)
    if ends is None:
        raise RepairError("no_customer_warranty_for_device")
    return ReplacementRecord(
        device_id, _text(component_type, "component_type", 64),
        old_serial, new_serial,
        tuple(c.coverage_id for c in relevant), ends,
        tuple(c.coverage_id for c in relevant
              if not c.covered_components
              or component_type not in c.covered_components
              or c.covers(on=on, component_type=component_type)))


# --------------------------------------------------------- handover / overdue

@dataclass(frozen=True)
class ServiceReport:
    custody_id: str
    device_id: str
    serial: str
    work_summary: str
    parts_serials: tuple
    total_cents: int


@dataclass(frozen=True)
class HandoverReceipt:
    custody_id: str
    customer_id: str
    collected_by: str
    collected_on: date
    accessories_returned: tuple
    report: ServiceReport


def handover(record, *, collected_by, collected_on, accessories_returned,
             report, authorized_collector=None):
    """Pickup: ready state, owner (or named collector), report, accessories."""
    if record.status != "ready_for_pickup":
        raise RepairError(f"handover_not_ready:{record.status}")
    collected_by = _text(collected_by, "collected_by", 64)
    if collected_by != record.customer_id \
            and collected_by != authorized_collector:
        raise RepairError("pickup_identity_not_authorized")
    if report is None or report.custody_id != record.custody_id:
        raise RepairError("service_report_required")
    returned = _texts(accessories_returned, "accessories_returned",
                      allow_empty=True)
    missing = tuple(a for a in record.accessories if a not in returned)
    if missing:
        raise RepairError("accessories_not_returned:" + ",".join(missing))
    _date(collected_on, "collected_on")
    if collected_on < record.received_on:
        raise RepairError("handover_before_intake")
    return HandoverReceipt(record.custody_id, record.customer_id,
                           collected_by, collected_on, returned, report)


def overdue_custody(records, *, today, threshold_days):
    """Uncollected devices past the threshold, oldest first."""
    _date(today, "today")
    _int(threshold_days, "threshold_days", minimum=1)
    overdue = []
    for record in records:
        if record.status != "ready_for_pickup" or record.ready_since is None:
            continue
        days = (today - record.ready_since).days
        if days > threshold_days:
            overdue.append((days, record))
    return tuple(r for _, r in sorted(overdue, key=lambda x: -x[0]))


def dispose_abandoned_device(record, **_kwargs):
    """Automatic disposal of abandoned devices is out of scope (#46)."""
    raise RepairError("automatic_disposal_forbidden")
