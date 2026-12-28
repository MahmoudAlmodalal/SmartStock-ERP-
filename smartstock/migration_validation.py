"""SS-20 (#56) migration validation, opening reconciliation, release gate.

Pure rules with no Frappe dependency, layered on ``migration_rules.preflight``
(which stays the row-level validator) and the release gates named in
docs/market-readiness/RELEASE_READINESS.md:

- ``validate_migration`` adds the whole-export checks preflight does not make
  (an empty export passes preflight; it must never pass validation) and
  summarises errors by code without dropping any of them.
- ``reconcile_opening_stock`` / ``reconcile_company_balances`` compare the
  approved opening balances with an independent readback key by key.
  Equal totals do not pass when quantities sit on the wrong shelf or the
  value landed in the wrong company.
- ``evaluate_release_gate`` is fail-closed: launch needs every required
  criterion ``passed`` with recorded evidence. Partial, blocked, failed,
  untested, missing or unknown criteria all block, and migration/opening
  results are injected from the real checks so they cannot be claimed
  passed while actually failing.

Nothing here imports data, moves stock or authorises cutover; a green gate
is one piece of evidence for the named decision owners, not permission.
"""

from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from smartstock import migration_rules

KNOWN_SECTIONS = (*migration_rules.LISTS, "opening_stock")

# Release criteria from RELEASE_READINESS.md, plus the two migration checks
# this module can evaluate itself. Order is the report order.
RELEASE_CRITERIA = (
    "local_engineering",
    "migration_validation",
    "opening_reconciliation",
    "warehouse_purchasing",
    "cashier_fiscal",
    "accounting_tax",
    "accessibility_devices",
    "backup_rehearsal",
    "security_operations",
    "performance",
    "commercial_decision",
)
CRITERION_STATUSES = ("passed", "partial", "blocked", "failed", "untested")


@dataclass(frozen=True)
class MigrationValidation:
    ok: bool
    errors: tuple  # every preflight error, plus whole-export errors
    error_counts: dict  # code -> count, for reviewable summaries
    warnings: tuple  # non-blocking, e.g. unknown top-level sections
    record_counts: dict  # section -> rows present
    company_counts: dict  # per-company counts from preflight
    checksums: dict
    opening_stock_rows: int


@dataclass(frozen=True)
class OpeningDiscrepancy:
    kind: str  # missing | unexpected | quantity_mismatch | valuation_mismatch |
    #            duplicate_expected | duplicate_observed | invalid_expected | invalid_observed
    company_id: str
    product_id: str
    location_id: str
    expected_quantity: int | None = None
    observed_quantity: int | None = None
    expected_value: Decimal | None = None  # quantity * valuation rate
    observed_value: Decimal | None = None


@dataclass(frozen=True)
class OpeningReconciliation:
    ok: bool
    discrepancies: tuple
    expected_rows: int
    observed_rows: int
    matched_rows: int
    company_totals: dict  # company_id -> {expected_quantity, observed_quantity,
    #                                     expected_value, observed_value}

    def summary(self):
        """Counts only, safe to share outside restricted storage."""
        kinds = Counter(d.kind for d in self.discrepancies)
        return {
            "ok": self.ok,
            "expected_rows": self.expected_rows,
            "observed_rows": self.observed_rows,
            "matched_rows": self.matched_rows,
            "discrepancies": dict(sorted(kinds.items())),
        }


@dataclass(frozen=True)
class BalanceReconciliation:
    ok: bool
    discrepancies: tuple  # (kind, company_id, expected, observed); kind in
    #                       missing | unexpected | amount_mismatch | invalid
    expected_total: Decimal
    observed_total: Decimal


@dataclass(frozen=True)
class ReleaseGate:
    ready: bool
    blockers: tuple  # (criterion, status, reason) in RELEASE_CRITERIA order
    passed: tuple
    statuses: dict  # every required criterion -> effective status


def validate_migration(export, *, require_opening_stock=False):
    """Whole-export validation; every problem stays one reviewable error."""
    report = migration_rules.preflight(export)
    errors = list(report["errors"])
    warnings = []
    record_counts = {name: 0 for name in KNOWN_SECTIONS}
    opening_rows = 0
    if isinstance(export, dict):
        for name in KNOWN_SECTIONS:
            rows = export.get(name)
            record_counts[name] = len(rows) if isinstance(rows, list) else 0
        opening_rows = record_counts["opening_stock"]
        for section in sorted(set(export) - set(KNOWN_SECTIONS)):
            # Extra metadata is tolerated (the decoder allows it) but a
            # misspelled section name must be visible, never silently lost.
            warnings.append({"entity": "export", "id": str(section),
                             "code": "unknown_section",
                             "message": "Unknown top-level section is ignored by the import."})
        if not record_counts["companies"]:
            errors.append({"entity": "companies", "id": "", "code": "no_companies",
                           "message": "The export contains no companies to migrate."})
        if require_opening_stock and not opening_rows:
            errors.append({"entity": "opening_stock", "id": "", "code": "opening_stock_required",
                           "message": "Include at least one opening_stock row."})
    return MigrationValidation(
        ok=not errors,
        errors=tuple(errors),
        error_counts=dict(sorted(Counter(e["code"] for e in errors).items())),
        warnings=tuple(warnings),
        record_counts=record_counts,
        company_counts=report["counts"],
        checksums=report["checksums"],
        opening_stock_rows=opening_rows,
    )


