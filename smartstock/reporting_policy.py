"""SS-15 (#51) reporting, dashboards and business analytics policy.

Pure, fail-closed decisions with no Frappe dependency, following the
``catalog_policy`` pattern. Persistence / rendering live elsewhere; this
module answers the reporting questions callers must not re-derive:

- reproducible report definitions: currency, period, source, reversal and
  inclusion rules are explicit and fingerprinted, so a saved filter rerun
  later means exactly the same thing;
- every total drills down to source-document references whose amounts sum
  back to the line — no orphan totals an auditor cannot check;
- gross receipts, net collections, revenue and outstanding stay distinct;
- receivables / payables aging buckets, stock aging and slow-moving stock;
- profitability after freight and returns, without double-counting bundle
  components or capitalised freight, provisional when costs are incomplete;
- role scope: financial data and exports only for roles that may see them,
  branch managers confined to their own branch.
"""

import hashlib
import json
from dataclasses import dataclass
from datetime import date

ROLES = ("owner", "finance", "auditor", "branch_manager", "warehouse",
         "sales", "purchasing", "technician_manager")
FINANCIAL_ROLES = ("owner", "finance", "auditor")
EXPORT_FORMATS = ("csv", "excel", "pdf")
AGING_BUCKETS = ("current", "1-30", "31-60", "61-90", "90+")
METRICS = ("sales", "collections", "receivables_aging", "payables_aging",
           "stock_aging", "profitability", "supplier_performance",
           "cashier_discrepancy", "repair_performance")


class ReportingError(ValueError):
    """Invalid reporting input or a policy refusal with a stable reason."""


def _text(value, field_name, limit=140):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise ReportingError(f"invalid_{field_name}")
    return value.strip()


def _cents(value, field_name="amount", *, allow_negative=False):
    if type(value) is not int or (value < 0 and not allow_negative):
        raise ReportingError(f"invalid_{field_name}")
    return value


def _qty(value, field_name="quantity", *, allow_zero=False):
    if type(value) is not int or value < (0 if allow_zero else 1):
        raise ReportingError(f"invalid_{field_name}")
    return value


def _date(value, field_name):
    if not isinstance(value, date):
        raise ReportingError(f"invalid_{field_name}")
    return value


# ------------------------------------------------------- report definitions

@dataclass(frozen=True)
class ReportDefinition:
    """A saved report/filter: every inclusion rule spelled out."""

    name: str
    metric: str
    currency: str
    period_start: date
    period_end: date
    source_doctypes: tuple
    include_reversals: bool = False   # net reversals in, vs exclude reversed
    branch: str | None = None         # None = all branches (role permitting)
    version: int = 1

    def __post_init__(self):
        object.__setattr__(self, "name", _text(self.name, "name", 80))
        if self.metric not in METRICS:
            raise ReportingError("invalid_metric")
        currency = _text(self.currency, "currency", 3).upper()
        if len(currency) != 3 or not currency.isalpha():
            raise ReportingError("invalid_currency")
        object.__setattr__(self, "currency", currency)
        _date(self.period_start, "period_start")
        _date(self.period_end, "period_end")
        if self.period_end < self.period_start:
            raise ReportingError("invalid_period")
        sources = tuple(_text(s, "source_doctype", 64)
                        for s in (self.source_doctypes or ()))
        if not sources or len(set(sources)) != len(sources):
            raise ReportingError("invalid_source_doctypes")
        object.__setattr__(self, "source_doctypes", sources)
        if self.branch is not None:
            object.__setattr__(self, "branch", _text(self.branch, "branch", 64))
        _qty(self.version, "version")

    @property
    def fingerprint(self):
        """Same definition -> same fingerprint, across reruns and users."""
        payload = {
            "name": self.name, "metric": self.metric,
            "currency": self.currency,
            "period_start": self.period_start.isoformat(),
            "period_end": self.period_end.isoformat(),
            "source_doctypes": sorted(self.source_doctypes),
            "include_reversals": self.include_reversals,
            "branch": self.branch, "version": self.version,
        }
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class SourceDocument:
    doctype: str
    document_id: str
    amount_cents: int
    currency: str
    posted_on: date
    branch: str | None = None
    reversed: bool = False
    is_reversal: bool = False

    def __post_init__(self):
        object.__setattr__(self, "doctype", _text(self.doctype, "doctype", 64))
        object.__setattr__(self, "document_id",
                           _text(self.document_id, "document_id", 64))
        _cents(self.amount_cents, allow_negative=True)
        currency = _text(self.currency, "currency", 3).upper()
        if len(currency) != 3:
            raise ReportingError("invalid_currency")
        object.__setattr__(self, "currency", currency)
        _date(self.posted_on, "posted_on")


