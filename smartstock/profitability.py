"""Read-only order margin arithmetic over independently verified source totals."""

import re
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP, localcontext

_MONEY = re.compile(r"(?:0|[1-9][0-9]{0,23})(?:\.[0-9]{1,8})?")
_COST_FIELDS = ("shipped_cogs", "returned_cogs", "outbound_carrier", "return_carrier", "carrier_credits")


def _amount(value):
    if not isinstance(value, str) or _MONEY.fullmatch(value) is None:
        raise ValueError("Provide a nonnegative fixed-point amount in the selected currency.")
    return Decimal(value)


def _percentage(profit, revenue):
    if profit is None or revenue <= 0:
        return None
    return (profit * 100 / revenue).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def order_profitability(
    currency, *, billed_goods, billed_freight, issued_credits, shipped_cogs=None, returned_cogs=None,
    outbound_carrier=None, return_carrier=None, carrier_credits=None,
):
    """Compute one order's single-currency margin without touching its ledger.

    Goods are after sale discounts and all revenue values exclude tax.
    Inputs are already scoped and reconciled by the caller; this is not that
    reconciliation. Only the posted COGS is counted, including capitalized
    inbound freight once. Pass an explicit zero after verifying there was no
    cost, return or carrier credit; None means the evidence is missing.
    """
    if not isinstance(currency, str) or re.fullmatch(r"[A-Z]{3}", currency) is None:
        raise ValueError("One three-letter currency is required.")
    values = {field: None if value is None else _amount(value) for field, value in zip(
        _COST_FIELDS, (shipped_cogs, returned_cogs, outbound_carrier, return_carrier, carrier_credits), strict=True,
    )}
    missing = tuple(field for field in _COST_FIELDS if values[field] is None)
    shipped, returned, outbound, returns, carrier_offset = values.values()
    with localcontext() as ctx:
        ctx.prec = 80
        revenue = _amount(billed_goods) + _amount(billed_freight) - _amount(issued_credits)
        cogs = None if shipped is None or returned is None else shipped - returned
        freight = None if outbound is None or returns is None or carrier_offset is None else outbound + returns - carrier_offset
        gross = None if cogs is None else revenue - cogs
        contribution = None if gross is None or freight is None else gross - freight
        return {
            "currency": currency, "net_revenue": revenue, "net_cogs": cogs, "net_carrier_cost": freight,
            "gross_profit": gross, "gross_profit_pct": _percentage(gross, revenue),
            "contribution_after_freight": contribution, "contribution_pct": _percentage(contribution, revenue),
            "provisional": bool(missing), "missing_cost_evidence": missing,
        }


@dataclass(frozen=True)
class DeliveryCostEvidence:
    """An internal projection of posted value and expense for one exact native note."""

    company: str
    order: str
    currency: str
    voucher: str
    return_against: str | None
    stock_value_difference: str
    cogs_debit_less_credit: str


def _signed_amount(value):
    if not isinstance(value, str):
        raise ValueError("Provide a verified fixed-point ledger amount.")
    sign = -1 if value.startswith("-") else 1
    amount = _amount(value[1:] if sign < 0 else value)
    # copy_negate is exact even under a narrower caller Decimal context.
    return amount.copy_negate() if sign < 0 else amount


