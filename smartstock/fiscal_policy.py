"""SS-14 (#50) German fiscal, DATEV and e-invoicing policy.

Pure, fail-closed decisions with no Frappe / provider dependency, following
the ``catalog_policy`` pattern. Persistence and provider APIs live elsewhere;
this module answers the fiscal questions callers must not re-derive:

- qualification gates: commercial operation needs an approved fiscal
  provider, approved German tax profile, test-import evidence and recorded
  specialist acceptance — and this module never claims regulatory
  certification or authorises paid provider activation;
- fiscal transaction evidence associated with each eligible sale, with
  completion / cancellation / return tied to persistent business refs;
- interruption / lost-acknowledgement recovery that never duplicates a
  transaction: unknown provider state quarantines instead of retrying;
- DATEV batch reconciliation to ERP totals, duplicate-export protection,
  changed-file detection and partial-failure quarantine;
- structured e-invoice (XRechnung / qualifying ZUGFeRD) validation states,
  original-payload retention and correction relationships.
"""

import hashlib
from dataclasses import dataclass, replace
from datetime import date

FISCAL_KINDS = ("sale", "cancellation", "return")
FISCAL_STATUSES = ("pending", "completed", "cancelled", "returned",
                   "uncertain", "interrupted", "quarantined")
MODES = ("test", "commercial")
EINVOICE_FORMATS = ("xrechnung", "zugferd")
EINVOICE_DIRECTIONS = ("outgoing", "incoming")
EINVOICE_STATUSES = ("draft", "valid", "invalid", "issued", "matched",
                     "corrected")
DATEV_KINDS = ("invoice", "credit", "gl_movement")


class FiscalError(ValueError):
    """Invalid fiscal input or a policy refusal with a stable reason."""


def _text(value, field_name, limit=140):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise FiscalError(f"invalid_{field_name}")
    return value.strip()


def _cents(value, field_name="amount", *, allow_negative=False):
    if type(value) is not int or (value < 0 and not allow_negative):
        raise FiscalError(f"invalid_{field_name}")
    return value


def _hash(value, field_name="file_hash"):
    text = _text(value, field_name, 128).lower()
    if len(text) < 16 or any(c not in "0123456789abcdef" for c in text):
        raise FiscalError(f"invalid_{field_name}")
    return text


# --------------------------------------------------------- qualification gate

@dataclass(frozen=True)
class QualificationGate:
    """Evidence required before commercial German retail operation.

    Every flag defaults to False: qualification is proven, never assumed.
    ``paid_activation_approved`` is separate — qualifying in a test
    environment never authorises activating paid provider services.
    """

    provider_approved: bool = False
    tax_profile_approved: bool = False
    test_import_evidence: bool = False
    specialist_acceptance_recorded: bool = False
    paid_activation_approved: bool = False

    @property
    def missing(self):
        required = ("provider_approved", "tax_profile_approved",
                    "test_import_evidence", "specialist_acceptance_recorded")
        return tuple(name for name in required if getattr(self, name) is not True)

    @property
    def qualified_for_commercial(self):
        return not self.missing


def require_mode_allowed(gate, mode):
    if mode not in MODES:
        raise FiscalError("invalid_mode")
    if not isinstance(gate, QualificationGate):
        raise FiscalError("invalid_qualification_gate")
    if mode == "commercial" and not gate.qualified_for_commercial:
        raise FiscalError("not_qualified_for_commercial_operation")
    return mode


def require_paid_activation(gate):
    require_mode_allowed(gate, "commercial")
    if gate.paid_activation_approved is not True:
        raise FiscalError("paid_activation_not_approved")
    return True


def certification_claim():
    """This software makes no regulatory-certification claim, ever."""
    raise FiscalError("certification_claim_not_supported")


# ------------------------------------------------------- fiscal transactions

@dataclass(frozen=True)
class TaxLine:
    rate_bps: int          # e.g. 1900 = 19%
    net_cents: int
    tax_cents: int

    def __post_init__(self):
        if type(self.rate_bps) is not int or not 0 <= self.rate_bps <= 10000:
            raise FiscalError("invalid_tax_rate")
        _cents(self.net_cents, "net", allow_negative=True)
        _cents(self.tax_cents, "tax", allow_negative=True)
        # Tax must be the rounded rate applied to net (within 1 cent).
        expected = round(self.net_cents * self.rate_bps / 10000)
        if abs(expected - self.tax_cents) > 1:
            raise FiscalError("tax_line_mismatch")

    @property
    def gross_cents(self):
        return self.net_cents + self.tax_cents


