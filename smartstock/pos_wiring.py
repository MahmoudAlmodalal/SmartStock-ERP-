"""SS-13 wiring (#49): pos_policy against request rows and site config.

Persistence/API layer following the ``finance_wiring`` pattern (#48).
Register, shift, basket, tender, cash-movement and catalog rows arrive
as request dicts and are parsed strictly (amounts as integer cents
only, ints or digit strings, bools/floats never pass as numbers,
explicit bool flags, known status enums only) before the pure policy
module decides; policy refusals surface as 409 conflicts with the
stable policy reason. Void/refund approval additionally requires the
approver to be listed in site config ``smartstock_pos_supervisors``
(one list, or a per-company mapping with an optional ``*`` default)
and fails closed when unconfigured, so no correction is ever approved
on an invented authority. Card details are never accepted: a tender
row carrying card-number-like keys is refused outright, only the
externally confirmed standalone-terminal reference may pass. No
dedicated POS capability exists yet, so previews require the existing
``manage_orders`` capability. Nothing here writes: register/shift/
basket/tender persistence, stock dispatch, invoice issuance, fiscal
signing (SS-14 qualification) and printing stay with the existing
modules — these are the decision previews only, and offline baskets
stay recoverable drafts, never finalized here.
"""

from decimal import Decimal

import frappe

from smartstock.access import AccessError, require_company_access
from smartstock.pos_policy import (
    Basket, BasketLine, CashMovement, CatalogItem, CompletedSale,
    PosError, Register, Shift, Tender, add_by_barcode, apply_tender,
    close_shift, complete_checkout, identify_customer, mark_print_result,
    open_shift, reconcile_terminal, record_cash_movement, refund_sale,
    reprint_receipt, require_customer_for, resolve_uncertain_tender,
    resume_basket, suspend_basket, void_basket,
)

MAX_ROWS = 500
CARD_DETAIL_KEYS = ("card_number", "card_no", "pan", "cvv", "cvc",
                    "expiry", "card_expiry", "track_data", "pin")


def _invalid(field, message="Invalid."):
    return AccessError("validation_error", 400, "Invalid request.",
                       {field: message})


def _conflict(reason):
    return AccessError("conflict", 409, "POS action refused by policy.",
                       {"reason": reason})


def _int(value):
    """Strict int from an int or digit string; bools/floats never pass."""
    if type(value) is int:
        return value
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None


def _text(value):
    if isinstance(value, str) and value.strip() \
            and len(value.strip()) <= 140:
        return value.strip()
    return None


def _bool(row, field, default=False):
    value = row.get(field, default)
    if type(value) is not bool:
        raise _invalid(field, "Must be true or false.")
    return value


def _cents(row, field, *, required=True):
    """Integer cents -> Decimal money; floats/sub-cent never pass."""
    value = _int(row.get(field))
    if value is None:
        if required:
            raise _invalid(field, "Must be integer cents.")
        return Decimal("0.00")
    return (Decimal(value) / 100).quantize(Decimal("0.01"))


def _rows(body, field):
    value = body.get(field)
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_ROWS \
            or any(not isinstance(row, dict) for row in value):
        raise _invalid(field, "Must be a list of rows.")
    return value


def _row(body, field):
    value = body.get(field)
    if not isinstance(value, dict):
        raise _invalid(field, "Must be a row.")
    return value


def _texts(row, field):
    value = row.get(field)
    if value is None:
        return ()
    if not isinstance(value, list) or any(_text(v) is None for v in value):
        raise _invalid(field, "Must be a list of ids.")
    return tuple(v.strip() for v in value)


def _access(body, capability="manage_orders"):
    if not isinstance(body, dict):
        raise AccessError("validation_error", 400, "Invalid request.")
    access = require_company_access(body.get("company_id") or "")
    if capability not in access.capabilities:
        raise AccessError("permission_denied", 403,
                          "This POS action is not allowed.")
    return access


