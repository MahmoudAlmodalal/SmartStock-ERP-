"""POS public commands with synthetic Frappe storage and no ERP or provider I/O."""

from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import conftest  # noqa: F401
import pytest

from smartstock import pos_register as pos
from smartstock.access import AccessError, CompanyAccess

COMPANY = str(uuid4())
WAREHOUSE = str(uuid4())
CASHIER = "cashier@example.com"
ACCESS = CompanyAccess(CASHIER, COMPANY, "Example", "m1", ("record_payments",), "Cashier")
REGISTER = "R-1"
CONFIG = {
    "smartstock_pos_registers": {
        COMPANY: {
            REGISTER: {
                "warehouse_id": WAREHOUSE,
                "branch": "East",
                "operators": [CASHIER],
                "currency": "EUR",
            }
        }
    }
}


def command(**fields):
    return dict(company_id=COMPANY, register_id=REGISTER, operation_ref=str(uuid4()), **fields)


def test_default_off_or_revoked_cashier_cannot_see_registers():
    with patch.object(pos.frappe, "conf", {}, create=True):
        assert not pos.enabled_for(ACCESS)
    with patch.object(pos.frappe, "conf", CONFIG, create=True):
        assert not pos.enabled_for(CompanyAccess(CASHIER, COMPANY, "Example", "m1", (), "Viewer"))
        assert not pos.enabled_for(
            CompanyAccess("other", COMPANY, "Example", "m2", ("record_payments",), "Cashier")
        )


class Storage:
    def __init__(self):
        self.rows = []
        self.assigned = True

    def get_value(self, doctype, filters, *args, **kwargs):
        if doctype == pos.REVIEW:
            return None
        if doctype == "SmartStock Warehouse":
            return WAREHOUSE
        if doctype == "SmartStock Warehouse Assignment":
            return "assignment" if self.assigned else None
        if doctype == pos.EVENT:
            if isinstance(filters, str):
                filters = {"operation_key": filters}
            return next(
                (row for row in reversed(self.rows) if all(getattr(row, k) == v for k, v in filters.items())),
                None,
            )
        raise AssertionError(doctype)

    def get_doc(self, data):
        return SimpleNamespace(
            flags=SimpleNamespace(), insert=lambda **kwargs: self.rows.append(SimpleNamespace(**data))
        )

    def get_query(self, doctype, *, filters, **kwargs):
        assert doctype == pos.EVENT
        rows = [row for row in self.rows if all(getattr(row, k) == v for k, v in filters.items())]
        return SimpleNamespace(run=lambda **kwargs: rows)


@pytest.fixture()
def storage(monkeypatch):
    db = Storage()
    monkeypatch.setattr(pos.frappe, "conf", CONFIG, raising=False)
    monkeypatch.setattr(pos.frappe, "db", db, raising=False)
    monkeypatch.setattr(pos.frappe, "qb", db, raising=False)
    monkeypatch.setattr(pos.frappe, "get_doc", db.get_doc, raising=False)
    monkeypatch.setattr(pos, "_active_actor", lambda: {"login": CASHIER})
    monkeypatch.setattr(pos, "_require_company_access", lambda *args, **kwargs: ACCESS)
    return db


def test_open_is_recoverable_and_scope_is_checked_on_every_read_and_replay(storage):
    assert pos.registers(COMPANY)["registers"][0]["warehouse_id"] == WAREHOUSE
    assert pos.current_shift(COMPANY, REGISTER)["status"] == "idle"
    request = command(opening_float="200")
    first = pos.open_shift(request)
    assert first["expected_cash"] == "200.00"
    assert first["status"] == "open"
    assert pos.current_shift(COMPANY, REGISTER) == first
    assert pos.open_shift(request) == first
    assert pos.result(COMPANY, REGISTER, request["operation_ref"]) == first
    with pytest.raises(AccessError, match="different"):
        pos.open_shift(dict(request, opening_float="250"))
    with pytest.raises(AccessError) as error:
        pos.open_shift(command(opening_float="200"))
    assert error.value.code == "pos_shift_conflict"
    storage.assigned = False
    for call in (
        lambda: pos.open_shift(request),
        lambda: pos.result(COMPANY, REGISTER, request["operation_ref"]),
    ):
        with pytest.raises(AccessError) as error:
            call()
        assert error.value.status == 403
    assert len(storage.rows) == 1