@dataclass(frozen=True)
class FiscalTransaction:
    business_ref: str       # persistent ERP reference (sale / invoice id)
    kind: str               # sale | cancellation | return
    tax_lines: tuple
    mode: str = "test"
    status: str = "pending"
    provider_ref: str | None = None
    evidence_ref: str | None = None    # retained fiscal evidence / receipt
    original_business_ref: str | None = None  # for cancellation / return
    attempts: int = 1

    def __post_init__(self):
        object.__setattr__(self, "business_ref",
                           _text(self.business_ref, "business_ref", 64))
        if self.kind not in FISCAL_KINDS:
            raise FiscalError("invalid_fiscal_kind")
        lines = tuple(self.tax_lines or ())
        if not lines or not all(isinstance(line, TaxLine) for line in lines):
            raise FiscalError("invalid_tax_lines")
        object.__setattr__(self, "tax_lines", lines)
        if self.mode not in MODES:
            raise FiscalError("invalid_mode")
        if self.status not in FISCAL_STATUSES:
            raise FiscalError("invalid_fiscal_status")
        if self.kind in ("cancellation", "return"):
            object.__setattr__(self, "original_business_ref",
                               _text(self.original_business_ref,
                                     "original_business_ref", 64))
            if self.original_business_ref == self.business_ref:
                raise FiscalError("fiscal_self_reference")
        if type(self.attempts) is not int or self.attempts < 1:
            raise FiscalError("invalid_attempts")

    @property
    def total_cents(self):
        return sum(line.gross_cents for line in self.tax_lines)

    @property
    def idempotency_key(self):
        """Stable across retries: recovery reuses it, never mints a new one."""
        return f"{self.business_ref}:{self.kind}"

    @property
    def has_evidence(self):
        return bool(self.provider_ref and self.evidence_ref)


def start_fiscal(*, gate, business_ref, kind, tax_lines, mode="test",
                 original=None):
    """Begin fiscal processing for an eligible sale / cancellation / return."""
    require_mode_allowed(gate, mode)
    if kind in ("cancellation", "return"):
        if not isinstance(original, FiscalTransaction) \
                or original.status != "completed" or original.kind != "sale":
            raise FiscalError("original_sale_not_completed")
        return FiscalTransaction(business_ref, kind, tax_lines, mode=mode,
                                 original_business_ref=original.business_ref)
    return FiscalTransaction(business_ref, kind, tax_lines, mode=mode)


def complete_fiscal(tx, *, provider_ref, evidence_ref):
    """Completion requires provider acknowledgement AND retained evidence."""
    if tx.status not in ("pending", "uncertain", "interrupted"):
        raise FiscalError("fiscal_not_completable")
    provider_ref = _text(provider_ref, "provider_ref", 128)
    evidence_ref = _text(evidence_ref, "evidence_ref", 128)
    status = {"sale": "completed", "cancellation": "cancelled",
              "return": "returned"}[tx.kind]
    return replace(tx, status=status, provider_ref=provider_ref,
                   evidence_ref=evidence_ref)


def mark_interrupted(tx, *, lost_acknowledgement=False):
    if tx.status != "pending":
        raise FiscalError("fiscal_not_pending")
    return replace(tx, status="uncertain" if lost_acknowledgement
                   else "interrupted")


@dataclass(frozen=True)
class RecoveryDecision:
    action: str            # already_completed | safe_retry | quarantine
    transaction: FiscalTransaction
    idempotency_key: str   # always the original key


def recover_fiscal(tx, *, provider_state, provider_ref=None,
                   evidence_ref=None):
    """Recover an interrupted / uncertain transaction without duplicating it.

    ``provider_state`` is what a provider lookup by idempotency key found:
    ``found`` (it did record it — adopt that evidence, send nothing new),
    ``not_found`` (safe to retry under the *same* key), or ``unknown``
    (outage / ambiguous — quarantine; a blind retry could duplicate).
    """
    if tx.status not in ("uncertain", "interrupted"):
        raise FiscalError("fiscal_not_recoverable")
    if provider_state == "found":
        done = complete_fiscal(tx, provider_ref=provider_ref,
                               evidence_ref=evidence_ref)
        return RecoveryDecision("already_completed", done, tx.idempotency_key)
    if provider_state == "not_found":
        retry = replace(tx, status="pending", attempts=tx.attempts + 1)
        return RecoveryDecision("safe_retry", retry, tx.idempotency_key)
    if provider_state == "unknown":
        held = replace(tx, status="quarantined")
        return RecoveryDecision("quarantine", held, tx.idempotency_key)
    raise FiscalError("invalid_provider_state")


