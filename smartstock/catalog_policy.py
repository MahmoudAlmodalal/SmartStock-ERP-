"""SS-02 (#38) product catalog, barcode and pricing policy.

Pure, fail-closed decisions with no Frappe dependency, following the
``approval_policy`` / ``subscription_lifecycle`` pattern. ``catalog.py``
remains the persistence layer (company-unique SKU/barcode in ERPNext); this
module answers the catalog questions callers must not re-derive:

- which product kinds / tracking modes exist and what capture they require,
- packaging conversion (a 20-unit carton counts as 20 base units),
- company-scoped barcode identity: one barcode maps to exactly one product
  and packaging unit, unknown mappings need independent approval,
- price resolution by customer / branch / quantity / effective date, with an
  explicit conflict outcome instead of silently picking a rule,
- minimum-margin control (exceptional discounts require approval),
- frozen transaction prices, bulk-import validation, archived products
  retained for history, and configurable warranty coverage.
"""

import calendar
from dataclasses import dataclass
from datetime import date

PRODUCT_KINDS = ("ordinary", "service", "bundle", "serialized_component", "finished_device")
TRACKING_MODES = ("none", "serial", "batch", "serial_batch")
# Kinds that must carry individual serial identity.
SERIAL_KINDS = ("serialized_component", "finished_device")


class CatalogError(ValueError):
    """Invalid catalog input or a policy refusal with a stable reason."""


def _text(value, field_name, limit=140):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise CatalogError(f"invalid_{field_name}")
    return value.strip()


def _cents(value, field_name="price"):
    if type(value) is not int or value < 0:
        raise CatalogError(f"invalid_{field_name}")
    return value


def canonical_sku(value):
    return _text(value, "sku", 64).upper()


@dataclass(frozen=True)
class Product:
    company_id: str
    sku: str
    name: str
    kind: str = "ordinary"
    tracking: str = "none"
    base_unit: str = "pcs"
    archived: bool = False
    warranty_months: int = 0
    attributes: tuple = ()  # tuple[tuple[str, str], ...] technical specs
    alternatives: tuple = ()  # SKUs that may substitute this product
    compatible_with: tuple = ()  # SKUs this product is compatible with

    def __post_init__(self):
        object.__setattr__(self, "company_id", _text(self.company_id, "company_id", 64))
        object.__setattr__(self, "sku", canonical_sku(self.sku))
        object.__setattr__(self, "name", _text(self.name, "name"))
        if self.kind not in PRODUCT_KINDS:
            raise CatalogError("invalid_kind")
        if self.tracking not in TRACKING_MODES:
            raise CatalogError("invalid_tracking")
        if self.kind in SERIAL_KINDS and self.tracking not in ("serial", "serial_batch"):
            raise CatalogError("serial_tracking_required")
        if self.kind == "service" and self.tracking != "none":
            raise CatalogError("service_cannot_be_tracked")
        if type(self.warranty_months) is not int or not 0 <= self.warranty_months <= 240:
            raise CatalogError("invalid_warranty_months")
        object.__setattr__(self, "attributes", tuple(sorted(
            (_text(k, "attribute", 64).lower(), _text(v, "attribute_value", 140))
            for k, v in self.attributes)))
        object.__setattr__(self, "alternatives",
                           tuple(canonical_sku(s) for s in self.alternatives))
        object.__setattr__(self, "compatible_with",
                           tuple(canonical_sku(s) for s in self.compatible_with))

    @property
    def requires_serials(self):
        return self.tracking in ("serial", "serial_batch")

    @property
    def requires_batch(self):
        return self.tracking in ("batch", "serial_batch")

    def attribute(self, key):
        return dict(self.attributes).get(key.lower())


def can_sell(product):
    """Archived products stay in historical documents but cannot be sold."""
    return isinstance(product, Product) and not product.archived


def historical_view(product):
    """What past transactions keep showing even after archiving."""
    return {"sku": product.sku, "name": product.name, "kind": product.kind,
            "archived": product.archived, "sellable": can_sell(product)}


@dataclass(frozen=True)
class PackagingUnit:
    code: str  # e.g. "pcs", "carton20"
    base_units: int  # base units in one package; 1 for the base unit itself

    def __post_init__(self):
        object.__setattr__(self, "code", _text(self.code, "packaging", 32).lower())
        if type(self.base_units) is not int or self.base_units < 1:
            raise CatalogError("invalid_packaging_factor")


def convert_to_base(quantity, packaging):
    """Carton quantities counted in base units (2 cartons of 20 -> 40)."""
    if type(quantity) is not int or quantity < 0:
        raise CatalogError("invalid_quantity")
    if not isinstance(packaging, PackagingUnit):
        raise CatalogError("invalid_packaging")
    return quantity * packaging.base_units