def match_delivery_costs(company, order, currency, *, shipments, original_by_return, evidence):
    """Reconcile only exact, transaction-scoped inventory and cost evidence.

    `shipments` lists the intended outbound vouchers; `original_by_return`
    maps each intended accepted return voucher to its original outbound one.
    The calling service must establish the authorized order and enumerate all
    eligible vouchers; this helper neither reads the ledger nor grants access.
    An omitted voucher leaves the full cost result provisional, not a partial
    sum, and an unexpected or inconsistent row is refused.
    """
    if (not isinstance(company, str) or not company or not isinstance(order, str) or not order
            or not isinstance(currency, str) or re.fullmatch(r"[A-Z]{3}", currency) is None):
        raise ValueError("An exact company, order and currency are required.")
    if (not isinstance(shipments, (list, tuple)) or not shipments or not isinstance(original_by_return, dict)
            or not isinstance(evidence, (list, tuple))):
        raise ValueError("An exact expected delivery, return and evidence scope is required.")
    if any(not isinstance(voucher, str) or not voucher for voucher in shipments):
        raise ValueError("Every delivery must have an exact voucher reference.")
    expected = dict.fromkeys(shipments)
    if len(expected) != len(shipments):
        raise ValueError("Each expected outbound voucher must be distinct.")
    for voucher, original in original_by_return.items():
        if (not isinstance(voucher, str) or not voucher or voucher in expected
                or not isinstance(original, str) or original not in shipments):
            raise ValueError("Each return must link to a distinct voucher for an expected outbound delivery.")
        expected[voucher] = original

    seen = set()
    with localcontext() as ctx:
        ctx.prec = 80
        shipped_cogs = returned_cogs = Decimal(0)
        for row in evidence:
            if (not isinstance(row, DeliveryCostEvidence) or (row.company, row.order, row.currency) != (company, order, currency)
                    or not isinstance(row.voucher, str) or row.voucher not in expected or row.voucher in seen
                    or row.return_against != expected[row.voucher]):
                raise ValueError("Cost evidence does not match the exact expected order vouchers.")
            seen.add(row.voucher)
            cost = _signed_amount(row.cogs_debit_less_credit)
            stock = _signed_amount(row.stock_value_difference)
            if cost != -stock or (cost < 0 if row.return_against is None else cost > 0):
                raise ValueError("Posted cost and stock value must agree with the direction of the movement.")
            if row.return_against is None:
                shipped_cogs += cost
            else:
                returned_cogs -= cost
        if seen != set(expected):
            return {"shipped_cogs": None, "returned_cogs": None, "missing_vouchers": tuple(sorted(set(expected) - seen))}
        return {"shipped_cogs": format(shipped_cogs, "f"), "returned_cogs": format(returned_cogs, "f"), "missing_vouchers": ()}


@dataclass(frozen=True)
class StockDispatchLine:
    """One verified delivery detail in the native stock unit."""

    detail: str
    item: str
    warehouse: str
    quantity: str


@dataclass(frozen=True)
class PostedDispatchStockRow:
    """A non-cancelled Stock Ledger row selected by the calling service."""

    company: str
    voucher: str
    detail: str
    item: str
    warehouse: str
    quantity_change: str
    value_change: str


def match_dispatch_stock_value(company, voucher, *, lines, rows):
    """Return signed stock value from every exact outbound delivery line.

    Intended for a single straightforward dispatch. The caller must establish
    company access and enumerate all posted rows for this voucher; a missing
    detail produces no total and an unexpected detail fails closed. ERPNext
    can use different movement structures for bundles, serial transfers or
    returns; those must be handled separately before this calculation is used.
    """
    if (not isinstance(company, str) or not company or not isinstance(voucher, str) or not voucher
            or not isinstance(lines, (tuple, list)) or not 1 <= len(lines) <= 100
            or not isinstance(rows, (tuple, list)) or len(rows) > 100):
        raise ValueError("An exact outbound company, delivery and bounded line scope are required.")
    expected = {}
    for line in lines:
        if (not isinstance(line, StockDispatchLine)
                or any(not isinstance(key, str) or not key for key in (line.detail, line.item, line.warehouse))
                or line.detail in expected):
            raise ValueError("Every expected stock line must have a distinct exact delivery detail.")
        quantity = _amount(line.quantity)
        if quantity <= 0 or quantity != quantity.to_integral_value():
            raise ValueError("An expected stock line requires a positive whole quantity.")
        expected[line.detail] = (line.item, line.warehouse, quantity)

    seen = set()
    with localcontext() as ctx:
        ctx.prec = 80
        total = Decimal(0)
        for row in rows:
            if (not isinstance(row, PostedDispatchStockRow) or (row.company, row.voucher) != (company, voucher)
                    or not isinstance(row.detail, str) or row.detail not in expected or row.detail in seen):
                raise ValueError("A posted movement does not match the exact outbound delivery details.")
            item, warehouse, quantity = expected[row.detail]
            quantity_change, value_change = _signed_amount(row.quantity_change), _signed_amount(row.value_change)
            if (row.item, row.warehouse) != (item, warehouse) or quantity_change != -quantity or value_change > 0:
                raise ValueError("Posted stock movement does not match the item, shelf, outbound quantity or value direction.")
            seen.add(row.detail)
            total += value_change
        missing = tuple(sorted(set(expected) - seen))
        return {"stock_value_difference": None if missing else format(total, "f"), "missing_details": missing}


