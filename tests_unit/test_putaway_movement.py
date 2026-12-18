import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import putaway_movement as movement
from smartstock.access import AccessError
from smartstock.putaway_route import PutAwayRoute


class TestPutAwayMovement(unittest.TestCase):
    def setUp(self):
        self.route = PutAwayRoute(Row(erpnext_company="Native A", product=Row(erpnext_item="ITEM-A")), "hold", "id", "shelf")
        self.header = Row(name="v1", docstatus=1, stock_entry_type="Material Transfer", purpose="Material Transfer")
        self.line = Row(name="line-1", item_code="ITEM-A", s_warehouse="hold", t_warehouse="shelf",
                        qty=2, transfer_qty=2, conversion_factor=1)
        common = {"company": "Native A", "voucher_detail_no": "line-1", "item_code": "ITEM-A"}
        self.minus = Row(**common, warehouse="hold", actual_qty=-2)
        self.plus = Row(**common, warehouse="shelf", actual_qty=2)
        self.lines = [self.line]
        self.movements = [self.plus, self.minus]
        self.db = Mock()
        self.db.get_value.return_value = self.header
        for shim in (
            patch.object(movement.frappe, "db", self.db, create=True),
            patch.object(movement.frappe, "get_all", side_effect=self.get_rows, create=True),
        ):
            shim.start()
            self.addCleanup(shim.stop)

    def get_rows(self, kind, filters, _fields):
        expected = {
            "Stock Entry Detail": {"parent": "v1", "parenttype": "Stock Entry", "parentfield": "items"},
            "Stock Ledger Entry": {"voucher_no": "v1", "voucher_type": "Stock Entry", "is_cancelled": 0},
        }
        self.assertEqual(filters, expected[kind])
        return self.lines if kind == "Stock Entry Detail" else self.movements

    def verify(self, quantity=2):
        return movement.verified_putaway_movement(self.route, "v1", quantity)

    def refuse(self, quantity=2):
        with self.assertRaises(AccessError) as refused:
            self.verify(quantity)
        self.assertEqual(refused.exception.code, "putaway_movement_unverified")

    def test_exact_out_and_in_entries_recover_the_original_voucher_without_a_write(self):
        self.assertEqual(self.verify(), movement.PutAwayMovement("v1", "line-1", 2))
        self.db.get_value.assert_called_once_with("Stock Entry", {"name": "v1", "company": "Native A"},
                                                   ["name", "docstatus", "stock_entry_type", "purpose"], as_dict=True)
        self.db.set_value.assert_not_called()
        self.db.commit.assert_not_called()

    def test_locked_recovery_uses_current_reads_for_header_detail_and_ledger(self):
        query = Mock()
        query.run.side_effect = [self.lines, self.movements]
        qb = Row(get_query=Mock(return_value=query))
        with patch.object(movement.frappe, "qb", qb, create=True):
            self.assertEqual(
                movement.verified_putaway_movement(self.route, "v1", 2, for_update=True),
                movement.PutAwayMovement("v1", "line-1", 2),
            )
        self.db.get_value.assert_called_once_with(
            "Stock Entry", {"name": "v1", "company": "Native A"},
            ["name", "docstatus", "stock_entry_type", "purpose"], as_dict=True, for_update=True,
        )
        reads = qb.get_query.call_args_list
        self.assertEqual([call.args[0] for call in reads], ["Stock Entry Detail", "Stock Ledger Entry"])
        self.assertEqual(reads[0].kwargs["filters"], {"parent": "v1", "parenttype": "Stock Entry", "parentfield": "items"})
        self.assertEqual(reads[1].kwargs["filters"], {"voucher_no": "v1", "voucher_type": "Stock Entry", "is_cancelled": 0})
        self.assertTrue(all(call.kwargs["for_update"] for call in reads))
        self.assertTrue(all(call.kwargs == {"as_dict": True} for call in query.run.call_args_list))
        movement.frappe.get_all.assert_not_called()
        self.db.commit.assert_not_called()

    def test_draft_cancelled_or_nontransfer_headers_are_rejected(self):
        for key, value in (("docstatus", 0), ("docstatus", 2), ("purpose", "Material Issue"), ("name", "another")):
            self.db.get_value.return_value = Row(**{**vars(self.header), key: value})
            with self.subTest(key=key, value=value):
                self.refuse()

    def test_missing_or_additional_rows_or_changed_detail_are_rejected(self):
        for rows in ([], [self.line, self.line]):
            self.lines = rows
            self.refuse()
        for key, value in (("t_warehouse", "wrong"), ("item_code", "OTHER"), ("transfer_qty", 3), ("conversion_factor", 2)):
            self.lines = [Row(**{**vars(self.line), key: value})]
            with self.subTest(key=key):
                self.refuse()

    def test_wrong_company_child_or_stock_sign_does_not_count_as_the_transfer(self):
        for rows in ([], [self.minus], [self.plus, self.minus, self.plus]):
            self.movements = rows
            self.refuse()
        for key, value in (("company", "Native B"), ("voucher_detail_no", "side-line"), ("actual_qty", -2), ("actual_qty", "NaN")):
            self.movements = [self.minus, Row(**{**vars(self.plus), key: value})]
            with self.subTest(key=key, value=value):
                self.refuse()

    def test_requested_quantity_must_be_the_original_positive_whole_quantity(self):
        for quantity in (True, 0, 1, 2.5, 3):
            with self.subTest(quantity=quantity):
                self.refuse(quantity)
