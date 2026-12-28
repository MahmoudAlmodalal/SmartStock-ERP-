"""Authenticated register commands for collecting fully invoiced orders.

Each append is atomic with its ERPNext payments. The company lock serializes
against both register and Finance writes. A register is scoped to a physical
warehouse, including the picked source locations, not the common staging bin.
"""

import hashlib
import json
import re
from decimal import Decimal
from uuid import UUID, uuid5

import frappe

from smartstock import pos_policy as policy
from smartstock import receivables, shipments
from smartstock.access import (
    AccessError,
    _active_actor,
    _require_company_access,
    public_uuid,
)
from smartstock.orders import ORDER, _invalid

EVENT = "SmartStock POS Event"
REVIEW = "SmartStock POS Review"
_APPEND = object()


def _allowed(access, *, write=False):
    if not {"record_payments", "manage_invoices"}.intersection(access.capabilities):
        return
    config = frappe.conf.get("smartstock_pos_registers")
    rows = config.get(access.company_id) if isinstance(config, dict) else None
    if not isinstance(rows, dict):
        return
    for name, row in rows.items():
        if not isinstance(name, str) or not re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{0,39}", name):
            continue
        if not isinstance(row, dict) or not isinstance(row.get("operators"), list):
            continue
        if access.actor not in row["operators"] or row.get("currency") not in ("EUR", "USD", "ILS"):
            continue
        try:
            warehouse_id = public_uuid(row.get("warehouse_id"), "warehouse_id")
            reg = policy.Register(name, access.company_id, row.get("branch"), warehouse_id, row["operators"])
        except (AccessError, policy.PosError):
            continue
        if not frappe.db.get_value(
            "SmartStock Warehouse",
            {
                "company": access.company_id,
                "name": warehouse_id,
                "active": 1,
            },
            "name",
            for_update=write,
        ):
            continue
        if "manage_invoices" not in access.capabilities and not frappe.db.get_value(
            "SmartStock Warehouse Assignment",
            {"membership": access.membership, "warehouse": warehouse_id},
            "name",
            for_update=write,
        ):
            continue
        yield reg, row["currency"]


def enabled_for(access):
    return next(_allowed(access), None) is not None


def _access(company_id, write=False):
    return _require_company_access(
        _active_actor()["login"], public_uuid(company_id, "company_id"), for_update=write
    )


def registers(company_id):
    access = _access(company_id)
    return {
        "registers": [
            {
                "register_id": reg.register_id,
                "branch": reg.branch,
                "warehouse_id": reg.warehouse,
                "currency": currency,
                "can_review": _can_review(access),
            }
            for reg, currency in _allowed(access)
        ]
    }


def _scope(company_id, register_id, *, write=False):
    access = _access(company_id, write)
    for reg, currency in _allowed(access, write=write):
        if reg.register_id == register_id:
            return access, reg, currency
    raise AccessError("permission_denied", 403, "Register access denied.")


def _idle(reg):
    return {
        "company_id": reg.company,
        "register_id": reg.register_id,
        "shift_id": None,
        "status": "idle",
        "opening_float": "0.00",
        "cash_sales": "0.00",
        "card_sales": "0.00",
        "paid_in": "0.00",
        "paid_out": "0.00",
        "counted_cash": None,
        "expected_cash": "0.00",
        "difference": None,
        "review_required": False,
    }


def _event(reg, operation_ref=None, *, write=False):
    filters = {"company": reg.company, "register_id": reg.register_id}
    if operation_ref:
        filters = {"operation_key": f"{reg.company}-{operation_ref}"}
    return frappe.db.get_value(
        EVENT,
        filters,
        [
            "register_id",
            "event_kind",
            "actor",
            "currency",
            "warehouse",
            "branch",
            "shift_id",
            "request_hash",
            "summary",
            "sequence_no",
        ],
        as_dict=True,
        order_by="sequence_no desc",
        for_update=write,
    )


def _owns(row, access, reg, currency):
    return (
        row.actor == access.actor
        and row.register_id == reg.register_id
        and row.warehouse == reg.warehouse
        and row.branch == reg.branch
        and row.currency == currency
    )


def _response(summary, sequence, *, write=False):
    rows = frappe.qb.get_query(
        EVENT,
        filters={
            "company": summary["company_id"],
            "shift_id": summary["shift_id"],
            "register_id": summary["register_id"],
            "event_kind": "checkout",
        },
        fields=["sequence_no", "details"],
        order_by="sequence_no asc",
        ignore_permissions=True,
        for_update=write,
    ).run(as_dict=True)
    return dict(summary, checkouts=[json.loads(row.details) for row in rows
                                    if sequence is None or row.sequence_no <= sequence])