def require_receipt_evidence(tx):
    """A receipt may only be issued from completed, evidenced fiscal data."""
    if tx.status not in ("completed", "cancelled", "returned") \
            or not tx.has_evidence:
        raise FiscalError("fiscal_evidence_missing")
    return tx.evidence_ref


# ------------------------------------------------------------- register export

@dataclass(frozen=True)
class RegisterExport:
    export_id: str
    period_start: date
    period_end: date
    business_refs: tuple
    total_cents: int
    file_hash: str
    format: str = "dsfinv-k"

    def __post_init__(self):
        object.__setattr__(self, "export_id", _text(self.export_id, "export_id", 64))
        if not isinstance(self.period_start, date) \
                or not isinstance(self.period_end, date) \
                or self.period_end < self.period_start:
            raise FiscalError("invalid_export_period")
        if self.format not in ("dsfinv-k", "provider"):
            raise FiscalError("invalid_export_format")
        object.__setattr__(self, "file_hash", _hash(self.file_hash))


def prepare_register_export(*, export_id, transactions, period_start,
                            period_end, file_hash, format="dsfinv-k",
                            seen_export_ids=()):
    """Only completed, evidenced transactions enter a register export."""
    if export_id in {str(i).strip() for i in seen_export_ids}:
        raise FiscalError("duplicate_export")
    txs = tuple(transactions or ())
    if not txs or not all(isinstance(tx, FiscalTransaction) for tx in txs):
        raise FiscalError("invalid_transactions")
    for tx in txs:
        require_receipt_evidence(tx)
    refs = tuple(tx.business_ref for tx in txs)
    if len(set(refs)) != len(refs):
        raise FiscalError("duplicate_business_ref_in_export")
    return RegisterExport(export_id, period_start, period_end, refs,
                          sum(tx.total_cents for tx in txs), file_hash, format)


def verify_export_file(export, *, actual_file_hash):
    """A changed file after export is a hard stop, not a re-send."""
    if _hash(actual_file_hash, "actual_file_hash") != export.file_hash:
        raise FiscalError("export_file_changed")
    return True


# ------------------------------------------------------------------- DATEV

@dataclass(frozen=True)
class DatevDocument:
    document_id: str
    kind: str              # invoice | credit | gl_movement
    account: str           # mapped DATEV account
    amount_cents: int      # signed; credits negative
    tax_cents: int = 0

    def __post_init__(self):
        object.__setattr__(self, "document_id",
                           _text(self.document_id, "document_id", 64))
        if self.kind not in DATEV_KINDS:
            raise FiscalError("invalid_datev_kind")
        object.__setattr__(self, "account", _text(self.account, "account", 32))
        _cents(self.amount_cents, "amount", allow_negative=True)
        _cents(self.tax_cents, "tax", allow_negative=True)
        if self.kind == "credit" and self.amount_cents > 0:
            raise FiscalError("credit_must_not_be_positive")
        if self.kind == "invoice" and self.amount_cents < 0:
            raise FiscalError("invoice_must_not_be_negative")


@dataclass(frozen=True)
class DatevBatch:
    batch_id: str
    documents: tuple
    file_hash: str
    status: str = "prepared"  # prepared|exported|reconciled|partial_quarantined

    def __post_init__(self):
        object.__setattr__(self, "batch_id", _text(self.batch_id, "batch_id", 64))
        docs = tuple(self.documents or ())
        if not docs or not all(isinstance(d, DatevDocument) for d in docs):
            raise FiscalError("invalid_datev_documents")
        ids = [d.document_id for d in docs]
        if len(set(ids)) != len(ids):
            raise FiscalError("duplicate_document_in_batch")
        object.__setattr__(self, "documents", docs)
        object.__setattr__(self, "file_hash", _hash(self.file_hash))
        if self.status not in ("prepared", "exported", "reconciled",
                               "partial_quarantined"):
            raise FiscalError("invalid_batch_status")

    @property
    def total_cents(self):
        return sum(d.amount_cents for d in self.documents)

    @property
    def tax_total_cents(self):
        return sum(d.tax_cents for d in self.documents)


