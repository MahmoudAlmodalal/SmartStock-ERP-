"""Orders should use bounded reads whether a page contains one or a hundred orders."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock.fixture_data import COMPANY_A
from smartstock.orders import ORDER, list_orders
from smartstock.shipments import SHIPMENT


class OrderListReads(unittest.TestCase):
    def setUp(self):
        frappe = "smartstock.orders.frappe."
        self.db = self.enterContext(patch(frappe + "db", Mock(), create=True))
        self.get_all = self.enterContext(patch(frappe + "get_all", create=True))
        self.get_doc = self.enterContext(patch(frappe + "get_doc", side_effect=AssertionError("per-order load"), create=True))
        self.enterContext(patch(frappe + "parse_json", json.loads, create=True))
        self.enterContext(patch("smartstock.orders._manager", return_value=SimpleNamespace(
            company_id=COMPANY_A, erpnext_company="Fixture", capabilities=[])))

    def test_full_page_batches_lines_for_only_the_scoped_parent_rows(self):
        names = [f"order-{i}" for i in range(100)]
        order_fields = dict(
            sales_customer=None, customer_phone=None, channel="Amazon", seller_account="Synthetic", marketplace="DE", external_order_id="matched",
            marketplace_hold="", status="imported", source_ref="fixture", recipient_name=None,
            shipping_address=None, sales_order=None, work_order=None, sales_invoice=None, credit_note=None,
            delivery_return=None, partial_return_id=None, shortage='[{"missing":2}]',
        )
        orders = [SimpleNamespace(name=name, portal_reference=f"SO-2026-{index:04d}", **order_fields) for index, name in enumerate(names, 1)]
        lines = [
            SimpleNamespace(parent=names[0], product="p1", seller_sku="SKU-1", quantity=2),
            SimpleNamespace(parent=names[0], product="p2", seller_sku="SKU-2", quantity=4),
            SimpleNamespace(parent=names[-1], product="p3", seller_sku="SKU-3", quantity=1),
        ]
        def read(doctype, *args, **kwargs):
            if doctype == ORDER:
                return names if kwargs.get("pluck") == "name" else orders
            if doctype == "SmartStock Order Line":
                return lines
            if doctype == SHIPMENT:
                return []
            raise AssertionError(f"Unexpected read of {doctype}")

        self.get_all.side_effect = read
        self.db.count.return_value = 202
        result = list_orders(COMPANY_A, page=2, page_size=100, order_reference=" matched ")
        self.assertEqual((result["page"], result["page_size"], result["total"]), (2, 100, 202))
        self.assertEqual([row["order_id"] for row in result["orders"]], names)
        self.assertEqual(result["orders"][0]["display_code"], "SO-2026-0001")
        self.assertEqual([line["seller_sku"] for line in result["orders"][0]["lines"]], ["SKU-1", "SKU-2"])
        self.assertEqual(result["orders"][1]["lines"], [])
        self.assertEqual(result["orders"][-1]["lines"], [{"product_id": "p3", "seller_sku": "SKU-3", "quantity": 1}])
        self.assertEqual(result["orders"][0]["shortages"], [{"missing": 2}])
        self.assertEqual(result["orders"][0]["shipments"], [])
        filters = {"company": COMPANY_A, "external_order_id": "matched"}
        self.db.count.assert_called_once_with(ORDER, filters)
        order_query, line_query, shipment_query = self.get_all.call_args_list
        self.assertEqual(order_query.args[:2], (ORDER, filters))
        self.assertEqual(order_query.kwargs["limit_start"], 100)
        self.assertEqual(order_query.kwargs["limit_page_length"], 100)
        self.assertEqual(line_query.args[0], "SmartStock Order Line")
        self.assertEqual(line_query.args[1], {"parent": ["in", names], "parenttype": ORDER, "parentfield": "lines"})
        self.assertEqual(line_query.kwargs["order_by"], "parent asc, idx asc")
        self.assertEqual(shipment_query.args[:2], (SHIPMENT, {"company": COMPANY_A, "order": ["in", names]}))
        self.get_doc.assert_not_called()

    def test_empty_page_does_not_query_any_order_lines_or_shipments(self):
        self.db.count.return_value = 0
        self.get_all.return_value = []
        self.assertEqual(list_orders(COMPANY_A), {"orders": [], "page": 1, "page_size": 25, "total": 0})
        self.assertEqual(self.get_all.call_count, 1)
        self.get_doc.assert_not_called()

    def test_assembly_reads_are_bounded_and_do_not_mix_serials(self):
        from smartstock.members import AUDIT
        from smartstock.stock_reads import PRODUCT

        for count in (1, 100):
            names = [f"WO-{i}" for i in range(count)]
            orders = [SimpleNamespace(name=f"O-{wo}", work_order=wo, sales_customer=None, customer_phone=None, channel="direct", seller_account="",
                      marketplace="", portal_reference=wo, external_order_id=wo, marketplace_hold="", status="assembling",
                      source_ref="", recipient_name="", shipping_address="", sales_order=None, sales_invoice=None,
                      credit_note=None, delivery_return=None, partial_return_id=None, shortage=None) for wo in names]
            data = {
                ORDER: orders, "SmartStock Order Line": [], SHIPMENT: [], AUDIT: [],
                "Work Order": [SimpleNamespace(name=n, production_item="PC", docstatus=1, description="", qty=1, produced_qty=0,
                               material_transferred_for_manufacturing=1) for n in names],
                "Work Order Item": [SimpleNamespace(parent=n, item_code="GPU") for n in names],
                PRODUCT: [SimpleNamespace(item="GPU", sku="GPU-001")],
                "Stock Entry": [SimpleNamespace(name=n, work_order=n, purpose="Material Transfer for Manufacture")
                                for n in names],
                "Stock Entry Detail": [SimpleNamespace(parent=n, item_code="GPU", s_warehouse="Shelf",
                                       serial_and_batch_bundle=n, qty=1) for n in names],
                "Serial and Batch Entry": [SimpleNamespace(parent=n, serial_no="SN-"+n, batch_no=None, qty=1)
                                           for n in names],
            }
            self.get_all.reset_mock()
            self.get_all.side_effect = lambda doctype, *args, **kwargs: data[doctype]
            self.db.count.return_value = count
            result = list_orders(COMPANY_A, page_size=100)
            self.assertEqual(self.get_all.call_count, len(data))
            self.get_doc.assert_not_called()
            for order in result["orders"]:
                self.assertEqual(order["build"]["components"][0]["serials"], ["SN-" + order["work_order"]])