def _conflict():
    return AccessError("pos_shift_conflict", 409, "Refresh the register and check the active shift.")


def current_shift(company_id, register_id):
    access, reg, currency = _scope(company_id, register_id)
    latest = _event(reg)
    if latest:
        summary = json.loads(latest.summary)
        if _owns(latest, access, reg, currency):
            if summary["review_required"] and frappe.db.get_value(
                REVIEW, {"closing_event": f"{reg.company}-{summary['operation_ref']}"}, "name"
            ):
                summary.update(review_required=False, reviewed=True)
            return _response(summary, latest.sequence_no)
        if summary["status"] == "open":
            raise _conflict()
    return dict(_idle(reg), checkouts=[])


def result(company_id, register_id, operation_ref):
    access, reg, currency = _scope(company_id, register_id)
    event = _event(reg, public_uuid(operation_ref, "operation_ref"))
    if not event or not _owns(event, access, reg, currency):
        raise AccessError("pos_result_not_found", 404, "No matching register result.")
    return _response(json.loads(event.summary), event.sequence_no)


def _amount(payload, name):
    value = payload.get(name)
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,14}(?:\.[0-9]{1,2})?", value):
        raise _invalid(name, "Enter a non-negative amount in decimal notation.")
    return policy.money(value, name, allow_zero=True)


def _command(payload, kind, fields, apply):
    allowed = {"company_id", "register_id", "operation_ref"} | fields
    if kind != "open":
        allowed.add("shift_id")
    if set(payload) - allowed:
        raise _invalid("request", "Unexpected register fields.")
    access, reg, currency = _scope(payload.get("company_id"), payload.get("register_id"), write=True)
    ref = public_uuid(payload.get("operation_ref"), "operation_ref")
    if frappe.db.get_value(REVIEW, {"operation_key": f"{reg.company}-{ref}"}, "name", for_update=True):
        raise AccessError("idempotency_conflict", 409, "Reference used for a register review.")
    digest = hashlib.sha256(json.dumps([kind, payload], sort_keys=True).encode()).hexdigest()
    replay = _event(reg, ref, write=True)
    if replay:
        if not _owns(replay, access, reg, currency) or replay.request_hash != digest:
            raise AccessError(
                "idempotency_conflict", 409, "Reference used for a different register operation."
            )
        return _response(json.loads(replay.summary), replay.sequence_no, write=True)
    latest = _event(reg, write=True)
    summary = json.loads(latest.summary) if latest else _idle(reg)
    if kind == "open":
        if summary["status"] == "open":
            raise _conflict()
        summary = _idle(reg)
    elif (
        summary["status"] != "open"
        or not _owns(latest, access, reg, currency)
        or summary["shift_id"] != payload.get("shift_id")
    ):
        raise _conflict()
    summary["operation_ref"] = ref
    try:
        details = apply(summary, access, reg, currency, payload)
    except policy.PosError as error:
        raise _invalid("request", str(error)) from None
    sequence = latest.sequence_no + 1 if latest else 1
    event = frappe.get_doc(
        {
            "doctype": EVENT,
            "operation_key": f"{reg.company}-{ref}",
            "company": reg.company,
            "register_id": reg.register_id,
            "branch": reg.branch,
            "warehouse": reg.warehouse,
            "actor": access.actor,
            "currency": currency,
            "shift_id": summary["shift_id"],
            "sequence_no": sequence,
            "event_kind": kind,
            "request_hash": digest,
            "details": json.dumps(details),
            "summary": json.dumps(summary),
        }
    )
    event.flags.pos_append = _APPEND
    event.insert(ignore_permissions=True)
    return _response(summary, sequence, write=True)


def open_shift(payload):
    def apply(summary, access, reg, currency, data):
        shift = policy.open_shift(
            reg,
            shift_id=summary["operation_ref"],
            cashier=access.actor,
            counted_float=_amount(data, "opening_float"),
        )
        summary.update(
            shift_id=shift.shift_id,
            status="open",
            opening_float=str(shift.opening_float),
            expected_cash=str(shift.opening_float),
        )
        return {"opening_float": summary["opening_float"]}

    return _command(payload, "open", {"opening_float"}, apply)


