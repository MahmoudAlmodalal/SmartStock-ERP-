from types import SimpleNamespace as Row
from unittest.mock import patch

import conftest  # noqa: F401
import frappe
import pytest

from smartstock import putaway_operator as operator
from smartstock.access import AccessError

COMPANY = "a0000000-0000-4000-8000-000000000001"
WAREHOUSE = "a0000000-0000-4000-8001-000000000001"
PRODUCT = "a0000000-0000-4000-8002-000000000001"
LOCATION = "a0000000-0000-4000-8003-000000000001"
REF = "a0000000-0000-4000-8004-000000000001"
REQUEST = {"company_id": COMPANY, "warehouse_id": WAREHOUSE, "product_id": PRODUCT,
               "location_id": LOCATION, "receipt": "PR-1", "receipt_detail": "detail-1", "quantity": 2, "operation_ref": REF}


def test_all_operator_actions_denied_without_explicit_warehouse_configuration():
    for conf in ({}, {"smartstock_incoming_hold_rehearsal": {COMPANY: {WAREHOUSE: "Hold"}}}):
        with patch.object(frappe, "conf", conf, create=True):
            assert operator.enabled_warehouses(COMPANY) == []
            for action in (lambda: operator.confirm_putaway(REQUEST),
                           lambda: operator.putaway_result(COMPANY, WAREHOUSE, REF),
                           lambda: operator.putaway_sources(COMPANY, WAREHOUSE, "PR-1"),
                           lambda: operator.preview_putaway(COMPANY, WAREHOUSE, "PR-1", "detail-1", PRODUCT, LOCATION)):
                with pytest.raises(AccessError) as raised:
                    action()
                assert raised.value.status == 403


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(frappe, "conf", {operator.PROFILE: {COMPANY: {WAREHOUSE: "Hold"}}}, raising=False)
    access = Row(actor="worker", company_id=COMPANY, erpnext_company="North", membership="member")
    monkeypatch.setattr(operator, "receiving_warehouse_scope", lambda *_: (access, WAREHOUSE, Row(active=1, warehouse="North")))
    return access


@pytest.mark.parametrize("quantity", [True, 0, -1, 2.5, "2", None])
def test_rejects_non_whole_quantity_before_posting(enabled, quantity):
    with pytest.raises(AccessError) as error:
        operator.confirm_putaway(dict(REQUEST, quantity=quantity))
    assert error.value.status == 400


def test_receipt_must_be_exact_and_scoped_to_selected_company_and_hold(enabled, monkeypatch):
    from unittest.mock import Mock
    db = Mock()
    db.get_value.return_value = None
    monkeypatch.setattr(frappe, "db", db, raising=False)
    with pytest.raises(AccessError) as raised:
        operator.putaway_sources(COMPANY, WAREHOUSE, "PR-1")
    assert raised.value.status == 409


def test_duplicate_identifiers_conflict_before_a_transfer(enabled):
    with pytest.raises(AccessError) as exc:
        operator.confirm_putaway(dict(REQUEST, serial_numbers=["SN-1", "sn-1"]))
    assert exc.value.fields == {"serial_numbers": "Each serial number must be unique."}


def test_only_current_exact_accepted_lines_are_listed(enabled, monkeypatch):
    """A held receipt can contain unrelated and ineligible rows."""
    from unittest.mock import Mock
    db = Mock()
    native = Row(name="Hold", warehouse_name="North Incoming Hold")
    item = Row(name="SSD", stock_uom="Nos", has_serial_no=1, has_batch_no=1, inspection_required_before_purchase=0)
    product = Row(name=PRODUCT, sku="SSD-1", item="SSD")
    line = Row(name="exact", item_code="SSD", warehouse="Hold", qty=4, stock_qty=4, received_qty=4, rejected_qty=0,
               conversion_factor=1, stock_uom="Nos", uom="Nos", serial_and_batch_bundle="accepted", quality_inspection=None)
    posting = Row(company="North", warehouse="Hold", item_code="SSD", actual_qty=4)

    def get_value(dt, filters, *_args, **_kwargs):
        if dt == "Warehouse":
            return "North" if filters["name"] == "North" else native
        return {"Purchase Receipt": "PR-1", "Item": item, "SmartStock Company Product": product}[dt]

    db.get_value.side_effect = get_value
    db.exists.return_value = False
    monkeypatch.setattr(frappe, "db", db, raising=False)
    monkeypatch.setattr(frappe, "get_all", lambda dt, **_kwargs: [line] if dt == "Purchase Receipt Item" else [posting],
                        raising=False)
    assert operator.putaway_sources(COMPANY, WAREHOUSE, "PR-1") == {
        "receipt": "PR-1", "lines": [{"receipt_detail": "exact", "product_id": PRODUCT, "sku": "SSD-1",
                                      "accepted": 4, "serials": True, "batch": True}]}
    for row, field, bad in ((posting, "actual_qty", 3), (posting, "warehouse", "Other"), (posting, "company", "Other"),
                            (line, "rejected_qty", 1), (line, "serial_and_batch_bundle", None),
                            (item, "inspection_required_before_purchase", 1)):
        with patch.object(row, field, bad), pytest.raises(AccessError):
            operator.putaway_sources(COMPANY, WAREHOUSE, "PR-1")