def parse_pos_supervisors(config, company_id):
    """Configured POS supervisors; fail closed to empty if unset/bad.

    ``smartstock_pos_supervisors`` is either one list of approver ids
    or a mapping company_id -> list with an optional ``*`` default.
    Anything malformed yields no supervisors at all.
    """
    value = config
    if isinstance(value, dict):
        value = value.get(company_id, value.get("*"))
    if not isinstance(value, list) \
            or any(_text(v) is None for v in value):
        return ()
    return tuple(v.strip() for v in value)


def _supervisors(body):
    return parse_pos_supervisors(
        frappe.conf.get("smartstock_pos_supervisors"),
        body.get("company_id") or "")


def _register(row):
    return Register(row.get("register_id"), row.get("company"),
                    row.get("branch"), row.get("warehouse"),
                    _texts(row, "authorized_operators"))


def _movement(row):
    return CashMovement(row.get("movement_id"), row.get("kind"),
                        _cents(row, "amount_cents"), row.get("reason"),
                        row.get("recorded_by"))


def _shift(row):
    return Shift(row.get("shift_id"), row.get("register_id"),
                 row.get("cashier"), _cents(row, "opening_float_cents"),
                 row.get("status") or "open",
                 tuple(_movement(m) for m in _rows(row, "movements")))


def _line(row):
    quantity = _int(row.get("quantity"))
    if quantity is None:
        raise _invalid("quantity", "Must be an integer.")
    return BasketLine(row.get("barcode"), row.get("sku"), quantity,
                      _cents(row, "unit_price_cents"))


def _tender(row):
    if any(key in row for key in CARD_DETAIL_KEYS):
        raise _invalid("tender", "Card details are never accepted.")
    return Tender(row.get("tender_id"), row.get("method"),
                  _cents(row, "amount_cents"),
                  row.get("status") or "confirmed",
                  row.get("terminal_reference"))


def _basket(row):
    version = _int(row.get("version", 1))
    if version is None:
        raise _invalid("version", "Must be an integer.")
    basket = Basket(
        row.get("basket_id"), row.get("shift_id"), row.get("cashier"),
        tuple(_line(line) for line in _rows(row, "lines")),
        tuple(_tender(t) for t in _rows(row, "tenders")),
        row.get("customer_kind") or "walk_in", row.get("customer_id"),
        row.get("status") or "open", version)
    for field, allowed in (
            ("payment_status",
             ("unpaid", "partial", "paid", "uncertain", "rejected")),
            ("stock_status", ("pending", "dispatched")),
            ("invoice_status", ("pending", "issued")),
            ("fiscal_status", ("pending", "signed")),
            ("print_status", ("pending", "printed", "print_failed"))):
        value = row.get(field)
        if value is not None:
            if value not in allowed:
                raise _invalid(field, "Unknown status.")
            object.__setattr__(basket, field, value)
    return basket


def _catalog(rows):
    catalog = {}
    for row in rows:
        item = CatalogItem(row.get("barcode"), row.get("sku"),
                           _cents(row, "unit_price_cents"))
        if item.barcode in catalog:
            raise _conflict("duplicate_catalog_barcode")
        catalog[item.barcode] = item
    return catalog


def _sale(body):
    """Rebuild a completed sale preview from its basket row."""
    basket = _basket(_row(body, "basket"))
    if basket.status != "completed":
        raise _conflict("receipt_requires_completed_sale")
    reprints = _int(body.get("reprint_count", 0))
    if reprints is None or reprints < 0:
        raise _invalid("reprint_count", "Must be a non-negative integer.")
    cash = sum((t.amount for t in basket.tenders
                if t.status == "confirmed" and t.method == "cash"),
               Decimal("0.00"))
    card = sum((t.amount for t in basket.tenders
                if t.status == "confirmed" and t.method == "card"),
               Decimal("0.00"))
    return CompletedSale(basket, basket.total, basket.change_due,
                         cash, card, reprints)


def _shift_view(shift):
    return {"shift_id": shift.shift_id, "register_id": shift.register_id,
            "cashier": shift.cashier,
            "opening_float": str(shift.opening_float),
            "status": shift.status,
            "paid_in_total": str(shift.paid_in_total),
            "paid_out_total": str(shift.paid_out_total),
            "movements": [{"movement_id": m.movement_id, "kind": m.kind,
                           "amount": str(m.amount), "reason": m.reason,
                           "recorded_by": m.recorded_by}
                          for m in shift.movements]}