def record_movement(payload):
    def apply(summary, access, reg, currency, data):
        move = policy.CashMovement(
            summary["operation_ref"],
            data.get("kind"),
            _amount(data, "amount"),
            data.get("reason"),
            access.actor,
        )
        summary[move.kind] = str(Decimal(summary[move.kind]) + move.amount)
        change = move.amount if move.kind == "paid_in" else -move.amount
        if Decimal(summary["expected_cash"]) + change < 0:
            raise _invalid("amount", "Cash withdrawal exceeds the drawer balance.")
        summary["expected_cash"] = str(Decimal(summary["expected_cash"]) + change)
        return {
            "movement_id": move.movement_id,
            "kind": move.kind,
            "amount": str(move.amount),
            "reason": move.reason,
            "recorded_by": move.recorded_by,
        }

    return _command(payload, "movement", {"kind", "amount", "reason"}, apply)


def _verify_collections(summary, access, currency):
    """Reconcile every journal tender to a still-submitted native receipt under lock."""
    expected = {}
    totals = {"card": Decimal(0), "cash": Decimal(0)}
    for sale in _response(summary, None, write=True)["checkouts"]:
        entries = iter(sale["payment_entries"])
        for key, method in (("card", receivables.TERMINAL), ("cash", "cash")):
            value = Decimal(sale[key])
            if not value:
                continue
            entry = next(entries, None)
            if not entry or entry in expected:
                raise _conflict()
            totals[key] += value
            operation = str(uuid5(UUID(sale["operation_ref"]), method))
            expected[entry] = (sale["order_id"], method, value, operation)
        if next(entries, None) is not None:
            raise _conflict()
    if any(totals[key] != Decimal(summary[key + "_sales"]) for key in totals):
        raise _conflict()
    if not expected:
        return
    rows = frappe.db.sql("""
        SELECT p.payment_entry, p.`order`, p.payment_method, p.amount, p.operation_reference
          FROM `tabSmartStock Customer Payment` p
          JOIN `tabPayment Entry` e ON e.name = p.payment_entry
         WHERE p.company = %s AND e.company = %s AND p.currency = %s
           AND p.payment_entry IN %s AND e.docstatus = 1
           AND e.received_amount = p.amount AND e.paid_to_account_currency = p.currency
           AND e.payment_type = 'Receive' AND e.party_type = 'Customer'
         ORDER BY p.payment_entry FOR UPDATE
    """, (access.company_id, access.erpnext_company, currency, tuple(expected)))
    for entry, order, method, value, operation in rows:
        if expected.pop(entry, None) != (order, method, Decimal(str(value)), operation):
            raise _conflict()
    if expected:
        raise _conflict()


def close_shift(payload):
    def apply(summary, access, reg, currency, data):
        _verify_collections(summary, access, currency)
        card_sales = Decimal(summary["card_sales"])
        counted_card = _amount(data, "counted_card") if card_sales or "counted_card" in data else Decimal("0.00")
        rows = frappe.qb.get_query(
            EVENT,
            filters={
                "company": reg.company,
                "shift_id": summary["shift_id"],
                "register_id": reg.register_id,
                "event_kind": "movement",
            },
            fields=["details"],
            order_by="sequence_no asc",
            ignore_permissions=True,
            for_update=True,
        ).run(as_dict=True)
        shift = policy.Shift(
            summary["shift_id"],
            reg.register_id,
            access.actor,
            summary["opening_float"],
            movements=tuple(policy.CashMovement(**json.loads(row.details)) for row in rows),
        )
        closed = policy.close_shift(
            shift, counted_cash=_amount(data, "counted_cash"), cash_sales=summary["cash_sales"]
        )
        if closed.expected_cash != Decimal(summary["expected_cash"]):
            raise _conflict()
        summary.update(
            status="closed",
            counted_cash=str(closed.counted_cash),
            difference=str(closed.difference),
            counted_card=str(counted_card),
            card_difference=str(counted_card - card_sales),
            review_required=closed.status == "review_required" or counted_card != card_sales,
        )
        return {"counted_cash": summary["counted_cash"], "counted_card": str(counted_card),
                "status": "review_required" if summary["review_required"] else closed.status}

    return _command(payload, "close", {"counted_cash", "counted_card"}, apply)


def _not_found():
    return AccessError("order_not_found", 404, "No order matches at this register.")


def _unavailable():
    return AccessError(
        "pos_basket_unavailable", 409, "Select a fully shipped, invoiced order with a balance."
    )