def _decimal(value):
    """Exact decimal from str/int/Decimal; floats and bools are refused."""
    if isinstance(value, bool) or isinstance(value, float):
        return None
    try:
        number = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() else None


def _quantity(value):
    if type(value) is int:
        return value
    number = _decimal(value)
    if number is not None and number == number.to_integral_value():
        return int(number)
    return None


def _index_opening(rows, side, discrepancies):
    """Index opening rows by (company, product, location); flag bad rows."""
    indexed = {}
    if not isinstance(rows, (list, tuple)):
        discrepancies.append(OpeningDiscrepancy(f"invalid_{side}", "", "", ""))
        return indexed
    for row in rows:
        if not isinstance(row, dict):
            discrepancies.append(OpeningDiscrepancy(f"invalid_{side}", "", "", ""))
            continue
        key = (row.get("company_id"), row.get("product_id"), row.get("location_id"))
        quantity = _quantity(row.get("quantity"))
        rate = _decimal(row.get("valuation_rate"))
        if not all(isinstance(part, str) and part for part in key) \
                or quantity is None or quantity <= 0 or rate is None or rate <= 0:
            discrepancies.append(OpeningDiscrepancy(
                f"invalid_{side}", *(str(part or "") for part in key)))
            continue
        if key in indexed:
            discrepancies.append(OpeningDiscrepancy(
                f"duplicate_{side}", *key,
                expected_quantity=quantity if side == "expected" else None,
                observed_quantity=quantity if side == "observed" else None,
                expected_value=quantity * rate if side == "expected" else None,
                observed_value=quantity * rate if side == "observed" else None,
            ))
            continue
        indexed[key] = (quantity, rate)
    return indexed


def reconcile_opening_stock(expected_rows, observed_rows):
    """Exact per-shelf opening-stock reconciliation.

    A row matches only when company, product, shelf, quantity and valuation
    rate all agree. Swapping quantities between shelves, replacing a product
    or moving value between companies fails even when grand totals agree.
    """
    discrepancies = []
    expected = _index_opening(expected_rows, "expected", discrepancies)
    observed = _index_opening(observed_rows, "observed", discrepancies)
    matched = 0
    totals = {}

    def total(company):
        return totals.setdefault(company, {
            "expected_quantity": 0, "observed_quantity": 0,
            "expected_value": Decimal(0), "observed_value": Decimal(0),
        })

    for key, (quantity, rate) in expected.items():
        entry = total(key[0])
        entry["expected_quantity"] += quantity
        entry["expected_value"] += quantity * rate
    for key, (quantity, rate) in observed.items():
        entry = total(key[0])
        entry["observed_quantity"] += quantity
        entry["observed_value"] += quantity * rate

    for key in sorted(set(expected) | set(observed)):
        company, product, location = key
        if key not in observed:
            quantity, rate = expected[key]
            discrepancies.append(OpeningDiscrepancy(
                "missing", company, product, location,
                expected_quantity=quantity, expected_value=quantity * rate))
        elif key not in expected:
            quantity, rate = observed[key]
            discrepancies.append(OpeningDiscrepancy(
                "unexpected", company, product, location,
                observed_quantity=quantity, observed_value=quantity * rate))
        else:
            (eq, er), (oq, orate) = expected[key], observed[key]
            if eq != oq:
                discrepancies.append(OpeningDiscrepancy(
                    "quantity_mismatch", company, product, location,
                    expected_quantity=eq, observed_quantity=oq,
                    expected_value=eq * er, observed_value=oq * orate))
            elif er != orate:
                discrepancies.append(OpeningDiscrepancy(
                    "valuation_mismatch", company, product, location,
                    expected_quantity=eq, observed_quantity=oq,
                    expected_value=eq * er, observed_value=oq * orate))
            else:
                matched += 1
    return OpeningReconciliation(
        ok=not discrepancies and matched == len(expected) == len(observed),
        discrepancies=tuple(discrepancies),
        expected_rows=len(expected_rows) if isinstance(expected_rows, (list, tuple)) else 0,
        observed_rows=len(observed_rows) if isinstance(observed_rows, (list, tuple)) else 0,
        matched_rows=matched,
        company_totals={company: totals[company] for company in sorted(totals)},
    )