def validate_capture(product, base_quantity, serials=(), batch=None):
    """Serial/batch capture required by the tracking mode; fail closed.

    Tracked cartons require individual serial capture: the serial count must
    equal the base quantity, with no duplicates and no blank identities.
    """
    if type(base_quantity) is not int or base_quantity < 0:
        raise CatalogError("invalid_quantity")
    serials = tuple(serials or ())
    if product.requires_serials:
        cleaned = [_text(s, "serial", 140) for s in serials]
        if len(cleaned) != base_quantity:
            raise CatalogError("serial_count_mismatch")
        if len(set(cleaned)) != len(cleaned):
            raise CatalogError("duplicate_serial")
    elif serials:
        raise CatalogError("serials_not_expected")
    if product.requires_batch and base_quantity and not (isinstance(batch, str) and batch.strip()):
        raise CatalogError("batch_required")
    return True


@dataclass(frozen=True)
class BarcodeMapping:
    company_id: str
    barcode: str
    sku: str
    packaging_code: str = "pcs"
    status: str = "approved"  # approved | pending

    def __post_init__(self):
        object.__setattr__(self, "company_id", _text(self.company_id, "company_id", 64))
        object.__setattr__(self, "barcode", _text(self.barcode, "barcode", 64))
        object.__setattr__(self, "sku", canonical_sku(self.sku))
        object.__setattr__(self, "packaging_code",
                           _text(self.packaging_code, "packaging", 32).lower())
        if self.status not in ("approved", "pending"):
            raise CatalogError("invalid_barcode_status")


class BarcodeRegistry:
    """Company-scoped barcode identity: one barcode, one product+packaging."""

    def __init__(self, mappings=()):
        self._by_key = {}
        for mapping in mappings:
            self.register(mapping)

    def register(self, mapping):
        key = (mapping.company_id, mapping.barcode)
        existing = self._by_key.get(key)
        if existing is not None:
            if existing == mapping:
                return existing  # exact replay is idempotent
            raise CatalogError("barcode_already_mapped")
        self._by_key[key] = mapping
        return mapping

    def resolve(self, company_id, barcode):
        """Approved mapping or None; pending/unknown barcodes never resolve."""
        mapping = self._by_key.get((_text(company_id, "company_id", 64),
                                    _text(barcode, "barcode", 64)))
        return mapping if mapping is not None and mapping.status == "approved" else None

    def propose_unknown(self, company_id, barcode, sku, packaging_code, proposed_by):
        _text(proposed_by, "proposed_by", 140)
        mapping = BarcodeMapping(company_id, barcode, sku, packaging_code, "pending")
        registered = self.register(mapping)
        return registered

    def approve_unknown(self, company_id, barcode, *, approver, proposed_by):
        """A catalog supervisor approves; the proposer cannot self-approve."""
        if _text(approver, "approver", 140) == _text(proposed_by, "proposed_by", 140):
            raise CatalogError("self_approval_forbidden")
        key = (company_id, barcode)
        mapping = self._by_key.get(key)
        if mapping is None or mapping.status != "pending":
            raise CatalogError("no_pending_barcode_mapping")
        approved = BarcodeMapping(mapping.company_id, mapping.barcode, mapping.sku,
                                  mapping.packaging_code, "approved")
        self._by_key[key] = approved
        return approved


@dataclass(frozen=True)
class PriceRule:
    sku: str
    unit_price_cents: int
    customer_id: str | None = None  # None = all customers
    branch_id: str | None = None  # None = all branches
    min_quantity: int = 1
    valid_from: date | None = None
    valid_to: date | None = None

    def __post_init__(self):
        object.__setattr__(self, "sku", canonical_sku(self.sku))
        _cents(self.unit_price_cents)
        if type(self.min_quantity) is not int or self.min_quantity < 1:
            raise CatalogError("invalid_min_quantity")
        if self.valid_from and self.valid_to and self.valid_to < self.valid_from:
            raise CatalogError("invalid_validity_window")

    @property
    def specificity(self):
        return (self.customer_id is not None, self.branch_id is not None, self.min_quantity)

    def eligible(self, *, customer_id, branch_id, quantity, on):
        return (
            (self.customer_id is None or self.customer_id == customer_id)
            and (self.branch_id is None or self.branch_id == branch_id)
            and quantity >= self.min_quantity
            and (self.valid_from is None or on >= self.valid_from)
            and (self.valid_to is None or on <= self.valid_to)
        )


@dataclass(frozen=True)
class PriceDecision:
    status: str  # resolved | conflict | no_rule
    unit_price_cents: int | None
    rule: PriceRule | None = None
    conflicting_prices: tuple = ()

    @property
    def requires_explicit_resolution(self):
        return self.status == "conflict"