@dataclass(frozen=True)
class PostedDispatchGLRow:
    """A non-cancelled GL row from the caller's exact posted delivery voucher."""

    identity: str
    company: str
    voucher: str
    account: str
    currency: str
    debit: str
    credit: str


def match_stocked_dispatch_cogs(company, order, currency, voucher, *, stock_value_difference,
                                 expense_accounts, inventory_accounts, entries):
    """Match one complete, simple outbound voucher's actual COGS to stock.

    Both account lists must be independently resolved from this company's
    exact eligible delivery lines and stock accounts before calling. COGS
    must be posted as debits and the inventory offset as credits. This
    intentionally excludes returns, rounding rows, foreign currency and
    any other profile that requires a more detailed ledger mapping.
    """
    if (not isinstance(company, str) or not company or not isinstance(order, str) or not order
            or not isinstance(voucher, str) or not voucher
            or not isinstance(currency, str) or re.fullmatch(r"[A-Z]{3}", currency) is None
            or not isinstance(entries, (list, tuple)) or len(entries) > 400):
        raise ValueError("An exact bounded delivery ledger scope is required.")

    def expected_accounts(values):
        if (not isinstance(values, (list, tuple)) or not 1 <= len(values) <= 100
                or any(not isinstance(key, str) or not key for key in values) or len(set(values)) != len(values)):
            raise ValueError("Distinct eligible delivery accounts are required.")
        return set(values)

    debit_accounts, credit_accounts = expected_accounts(expense_accounts), expected_accounts(inventory_accounts)
    if debit_accounts & credit_accounts:
        raise ValueError("Inventory and expense accounts must be different.")
    stock_delta = None if stock_value_difference is None else _signed_amount(stock_value_difference)
    if stock_delta is not None and stock_delta > 0:
        raise ValueError("The expected stock value is an outbound movement.")
    seen_rows, seen_accounts = set(), set()
    with localcontext() as ctx:
        ctx.prec = 80
        debits = credits = Decimal(0)
        for row in entries:
            if (not isinstance(row, PostedDispatchGLRow) or (row.company, row.voucher, row.currency) != (company, voucher, currency)
                    or not isinstance(row.identity, str) or not row.identity or row.identity in seen_rows
                    or not isinstance(row.account, str) or row.account not in debit_accounts | credit_accounts):
                raise ValueError("A posted GL row does not match the exact delivery and eligible account scope.")
            seen_rows.add(row.identity)
            seen_accounts.add(row.account)
            debit, credit = _amount(row.debit), _amount(row.credit)
            if row.account in debit_accounts:
                if debit <= 0 or credit != 0:
                    raise ValueError("Outbound COGS must debit the verified expense account only.")
                debits += debit
            else:
                if credit <= 0 or debit != 0:
                    raise ValueError("Outbound inventory must credit the verified stock account only.")
                credits += credit
        if stock_delta is None or seen_accounts != debit_accounts | credit_accounts:
            return {"shipped_cogs": None, "returned_cogs": None, "missing_vouchers": (voucher,)}
        if debits != credits:
            raise ValueError("The posted delivery GL does not balance.")
        return match_delivery_costs(company, order, currency, shipments=(voucher,), original_by_return={}, evidence=(
            DeliveryCostEvidence(company, order, currency, voucher, None, stock_value_difference, format(debits, "f")),
        ))


@dataclass(frozen=True)
class ExpectedSalesOrderStockLine:
    detail: str
    item: str
    quantity: str


@dataclass(frozen=True)
class RegisteredSplitDispatch:
    company: str
    order: str
    shipment: str
    voucher: str
    # SmartStock's saved item quantities for this exact shipment, not the
    # original pick list or a draft request reconstructed from the browser.
    item_quantities: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class PostedSplitDispatchLine:
    company: str
    sales_order: str
    sales_detail: str
    voucher: str
    stock_line: StockDispatchLine


