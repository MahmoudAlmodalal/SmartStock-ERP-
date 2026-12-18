"""SS-11 (#47) returns, exchanges and RMA policy.

Pure, fail-closed decisions with no Frappe dependency. Persistence and
posting live elsewhere; this module owns the rules callers must not
re-derive:

- a return validates the original shipment, eligible remaining quantity,
  serial and lot -- unrelated or already-returned serials cannot come back
  (duplicate returns never overstate physical or financial quantities);
- request, physical receipt, inspection, credit and refund are distinct
  stages in that order; received items are quarantined and unavailable
  until inspected;
- inspection classifies each item restock / repair / scrap / supplier-RMA;
  defective items never restock, scrap and supplier routes need their
  authorizations/references;
- exchanges link the original return to a new sale and settle the exact
  price difference (customer pays, refund due, or even);
- credit notes link the original invoice; uninvoiced returns need Finance
  reconciliation; exported / closed-period / closed-shift documents are
  preserved and corrected through linked corrections in an open period,
  never edited or reopened;
- cross-branch returns need authorized verification; a component from a
  whole-device sale routes through repair/warranty unless it was
  independently billed, when an ordinary partial return is allowed;
- refund eligibility is never decided automatically without a configured
  business policy (out of scope in #47).
"""

from dataclasses import dataclass, replace
from datetime import date

STAGES = ("requested", "received_quarantined", "inspected", "credited",
          "refunded", "exchanged", "rejected")
DISPOSITIONS = ("restock", "repair", "scrap", "supplier_rma")
CONDITIONS = ("sealed", "opened_ok", "defective", "damaged")


class ReturnsError(ValueError):
    """Invalid returns input or a policy refusal with a stable reason."""


def _text(value, field_name, limit=140):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise ReturnsError(f"invalid_{field_name}")
    return value.strip()


def _int(value, field_name, minimum=0):
    if type(value) is not int or value < minimum:
        raise ReturnsError(f"invalid_{field_name}")
    return value


def _date(value, field_name):
    if not isinstance(value, date):
        raise ReturnsError(f"invalid_{field_name}")
    return value


def _bool(value, field_name):
    if type(value) is not bool:
        raise ReturnsError(f"invalid_{field_name}")
    return value


def _texts(value, field_name, *, allow_empty=False):
    if isinstance(value, (str, bytes)) or value is None:
        raise ReturnsError(f"invalid_{field_name}")
    items = tuple(_text(v, field_name, 80) for v in value)
    if not allow_empty and not items:
        raise ReturnsError(f"missing_{field_name}")
    if len(set(items)) != len(items):
        raise ReturnsError(f"duplicate_{field_name}")
    return items


# ------------------------------------------------------------ original sale

@dataclass(frozen=True)
class ShipmentLine:
    shipment_id: str
    customer_id: str
    branch_id: str
    sku: str
    quantity: int
    unit_price_cents: int
    serials: tuple = ()          # () for non-serialised goods
    lot: str = None
    invoice_id: str = None       # None = not yet invoiced
    sold_on: date = None
    independently_billed: bool = True
    component_of_whole_device: bool = False
    exported: bool = False
    period_closed: bool = False
    shift_id: str = None
    shift_closed: bool = False

    def __post_init__(self):
        for name in ("shipment_id", "customer_id", "branch_id"):
            object.__setattr__(self, name, _text(getattr(self, name), name, 64))
        object.__setattr__(self, "sku", _text(self.sku, "sku", 64).upper())
        _int(self.quantity, "quantity", minimum=1)
        _int(self.unit_price_cents, "unit_price")
        object.__setattr__(self, "serials",
                           _texts(self.serials, "serials", allow_empty=True))
        if self.serials and len(self.serials) != self.quantity:
            raise ReturnsError("serial_count_mismatch")
        if self.lot is not None:
            object.__setattr__(self, "lot", _text(self.lot, "lot", 64))
        if self.invoice_id is not None:
            object.__setattr__(self, "invoice_id",
                               _text(self.invoice_id, "invoice_id", 64))
        if self.sold_on is not None:
            _date(self.sold_on, "sold_on")
        for name in ("independently_billed", "component_of_whole_device",
                     "exported", "period_closed", "shift_closed"):
            _bool(getattr(self, name), name)


@dataclass(frozen=True)
class ReturnPolicy:
    """Configured business policy; without one, no automatic eligibility."""
    window_days: int
    restocking_fee_cents: int = 0
    opened_goods_accepted: bool = True

    def __post_init__(self):
        _int(self.window_days, "window_days", minimum=1)
        _int(self.restocking_fee_cents, "restocking_fee")
        _bool(self.opened_goods_accepted, "opened_goods_accepted")


@dataclass(frozen=True)
class Eligibility:
    shipment_id: str
    sku: str
    requested_quantity: int
    remaining_quantity: int
    serials: tuple
    route: str  # ordinary_return | repair_or_warranty


