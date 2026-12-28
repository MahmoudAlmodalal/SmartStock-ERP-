"""Public transfer operations on a synthetic Frappe database."""
from types import SimpleNamespace as Row
from unittest.mock import patch
from uuid import uuid4

import pytest
import frappe

from smartstock import transfer_operations as transfers
from smartstock.access import AccessError, CompanyAccess

COMPANY, SOURCE, DEST, PRODUCT, A, B = (str(uuid4()) for _ in range(6))
ACTOR = CompanyAccess("operator", COMPANY, "Business", "worker", ("dispatch_orders",))
MANAGER = CompanyAccess("manager", COMPANY, "Business", "manager", ("manage_orders", "approve_operations"))
CONFIG = {
    "smartstock_transfer_approvers": {COMPANY: ["manager"]},
    "smartstock_interwarehouse": {COMPANY: {
        "enabled": True, "operators": ["operator", "manager"],
        "source": A, "destination": B, "reserved": "Outbound", "transit": "Truck", "received": "Inbound",
    }},
}


def test_operator_requires_explicit_enabled_route_and_permissions():
    for config in ({}, {"smartstock_interwarehouse": {COMPANY: {"enabled": True}}}):
        with patch.object(frappe, "conf", config, create=True):
            assert not transfers.enabled(ACTOR)
    with patch.object(frappe, "conf", CONFIG, create=True):
        assert transfers.enabled(ACTOR)
        assert transfers.enabled(MANAGER)
        assert not transfers.enabled(CompanyAccess("operator", COMPANY, "Business", "worker", ("view_stock",)))
        assert not transfers.enabled(CompanyAccess("outsider", COMPANY, "Business", "other", ("dispatch_orders",)))


class Database:
    def __init__(self):
        self.rows = {
            "SmartStock Warehouse": [
                dict(name=A, active=1, company=COMPANY, warehouse="West"),
                dict(name=B, active=1, company=COMPANY, warehouse="East"),
            ],
            "SmartStock Warehouse Assignment": [
                dict(name=str(uuid4()), membership=member, warehouse=wh)
                for wh in [A, B] for member in ["worker", "manager"]
            ],
            "SmartStock Location": [
                dict(name=SOURCE, warehouse=A, erpnext_warehouse="West A", location_code="A", active=1),
                dict(name=DEST, warehouse=B, erpnext_warehouse="East A", location_code="A", active=1),
            ],
            "Warehouse": [
                dict(name=k, company="Business", disabled=0, is_group=int(k in ["West", "East"]),
                     parent_warehouse=k.split()[0], warehouse_name={
                         "Outbound": "Transfer Outbound", "Truck": "Transfer Transit",
                         "Inbound": "Transfer Inbound"}.get(k, k))
                for k in ["West", "East", "West A", "East A", "Outbound", "Truck", "Inbound"]
            ],
            "SmartStock Company Product": [dict(name=PRODUCT, sku="A-1", active=1, company=COMPANY, item="ERP-A")],
            "Item": [dict(name="ERP-A", disabled=0, is_stock_item=1, has_batch_no=0, has_serial_no=0)],
            "Bin": [dict(warehouse="West A", item_code="ERP-A", actual_qty=10, reserved_stock=3)],
            "Stock Ledger Entry": [],
        }
        self.actor = ACTOR

    def get_values(self, table, filters, fields, **kwargs):
        if isinstance(filters, str):
            filters = {"name": filters}
        return [
            {field: row.get(field) for field in fields} if isinstance(fields, list) else row[fields]
            for row in self.rows.get(table, [])
            if all(row.get(field) == value for field, value in filters.items())
        ]

    def get_value(self, table, filters, fields, **kwargs):
        rows = self.get_values(table, filters, fields, **kwargs)
        return rows[0] if rows else None

    def get_doc(self, payload):
        doc = Row(**payload, flags=Row())
        def insert(**kwargs):
            doc.name = str(uuid4())
            self.rows.setdefault(doc.doctype, []).append(vars(doc))
            return doc
        doc.insert = insert
        return doc

    def set_value(self, table, name, values):
        next(row for row in self.rows[table] if row["name"] == name).update(values)