def match_split_dispatch_scope(company, native_company, order, sales_order, *, ordered, shipments, posted):
    """Verify a fully shipped, outbound-only order before reading any value.

    The authorized caller must establish the mapping between the SmartStock
    company ID and the native ERPNext company, then enumerate all active records for this exact
    SmartStock order and all submitted native deliveries for its Sales
    Order. It must already reject any return, legacy/split overlap, cancelled
    note and non-stock, bundled or non-unit-converted operation.
    """
    def id_ok(value):
        return isinstance(value, str) and bool(value.strip()) and value == value.strip()

    def whole(value):
        quantity = _amount(value)
        if quantity <= 0 or quantity != quantity.to_integral_value():
            raise ValueError("Only exact positive whole stock quantities are supported.")
        return int(quantity)

    if (not all(id_ok(x) for x in (company, native_company, order, sales_order))
            or not isinstance(ordered, (list, tuple)) or not 1 <= len(ordered) <= 100
            or not isinstance(shipments, (list, tuple)) or not 2 <= len(shipments) <= 50
            or not isinstance(posted, (list, tuple)) or not 2 <= len(posted) <= 5000):
        raise ValueError("An exact bounded complete order and split shipment scope are required.")

    expected, undelivered = {}, {}
    for row in ordered:
        if (not isinstance(row, ExpectedSalesOrderStockLine) or not id_ok(row.detail)
                or not id_ok(row.item) or row.detail in expected):
            raise ValueError("The native order must have distinct exact stock details.")
        expected[row.detail], undelivered[row.detail] = row.item, whole(row.quantity)

    by_voucher, shipment_ids = {}, set()
    for record in shipments:
        if (not isinstance(record, RegisteredSplitDispatch) or (record.company, record.order) != (company, order)
                or not id_ok(record.shipment) or record.shipment in shipment_ids
                or not id_ok(record.voucher) or record.voucher in by_voucher
                or not isinstance(record.item_quantities, (list, tuple)) or not 1 <= len(record.item_quantities) <= 100):
            raise ValueError("Each posted delivery must map to one authorized saved shipment.")
        remaining = {}
        for item_qty in record.item_quantities:
            if (not isinstance(item_qty, (tuple, list)) or len(item_qty) != 2
                    or not id_ok(item_qty[0]) or item_qty[0] in remaining):
                raise ValueError("A saved shipment must have distinct exact product quantities.")
            remaining[item_qty[0]] = whole(item_qty[1])
        by_voucher[record.voucher] = remaining
        shipment_ids.add(record.shipment)

    result = {voucher: [] for voucher in by_voucher}
    seen = set()
    for row in posted:
        if (not isinstance(row, PostedSplitDispatchLine) or (row.company, row.sales_order) != (native_company, sales_order)
                or not id_ok(row.voucher) or row.voucher not in by_voucher
                or not id_ok(row.sales_detail) or row.sales_detail not in expected
                or not isinstance(row.stock_line, StockDispatchLine)):
            raise ValueError("A submitted native line is outside the selected order and shipment scope.")
        line = row.stock_line
        if (not id_ok(line.detail) or line.detail in seen or not id_ok(line.item) or not id_ok(line.warehouse)
                or line.item != expected[row.sales_detail] or len(result[row.voucher]) >= 100):
            raise ValueError("A native delivery detail does not match its exact stock line.")
        remaining = by_voucher[row.voucher]
        quantity = whole(line.quantity)
        if quantity > undelivered[row.sales_detail] or quantity > remaining.get(line.item, 0):
            raise ValueError("A delivery contains more stock than its registered shipment or Sales Order line.")
        undelivered[row.sales_detail] -= quantity
        remaining[line.item] -= quantity
        seen.add(line.detail)
        result[row.voucher].append(line)
    if any(undelivered.values()) or any(qty for quantities in by_voucher.values() for qty in quantities.values()):
        raise ValueError("The native deliveries do not fully reconcile to the saved shipments and Sales Order.")
    return {voucher: tuple(sorted(lines, key=lambda line: line.detail)) for voucher, lines in sorted(result.items())}


@dataclass(frozen=True)
class RegisteredRestockedReturn:
    company: str
    order: str
    return_id: str
    original_voucher: str
    return_voucher: str
    restock_entry: str
    quarantine: str
    destination: str
    item_quantities: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class PostedReturnDetail:
    native_company: str
    voucher: str
    return_against: str
    detail: str
    original_detail: str
    item: str
    warehouse: str
    quantity: str


@dataclass(frozen=True)
class PostedRestockDetail:
    native_company: str
    entry: str
    detail: str
    item: str
    source: str
    destination: str
    quantity: str