def export_datev_batch(batch, *, seen_batch_ids=(), seen_document_ids=(),
                       actual_file_hash=None):
    """Duplicate protection: a batch or document is transferred once."""
    if batch.status != "prepared":
        raise FiscalError("batch_not_prepared")
    if batch.batch_id in {str(i).strip() for i in seen_batch_ids}:
        raise FiscalError("duplicate_export")
    seen_docs = {str(i).strip() for i in seen_document_ids}
    if any(d.document_id in seen_docs for d in batch.documents):
        raise FiscalError("duplicate_document_export")
    if actual_file_hash is not None \
            and _hash(actual_file_hash, "actual_file_hash") != batch.file_hash:
        raise FiscalError("export_file_changed")
    return replace(batch, status="exported")


@dataclass(frozen=True)
class Reconciliation:
    reconciled: bool
    batch_total_cents: int
    erp_total_cents: int
    difference_cents: int
    missing_in_erp: tuple     # in batch, not in ERP
    extra_in_erp: tuple       # in ERP, not in batch
    amount_mismatches: tuple  # document ids present in both, amounts differ
    tax_difference_cents: int


def reconcile_datev(batch, *, erp_documents):
    """Reconcile a batch document-by-document against ERPNext evidence."""
    erp = {}
    for doc in erp_documents or ():
        if not isinstance(doc, DatevDocument):
            raise FiscalError("invalid_erp_documents")
        if doc.document_id in erp:
            raise FiscalError("duplicate_erp_document")
        erp[doc.document_id] = doc
    batch_ids = {d.document_id for d in batch.documents}
    mismatches = tuple(d.document_id for d in batch.documents
                       if d.document_id in erp
                       and (erp[d.document_id].amount_cents != d.amount_cents
                            or erp[d.document_id].tax_cents != d.tax_cents
                            or erp[d.document_id].account != d.account))
    erp_total = sum(d.amount_cents for d in erp.values())
    erp_tax = sum(d.tax_cents for d in erp.values())
    missing = tuple(sorted(batch_ids - set(erp)))
    extra = tuple(sorted(set(erp) - batch_ids))
    reconciled = not (missing or extra or mismatches) \
        and erp_total == batch.total_cents \
        and erp_tax == batch.tax_total_cents
    return Reconciliation(reconciled, batch.total_cents, erp_total,
                          batch.total_cents - erp_total, missing, extra,
                          mismatches, batch.tax_total_cents - erp_tax)


@dataclass(frozen=True)
class ImportOutcome:
    batch: DatevBatch
    accepted_ids: tuple
    quarantined_ids: tuple   # rejected + unknown: controlled, investigated
    unknown_ids: tuple


def record_datev_import(batch, *, accepted_ids=(), rejected_ids=(),
                        unknown_ids=()):
    """Partial failure: unknown postings are quarantined, never assumed.

    Every document in the batch must be accounted for exactly once across
    accepted / rejected / unknown; anything unreported is treated unknown.
    """
    if batch.status != "exported":
        raise FiscalError("batch_not_exported")
    batch_ids = {d.document_id for d in batch.documents}
    groups = [tuple(str(i).strip() for i in group)
              for group in (accepted_ids, rejected_ids, unknown_ids)]
    reported = [i for group in groups for i in group]
    if len(set(reported)) != len(reported) or not set(reported) <= batch_ids:
        raise FiscalError("invalid_import_report")
    unreported = tuple(sorted(batch_ids - set(reported)))
    unknown = groups[2] + unreported
    quarantined = groups[1] + unknown
    status = "partial_quarantined" if quarantined else "reconciled"
    return ImportOutcome(replace(batch, status=status), groups[0],
                         quarantined, unknown)


def resolve_quarantine(outcome, *, investigation_ref, resolved_ids):
    """Quarantine clears only per investigated document, with a reference."""
    _text(investigation_ref, "investigation_ref", 128)
    resolved = {str(i).strip() for i in resolved_ids or ()}
    if not resolved or not resolved <= set(outcome.quarantined_ids):
        raise FiscalError("invalid_quarantine_resolution")
    remaining = tuple(i for i in outcome.quarantined_ids if i not in resolved)
    unknown = tuple(i for i in outcome.unknown_ids if i not in resolved)
    batch = outcome.batch
    if not remaining:
        batch = replace(batch, status="reconciled")
    return ImportOutcome(batch, outcome.accepted_ids + tuple(sorted(resolved)),
                         remaining, unknown)