def _basket(access, reg, currency, order_id, *, write=False):
    name = frappe.db.get_value(
        ORDER,
        {"company": reg.company, "name": public_uuid(order_id, "order_id")},
        "name",
        for_update=write,
    )
    if not name:
        raise _not_found()
    order = frappe.get_doc(ORDER, name, for_update=write)
    # Dispatch uses a shared staging bin. Only source locations prove that
    # every item in this order belongs to the register's warehouse.
    try:
        picks = json.loads(order.pick_record or "[]")
    except (TypeError, ValueError):
        raise _not_found() from None
    if not picks or not isinstance(picks, list):
        raise _not_found()
    for pick in picks:
        if (
            not isinstance(pick, dict)
            or not isinstance(pick.get("location_id"), str)
            or not isinstance(pick.get("shelf"), str)
            or not frappe.db.get_value(
                "SmartStock Location",
                {"name": pick["location_id"], "erpnext_warehouse": pick["shelf"], "warehouse": reg.warehouse},
                "name",
                for_update=write,
            )
        ):
            raise _not_found()
    parts = shipments.list_for_orders(reg.company, [name])
    if (
        order.status != "dispatched"
        or not order.sales_order
        or not order.lines
        or not (parts or order.delivery_note and order.sales_invoice)
        or any(not p.sales_invoice or p.status != "dispatched" for p in parts)
    ):
        raise _unavailable()
    view = receivables.balance(access.erpnext_company, order, parts)
    if view.get("currency") != currency or Decimal(view["outstanding_amount"]) <= 0:
        raise _unavailable()
    return {
        "order_id": name,
        "external_order_id": order.external_order_id,
        "currency": currency,
        "outstanding_amount": view["outstanding_amount"],
        "lines": [{"sku": line.seller_sku, "quantity": line.quantity} for line in order.lines],
    }


def basket(company_id, register_id, order_id=None, order_reference=None):
    access, reg, currency = _scope(company_id, register_id)
    if order_reference is not None:
        if (
            order_id is not None
            or not isinstance(order_reference, str)
            or not 1 <= len(order_reference.strip()) <= 140
        ):
            raise _invalid("order_reference", "Enter one exact order number.")
        reference = order_reference.strip()
        matches = frappe.get_all(
            ORDER,
            filters={"company": reg.company},
            or_filters={"portal_reference": reference, "external_order_id": reference, "name": reference},
            pluck="name",
            limit_page_length=2,
        )
        if not matches:
            raise _not_found()
        if len(matches) > 1:
            raise AccessError("pos_order_ambiguous", 409, "Enter a unique order number.")
        order_id = matches[0]
    return _basket(access, reg, currency, order_id)


def complete_checkout(payload):
    """Receive the entire remaining invoice balance, never a new card authorization."""

    def apply(summary, access, reg, currency, data):
        cash = _amount(data, "cash")
        card = _amount(data, "card")
        if card:
            receivables._terminal_key(
                reg.company, data.get("terminal_reference"), data.get("terminal_confirmed")
            )
        elif "terminal_reference" in data or "terminal_confirmed" in data:
            raise _invalid("terminal_reference", "Cash payments cannot include a terminal transaction.")
        current = _basket(access, reg, currency, data.get("order_id"), write=True)
        due = Decimal(current["outstanding_amount"])
        if cash + card != due:
            raise AccessError("pos_payment_mismatch", 409, "Payment must match the remaining invoice amount.")
        entries = []
        # Record terminal first. Any failure, including a cash failure, rolls
        # back both postings via the same Frappe request transaction.
        for method, amount in ((receivables.TERMINAL, card), ("cash", cash)):
            if not amount:
                continue
            payment = {
                "company_id": reg.company,
                "order_id": current["order_id"],
                "operation_reference": str(uuid5(UUID(summary["operation_ref"]), method)),
                "amount": str(amount),
                "payment_method": method,
            }
            if method == receivables.TERMINAL:
                payment.update(reference_number=data["terminal_reference"], terminal_confirmed=True)
            posted = receivables._record_customer_payment(access, payment, allow_replay=False)
            due -= amount
            if Decimal(posted["outstanding_amount"]) != due:
                raise _unavailable()
            entries.append(posted["payment_entry"])
        summary["cash_sales"] = str(Decimal(summary["cash_sales"]) + cash)
        summary["card_sales"] = str(Decimal(summary["card_sales"]) + card)
        summary["expected_cash"] = str(Decimal(summary["expected_cash"]) + cash)
        return dict(
            current,
            operation_ref=summary["operation_ref"],
            cash=str(cash),
            card=str(card),
            payment_entries=entries,
        )

    return _command(
        payload,
        "checkout",
        {
            "order_id",
            "cash",
            "card",
            "terminal_reference",
            "terminal_confirmed",
        },
        apply,
    )