def select_documents(definition, documents, *, cutoff=None):
    """Apply period / source / currency / reversal / cutoff rules exactly.

    Mixed currencies are rejected, never silently summed. With
    ``include_reversals=False`` reversed documents and their reversals are
    both excluded; with True both are kept and net to zero. ``cutoff``
    gives the historical view as of that date.
    """
    if not isinstance(definition, ReportDefinition):
        raise ReportingError("invalid_definition")
    if cutoff is not None:
        _date(cutoff, "cutoff")
    selected = []
    for doc in documents or ():
        if not isinstance(doc, SourceDocument):
            raise ReportingError("invalid_document")
        if doc.doctype not in definition.source_doctypes:
            continue
        if not definition.period_start <= doc.posted_on <= definition.period_end:
            continue
        if cutoff is not None and doc.posted_on > cutoff:
            continue
        if definition.branch is not None and doc.branch != definition.branch:
            continue
        if doc.currency != definition.currency:
            raise ReportingError("mixed_currency_report")
        if not definition.include_reversals and (doc.reversed or doc.is_reversal):
            continue
        selected.append(doc)
    return tuple(selected)


# ------------------------------------------------------------ drill-down

@dataclass(frozen=True)
class ReportLine:
    label: str
    amount_cents: int
    source_refs: tuple   # tuple[SourceDocument, ...] summing to the amount

    def __post_init__(self):
        object.__setattr__(self, "label", _text(self.label, "label", 80))
        _cents(self.amount_cents, allow_negative=True)
        refs = tuple(self.source_refs or ())
        if not all(isinstance(r, SourceDocument) for r in refs):
            raise ReportingError("invalid_source_refs")
        object.__setattr__(self, "source_refs", refs)
        if sum(r.amount_cents for r in refs) != self.amount_cents:
            raise ReportingError("line_does_not_reconcile_to_sources")
        if self.amount_cents != 0 and not refs:
            raise ReportingError("line_without_source_refs")


def build_line(label, documents):
    docs = tuple(documents or ())
    return ReportLine(label, sum(d.amount_cents for d in docs), docs)


def drill_down(line):
    """Auditor view: the exact source documents behind a total."""
    if not isinstance(line, ReportLine):
        raise ReportingError("invalid_line")
    return tuple((r.doctype, r.document_id, r.amount_cents)
                 for r in line.source_refs)


def report_total(lines):
    lines = tuple(lines or ())
    if not all(isinstance(line, ReportLine) for line in lines):
        raise ReportingError("invalid_lines")
    return sum(line.amount_cents for line in lines)


# ------------------------------------------------------ distinct money views

@dataclass(frozen=True)
class SalesSummary:
    gross_receipts_cents: int    # everything tendered at tills
    refunds_cents: int
    revenue_cents: int           # recognised sales net of returns/credits
    net_collections_cents: int   # cash actually collected, net of refunds
    outstanding_cents: int       # still owed by customers


def sales_summary(*, gross_receipts_cents, refunds_cents, returns_cents,
                  credits_cents, collected_cents, invoiced_cents):
    """Gross receipts, collections, revenue and outstanding never merge."""
    for name, value in locals().items():
        _cents(value, name)
    if refunds_cents > gross_receipts_cents:
        raise ReportingError("refunds_exceed_receipts")
    if collected_cents > invoiced_cents:
        raise ReportingError("collections_exceed_invoiced")
    return SalesSummary(
        gross_receipts_cents=gross_receipts_cents,
        refunds_cents=refunds_cents,
        revenue_cents=invoiced_cents - returns_cents - credits_cents,
        net_collections_cents=collected_cents - refunds_cents,
        outstanding_cents=invoiced_cents - returns_cents - credits_cents
        - collected_cents)