@pytest.fixture
def db(monkeypatch):
    db = Database()
    monkeypatch.setattr(frappe, "db", db, raising=False)
    monkeypatch.setattr(frappe, "conf", CONFIG, raising=False)
    monkeypatch.setattr(frappe, "get_doc", db.get_doc, raising=False)
    monkeypatch.setattr(frappe, "get_all", db.get_values, raising=False)
    monkeypatch.setattr(transfers.access, "require_company_access", lambda company: db.actor)
    monkeypatch.setattr(transfers.access, "_require_company_access", lambda *a, **k: db.actor)
    return db


def request():
    return dict(company_id=COMPANY, operation_ref=str(uuid4()), source_location=SOURCE,
                destination_location=DEST, sku="A-1", quantity=4)


def test_request_recovery_and_revocation(db):
    body = request()
    saved = transfers.request_transfer(body)
    assert saved["status"] == "requested"
    assert transfers.request_transfer(body) == saved
    assert transfers.transfer_result(COMPANY, body["operation_ref"])["result"] == saved
    with pytest.raises(AccessError, match="reference"):
        transfers.request_transfer(dict(body, quantity=5))
    db.rows["SmartStock Warehouse Assignment"].clear()
    with pytest.raises(AccessError) as denied:
        transfers.request_transfer(body)
    assert denied.value.status == 403
    with pytest.raises(AccessError):
        transfers.transfer_result(COMPANY, body["operation_ref"])


def command(saved, action, **fields):
    return dict(company_id=COMPANY, operation_ref=str(uuid4()), transfer_id=saved["transfer_id"],
                revision=saved["revision"], action=action, **fields)


def test_approval_independent_and_free_stock_only(db):
    db.actor = MANAGER
    saved = transfers.request_transfer(request())
    with pytest.raises(AccessError) as denied:
        transfers.advance_transfer(command(saved, "reserve"))
    assert denied.value.status == 403
    db.actor = ACTOR
    saved = transfers.request_transfer(dict(request(), quantity=8))
    db.actor = MANAGER
    with pytest.raises(AccessError) as conflict:
        transfers.advance_transfer(command(saved, "reserve"))
    assert conflict.value.status == 409
    assert not db.rows["Stock Ledger Entry"]


@pytest.fixture
def native(db, monkeypatch):
    from contextlib import nullcontext
    import sys
    monkeypatch.setitem(sys.modules, "smartstock.blind_count_receipt_guard",
                        Row(require_stock_scope_clear=lambda *args: None))
    monkeypatch.setitem(sys.modules, "smartstock.orders", Row(_as_erpnext=nullcontext))
    original = db.get_doc
    def erp(payload):
        doc = original(payload)
        def submit():
            row = doc.items[0]
            for key, sign in (("s_warehouse", -1), ("t_warehouse", 1)):
                wh, delta = row[key], row["qty"] * sign
                db.rows["Stock Ledger Entry"].append(dict(voucher_type="Stock Entry", voucher_no=doc.name,
                    warehouse=wh, item_code=row["item_code"], is_cancelled=0, actual_qty=delta))
                target = next((r for r in db.rows["Bin"] if r["warehouse"] == wh), None)
                if not target:
                    target = dict(warehouse=wh, item_code=row["item_code"], actual_qty=0, reserved_stock=0)
                    db.rows["Bin"].append(target)
                target["actual_qty"] += delta
        doc.submit = submit
        return doc
    monkeypatch.setattr(frappe, "get_doc", erp)
    return db