def test_movements_and_close_are_counted_once_and_old_shift_cannot_be_reused(storage):
    shift = pos.open_shift(command(opening_float="200"))["shift_id"]
    with pytest.raises(AccessError):
        pos.record_movement(command(shift_id=shift, kind="paid_out", reason="Excess", amount="201"))
    request = command(shift_id=shift, kind="paid_in", reason="Float", amount="50.00")
    first = pos.record_movement(request)
    assert first["expected_cash"] == "250.00"
    assert pos.record_movement(request) == first
    pos.record_movement(command(shift_id=shift, kind="paid_out", reason="Cash pickup", amount="70"))
    close = command(shift_id=shift, counted_cash="170")
    closed = pos.close_shift(close)
    assert closed["review_required"] is True
    assert closed["difference"] == "-10.00"
    assert closed["expected_cash"] == "180.00"
    assert closed["status"] == "closed"
    assert pos.open_shift(command(opening_float="0"))["expected_cash"] == "0.00"
    assert pos.close_shift(close) == closed
    with pytest.raises(AccessError):
        pos.record_movement(dict(request, operation_ref=str(uuid4())))
    assert len(storage.rows) == 5


@pytest.fixture
def dispatched(storage, monkeypatch):
    order_id, shelf_id = str(uuid4()), str(uuid4())
    order = SimpleNamespace(
        name=order_id,
        company=COMPANY,
        external_order_id="SO-123",
        status="dispatched",
        sales_order="SAL-1",
        delivery_note="DN-1",
        sales_invoice="INV-1",
        lines=[SimpleNamespace(seller_sku="A", quantity=1)],
        pick_record='[{"location_id":"' + shelf_id + '","shelf":"Shelf 1","quantity":1}]',
    )

    def read(doctype, filters, *args, **kwargs):
        if doctype == "SmartStock Order":
            return order.name if filters == {"company": COMPANY, "name": order_id} else None
        if doctype == "SmartStock Location":
            return (
                shelf_id
                if filters
                == {
                    "name": shelf_id,
                    "erpnext_warehouse": "Shelf 1",
                    "warehouse": WAREHOUSE,
                }
                else None
            )
        return storage.get_value(doctype, filters, *args, **kwargs)

    monkeypatch.setattr(pos.frappe, "db", SimpleNamespace(get_value=read, sql=lambda *a: storage.sql(*a)))
    monkeypatch.setattr(
        pos.frappe,
        "get_doc",
        lambda name, *args, **kwargs: order if name == "SmartStock Order" else storage.get_doc(name),
    )
    monkeypatch.setattr(pos.frappe, "get_all", lambda *args, **kwargs: [order.name], raising=False)
    monkeypatch.setattr(pos.shipments, "list_for_orders", lambda *args: [])
    monkeypatch.setattr(
        pos.receivables, "balance", lambda *args: {"outstanding_amount": "800.00", "currency": "EUR"}
    )
    return order


def test_register_uses_source_shelves_and_billed_balance(dispatched):
    assert pos.basket(COMPANY, REGISTER, order_reference="SO-123") == {
        "order_id": dispatched.name,
        "currency": "EUR",
        "outstanding_amount": "800.00",
        "external_order_id": "SO-123",
        "lines": [{"sku": "A", "quantity": 1}],
    }
    dispatched.pick_record = dispatched.pick_record.replace("Shelf 1", "Other shelf")
    with pytest.raises(AccessError) as error:
        pos.basket(COMPANY, REGISTER, dispatched.name)
    assert error.value.code == "order_not_found"


def test_split_checkout_is_idempotent_and_close_excludes_card(dispatched, storage, monkeypatch):
    shift = pos.open_shift(command(opening_float="20"))["shift_id"]
    payments = []

    def collect(access, payload, *, allow_replay):
        assert access == ACCESS and not allow_replay
        payments.append(payload)
        return {
            "payment_entry": f"PE-{len(payments)}",
            "outstanding_amount": "700.00" if len(payments) == 1 else "0.00",
        }

    monkeypatch.setattr(pos.receivables, "_record_customer_payment", collect)
    request = command(
        shift_id=shift,
        order_id=dispatched.name,
        card="100.00",
        cash="700",
        terminal_reference="T-105",
        terminal_confirmed=True,
    )
    first = pos.complete_checkout(request)
    assert first["cash_sales"] == "700.00" and first["card_sales"] == "100.00"
    assert first["checkouts"][0]["payment_entries"] == ["PE-1", "PE-2"]
    assert first["checkouts"][0]["external_order_id"] == "SO-123"
    assert pos.complete_checkout(request) == first
    close = command(shift_id=shift, counted_cash="720.00", counted_card="100")
    storage.sql = lambda *args: []
    with pytest.raises(AccessError):
        pos.close_shift(close)
    storage.sql = lambda *args: [
        (f"PE-{i}", dispatched.name, p["payment_method"], p["amount"], p["operation_reference"])
        for i, p in enumerate(payments, 1)
    ]
    closed = pos.close_shift(close)
    assert not closed["review_required"]
    assert pos.result(COMPANY, REGISTER, request["operation_ref"]) == first
    assert [(p["payment_method"], p["amount"]) for p in payments] == [
        ("card_terminal", "100.00"),
        ("cash", "700.00"),
    ]
    assert len({p["operation_reference"] for p in payments}) == 2