# ------------------------------------------------------------------- aging

def aging_bucket(due_on, as_of):
    _date(due_on, "due_on")
    _date(as_of, "as_of")
    overdue = (as_of - due_on).days
    if overdue <= 0:
        return "current"
    if overdue <= 30:
        return "1-30"
    if overdue <= 60:
        return "31-60"
    if overdue <= 90:
        return "61-90"
    return "90+"


@dataclass(frozen=True)
class AgingItem:
    document_id: str
    party: str
    amount_cents: int   # outstanding, positive
    due_on: date

    def __post_init__(self):
        object.__setattr__(self, "document_id",
                           _text(self.document_id, "document_id", 64))
        object.__setattr__(self, "party", _text(self.party, "party", 80))
        _cents(self.amount_cents)
        _date(self.due_on, "due_on")


@dataclass(frozen=True)
class AgingReport:
    as_of: date
    buckets: tuple       # tuple[(bucket, total_cents, document_ids), ...]
    total_cents: int
    overdue_cents: int


def aging_report(items, *, as_of):
    _date(as_of, "as_of")
    grouped = {bucket: [] for bucket in AGING_BUCKETS}
    for item in items or ():
        if not isinstance(item, AgingItem):
            raise ReportingError("invalid_aging_item")
        grouped[aging_bucket(item.due_on, as_of)].append(item)
    buckets = tuple(
        (bucket, sum(i.amount_cents for i in grouped[bucket]),
         tuple(i.document_id for i in grouped[bucket]))
        for bucket in AGING_BUCKETS)
    total = sum(total for _, total, _ in buckets)
    overdue = total - buckets[0][1]
    return AgingReport(as_of, buckets, total, overdue)


# -------------------------------------------------------------- stock aging

@dataclass(frozen=True)
class StockItem:
    sku: str
    quantity: int
    unit_cost_cents: int
    received_on: date
    last_movement_on: date

    def __post_init__(self):
        object.__setattr__(self, "sku", _text(self.sku, "sku", 64).upper())
        _qty(self.quantity, allow_zero=True)
        _cents(self.unit_cost_cents, "unit_cost")
        _date(self.received_on, "received_on")
        _date(self.last_movement_on, "last_movement_on")
        if self.last_movement_on < self.received_on:
            raise ReportingError("movement_before_receipt")

    @property
    def value_cents(self):
        return self.quantity * self.unit_cost_cents


@dataclass(frozen=True)
class StockAgingLine:
    sku: str
    quantity: int
    age_days: int
    idle_days: int
    value_cents: int
    slow_moving: bool


def stock_aging(items, *, as_of, slow_moving_days=90):
    """Slow-moving = stock on hand with no movement for the threshold."""
    _date(as_of, "as_of")
    _qty(slow_moving_days, "slow_moving_days")
    lines = []
    for item in items or ():
        if not isinstance(item, StockItem):
            raise ReportingError("invalid_stock_item")
        if item.received_on > as_of:
            raise ReportingError("stock_received_in_future")
        idle = (as_of - item.last_movement_on).days
        lines.append(StockAgingLine(
            item.sku, item.quantity, (as_of - item.received_on).days, idle,
            item.value_cents,
            slow_moving=item.quantity > 0 and idle >= slow_moving_days))
    return tuple(sorted(lines, key=lambda line: -line.idle_days))


def slow_moving_value(lines):
    return sum(line.value_cents for line in lines if line.slow_moving)


# ------------------------------------------------------------ profitability

@dataclass(frozen=True)
class Profitability:
    revenue_cents: int          # net of returns and credits
    cogs_cents: int
    freight_cents: int          # freight actually charged against profit
    profit_cents: int
    margin_bps: int | None      # None when revenue is not positive
    provisional: bool           # True when any cost evidence is incomplete