def _basket_view(basket):
    return {"basket_id": basket.basket_id, "shift_id": basket.shift_id,
            "cashier": basket.cashier, "status": basket.status,
            "version": basket.version,
            "customer_kind": basket.customer_kind,
            "customer_id": basket.customer_id,
            "total": str(basket.total),
            "amount_due": str(basket.amount_due),
            "change_due": str(basket.change_due),
            "payment_status": basket.payment_status,
            "stock_status": basket.stock_status,
            "invoice_status": basket.invoice_status,
            "fiscal_status": basket.fiscal_status,
            "print_status": basket.print_status,
            "lines": [{"barcode": line.barcode, "sku": line.sku,
                       "quantity": line.quantity,
                       "unit_price": str(line.unit_price),
                       "total": str(line.total)}
                      for line in basket.lines],
            "tenders": [{"tender_id": t.tender_id, "method": t.method,
                         "amount": str(t.amount), "status": t.status,
                         "terminal_reference": t.terminal_reference}
                        for t in basket.tenders]}


def _sale_view(sale):
    return {"basket": _basket_view(sale.basket),
            "total": str(sale.total), "change_due": str(sale.change_due),
            "cash_tendered": str(sale.cash_tendered),
            "card_tendered": str(sale.card_tendered),
            "reprint_count": sale.reprint_count}


def _record_view(record):
    return {"record_id": record.record_id, "kind": record.kind,
            "basket_id": record.basket_id, "amount": str(record.amount),
            "reason": record.reason, "requested_by": record.requested_by,
            "approved_by": record.approved_by}


def _run(func):
    try:
        return func()
    except PosError as error:
        raise _conflict(str(error)) from None


def preview_open_shift(body):
    _access(body)
    register = _run(lambda: _register(_row(body, "register")))
    shift = _run(lambda: open_shift(
        register, shift_id=body.get("shift_id"),
        cashier=body.get("cashier"),
        counted_float=_cents(body, "counted_float_cents")))
    return _shift_view(shift)


def preview_cash_movement(body):
    _access(body)
    shift = _run(lambda: _shift(_row(body, "shift")))
    movement = _run(lambda: _movement(_row(body, "movement")))
    return _shift_view(_run(lambda: record_cash_movement(shift, movement)))


def preview_add_by_barcode(body):
    _access(body)
    basket = _run(lambda: _basket(_row(body, "basket")))
    catalog = _run(lambda: _catalog(_rows(body, "catalog")))
    quantity = _int(body.get("quantity", 1))
    if quantity is None:
        raise _invalid("quantity", "Must be an integer.")
    expected = body.get("expected_version")
    if expected is not None and _int(expected) is None:
        raise _invalid("expected_version", "Must be an integer.")
    register = _run(lambda: _register(_row(body, "register"))) \
        if isinstance(body.get("register"), dict) else None
    updated = _run(lambda: add_by_barcode(
        basket, barcode=body.get("barcode"), catalog=catalog,
        quantity=quantity, operator=body.get("operator"),
        expected_version=_int(expected) if expected is not None else None,
        register=register))
    return _basket_view(updated)


def preview_identify_customer(body):
    _access(body)
    basket = _run(lambda: _basket(_row(body, "basket")))
    updated = _run(lambda: identify_customer(
        basket, customer_id=body.get("customer_id")))
    purpose = body.get("purpose")
    if purpose is not None:
        _run(lambda: require_customer_for(updated, purpose))
    return _basket_view(updated)


def preview_customer_requirement(body):
    _access(body)
    basket = _run(lambda: _basket(_row(body, "basket")))
    _run(lambda: require_customer_for(basket, body.get("purpose")))
    return _basket_view(basket)


def preview_suspend_basket(body):
    _access(body)
    basket = _run(lambda: _basket(_row(body, "basket")))
    return _basket_view(_run(lambda: suspend_basket(
        basket, offline=_bool(body, "offline"))))


def preview_resume_basket(body):
    _access(body)
    basket = _run(lambda: _basket(_row(body, "basket")))
    return _basket_view(_run(lambda: resume_basket(
        basket, operator=body.get("operator"))))