@pytest.mark.parametrize(
    "changes",
    [
        {"cash": "799.99"},
        {"cash": "800.01"},
        {"cash": 800},
        {"card_number": "foo"},
        {"cash": "0", "card": "800", "terminal_confirmed": False, "terminal_reference": "T-105"},
        {"cash": "0", "card": "800", "terminal_confirmed": True, "terminal_reference": "1111222233334444"},
        {"terminal_reference": "T-105"},
    ],
)
def test_refuse_over_under_or_uncertain_payment(dispatched, storage, monkeypatch, changes):
    shift = pos.open_shift(command(opening_float="20"))["shift_id"]
    monkeypatch.setattr(
        pos.receivables, "_record_customer_payment", lambda *args, **kwargs: pytest.fail("unexpected payment")
    )
    request = command(shift_id=shift, order_id=dispatched.name, card="0", cash="800")
    with pytest.raises(AccessError):
        pos.complete_checkout(dict(request, **changes))
    assert len(storage.rows) == 1


def test_missing_results_are_not_confirmations(storage):
    with pytest.raises(AccessError) as raised:
        pos.result(COMPANY, REGISTER, str(uuid4()))
    assert raised.value.code == "pos_result_not_found"
    assert not storage.rows


def test_discrepancy_review_is_independent_and_preserves_original_counts(storage, monkeypatch):
    supervisor = CompanyAccess("manager@example.test", COMPANY, "Example", "m2",
                              ("manage_invoices", "approve_operations"), "Finance")
    review_book = []
    config = CONFIG["smartstock_pos_registers"][COMPANY][REGISTER]
    monkeypatch.setitem(config, "operators", [CASHIER, supervisor.actor])
    monkeypatch.setitem(CONFIG, "smartstock_pos_supervisors", {COMPANY: [CASHIER, supervisor.actor]})
    original = storage.get_value
    create = storage.get_doc

    def get_value(dt, filters, *a, **kw):
        if dt == pos.REVIEW:
            return next((r for r in review_book if all(getattr(r, k) == v for k, v in filters.items())), None)
        return original(dt, filters, *a, **kw)

    def get_doc(data):
        if data["doctype"] == pos.REVIEW:
            return SimpleNamespace(flags=SimpleNamespace(), insert=lambda **kw: review_book.append(SimpleNamespace(**data)))
        return create(data)

    monkeypatch.setattr(storage, "get_value", get_value)
    monkeypatch.setattr(pos.frappe, "get_doc", get_doc)
    shift = pos.open_shift(command(opening_float="880"))
    close = command(shift_id=shift["shift_id"], counted_cash="870")
    snapshot = pos.close_shift(close)
    review = command(close_ref=close["operation_ref"], resolution="Recount verified. See FIN-22.")
    with pytest.raises(AccessError):
        pos.resolve_variance(review)
    # Another shift can open before Finance has reviewed the previous shift.
    pos.open_shift(command(opening_float="10"))
    monkeypatch.setattr(pos, "_require_company_access", lambda *a, **k: supervisor)
    saved = pos.resolve_variance(review)
    assert saved["reviewer"] == supervisor.actor and saved["cashier"] == CASHIER
    assert saved["difference"] == "-10.00"
    assert pos.resolve_variance(review) == saved
    for changed in [dict(review, resolution="different"), dict(review, operation_ref=str(uuid4()))]:
        with pytest.raises(AccessError) as conflict:
            pos.resolve_variance(changed)
        assert conflict.value.status == 409
    assert len(review_book) == 1
    monkeypatch.setitem(CONFIG, "smartstock_pos_supervisors", {})
    with pytest.raises(AccessError):
        pos.resolve_variance(review)
    monkeypatch.setattr(pos, "_require_company_access", lambda *a, **k: ACCESS)
    assert pos.close_shift(close) == snapshot


def test_cashier_sees_resolution_on_refresh_without_changing_recorded_close(storage, monkeypatch):
    shift = pos.open_shift(command(opening_float="100"))
    close = command(shift_id=shift["shift_id"], counted_cash="90")
    original = pos.close_shift(close)
    lookup = storage.get_value
    def resolved(dt, filters, *args, **kwargs):
        if dt == pos.REVIEW and filters == {"closing_event": COMPANY + "-" + close["operation_ref"]}:
            return "REVIEW-1"
        return lookup(dt, filters, *args, **kwargs)
    monkeypatch.setattr(storage, "get_value", resolved)
    current = pos.current_shift(COMPANY, REGISTER)
    assert not current["review_required"] and current["reviewed"]
    assert current["difference"] == "-10.00"
    assert pos.close_shift(close) == original
    assert original["review_required"]