def profitability(*, invoiced_cents, returns_cents=0, credits_cents=0,
                  cogs_cents, freight_cents=0,
                  freight_capitalised_in_cogs=False,
                  bundle_component_cost_cents=0,
                  bundle_components_in_cogs=False,
                  costs_complete=True):
    """Profit after freight and returns, with double-count guards.

    Freight already capitalised into COGS, and bundle components already
    inside finished-device COGS, are not subtracted a second time.
    Incomplete cost evidence marks the result provisional, not final.
    """
    for name, value in (("invoiced", invoiced_cents), ("returns", returns_cents),
                        ("credits", credits_cents), ("cogs", cogs_cents),
                        ("freight", freight_cents),
                        ("bundle_component_cost", bundle_component_cost_cents)):
        _cents(value, name)
    revenue = invoiced_cents - returns_cents - credits_cents
    freight_charged = 0 if freight_capitalised_in_cogs else freight_cents
    extra_components = 0 if bundle_components_in_cogs \
        else bundle_component_cost_cents
    profit = revenue - cogs_cents - freight_charged - extra_components
    margin = round(profit * 10000 / revenue) if revenue > 0 else None
    return Profitability(revenue, cogs_cents + extra_components,
                         freight_charged, profit, margin,
                         provisional=costs_complete is not True)


# ------------------------------------------------------- performance grouping

def performance_by(documents, *, key):
    """Group source documents by a key function into reconciled lines."""
    groups = {}
    for doc in documents or ():
        if not isinstance(doc, SourceDocument):
            raise ReportingError("invalid_document")
        label = _text(key(doc), "group_key", 80)
        groups.setdefault(label, []).append(doc)
    return tuple(build_line(label, groups[label]) for label in sorted(groups))


def cashier_discrepancies(shifts):
    """Shifts whose counted cash differs from expected, worst first."""
    result = []
    for shift in shifts or ():
        cashier = _text(shift.get("cashier"), "cashier", 64) \
            if isinstance(shift, dict) else None
        if cashier is None:
            raise ReportingError("invalid_shift")
        expected = _cents(shift.get("expected_cents"), "expected",
                          allow_negative=True)
        counted = _cents(shift.get("counted_cents"), "counted",
                         allow_negative=True)
        if counted != expected:
            result.append((cashier, counted - expected))
    return tuple(sorted(result, key=lambda row: -abs(row[1])))


# ---------------------------------------------------------------- role scope

@dataclass(frozen=True)
class Viewer:
    user_id: str
    role: str
    branch: str | None = None

    def __post_init__(self):
        object.__setattr__(self, "user_id", _text(self.user_id, "user_id", 64))
        if self.role not in ROLES:
            raise ReportingError("invalid_role")
        if self.role == "branch_manager":
            object.__setattr__(self, "branch", _text(self.branch, "branch", 64))
        elif self.branch is not None:
            object.__setattr__(self, "branch", _text(self.branch, "branch", 64))


_FINANCIAL_METRICS = ("collections", "receivables_aging", "payables_aging",
                      "profitability", "cashier_discrepancy")
_ROLE_METRICS = {
    "owner": METRICS,
    "finance": METRICS,
    "auditor": METRICS,
    "branch_manager": ("sales", "collections", "stock_aging",
                       "cashier_discrepancy", "repair_performance"),
    "warehouse": ("stock_aging",),
    "sales": ("sales", "stock_aging"),
    "purchasing": ("supplier_performance", "stock_aging"),
    "technician_manager": ("repair_performance", "stock_aging"),
}


def require_report_access(viewer, definition):
    """Role + branch scope, checked before any data is produced."""
    if not isinstance(viewer, Viewer) or not isinstance(definition, ReportDefinition):
        raise ReportingError("invalid_access_check")
    if definition.metric in _FINANCIAL_METRICS \
            and viewer.role not in FINANCIAL_ROLES \
            and definition.metric not in _ROLE_METRICS[viewer.role]:
        raise ReportingError("financial_data_not_accessible")
    if definition.metric not in _ROLE_METRICS[viewer.role]:
        raise ReportingError("report_not_accessible_for_role")
    if viewer.role == "branch_manager" and definition.branch != viewer.branch:
        # Own branch only — an all-branches definition is also refused.
        raise ReportingError("branch_scope_violation")
    return True


def require_export_access(viewer, definition, format):
    require_report_access(viewer, definition)
    if format not in EXPORT_FORMATS:
        raise ReportingError("invalid_export_format")
    if format in ("excel", "pdf") and viewer.role not in FINANCIAL_ROLES \
            and viewer.role != "branch_manager":
        raise ReportingError("export_format_not_permitted")
    return True