def check_eligibility(line, *, shipment_id, quantity, serials=(), lot=None,
                      already_returned_quantity=0,
                      already_returned_serials=(), requested_on=None,
                      policy=None):
    """Validate shipment, remaining qty, serial, lot, window and routing."""
    if _text(shipment_id, "shipment_id", 64) != line.shipment_id:
        raise ReturnsError("return_shipment_mismatch")
    _int(quantity, "quantity", minimum=1)
    _int(already_returned_quantity, "already_returned_quantity")
    if already_returned_quantity > line.quantity:
        raise ReturnsError("already_returned_exceeds_shipped")
    remaining = line.quantity - already_returned_quantity
    if quantity > remaining:
        raise ReturnsError("return_quantity_exceeds_eligible_remaining")
    serials = _texts(serials, "serials", allow_empty=True)
    if line.serials:
        if len(serials) != quantity:
            raise ReturnsError("serial_verification_required")
        unknown = tuple(s for s in serials if s not in line.serials)
        if unknown:
            raise ReturnsError("serial_not_in_original_shipment:"
                               + ",".join(unknown))
        duplicates = tuple(s for s in serials
                           if s in set(already_returned_serials))
        if duplicates:
            raise ReturnsError("duplicate_return_serial:"
                               + ",".join(duplicates))
    elif serials:
        raise ReturnsError("serials_not_on_original_shipment")
    if line.lot is not None and lot != line.lot:
        raise ReturnsError("lot_mismatch")
    if policy is not None and requested_on is not None \
            and line.sold_on is not None:
        _date(requested_on, "requested_on")
        if requested_on < line.sold_on:
            raise ReturnsError("return_before_sale")
        if (requested_on - line.sold_on).days > policy.window_days:
            raise ReturnsError("return_window_expired")
    route = "ordinary_return"
    if line.component_of_whole_device and not line.independently_billed:
        route = "repair_or_warranty"
    return Eligibility(line.shipment_id, line.sku, quantity, remaining,
                       serials, route)


def require_ordinary_return(eligibility):
    if eligibility.route != "ordinary_return":
        raise ReturnsError(
            "component_routes_through_repair_or_warranty")
    return True


# ------------------------------------------------------------- return stages

@dataclass(frozen=True)
class ReturnItem:
    sku: str
    serial: str = None
    quantity: int = 1
    condition: str = None
    disposition: str = None
    status: str = "quarantined"  # quarantined until inspected/disposed

    def __post_init__(self):
        object.__setattr__(self, "sku", _text(self.sku, "sku", 64).upper())
        if self.serial is not None:
            object.__setattr__(self, "serial", _text(self.serial, "serial", 80))
        _int(self.quantity, "quantity", minimum=1)
        if self.condition is not None and self.condition not in CONDITIONS:
            raise ReturnsError("invalid_condition")
        if self.disposition is not None \
                and self.disposition not in DISPOSITIONS:
            raise ReturnsError("invalid_disposition")

    @property
    def available_for_sale(self):
        return self.status == "restocked"