def match_restocked_return_scope(company, native_company, order, *, dispatches, returns, posted_returns, restock_rows):
    """Verify physical returns and restocks before treating them as cost offsets.

    Callers must enumerate the exact order's eligible original dispatches and
    all associated returns, verify authorization, the final restock disposition,
    posted native vouchers and distinct company warehouses, and exclude scrap,
    unfinished inspection, tracked products, price-only credits and conversions.
    Empty evidence is not proof that an order has no returns.
    """
    def identity(value):
        return isinstance(value, str) and bool(value.strip()) and value.strip() == value

    def whole(value, *, returned=False):
        qty = _signed_amount(value) if returned else _amount(value)
        if qty != qty.to_integral_value() or (qty >= 0 if returned else qty <= 0):
            raise ValueError("Return evidence requires exact whole movement quantities and direction.")
        return abs(int(qty))

    if (not all(identity(v) for v in (company, native_company, order))
            or not isinstance(dispatches, dict) or not 1 <= len(dispatches) <= 50
            or not isinstance(returns, (list, tuple)) or not 1 <= len(returns) <= 50
            or not isinstance(posted_returns, (list, tuple)) or not 1 <= len(posted_returns) <= 5000
            or not isinstance(restock_rows, (list, tuple)) or not 1 <= len(restock_rows) <= 5000):
        raise ValueError("An exact bounded physical-return scope is required.")

    original_lines = {}
    for voucher, lines in dispatches.items():
        if not identity(voucher) or not isinstance(lines, (tuple, list)) or not 1 <= len(lines) <= 100:
            raise ValueError("Original posted deliveries must be exact and bounded.")
        for line in lines:
            if (not isinstance(line, StockDispatchLine) or not all(identity(v) for v in (line.detail, line.item, line.warehouse))
                    or line.detail in original_lines):
                raise ValueError("Original outbound stock details must be unique.")
            original_lines[line.detail] = [voucher, line.item, whole(line.quantity)]

    by_return, by_entry, return_ids, expected, expected_restock = {}, {}, set(), {}, {}
    for record in returns:
        if (not isinstance(record, RegisteredRestockedReturn) or (record.company, record.order) != (company, order)
                or not all(identity(v) for v in (record.return_id, record.original_voucher, record.return_voucher,
                                                  record.restock_entry, record.quarantine, record.destination))
                or record.return_id in return_ids or record.restock_entry in by_entry or record.return_voucher in by_return
                or record.original_voucher not in dispatches or record.return_voucher in dispatches
                or record.quarantine == record.destination or not isinstance(record.item_quantities, (list, tuple))
                or not 1 <= len(record.item_quantities) <= 100):
            raise ValueError("Each approved restock requires a distinct exact return and stock entry.")
        counts = {}
        for row in record.item_quantities:
            if (not isinstance(row, (tuple, list)) or len(row) != 2 or not identity(row[0]) or row[0] in counts):
                raise ValueError("Each registered return must specify distinct exact items.")
            counts[row[0]] = whole(row[1])
        return_ids.add(record.return_id)
        by_return[record.return_voucher] = record
        by_entry[record.restock_entry] = record
        expected[record.return_voucher] = counts
        expected_restock[record.restock_entry] = counts.copy()

    seen, seen_restock = set(), set()
    for row in posted_returns:
        if (not isinstance(row, PostedReturnDetail) or row.native_company != native_company
                or not all(identity(x) for x in (row.voucher, row.detail, row.original_detail, row.item))
                or row.detail in seen or row.detail in original_lines
                or row.voucher not in by_return or row.original_detail not in original_lines):
            raise ValueError("Native return does not match the requested order details.")
        approved = by_return[row.voucher]
        original = original_lines[row.original_detail]
        qty = whole(row.quantity, returned=True)
        remaining = expected[row.voucher]
        if ((row.return_against, row.warehouse) != (approved.original_voucher, approved.quarantine)
                or original[:2] != [approved.original_voucher, row.item]
                or qty > original[2] or qty > remaining.get(row.item, 0)):
            raise ValueError("Returned stock exceeds or does not match the exact original delivery and approval.")
        original[2] -= qty
        remaining[row.item] -= qty
        seen.add(row.detail)

    for row in restock_rows:
        if (not isinstance(row, PostedRestockDetail) or row.native_company != native_company
                or not all(identity(x) for x in (row.entry, row.detail, row.item))
                or row.detail in seen_restock or row.entry not in by_entry):
            raise ValueError("The restock movement is outside the exact approved physical receipts.")
        approved = by_entry[row.entry]
        remaining = expected_restock[row.entry]
        qty = whole(row.quantity)
        if (row.source, row.destination) != (approved.quarantine, approved.destination) or qty > remaining.get(row.item, 0):
            raise ValueError("The posted restock movement does not match approved location and quantities.")
        remaining[row.item] -= qty
        seen_restock.add(row.detail)
    if any(qty for contents in (expected, expected_restock) for quantities in contents.values() for qty in quantities.values()):
        raise ValueError("One or more approved physical returns or restock movements are missing or incomplete.")
    return {voucher: record.original_voucher for voucher, record in sorted(by_return.items())}