def opening_ledgers_match(balances, offset_account, movements, entries, warehouse_accounts):
    """Compare one opening voucher's active native rows with its approved balances.

    Stock Reconciliation sets absolute quantities. On a fresh company the
    full value of those units must also appear as the change in stock value.
    ERPNext returns native numeric fields as floats or decimals.
    """
    if not balances or not offset_account or len(movements) != len(balances):
        return False
    pending = dict(balances)
    expected_debits = Counter()
    total = Decimal(0)
    for row in movements:
        expected = pending.pop((row.get("item_code"), row.get("warehouse")), None)
        if not expected:
            return False
        qty, rate = expected
        if (_decimal(str(row.get("qty_after_transaction"))) != qty
                or _decimal(str(row.get("stock_value_difference"))) != qty * rate):
            return False
        total += qty * rate
        account = warehouse_accounts.get(row["warehouse"])
        if not account or account == offset_account:
            return False
        expected_debits[account] += qty * rate
    debits = credits = Decimal(0)
    for row in entries:
        account = row.get("account")
        debit = _decimal(str(row.get("debit")))
        credit = _decimal(str(row.get("credit")))
        if not account or debit is None or credit is None:
            return False
        if account == offset_account:
            if credit <= 0 or debit != 0:
                return False
            credits += credit
        else:
            if debit <= 0 or credit != 0 or account not in expected_debits:
                return False
            expected_debits[account] -= debit
            debits += debit
    return debits == credits == total and not any(expected_debits.values())


def opening_company_balances(opening_rows):
    """Approved opening value per company, for the balance-account check."""
    discrepancies = []
    indexed = _index_opening(opening_rows, "expected", discrepancies)
    if discrepancies:
        raise ValueError("Opening rows are not valid balances.")
    balances = {}
    for (company, _product, _location), (quantity, rate) in indexed.items():
        balances[company] = balances.get(company, Decimal(0)) + quantity * rate
    return balances


def reconcile_company_balances(expected, observed):
    """Exact opening-balance reconciliation per company (to the cent)."""
    discrepancies = []
    parsed = {}
    for side, balances in (("expected", expected), ("observed", observed)):
        parsed[side] = {}
        if not isinstance(balances, dict):
            discrepancies.append(("invalid", "", None, None))
            continue
        for company, amount in balances.items():
            value = _decimal(amount)
            try:
                cents = value is not None and value == value.quantize(Decimal("0.01"))
            except InvalidOperation:
                cents = False
            if not isinstance(company, str) or not company or value is None or value < 0 \
                    or not cents:
                discrepancies.append(("invalid", str(company), None, None))
                continue
            parsed[side][company] = value
    for company in sorted(set(parsed["expected"]) | set(parsed["observed"])):
        exp, obs = parsed["expected"].get(company), parsed["observed"].get(company)
        if obs is None:
            discrepancies.append(("missing", company, exp, None))
        elif exp is None:
            discrepancies.append(("unexpected", company, None, obs))
        elif exp != obs:
            discrepancies.append(("amount_mismatch", company, exp, obs))
    return BalanceReconciliation(
        ok=not discrepancies,
        discrepancies=tuple(discrepancies),
        expected_total=sum(parsed["expected"].values(), Decimal(0)),
        observed_total=sum(parsed["observed"].values(), Decimal(0)),
    )


def evaluate_release_gate(evidence, *, required=RELEASE_CRITERIA):
    """Fail-closed release-criteria gate.

    ``evidence`` maps criterion -> {"status": ..., "evidence": ref} (a bare
    status string is accepted but can never pass: ``passed`` requires a
    recorded evidence reference). Unknown criteria block rather than being
    ignored, so a typo cannot quietly drop a gate.
    """
    if not isinstance(evidence, dict):
        evidence = {}
    statuses = {}
    blockers = []
    for criterion in required:
        entry = evidence.get(criterion)
        if isinstance(entry, dict):
            status, ref = entry.get("status"), entry.get("evidence")
        else:
            status, ref = entry, None
        if criterion not in evidence:
            status, reason = "untested", "criterion_missing"
        elif status not in CRITERION_STATUSES:
            status, reason = "untested", "criterion_status_invalid"
        elif status == "passed" and not (isinstance(ref, str) and ref.strip()):
            status, reason = "untested", "evidence_reference_required"
        elif status != "passed":
            reason = f"criterion_{status}"
        else:
            reason = None
        statuses[criterion] = status
        if reason is not None:
            blockers.append((criterion, status, reason))
    for criterion in sorted(set(evidence) - set(required)):
        blockers.append((str(criterion), "untested", "unknown_criterion"))
    passed = tuple(c for c in required if statuses[c] == "passed")
    return ReleaseGate(
        ready=not blockers and len(passed) == len(required),
        blockers=tuple(blockers),
        passed=passed,
        statuses=statuses,
    )


def release_gate_with_migration(evidence, validation, opening, balances=None):
    """Release gate with migration/opening criteria taken from real results.

    Whatever ``evidence`` claims for those two criteria is replaced by the
    actual validation/reconciliation outcome; the caller still supplies the
    evidence reference (candidate revision, report location) for a pass.
    """
    evidence = dict(evidence) if isinstance(evidence, dict) else {}

    def inject(criterion, ok):
        entry = evidence.get(criterion)
        ref = entry.get("evidence") if isinstance(entry, dict) else None
        evidence[criterion] = {
            "status": "passed" if ok else "failed",
            "evidence": ref,
        }

    inject("migration_validation", bool(validation and validation.ok))
    opening_ok = bool(opening and opening.ok) and (balances is None or balances.ok)
    inject("opening_reconciliation", opening_ok)
    return evaluate_release_gate(evidence)