class ReturnCase:
    """One return through request -> receipt -> inspection -> credit/refund.

    Stages are distinct and ordered: nothing is credited before it is
    physically received and inspected, and received stock is quarantined
    (unavailable) until a disposition restocks it.
    """

    _ORDER = {stage: i for i, stage in enumerate(
        ("requested", "received_quarantined", "inspected", "credited"))}

    def __init__(self, return_id, line, *, quantity, serials=(),
                 branch_id, requested_by, reason,
                 already_returned_quantity=0, already_returned_serials=(),
                 cross_branch_verifier=None, requested_on=None,
                 policy=None, lot=None):
        self._return_id = _text(return_id, "return_id", 64)
        self._line = line
        self._eligibility = check_eligibility(
            line, shipment_id=line.shipment_id, quantity=quantity,
            serials=serials, lot=lot,
            already_returned_quantity=already_returned_quantity,
            already_returned_serials=already_returned_serials,
            requested_on=requested_on, policy=policy)
        require_ordinary_return(self._eligibility)
        branch_id = _text(branch_id, "branch_id", 64)
        requested_by = _text(requested_by, "requested_by", 64)
        if branch_id != line.branch_id:
            # Cross-branch returns need authorized verification (#47 s.8).
            if not cross_branch_verifier:
                raise ReturnsError("cross_branch_verification_required")
            verifier = _text(cross_branch_verifier, "cross_branch_verifier", 64)
            if verifier == requested_by:
                raise ReturnsError("cross_branch_self_verification_forbidden")
        self._branch_id = branch_id
        self._reason = _text(reason, "reason")
        self._quantity = quantity
        self._serials = tuple(serials)
        self._stage = "requested"
        self._items = ()
        self._credit = None

    @property
    def return_id(self):
        return self._return_id

    @property
    def stage(self):
        return self._stage

    @property
    def line(self):
        return self._line

    @property
    def quantity(self):
        return self._quantity

    @property
    def serials(self):
        return self._serials

    @property
    def items(self):
        return self._items

    @property
    def eligibility(self):
        return self._eligibility

    @property
    def return_value_cents(self):
        return self._quantity * self._line.unit_price_cents

    def _require_stage(self, stage):
        if self._stage != stage:
            raise ReturnsError(
                f"invalid_return_stage:{self._stage}->{stage}")

    def receive(self, *, received_by):
        """Physical receipt quarantines every item: unavailable for sale."""
        self._require_stage("requested")
        _text(received_by, "received_by", 64)
        if self._serials:
            self._items = tuple(ReturnItem(self._line.sku, serial=s)
                                 for s in self._serials)
        else:
            self._items = (ReturnItem(self._line.sku,
                                      quantity=self._quantity),)
        self._stage = "received_quarantined"
        return self._items

    def inspect(self, inspections, *, inspector):
        """Classify every quarantined item; none may be skipped.

        ``inspections``: {serial or sku: (condition, disposition)} plus
        optional per-item authorizations via ``disposition_kwargs`` on the
        module-level :func:`classify_item` rules.
        """
        self._require_stage("received_quarantined")
        _text(inspector, "inspector", 64)
        classified = []
        for item in self._items:
            key = item.serial or item.sku
            if key not in inspections:
                raise ReturnsError(f"inspection_required:{key}")
            spec = inspections[key]
            if isinstance(spec, dict):
                classified.append(classify_item(item, **spec))
            else:
                condition, disposition = spec
                classified.append(classify_item(
                    item, condition=condition, disposition=disposition))
        if set(inspections) - {i.serial or i.sku for i in self._items}:
            raise ReturnsError("inspection_for_unknown_item")
        self._items = tuple(classified)
        self._stage = "inspected"
        return self._items

    def disposition_summary(self):
        summary = {d: 0 for d in DISPOSITIONS}
        for item in self._items:
            if item.disposition:
                summary[item.disposition] += item.quantity
        return summary

    def credit(self, *, actor_role, finance_reconciled=False,
               correction_period=None):
        self._require_stage("inspected")
        self._credit = issue_credit_note(
            self, actor_role=actor_role,
            finance_reconciled=finance_reconciled,
            correction_period=correction_period)
        self._stage = "credited"
        return self._credit

    def refund(self, *, amount_cents, policy, paid_cents):
        if self._stage != "credited":
            raise ReturnsError(f"refund_requires_credit_first:{self._stage}")
        result = decide_refund(self._credit, amount_cents=amount_cents,
                               policy=policy, paid_cents=paid_cents)
        self._stage = "refunded"
        return result


def classify_item(item, *, condition, disposition, supervisor=None,
                  supplier_id=None, rma_reference=None):
    """Restock / repair / scrap / supplier-RMA, fail-closed per condition."""
    if item.status != "quarantined":
        raise ReturnsError("item_not_quarantined")
    if condition not in CONDITIONS:
        raise ReturnsError("invalid_condition")
    if disposition not in DISPOSITIONS:
        raise ReturnsError("invalid_disposition")
    if disposition == "restock" and condition in ("defective", "damaged"):
        raise ReturnsError("defective_item_must_not_restock")
    if disposition == "scrap" and not supervisor:
        raise ReturnsError("scrap_supervisor_approval_required")
    if disposition == "supplier_rma" and not supplier_id:
        raise ReturnsError("supplier_rma_supplier_required")
    status = {"restock": "restocked", "repair": "in_repair",
              "scrap": "scrapped", "supplier_rma": "awaiting_supplier_rma",
              }[disposition]
    return replace(item, condition=condition, disposition=disposition,
                   status=status)


@dataclass(frozen=True)
class SupplierRma:
    rma_id: str
    supplier_id: str
    return_id: str
    serials: tuple
    quantity: int
    reason: str
    status: str = "open"


def create_supplier_rma(case, *, rma_id, supplier_id, reason):
    """RMA only for inspected items classified supplier_rma."""
    if case.stage not in ("inspected", "credited", "refunded", "exchanged"):
        raise ReturnsError("rma_requires_inspection_first")
    supplier_id = _text(supplier_id, "supplier_id", 64)
    items = [i for i in case.items if i.disposition == "supplier_rma"]
    if not items:
        raise ReturnsError("no_items_classified_supplier_rma")
    return SupplierRma(
        _text(rma_id, "rma_id", 64), supplier_id, case.return_id,
        tuple(i.serial for i in items if i.serial),
        sum(i.quantity for i in items), _text(reason, "reason"))


# ----------------------------------------------------- credit / refund / fix