def _can_review(access):
    from smartstock.pos_wiring import parse_pos_supervisors

    supervisors = parse_pos_supervisors(frappe.conf.get("smartstock_pos_supervisors"), access.company_id)
    return ("approve_operations" in access.capabilities and "manage_invoices" in access.capabilities
            and access.actor in supervisors)


def _review_scope(company_id, register_id, *, write=False):
    access, reg, currency = _scope(company_id, register_id, write=write)
    if not _can_review(access):
        raise AccessError("permission_denied", 403, "Independent register review is not permitted.")
    return access, reg, currency


def _variance(row):
    summary = json.loads(row.summary)
    if summary.get("status") != "closed" or summary.get("review_required") is not True:
        return None
    return {
        "close_ref": summary["operation_ref"], "cashier": row.actor, "shift_id": row.shift_id,
        "difference": summary["difference"], "card_difference": summary.get("card_difference"),
        "counted_cash": summary["counted_cash"], "counted_card": summary.get("counted_card"),
    }


def pending_variances(company_id, register_id):
    access, reg, currency = _review_scope(company_id, register_id)
    rows = frappe.db.sql("""
        SELECT event.summary, event.actor, event.shift_id
        FROM `tabSmartStock POS Event` event
        LEFT JOIN `tabSmartStock POS Review` review ON review.closing_event = event.name
        WHERE event.company = %s AND event.register_id = %s AND event.warehouse = %s
          AND event.branch = %s AND event.currency = %s AND event.event_kind = 'close'
          AND event.actor != %s AND review.name IS NULL
          AND JSON_EXTRACT(event.summary, '$.review_required') = true
        ORDER BY event.sequence_no LIMIT 50
    """, (reg.company, reg.register_id, reg.warehouse, reg.branch, currency, access.actor), as_dict=True)
    return {"company_id": reg.company, "register_id": register_id, "currency": currency,
            "pending": [entry for row in rows if (entry := _variance(row))]}


def resolve_variance(payload):
    """An append-only explanation of the variance, never a balancing posting."""
    if set(payload) != {"company_id", "register_id", "close_ref", "operation_ref", "resolution"}:
        raise _invalid("request", "Use the original closing reference and a resolution.")
    access, reg, currency = _review_scope(payload["company_id"], payload["register_id"], write=True)
    ref = public_uuid(payload["operation_ref"], "operation_ref")
    close_ref = public_uuid(payload["close_ref"], "close_ref")
    note = payload["resolution"]
    if not isinstance(note, str) or not 1 <= len(note.strip()) <= 300 or not note.isprintable():
        raise _invalid("resolution", "Enter the decision and supporting reference.")
    close = _event(reg, close_ref, write=True)
    if (not close or close.register_id != reg.register_id or close.currency != currency
            or close.warehouse != reg.warehouse or close.branch != reg.branch or close.event_kind != "close"):
        raise _conflict()
    if close.actor == access.actor:
        raise AccessError("permission_denied", 403, "A different operator must review the shift.")
    variance = _variance(close)
    if not variance:
        raise _conflict()
    fields = {"operation_key": f"{reg.company}-{ref}", "closing_event": f"{reg.company}-{close_ref}",
              "reviewer": access.actor, "resolution": note.strip()}
    existing = frappe.db.get_value(REVIEW, {"operation_key": fields["operation_key"]},
                                   list(fields), as_dict=True, for_update=True)
    if existing:
        if any(getattr(existing, key) != value for key, value in fields.items()):
            raise AccessError("idempotency_conflict", 409, "Different decision for the same reference.")
    elif (_event(reg, ref, write=True) or frappe.db.get_value(
            REVIEW, {"closing_event": fields["closing_event"]}, "name", for_update=True)):
        raise _conflict()
    else:
        doc = frappe.get_doc({"doctype": REVIEW, **fields})
        doc.flags.pos_review = _APPEND
        doc.insert(ignore_permissions=True)
    return dict(variance, reviewer=access.actor, operation_ref=ref, resolution=fields["resolution"])