# ---------------------------------------------------------------- e-invoices

@dataclass(frozen=True)
class EInvoice:
    invoice_number: str
    format: str            # xrechnung | zugferd
    direction: str         # outgoing | incoming
    seller_tax_id: str
    buyer_tax_id: str
    net_cents: int
    tax_cents: int
    total_cents: int
    original_payload_hash: str   # retained original file, always
    status: str = "draft"
    validation_ref: str | None = None
    correction_of: str | None = None
    zugferd_profile: str | None = None  # must qualify, e.g. "en16931"

    def __post_init__(self):
        object.__setattr__(self, "invoice_number",
                           _text(self.invoice_number, "invoice_number", 64))
        if self.format not in EINVOICE_FORMATS:
            raise FiscalError("invalid_einvoice_format")
        if self.direction not in EINVOICE_DIRECTIONS:
            raise FiscalError("invalid_einvoice_direction")
        object.__setattr__(self, "seller_tax_id",
                           _text(self.seller_tax_id, "seller_tax_id", 64))
        object.__setattr__(self, "buyer_tax_id",
                           _text(self.buyer_tax_id, "buyer_tax_id", 64))
        for name in ("net_cents", "tax_cents", "total_cents"):
            _cents(getattr(self, name), name, allow_negative=True)
        object.__setattr__(self, "original_payload_hash",
                           _hash(self.original_payload_hash, "payload_hash"))
        if self.status not in EINVOICE_STATUSES:
            raise FiscalError("invalid_einvoice_status")


@dataclass(frozen=True)
class EInvoiceValidation:
    invoice: EInvoice
    valid: bool
    errors: tuple


def validate_einvoice(invoice, *, validation_ref):
    """Structural validation; result and original payload are both retained."""
    if not isinstance(invoice, EInvoice):
        raise FiscalError("invalid_einvoice")
    _text(validation_ref, "validation_ref", 128)
    errors = []
    if invoice.net_cents + invoice.tax_cents != invoice.total_cents:
        errors.append("total_mismatch")
    if invoice.seller_tax_id == invoice.buyer_tax_id:
        errors.append("seller_equals_buyer")
    if invoice.format == "zugferd" \
            and (invoice.zugferd_profile or "").lower() not in ("en16931", "xrechnung"):
        errors.append("zugferd_profile_not_qualifying")
    valid = not errors
    checked = replace(invoice, status="valid" if valid else "invalid",
                      validation_ref=validation_ref.strip())
    return EInvoiceValidation(checked, valid, tuple(errors))


def issue_einvoice(invoice):
    if invoice.direction != "outgoing" or invoice.status != "valid" \
            or not invoice.validation_ref:
        raise FiscalError("einvoice_not_issuable")
    return replace(invoice, status="issued")


def match_incoming_einvoice(invoice, *, purchase_order_ref):
    if invoice.direction != "incoming" or invoice.status != "valid" \
            or not invoice.validation_ref:
        raise FiscalError("einvoice_not_matchable")
    _text(purchase_order_ref, "purchase_order_ref", 64)
    return replace(invoice, status="matched")


def correct_einvoice(invoice, *, new_invoice_number, net_cents, tax_cents,
                     total_cents, original_payload_hash):
    """Correction is a new linked document; the original stays retained."""
    if invoice.status not in ("issued", "matched", "valid"):
        raise FiscalError("einvoice_not_correctable")
    if new_invoice_number == invoice.invoice_number:
        raise FiscalError("correction_needs_new_number")
    corrected_original = replace(invoice, status="corrected")
    correction = EInvoice(
        new_invoice_number, invoice.format, invoice.direction,
        invoice.seller_tax_id, invoice.buyer_tax_id, net_cents, tax_cents,
        total_cents, original_payload_hash,
        correction_of=invoice.invoice_number,
        zugferd_profile=invoice.zugferd_profile)
    return corrected_original, correction


def payload_fingerprint(payload: bytes) -> str:
    if not isinstance(payload, (bytes, bytearray)) or not payload:
        raise FiscalError("invalid_payload")
    return hashlib.sha256(bytes(payload)).hexdigest()