def test_lifecycle_and_partial_receipts(native):
    db = native
    saved = transfers.request_transfer(request())
    db.actor = MANAGER
    reserve = command(saved, "reserve")
    saved = transfers.advance_transfer(reserve)
    assert saved["status"] == "reserved"
    assert transfers.advance_transfer(reserve) == saved
    db.actor = ACTOR
    saved = transfers.advance_transfer(command(saved, "prepare"))
    saved = transfers.advance_transfer(command(saved, "dispatch"))
    partial = command(saved, "receive", quantity=1)
    saved = transfers.advance_transfer(partial)
    assert saved["status"] == "in_transit"
    with pytest.raises(AccessError):
        transfers.advance_transfer(dict(partial, operation_ref=str(uuid4())))
    with pytest.raises(AccessError):
        transfers.advance_transfer(command(saved, "close"))
    saved = transfers.advance_transfer(command(saved, "receive", quantity=3))
    assert saved["status"] == "received"
    saved = transfers.advance_transfer(command(saved, "close"))
    assert saved["status"] == "closed"
    assert len(db.rows["Stock Entry"]) == 5
    assert {row["warehouse"]: row["actual_qty"] for row in db.rows["Bin"]} == {
        "West A": 6, "Outbound": 0, "Truck": 0, "Inbound": 0, "East A": 4,
    }


def test_only_independent_manager_sees_reserve_action(db):
    saved = transfers.request_transfer(request())
    options = transfers.list_transfer_options(COMPANY)
    assert options["source"]["name"] == "West"
    assert options["destination"]["locations"] == [{"name": DEST, "location_code": "A"}]
    assert transfers.list_transfers(COMPANY)["transfers"][0]["actions"] == ["cancel"]
    db.actor = MANAGER
    row = transfers.list_transfers(COMPANY)["transfers"][0]
    assert row["name"] == saved["transfer_id"]
    assert row["actions"] == ["reserve", "cancel"]


def test_wrong_buffer_or_reassigned_shelf_blocks_approval(db):
    saved = transfers.request_transfer(request())
    db.actor = MANAGER
    db.rows["Warehouse"][-1]["warehouse_name"] = "Other Incoming Hold"
    with pytest.raises(AccessError):
        transfers.advance_transfer(command(saved, "reserve"))
    db.rows["Warehouse"][-1]["warehouse_name"] = "Transfer Inbound"
    db.rows["SmartStock Location"][0]["warehouse"] = B
    with pytest.raises(AccessError):
        transfers.advance_transfer(command(saved, "reserve"))
    assert not db.rows["Stock Ledger Entry"]


def test_discrepancy_in_transit_blocks_other_transfers(native):
    db = native
    saved = transfers.request_transfer(request())
    db.actor = MANAGER
    saved = transfers.advance_transfer(command(saved, "reserve"))
    saved = transfers.advance_transfer(command(saved, "prepare"))
    saved = transfers.advance_transfer(command(saved, "dispatch"))
    next(r for r in db.rows["Bin"] if r["warehouse"] == "Truck")["actual_qty"] = 3
    with pytest.raises(AccessError):
        transfers.advance_transfer(command(saved, "receive", quantity=1))
    assert len(db.rows["Stock Entry"]) == 2


@pytest.mark.parametrize("incident", ["damage", "loss"])
def test_remaining_stock_is_held_until_independent_clearance(native, incident):
    db = native
    saved = transfers.request_transfer(request())
    db.actor = MANAGER
    saved = transfers.advance_transfer(command(saved, "reserve"))
    db.actor = ACTOR
    saved = transfers.advance_transfer(command(saved, "prepare"))
    saved = transfers.advance_transfer(command(saved, "dispatch"))
    saved = transfers.advance_transfer(command(saved, "receive", quantity=1))
    report = command(saved, incident, reason="Package requires inspection")
    hold = transfers.advance_transfer(report)
    assert transfers.advance_transfer(report) == hold
    assert hold["status"] == incident + "_hold"
    assert not transfers.list_transfers(COMPANY)["transfers"][0]["actions"]
    for action, data in [("receive", {"quantity": 3}), ("return", {"reason": "test"}), ("close", {}),
                         ("clear", {"reason": "test"})]:
        with pytest.raises(AccessError):
            transfers.advance_transfer(command(hold, action, **data))
    db.actor = MANAGER
    assert transfers.list_transfers(COMPANY)["transfers"][0]["actions"] == ["clear"]
    saved = transfers.advance_transfer(command(hold, "clear", reason="All remaining goods located and passed inspection"))
    assert saved["status"] == "in_transit"
    assert len(db.rows["Stock Entry"]) == 3
    assert transfers.advance_transfer(command(saved, "receive", quantity=3))["status"] == "received"
