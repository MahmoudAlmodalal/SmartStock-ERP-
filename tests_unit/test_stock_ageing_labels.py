"""The ageing CSV matches the stock report's human labels without widening scope."""

import csv
from datetime import date
from importlib import import_module
from io import StringIO
import sys
from types import SimpleNamespace as Row
import unittest
from unittest.mock import patch

import conftest  # noqa: F401
import frappe

from smartstock.stock_reads import LOCATION, PRODUCT, WAREHOUSE


class TestStockAgeingLabels(unittest.TestCase):
    def test_two_a01_shelves_use_display_names_and_keep_the_assigned_boundary(self):
        labels = {"North Receiving - SSA": "North Receiving", "South Receiving - SSA": "South Receiving"}
        parents = {"north-shelf": "North Receiving - SSA", "south-shelf": "South Receiving - SSA"}
        locations = (
            Row(warehouse="north", erpnext_warehouse="north-shelf", location_code="A-01"),
            Row(warehouse="south", erpnext_warehouse="south-shelf", location_code="A-01"),
        )
        warehouses = (
            Row(name="north", warehouse="North Receiving - SSA"),
            Row(name="south", warehouse="South Receiving - SSA"),
        )

        def get_all(doctype, filters, *fields, **options):
            if doctype == WAREHOUSE:
                if options.get("pluck"):
                    return ["north", "south"]
                return [row for row in warehouses if row.name in filters["name"][1]]
            if doctype == LOCATION:
                return [row for row in locations if row.warehouse in filters["warehouse"][1]]
            if doctype == PRODUCT:
                return [Row(item="fixture-ram", sku="RAM-001")]
            raise AssertionError(doctype)

        columns = ("warehouse", "item_code", "qty", "average_age", "range1", "range2", "range3", "range4",
                   "range1value", "range2value", "range3value", "range4value")
        native = "erpnext.stock.report.stock_ageing.stock_ageing"
        report = Row(execute=lambda filters: (
            [{"fieldname": field} for field in columns],
            [[shelf, "fixture-ram", qty, 1, qty, 0, 0, 0, qty * 10, 0, 0, 0]
             for shelf, qty in (("north-shelf", 6), ("south-shelf", 4))],
        ))
        access = Row(company_id="fixture-a", erpnext_company="Fixture Co", capabilities=("manage_catalog",))
        with patch.dict(sys.modules, {
            "smartstock.inventory_trace": Row(delivery_identities=None),
            "smartstock.repairs": Row(financial_rows=None),
        }):
            operations_report = import_module("smartstock.operations_report")
        with (
            patch.dict(sys.modules, {native: report}),
            patch.object(frappe, "_dict", dict, create=True),
            patch.object(frappe, "get_all", get_all, create=True),
            patch.object(frappe, "db", Row(get_value=lambda _table, name, _field: labels[name]), create=True),
            patch.object(frappe, "get_cached_value", lambda _table, name, _field: parents[name], create=True),
            patch.object(frappe, "utils", Row(getdate=lambda: date(2026, 12, 15)), create=True),
            patch.object(operations_report, "_access", return_value=access),
            patch.object(operations_report, "_assigned_warehouses", return_value={"north": {}}),
        ):
            def data():
                exported = operations_report.stock_ageing("fixture-a", "2026-12-15")
                self.assertEqual((exported["company_id"], exported["as_of"], exported["filename"]),
                                 ("fixture-a", "2026-12-15", "stock-ageing-2026-12-15.csv"))
                return [(row["warehouse"], row["shelf"], row["quantity"])
                        for row in csv.DictReader(StringIO(exported["csv"]))]

            self.assertEqual(data(), [("North Receiving", "A-01", "6"), ("South Receiving", "A-01", "4")])
            access.capabilities = ("manage_memberships",)
            self.assertEqual(data(), [("North Receiving", "A-01", "6")])
