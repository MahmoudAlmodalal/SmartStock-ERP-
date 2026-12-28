from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.access import AccessError
from smartstock.catalog import (
    find_by_barcode,
    get_product,
    update_product,
    validate_import,
)
from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, VIEWER
from smartstock.test_catalog import new
from smartstock.test_invitations import acting_as
from smartstock.test_receiving import signed_in_as


class TestCartonBarcodes(IntegrationTestCase):
    def test_carton_mapping_is_unique_and_resolves_without_price_or_stock_changes(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, smartstock_carton_barcodes={COMPANY_A: True}):
            product = new(sku="PACKAGE-A", barcode="UNIT-A")
            pid = product["product_id"]
            args = {"company_id": COMPANY_A, "product_id": pid}
            body = dict(args, revision=get_product(COMPANY_A, pid)["revision"],
                        carton={"barcode": "BOX-20", "units": 20})
            self.assertEqual(update_product(body)["carton"], body["carton"])
            self.assertEqual(get_product(COMPANY_A, pid)["carton"], body["carton"])
            with self.assertRaises(AccessError):
                update_product(body)
            with self.assertRaises(AccessError):
                new(sku="PACKAGE-B", barcode="BOX-20")
            with self.assertRaises(AccessError):
                update_product(dict(args, barcode="BOX-20"))
            preview = validate_import({"company_id": COMPANY_A, "rows": [
                {"sku": "PACKAGE-C", "name": "Carton", "unit_code": "pcs", "barcode": "BOX-20"}
            ]})
            self.assertTrue(any(e["reason"] == "existing_value" for e in preview["errors"]))
            with acting_as(VIEWER):
                with self.assertRaises(AccessError):
                    find_by_barcode(COMPANY_A, "BOX-20")
                found = find_by_barcode(COMPANY_A, "BOX-20", packages="1")
                self.assertEqual(found["scan"], {"barcode": "BOX-20", "unit": "carton", "base_units": 20})
                self.assertFalse(found["has_movements"])
                self.assertNotIn("approved_rate", found)
            update_product(dict(args, revision=get_product(COMPANY_A, pid)["revision"],
                                carton={"barcode": "", "units": 0}))
            with self.assertRaises(AccessError):
                find_by_barcode(COMPANY_A, "BOX-20", packages="1")
