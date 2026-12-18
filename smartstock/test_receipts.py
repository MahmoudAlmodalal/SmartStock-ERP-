"""ERP-002C integration tests. Run on a fixture site: bench run-tests --app smartstock."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.access import AccessError
from smartstock.fixture_data import (
    ADMINISTRATOR,
    APPROVED_RATE,
    BOTH_RECEIVER,
    COMPANY_A,
    ITEM_A,
    LOCATION_A1_A01,
    LOCATION_A1_B03,
    LOCATION_A2_A01,
    OWNER,
    PRODUCT_A,
    SINGLE_RECEIVER,
    VIEWER,
    WAREHOUSE_A1,
    WAREHOUSE_A2,
)
from smartstock.receipts import post_receipt, receipt_result
from smartstock.stock_reads import (
    list_balances,
    list_locations,
    list_movements,
)
from smartstock.test_invitations import acting_as
from smartstock.test_receiving import signed_in_as

RECEIPT = "SmartStock Receipt"
OP1 = "c0000000-0000-4000-8000-000000000001"
OP2 = "c0000000-0000-4000-8000-000000000002"
OP3 = "c0000000-0000-4000-8000-000000000003"
OP4 = "c0000000-0000-4000-8000-000000000004"


def receipt(
    op, location=LOCATION_A1_A01, warehouse=WAREHOUSE_A1, quantity="10", **extra
):
    return {
        "company_id": COMPANY_A,
        "product_id": PRODUCT_A,
        "warehouse_id": warehouse,
        "location_id": location,
        "operation_ref": op,
        "quantity": quantity,
        "expected_unit_code": "pcs",
        **extra,
    }


def denied_code(test, call):
    with test.assertRaises(AccessError) as caught:
        call()
    return caught.exception.code


class TestReceiptApi(IntegrationTestCase):
    def setUp(self):
        # Start every test from the seeded product state and no leftover receipts.
        frappe.db.rollback()
        frappe.db.delete(RECEIPT)
        frappe.db.set_value(
            "SmartStock Company Product",
            PRODUCT_A,
            {"approved_rate": APPROVED_RATE, "unit_code": "pcs", "active": 1},
        )
        frappe.db.commit()

    def tearDown(self):
        frappe.db.rollback()

    def test_two_locations_total_fifteen_with_the_approved_rate(self):
        with signed_in_as(BOTH_RECEIVER):
            status, first = post_receipt(receipt(OP1))
            self.assertEqual(status, 201)
            post_receipt(receipt(OP2, LOCATION_A1_B03, quantity="5"))
            balances = list_balances(COMPANY_A, product_id=PRODUCT_A)
            self.assertEqual(first["quantity"], "10")
            self._check_total_and_rate(balances)

    def _check_total_and_rate(self, balances):
        self.assertEqual(balances["balances"][0]["total_quantity"], "15")
        entry = frappe.db.get_value(
            "SmartStock Receipt", {"operation_ref": OP1}, "stock_entry"
        )
        rate = frappe.db.get_value(
            "Stock Entry Detail", {"parent": entry}, "basic_rate"
        )
        self.assertEqual(float(rate), 10.0)
        self.assertEqual(
            frappe.db.count(
                "SmartStock Receipt", {"operation_ref": ["in", [OP1, OP2]]}
            ),
            2,
        )

    def test_movement_receipt_attribution_uses_the_company_and_stock_entry(self):
        with signed_in_as(SINGLE_RECEIVER):
            status, posted = post_receipt(receipt(OP1, quantity="3"))
            self.assertEqual(status, 201)
            original = frappe.db.get_value(RECEIPT, {"company": COMPANY_A, "operation_ref": OP1}, "stock_entry")
            self.assertTrue(original)
            with patch.object(frappe, "get_all", wraps=frappe.get_all) as reads:
                result = list_movements(COMPANY_A, product_id=PRODUCT_A, location_id=LOCATION_A1_A01)
            scoped = [call.args[1] for call in reads.call_args_list if call.args and call.args[0] == RECEIPT]
            self.assertEqual(scoped, [{"company": COMPANY_A, "stock_entry": ["in", [original]]}])
            row = next(row for row in result["movements"] if row["movement_id"] == posted["movement_id"])
            self.assertEqual((row["type"], row["operation_ref"], row["actor"]), ("receipt", OP1, SINGLE_RECEIVER))

    def test_recorded_receipt_lookup_is_read_only_and_own_assigned_warehouse_only(self):
        with signed_in_as(SINGLE_RECEIVER):
            self.assertEqual(receipt_result(COMPANY_A, WAREHOUSE_A1, OP1), {"status": "unconfirmed"})
            status, posted = post_receipt(receipt(OP1, quantity="3"))
            self.assertEqual(status, 201)
            before = frappe.db.count("Stock Ledger Entry", {"item_code": ITEM_A})
            self.assertEqual(receipt_result(COMPANY_A, WAREHOUSE_A1, OP1), {"status": "recorded", "receipt": posted})
            with acting_as(BOTH_RECEIVER):
                self.assertEqual(receipt_result(COMPANY_A, WAREHOUSE_A1, OP1), {"status": "unconfirmed"})
            self.assertEqual(denied_code(self, lambda: receipt_result(COMPANY_A, WAREHOUSE_A2, OP1)), "permission_denied")
            with acting_as(VIEWER):
                self.assertEqual(denied_code(self, lambda: receipt_result(COMPANY_A, WAREHOUSE_A1, OP1)), "permission_denied")
            # Archiving does not revoke the original receipt acknowledgment.
            with acting_as(ADMINISTRATOR):
                from smartstock.catalog import update_product
                update_product({"company_id": COMPANY_A, "product_id": PRODUCT_A, "active": 0})
            self.assertEqual(receipt_result(COMPANY_A, WAREHOUSE_A1, OP1), {"status": "recorded", "receipt": posted})
            self.assertEqual(frappe.db.count("Stock Ledger Entry", {"item_code": ITEM_A}), before)
            self.assertEqual(frappe.db.count(RECEIPT, {"company": COMPANY_A}), 1)

    def test_missing_rate_writes_nothing(self):
        with signed_in_as(SINGLE_RECEIVER):
            frappe.db.set_value("SmartStock Company Product", PRODUCT_A, "approved_rate", 0)
            self.assertEqual(
                denied_code(self, lambda: post_receipt(receipt(OP3))),
                "receipt_rate_missing",
            )
        self.assertFalse(frappe.db.exists("SmartStock Receipt", {"operation_ref": OP3}))
        self.assertFalse(frappe.db.exists("Stock Entry Detail", {"item_code": ITEM_A}))

    def test_caller_rate_is_rejected(self):
        with signed_in_as(SINGLE_RECEIVER):
            self.assertEqual(
                denied_code(self, lambda: post_receipt(receipt(OP3, rate="1"))),
                "validation_error",
            )

    def test_replay_returns_the_saved_body_even_after_a_rate_change(self):
        with signed_in_as(SINGLE_RECEIVER):
            _, original = post_receipt(receipt(OP1))
            frappe.db.set_value(
                "SmartStock Company Product", PRODUCT_A, "approved_rate", 99
            )
            status, replay = post_receipt(receipt(OP1))
            self.assertEqual((status, replay), (200, original))
            self.assertEqual(
                frappe.db.count("SmartStock Receipt", {"operation_ref": OP1}), 1
            )

    def test_different_input_under_the_same_reference_conflicts(self):
        with signed_in_as(SINGLE_RECEIVER):
            post_receipt(receipt(OP1))
            self.assertEqual(
                denied_code(self, lambda: post_receipt(receipt(OP1, quantity="11"))),
                "idempotency_conflict",
            )

    def test_replay_after_revocation_is_denied(self):
        with signed_in_as(SINGLE_RECEIVER):
            post_receipt(receipt(OP1))
            frappe.db.set_value(
                "SmartStock Company Membership",
                {"company": COMPANY_A, "user": SINGLE_RECEIVER},
                "active",
                0,
            )
            self.assertEqual(
                denied_code(self, lambda: post_receipt(receipt(OP1))),
                "permission_denied",
            )

    def test_stale_unit_is_denied(self):
        with signed_in_as(SINGLE_RECEIVER):
            frappe.db.set_value("SmartStock Company Product", PRODUCT_A, "unit_code", "box")
            self.assertEqual(
                denied_code(self, lambda: post_receipt(receipt(OP1))), "unit_mismatch"
            )

    def test_unit_is_locked_after_the_first_movement(self):
        with signed_in_as(SINGLE_RECEIVER):
            post_receipt(receipt(OP1))
            product = frappe.get_doc("SmartStock Company Product", PRODUCT_A)
            product.unit_code = "box"
            with self.assertRaisesRegex(frappe.ValidationError, "cannot change"):
                product.save(ignore_permissions=True)

    def test_viewer_and_foreign_location_are_denied(self):
        with signed_in_as(VIEWER):
            self.assertEqual(
                denied_code(self, lambda: post_receipt(receipt(OP1))),
                "permission_denied",
            )
        with signed_in_as(SINGLE_RECEIVER):
            self.assertEqual(
                denied_code(
                    self,
                    lambda: post_receipt(receipt(OP1, LOCATION_A2_A01, WAREHOUSE_A1)),
                ),
                "location_not_found",
            )
            self.assertEqual(
                denied_code(
                    self,
                    lambda: post_receipt(receipt(OP1, LOCATION_A2_A01, WAREHOUSE_A2)),
                ),
                "permission_denied",
            )
        self.assertFalse(frappe.db.exists("SmartStock Receipt", {"operation_ref": OP1}))

    def test_restricted_warehouse_stock_is_hidden_from_every_read(self):
        with signed_in_as(BOTH_RECEIVER):
            post_receipt(receipt(OP4, LOCATION_A2_A01, WAREHOUSE_A2, quantity="7"))
        with signed_in_as(SINGLE_RECEIVER):
            locations = list_locations(COMPANY_A)
            ids = {row["location_id"] for row in locations["locations"]}
            self.assertNotIn(LOCATION_A2_A01, ids)
            self.assertEqual(locations["total"], len(ids))
            self.assertEqual(list_movements(COMPANY_A)["total"], 0)
            self.assertEqual(list_balances(COMPANY_A)["balances"], [])
            self.assertEqual(
                denied_code(self, lambda: list_locations(COMPANY_A, WAREHOUSE_A2)),
                "permission_denied",
            )
        with signed_in_as(OWNER):
            self.assertEqual(list_movements(COMPANY_A)["total"], 0)
