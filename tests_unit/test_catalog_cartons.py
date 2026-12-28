from types import SimpleNamespace as Row

import pytest

from smartstock import catalog
from smartstock.access import AccessError
from smartstock.fixture_data import COMPANY_A, PRODUCT_A


@pytest.fixture
def product(monkeypatch):
    access = Row(company_id=COMPANY_A, capabilities=("view_catalog", "manage_catalog"))
    monkeypatch.setattr(catalog, "require_company_access", lambda company: access)
    item = Row(item_name="RAM", has_serial_no=0, has_batch_no=0)
    row = Row(name=PRODUCT_A, company=COMPANY_A, sku="RAM", item="item", active=1, unit_code="pcs",
              barcode="UNIT", carton_barcode="BOX", carton_units=20, modified="revision",
              approved_rate=None, sales_rate=None)

    def selected(doctype, filters, fields, **kwargs):
        return [row] if all(getattr(row, field) == value for field, value in filters.items()) else []

    def lookup(doctype, *args, **kwargs):
        return item if doctype == "Item" else row

    db = Row(get_value=lookup, exists=lambda *args: False,
             set_value=lambda *args: pytest.fail("Unexpected product write"))
    monkeypatch.setattr(catalog, "frappe", Row(get_all=selected, db=db,
                        conf={"smartstock_carton_barcodes": {COMPANY_A: True}}))
    return row, item


def test_package_lookup_is_explicit_and_preserves_unit_barcode(product):
    with pytest.raises(AccessError, match="not found"):
        catalog.find_by_barcode(COMPANY_A, "BOX")
    result = catalog.find_by_barcode(COMPANY_A, "BOX", packages="1")
    assert result["barcode"] == "UNIT"
    assert result["scan"] == {"barcode": "BOX", "unit": "carton", "base_units": 20}
    assert "approved_rate" not in result
    assert catalog.find_by_barcode(COMPANY_A, "UNIT", packages="1")["scan"]["base_units"] == 1
    product[1].has_serial_no = 1
    with pytest.raises(AccessError):
        catalog.find_by_barcode(COMPANY_A, "BOX", packages="1")


@pytest.mark.parametrize("units", [1, -1, True, 2.1, 1000000, "20"])
def test_carton_changes_require_a_valid_whole_factor(product, units):
    request = {"company_id": COMPANY_A, "product_id": PRODUCT_A, "revision": "revision",
               "carton": {"barcode": "CASE", "units": units}}
    with pytest.raises(AccessError) as bad:
        catalog.update_product(request)
    assert "carton" in bad.value.fields and "units" in bad.value.fields["carton"]


def test_revoked_carton_feature_stops_resolution_and_edits(product):
    catalog.frappe.conf.clear()
    with pytest.raises(AccessError) as denial:
        catalog.update_product({"company_id": COMPANY_A, "product_id": PRODUCT_A, "revision": "revision",
                                "carton": {"barcode": "CASE", "units": 6}})
    assert denial.value.status == 403
    with pytest.raises(AccessError) as unavailable:
        catalog.find_by_barcode(COMPANY_A, "BOX", packages="1")
    assert unavailable.value.status == 404


def test_unit_change_cannot_orphan_an_existing_carton(product, monkeypatch):
    monkeypatch.setitem(catalog.UNIT_UOM, "kg", "Kg")
    with pytest.raises(AccessError) as refused:
        catalog.update_product({"company_id": COMPANY_A, "product_id": PRODUCT_A, "revision": "revision",
                                "unit_code": "kg", "approved_rate": "12.00"})
    assert refused.value.code == "unit_locked"