def resolve_price(rules, sku, *, customer_id=None, branch_id=None, quantity=1, on):
    """Most specific eligible rule wins; equal-specificity price ties conflict."""
    sku = canonical_sku(sku)
    if type(quantity) is not int or quantity < 1 or not isinstance(on, date):
        raise CatalogError("invalid_price_query")
    eligible = [r for r in rules if r.sku == sku and r.eligible(
        customer_id=customer_id, branch_id=branch_id, quantity=quantity, on=on)]
    if not eligible:
        return PriceDecision("no_rule", None)
    best = max(r.specificity for r in eligible)
    winners = [r for r in eligible if r.specificity == best]
    prices = tuple(sorted({r.unit_price_cents for r in winners}))
    if len(prices) > 1:
        return PriceDecision("conflict", None, conflicting_prices=prices)
    return PriceDecision("resolved", prices[0], rule=winners[0])


@dataclass(frozen=True)
class MarginDecision:
    allowed: bool
    approval_required: bool
    margin_bps: int  # gross margin on price, basis points (may be negative)
    reason: str


def check_margin(unit_price_cents, unit_cost_cents, min_margin_bps):
    """Below the minimum margin the sale needs approval, it is not auto-allowed."""
    _cents(unit_price_cents)
    _cents(unit_cost_cents, "cost")
    if type(min_margin_bps) is not int or not -10000 <= min_margin_bps <= 10000:
        raise CatalogError("invalid_min_margin")
    if unit_price_cents == 0:
        return MarginDecision(False, True, -10000, "zero_price_requires_approval")
    margin_bps = (unit_price_cents - unit_cost_cents) * 10000 // unit_price_cents
    if margin_bps >= min_margin_bps:
        return MarginDecision(True, False, margin_bps, "margin_ok")
    return MarginDecision(False, True, margin_bps, "below_minimum_margin")


@dataclass(frozen=True)
class FrozenPrice:
    """Approved transaction price, independent of later catalog changes."""

    sku: str
    unit_price_cents: int
    quantity: int
    frozen_on: date

    @property
    def total_cents(self):
        return self.unit_price_cents * self.quantity


def freeze_price(decision, sku, quantity, on):
    if not isinstance(decision, PriceDecision) or decision.status != "resolved":
        raise CatalogError("price_not_resolved")
    if type(quantity) is not int or quantity < 1:
        raise CatalogError("invalid_quantity")
    return FrozenPrice(canonical_sku(sku), decision.unit_price_cents, quantity, on)


@dataclass(frozen=True)
class ImportRowResult:
    row: int  # 1-based, as shown to the importer
    sku: str | None
    errors: tuple = ()

    @property
    def valid(self):
        return not self.errors


@dataclass(frozen=True)
class ImportValidation:
    rows: tuple
    posting_allowed: bool  # all-or-nothing: any bad row blocks the import


def validate_bulk_import(rows, *, existing_skus=(), existing_barcodes=()):
    """Identify incorrect data before posting; never partially posts."""
    seen_skus, seen_barcodes = set(), set()
    known_skus = {canonical_sku(s) for s in existing_skus}
    known_barcodes = {str(b).strip() for b in existing_barcodes}
    results = []
    for index, row in enumerate(rows, start=1):
        errors, sku = [], None
        if not isinstance(row, dict):
            results.append(ImportRowResult(index, None, ("row_not_object",)))
            continue
        try:
            product = Product(
                company_id=row.get("company_id", "import"),
                sku=row.get("sku"), name=row.get("name"),
                kind=row.get("kind", "ordinary"), tracking=row.get("tracking", "none"),
                warranty_months=row.get("warranty_months", 0))
            sku = product.sku
        except CatalogError as exc:
            errors.append(str(exc))
        if sku:
            if sku in seen_skus or sku in known_skus:
                errors.append("duplicate_sku")
            seen_skus.add(sku)
        barcode = row.get("barcode")
        if barcode not in (None, ""):
            if not isinstance(barcode, str) or len(barcode.strip()) > 64:
                errors.append("invalid_barcode")
            elif barcode.strip() in seen_barcodes or barcode.strip() in known_barcodes:
                errors.append("duplicate_barcode")
            else:
                seen_barcodes.add(barcode.strip())
        price = row.get("unit_price_cents")
        if price is not None and (type(price) is not int or price < 0):
            errors.append("invalid_price")
        results.append(ImportRowResult(index, sku, tuple(errors)))
    return ImportValidation(tuple(results), all(r.valid for r in results) and bool(results))


def warranty_until(purchased_on, warranty_months):
    """Configurable warranty period; month-end dates clamp to the last day."""
    if not isinstance(purchased_on, date) or type(warranty_months) is not int \
            or not 0 <= warranty_months <= 240:
        raise CatalogError("invalid_warranty")
    month_index = purchased_on.month - 1 + warranty_months
    year, month = purchased_on.year + month_index // 12, month_index % 12 + 1
    day = min(purchased_on.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def under_warranty(product, purchased_on, on):
    return product.warranty_months > 0 and purchased_on <= on <= warranty_until(
        purchased_on, product.warranty_months)


def is_compatible(product, other_sku, required_attributes=None):
    """Compatibility metadata plus technical-attribute requirements."""
    if canonical_sku(other_sku) not in product.compatible_with:
        return False
    return all(product.attribute(k) == v for k, v in (required_attributes or {}).items())