@dataclass(frozen=True)
class CreditNote:
    credit_id: str
    return_id: str
    original_invoice_id: str   # None only for Finance-reconciled uninvoiced
    amount_cents: int
    correction_of: str = None  # original doc preserved, correction linked
    correction_period: str = None
    original_document_preserved: bool = True


def issue_credit_note(case, *, actor_role, credit_id=None,
                      finance_reconciled=False, correction_period=None):
    """Credit linked to the original invoice, with controlled correction.

    Uninvoiced returns need Finance reconciliation; exported, closed-period
    or closed-shift originals are never edited/reopened -- the credit is a
    linked correction booked in an open correction period/shift.
    """
    if actor_role != "finance":
        raise ReturnsError("credit_note_finance_role_required")
    line = case.line
    if line.invoice_id is None and not finance_reconciled:
        raise ReturnsError("uninvoiced_return_finance_reconciliation_required")
    needs_correction = line.exported or line.period_closed or line.shift_closed
    if needs_correction and not correction_period:
        raise ReturnsError("linked_correction_period_required")
    return CreditNote(
        _text(credit_id, "credit_id", 64) if credit_id
        else f"CN-{case.return_id}",
        case.return_id, line.invoice_id, case.return_value_cents,
        correction_of=line.invoice_id if needs_correction else None,
        correction_period=correction_period if needs_correction else None)


def edit_original_document(line, **_changes):
    """Exported/closed documents are preserved; use a linked correction."""
    if line.exported or line.period_closed or line.shift_closed:
        raise ReturnsError("original_document_preserved_use_linked_correction")
    raise ReturnsError("original_document_immutable")


@dataclass(frozen=True)
class RefundDecision:
    amount_cents: int
    restocking_fee_cents: int
    net_refund_cents: int


def decide_refund(credit, *, amount_cents, policy, paid_cents):
    """No configured policy -> no automatic refund eligibility decision."""
    if policy is None:
        raise ReturnsError("refund_policy_not_configured")
    _int(amount_cents, "amount", minimum=1)
    _int(paid_cents, "paid")
    if amount_cents > credit.amount_cents:
        raise ReturnsError("refund_exceeds_credit_note")
    if amount_cents > paid_cents:
        raise ReturnsError("refund_exceeds_amount_paid")
    fee = min(policy.restocking_fee_cents, amount_cents)
    return RefundDecision(amount_cents, fee, amount_cents - fee)


# ------------------------------------------------------------------ exchange

@dataclass(frozen=True)
class Exchange:
    return_id: str
    new_sale_id: str
    returned_value_cents: int
    replacement_sku: str
    replacement_price_cents: int
    price_difference_cents: int   # replacement - returned; may be negative
    settlement: str               # customer_pays | refund_due | even
    amount_cents: int             # absolute amount to settle


def exchange(case, *, new_sale_id, replacement_sku,
             replacement_price_cents):
    """Exchange links original return + new sale; difference settled exact."""
    if case.stage not in ("inspected", "credited"):
        raise ReturnsError(f"exchange_requires_inspected_return:{case.stage}")
    _int(replacement_price_cents, "replacement_price")
    difference = replacement_price_cents - case.return_value_cents
    settlement = ("customer_pays" if difference > 0
                  else "refund_due" if difference < 0 else "even")
    result = Exchange(
        case.return_id, _text(new_sale_id, "new_sale_id", 64),
        case.return_value_cents,
        _text(replacement_sku, "replacement_sku", 64).upper(),
        replacement_price_cents, difference, settlement, abs(difference))
    case._stage = "exchanged"
    return result


# --------------------------------------------------------- duplicate ledger

class ReturnLedger:
    """Tracks returned qty/serials per shipment so duplicates cannot post."""

    def __init__(self):
        self._returned_qty = {}
        self._returned_serials = {}
        self._return_ids = set()

    def returned_quantity(self, shipment_id, sku):
        return self._returned_qty.get((shipment_id, sku.upper()), 0)

    def returned_serials(self, shipment_id):
        return tuple(sorted(self._returned_serials.get(shipment_id, ())))

    def register(self, case):
        if case.return_id in self._return_ids:
            raise ReturnsError("duplicate_return_id")
        line = case.line
        # Re-validate against everything already returned (race-safe check).
        check_eligibility(
            line, shipment_id=line.shipment_id, quantity=case.quantity,
            serials=case.serials, lot=line.lot,
            already_returned_quantity=self.returned_quantity(
                line.shipment_id, line.sku),
            already_returned_serials=self.returned_serials(line.shipment_id))
        self._return_ids.add(case.return_id)
        key = (line.shipment_id, line.sku)
        self._returned_qty[key] = self._returned_qty.get(key, 0) + case.quantity
        self._returned_serials.setdefault(line.shipment_id, set()) \
            .update(case.serials)
        return case