def preview_tender(body):
    _access(body)
    basket = _run(lambda: _basket(_row(body, "basket")))
    tender = _run(lambda: _tender(_row(body, "tender")))
    expected = body.get("expected_version")
    if expected is not None and _int(expected) is None:
        raise _invalid("expected_version", "Must be an integer.")
    updated = _run(lambda: apply_tender(
        basket, tender,
        existing_terminal_references=_texts(
            body, "existing_terminal_references"),
        operator=body.get("operator"),
        expected_version=_int(expected) if expected is not None else None))
    return _basket_view(updated)


def preview_resolve_uncertain(body):
    _access(body)
    basket = _run(lambda: _basket(_row(body, "basket")))
    updated = _run(lambda: resolve_uncertain_tender(
        basket, terminal_reference=body.get("terminal_reference"),
        outcome=body.get("outcome"),
        investigated_by=body.get("investigated_by")))
    return _basket_view(updated)


def preview_complete_checkout(body):
    _access(body)
    basket = _run(lambda: _basket(_row(body, "basket")))
    register = _run(lambda: _register(_row(body, "register"))) \
        if isinstance(body.get("register"), dict) else None
    sale = _run(lambda: complete_checkout(
        basket, purpose=body.get("purpose"), register=register))
    return _sale_view(sale)


def preview_receipt(body):
    _access(body)
    sale = _sale(body)
    action = body.get("action")
    if action == "reprint":
        return _sale_view(_run(lambda: reprint_receipt(sale)))
    if action == "mark_print":
        return _sale_view(mark_print_result(
            sale, printed=_bool(body, "printed")))
    raise _invalid("action", "Must be reprint or mark_print.")


def _supervisor(body):
    approved_by = _text(body.get("approved_by"))
    if approved_by is None or approved_by not in _supervisors(body):
        raise _conflict("pos_supervisor_not_configured")
    return approved_by


def preview_void(body):
    _access(body)
    basket = _run(lambda: _basket(_row(body, "basket")))
    approved_by = _supervisor(body)
    voided, record = _run(lambda: void_basket(
        basket, record_id=body.get("record_id"),
        reason=body.get("reason"), requested_by=body.get("requested_by"),
        approved_by=approved_by, approver_role="supervisor"))
    return {"basket": _basket_view(voided), "record": _record_view(record)}


def preview_refund(body):
    _access(body)
    sale = _sale(body)
    approved_by = _supervisor(body)
    record = _run(lambda: refund_sale(
        sale, record_id=body.get("record_id"),
        amount=_cents(body, "amount_cents"), reason=body.get("reason"),
        requested_by=body.get("requested_by"),
        approved_by=approved_by, approver_role="supervisor"))
    return _record_view(record)


def preview_close_shift(body):
    _access(body)
    shift = _run(lambda: _shift(_row(body, "shift")))
    close = _run(lambda: close_shift(
        shift, counted_cash=_cents(body, "counted_cash_cents"),
        cash_sales=_cents(body, "cash_sales_cents"),
        cash_refunds=_cents(body, "cash_refunds_cents", required=False),
        resolution_by=body.get("resolution_by"),
        resolution_note=body.get("resolution_note")))
    return {"shift": _shift_view(close.shift),
            "expected_cash": str(close.expected_cash),
            "counted_cash": str(close.counted_cash),
            "difference": str(close.difference), "status": close.status,
            "resolution_by": close.resolution_by,
            "resolution_note": close.resolution_note}


def preview_terminal_reconciliation(body):
    _access(body)
    result = _run(lambda: reconcile_terminal(
        card_sales_total=_cents(body, "card_sales_total_cents"),
        settled_amount=_cents(body, "settled_amount_cents"),
        fees=_cents(body, "fees_cents", required=False),
        pending_amount=_cents(body, "pending_amount_cents",
                              required=False)))
    return {"card_sales_total": str(result.card_sales_total),
            "settled_amount": str(result.settled_amount),
            "fees": str(result.fees),
            "pending_amount": str(result.pending_amount),
            "difference": str(result.difference),
            "balanced": result.balanced}