def match_restocked_return_cogs(company, order, currency, original_voucher, return_voucher, *,
                                stock_value_difference, expense_accounts, inventory_accounts, entries):
    """Reconcile one accepted physical return, excluding the later restock transfer.

    The caller must verify the return, its restock and native accounts before
    reading the submitted return Delivery Note's own Stock Ledger and GL.
    Price-only credits, carrier credits and settlement do not belong here.
    """
    identifiers = (company, order, original_voucher, return_voucher)
    if (any(not isinstance(value, str) or not value for value in identifiers)
            or original_voucher == return_voucher or not isinstance(currency, str)
            or re.fullmatch(r"[A-Z]{3}", currency) is None
            or not isinstance(entries, (list, tuple)) or len(entries) > 400):
        raise ValueError("An exact bounded physical return ledger scope is required.")

    def names(values):
        if (not isinstance(values, (list, tuple)) or not 1 <= len(values) <= 100
                or any(not isinstance(value, str) or not value for value in values) or len(set(values)) != len(values)):
            raise ValueError("Distinct eligible return accounts are required.")
        return set(values)

    credits, debits = names(expense_accounts), names(inventory_accounts)
    if credits & debits:
        raise ValueError("The return must separate inventory from expense.")
    stock = None if stock_value_difference is None else _signed_amount(stock_value_difference)
    if stock is not None and stock < 0:
        raise ValueError("A physical return must increase stock value, not issue stock.")

    seen, covered = set(), set()
    with localcontext() as ctx:
        ctx.prec = 80
        expense_credit = inventory_debit = Decimal(0)
        account_scope = credits | debits
        for row in entries:
            if (not isinstance(row, PostedDispatchGLRow)
                    or (row.company, row.voucher, row.currency) != (company, return_voucher, currency)
                    or not isinstance(row.identity, str) or not row.identity or row.identity in seen
                    or not isinstance(row.account, str) or row.account not in account_scope):
                raise ValueError("A posted GL row is not from the exact physical return and accounts.")
            seen.add(row.identity)
            covered.add(row.account)
            debit, credit = _amount(row.debit), _amount(row.credit)
            if row.account in credits:
                if debit != 0 or credit <= 0:
                    raise ValueError("The returned cost must credit the verified COGS account.")
                expense_credit += credit
            else:
                if debit <= 0 or credit != 0:
                    raise ValueError("The physical return must debit the verified inventory account.")
                inventory_debit += debit
        if stock is None or covered != account_scope:
            return {"returned_cogs": None, "missing_vouchers": (return_voucher,)}
        if expense_credit != inventory_debit or expense_credit != stock:
            raise ValueError("Posted return cost and inbound inventory value do not match.")
        return {"returned_cogs": format(expense_credit, "f"), "missing_vouchers": ()}


@dataclass(frozen=True)
class PostedOrderRevenueEvidence:
    """Amounts from one known posted invoice or linked non-stock customer credit."""

    company: str
    order: str
    currency: str
    voucher: str
    delivery: str
    credit_against: str | None
    goods_net: str
    billed_freight: str
    sales_tax: str
    posted_revenue: str
    posted_tax: str
    posted_receivable: str
    posted_goods: str | None = None
    posted_freight: str | None = None


def match_order_revenue(company, order, currency, *, invoice_by_delivery, original_by_credit, entries):
    """Reconcile authorized, posted revenue and tax without using cash collection.

    The caller proves the exact invoices and their delivered quantities, and
    obtains line values and the persisted GL independently. All amounts are
    signed in one company currency, excluding any quote, settlement or COGS.
    This initial scope requires one invoice per known delivery and only
    exact linked buyer credits without additional rounding/foreign currency.
    When billed freight is nonzero, independent goods and billed-freight
    ledger legs are mandatory: equal combined income is not enough.
    """
    def identifier(value):
        return isinstance(value, str) and bool(value.strip()) and value.strip() == value

    if (not identifier(company) or not identifier(order) or not isinstance(currency, str)
            or re.fullmatch(r"[A-Z]{3}", currency) is None or not isinstance(invoice_by_delivery, dict)
            or not 1 <= len(invoice_by_delivery) <= 50 or not isinstance(original_by_credit, dict)
            or len(original_by_credit) > 50 or not isinstance(entries, (tuple, list)) or len(entries) > 100):
        raise ValueError("An exact bounded order revenue scope is required.")

    expected = {}
    for delivery, voucher in invoice_by_delivery.items():
        if not identifier(delivery) or not identifier(voucher) or voucher in expected:
            raise ValueError("Each delivered shipment must link to a distinct exact posted invoice.")
        expected[voucher] = delivery, None
    for voucher, original in original_by_credit.items():
        if (not identifier(voucher) or voucher in expected or not identifier(original)
                or original not in expected or expected[original][1] is not None):
            raise ValueError("A buyer credit must have its own voucher and link to an expected original invoice.")
        expected[voucher] = expected[original][0], original

    verified, offsets = {}, {}
    with localcontext() as ctx:
        ctx.prec = 80
        for row in entries:
            if (not isinstance(row, PostedOrderRevenueEvidence)
                    or (row.company, row.order, row.currency) != (company, order, currency)
                    or not identifier(row.voucher) or row.voucher not in expected or row.voucher in verified
                    or (row.delivery, row.credit_against) != expected[row.voucher]):
                raise ValueError("A posted revenue row does not match the exact authorized order voucher.")
            goods, freight, tax = (_signed_amount(x) for x in (row.goods_net, row.billed_freight, row.sales_tax))
            revenue, tax_ledger, receivable = (
                _signed_amount(x) for x in (row.posted_revenue, row.posted_tax, row.posted_receivable)
            )
            if ((revenue, tax_ledger, receivable) != (goods + freight, tax, goods + freight + tax)
                    or any(v < 0 if row.credit_against is None else v > 0 for v in (goods, freight, tax))):
                raise ValueError("Posted revenue, sales tax and receivable must match the exact invoice or credit lines.")
            if freight or row.posted_goods is not None or row.posted_freight is not None:
                if (row.posted_goods is None or row.posted_freight is None
                        or (_signed_amount(row.posted_goods), _signed_amount(row.posted_freight)) != (goods, freight)):
                    raise ValueError("Goods and billed freight must match separate posted ledger amounts.")
            verified[row.voucher] = goods, freight, tax
            if row.credit_against is not None:
                previous = offsets.get(row.credit_against, (Decimal(0), Decimal(0), Decimal(0)))
                offsets[row.credit_against] = tuple(i - j for i, j in zip(previous, (goods, freight, tax), strict=True))

        for original, credited in offsets.items():
            if original in verified and any(
                credit > invoiced for credit, invoiced in zip(credited, verified[original], strict=True)
            ):
                raise ValueError("A linked buyer credit exceeds the original invoice component.")
        missing = tuple(sorted(set(expected) - set(verified)))
        if missing:
            return {"net_revenue": None, "net_goods": None, "net_billed_freight": None, "sales_tax": None,
                    "missing_vouchers": missing}
        goods = sum((row[0] for row in verified.values()), Decimal(0))
        freight = sum((row[1] for row in verified.values()), Decimal(0))
        tax = sum((row[2] for row in verified.values()), Decimal(0))
        return {"net_revenue": format(goods + freight, "f"), "net_goods": format(goods, "f"),
                "net_billed_freight": format(freight, "f"), "sales_tax": format(tax, "f"), "missing_vouchers": ()}


@dataclass(frozen=True)
class PostedCarrierChargeEvidence:
    """One reviewed carrier invoice or non-stock debit note, independently matched to GL."""

    company: str
    order: str
    currency: str
    movement: str
    voucher: str
    line: str
    supplier: str
    original: str | None
    original_line: str | None
    signed_line_cost: str
    expense_debit_less_credit: str
    payable_credit_less_debit: str


def match_order_carrier_cost(company, order, currency, *, shipments, original_by_return,
                             bills_by_movement, credits_by_original, entries):
    """Match posted carrier expense to every reviewed movement and credit.

    Deliberately narrow: one non-stock same-currency untaxed bill line per
    movement, and bounded reviewed debit notes. The caller proves all exact
    movement/voucher/line links and rejects unlisted credits. This helper
    reads nothing and does not infer charges from a label, quote, or buyer
    invoice. Missing any evidence withholds the entire result.
    """
    def key(value):
        return isinstance(value, str) and bool(value) and value == value.strip()

    if (not key(company) or not key(order) or not isinstance(currency, str)
            or re.fullmatch(r"[A-Z]{3}", currency) is None
            or not isinstance(shipments, (tuple, list)) or not 1 <= len(shipments) <= 20
            or not all(map(key, shipments)) or len(set(shipments)) != len(shipments)
            or not isinstance(original_by_return, dict) or len(original_by_return) > 20
            or not isinstance(bills_by_movement, dict) or not isinstance(credits_by_original, dict)
            or not isinstance(entries, (tuple, list)) or len(entries) > 100):
        raise ValueError("Provide a bounded reviewed shipment and carrier evidence scope.")
    outbound = set(shipments)
    if any(not key(ret) or ret in outbound or not key(parent) or parent not in outbound
           for ret, parent in original_by_return.items()):
        raise ValueError("Each carrier return must link to a known outbound movement.")
    if set(bills_by_movement) != outbound | set(original_by_return):
        raise ValueError("Review one mapped carrier bill for every authorized movement.")

    expected, used_lines, originals = {}, set(), {}
    def register(voucher, line, supplier, movement, original=None, original_line=None):
        if (not all(map(key, (voucher, line, supplier))) or voucher in expected or line in used_lines
                or len(expected) >= 100):
            raise ValueError("Each mapped carrier posting needs a distinct exact voucher and line.")
        expected[voucher] = (movement, line, supplier, original, original_line)
        used_lines.add(line)

    for movement, claim in bills_by_movement.items():
        if not isinstance(claim, tuple) or len(claim) != 3:
            raise ValueError("Review each carrier bill and original line.")
        voucher, line, supplier = claim
        register(voucher, line, supplier, movement)
        originals[voucher] = movement, line, supplier
    if any(not key(voucher) or voucher not in originals for voucher in credits_by_original):
        raise ValueError("A carrier credit must point to an authorized original bill.")
    for original, credits in credits_by_original.items():
        movement, source_line, supplier = originals[original]
        if not isinstance(credits, (tuple, list)) or not 1 <= len(credits) <= 20:
            raise ValueError("Review the exact linked carrier credit lines.")
        for credit in credits:
            if not isinstance(credit, tuple) or len(credit) != 2:
                raise ValueError("Each carrier credit needs a voucher and line.")
            register(*credit, supplier, movement, original, source_line)

    values, credits_total = {}, {}
    with localcontext() as ctx:
        ctx.prec = 80
        for row in entries:
            if (not isinstance(row, PostedCarrierChargeEvidence) or not key(row.voucher)
                    or (row.company, row.order, row.currency) != (company, order, currency)
                    or row.voucher not in expected or row.voucher in values
                    or (row.movement, row.line, row.supplier, row.original, row.original_line) != expected[row.voucher]):
                raise ValueError("Carrier evidence does not match the reviewed movement, invoice and line.")
            charge, expense, payable = map(_signed_amount, (row.signed_line_cost, row.expense_debit_less_credit,
                                                           row.payable_credit_less_debit))
            if charge != expense or charge != payable or (charge >= 0 if row.original else charge <= 0):
                raise ValueError("Carrier line, expense and payable signs and amounts must reconcile.")
            values[row.voucher] = charge
            if row.original:
                credits_total[row.original] = credits_total.get(row.original, Decimal(0)) - charge
        if any(original in values and offset > values[original] for original, offset in credits_total.items()):
            raise ValueError("Posted carrier credits exceed their original carrier line.")
        missing = tuple(sorted(set(expected) - set(values)))
        if missing:
            return {"outbound_carrier": None, "return_carrier": None, "carrier_credits": None,
                    "net_carrier_cost": None, "missing_vouchers": missing}
        sent = sum((values[v] for v, (movement, _, _) in originals.items() if movement in outbound), Decimal(0))
        returned = sum((values[v] for v, (movement, _, _) in originals.items() if movement not in outbound), Decimal(0))
        credited = sum(credits_total.values(), Decimal(0))
        return {"outbound_carrier": format(sent, "f"), "return_carrier": format(returned, "f"),
                "carrier_credits": format(credited, "f"), "net_carrier_cost": format(sent + returned - credited, "f"),
                "missing_vouchers": ()}
