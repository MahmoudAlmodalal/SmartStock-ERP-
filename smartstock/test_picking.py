"""Picking tests. Run on a fixture site: bench run-tests --app smartstock."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from smartstock import shipments
from smartstock.access import get_context
from smartstock.fixture_data import (
    ADMINISTRATOR,
    BOTH_RECEIVER,
    COMPANY_A,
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
from smartstock.orders import cancel_order, confirm_order, import_orders, list_orders
from smartstock.picking import (
    FULFILLMENT_REHEARSAL_PROFILE,
    STAGING_NAME,
    _fulfillment_rehearsal_enabled,
    _order_line_quantity_evidence,
    confirm_pick,
    confirm_return,
    dispatch_order,
    get_pick_list,
    order_fulfillment_rehearsal,
    print_delivery_note,
    print_pick_list,
    shipment_options,
)
from smartstock.stock_reads import list_balances
from smartstock.test_invitations import acting_as
from smartstock.test_orders import ADDRESS_HEADER, balance, code, put_stock, run
from smartstock.test_receiving import signed_in_as


def staging_bin():
    item = frappe.db.get_value("SmartStock Company Product", PRODUCT_A, "item")
    shelf = frappe.db.get_value("SmartStock Location", LOCATION_A1_A01, "erpnext_warehouse")
    abbr = frappe.db.get_value("Company", frappe.db.get_value("Warehouse", shelf, "company"), "abbr")
    row = frappe.db.get_value("Bin", {"warehouse": f"{STAGING_NAME} - {abbr}", "item_code": item}, ["actual_qty", "reserved_stock"], as_dict=True)
    return (int(row.actual_qty), int(row.reserved_stock or 0)) if row else (0, 0)


def reserved_orders(*rows):
    frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)
    put_stock(5)
    run(*rows)
    ids = [o["order_id"] for o in list_orders(COMPANY_A)["orders"]]
    for order in ids:
        confirm_order({"company_id": COMPANY_A, "order_id": order})
    return ids


class TestPicking(IntegrationTestCase):
    def test_pick_one_of_five_leaves_four_on_the_shelf_and_one_staged(self):
        with signed_in_as(ADMINISTRATOR):
            (order,) = reserved_orders("P-1\ti1\t2026-12-01\tRAM-001\t1")
            self.assertEqual(balance(), ("5", "1", "4"))
            selection = get_pick_list(COMPANY_A, order)
            self.assertEqual((selection["company_id"], selection["order_id"]), (COMPANY_A, order))
            lines = selection["lines"]
            self.assertEqual([(l["sku"], l["location_code"], l["quantity"]) for l in lines], [("RAM-001", "A-01", 1)])
            before = frappe.db.count("Stock Entry")
            result = confirm_pick({"company_id": COMPANY_A, "order_id": order})
            self.assertEqual(result["status"], "picked")
            self.assertEqual(balance(), ("4", "0", "4"))
            self.assertEqual(staging_bin(), (1, 1))
            row = list_balances(COMPANY_A, PRODUCT_A)["balances"][0]
            self.assertEqual(row["staged_quantity"], "1")
            self.assertEqual(frappe.db.count("Stock Entry"), before + 1)
            again = confirm_pick({"company_id": COMPANY_A, "order_id": order})
            self.assertEqual(again, result)
            self.assertEqual(frappe.db.count("Stock Entry"), before + 1)
            self.assertEqual(staging_bin(), (1, 1))
            self.assertEqual(get_pick_list(COMPANY_A, order)["lines"], result["lines"])
            self.assertEqual(cancel_order({"company_id": COMPANY_A, "order_id": order})["status"], "return_pending")

    def test_repeated_sku_on_one_shelf_can_be_picked_by_distinct_reservations(self):
        with signed_in_as(ADMINISTRATOR):
            (order,) = reserved_orders("P-DUP\ti1\t2026-12-01\tRAM-001\t2", "P-DUP\ti2\t2026-12-01\tRAM-001\t3")
            base = {"company_id": COMPANY_A, "order_id": order}
            first, second = sorted(get_pick_list(COMPANY_A, order)["lines"], key=lambda line: line["quantity"])
            keys = ("location_id", "sku", "reservation_id")
            self.assertEqual((first["location_id"], second["location_id"]), (LOCATION_A1_A01, LOCATION_A1_A01))
            self.assertNotEqual(first["reservation_id"], second["reservation_id"])
            legacy = {"location_id": LOCATION_A1_A01, "sku": "RAM-001", "quantity": 1}
            self.assertEqual(code(self, lambda: confirm_pick({**base, "picked": [legacy]})), "validation_error")
            self.assertEqual(staging_bin(), (0, 0))
            draft = [{**{key: line[key] for key in keys}, "quantity": qty} for line, qty in ((first, 1), (second, 3))]
            result = confirm_pick({**base, "picked": draft})
            self.assertEqual(result["status"], "picking")
            self.assertEqual(staging_bin(), (4, 4))
            (remaining,) = get_pick_list(COMPANY_A, order)["lines"]
            self.assertEqual(remaining["quantity"], 1)
            self.assertNotEqual(remaining["reservation_id"], first["reservation_id"])
            # The operator who did not receive the first acknowledgement can
            # still have this earlier reservation in another tab. Replaying just
            # that old line must not select the remaining same-SKU/shelf line.
            entries = frappe.db.count("Stock Entry")
            self.assertEqual(code(self, lambda: confirm_pick({**base, "picked": [draft[0]]})), "pick_reservation_changed")
            self.assertEqual(frappe.db.count("Stock Entry"), entries)
            self.assertEqual(staging_bin(), (4, 4))
            self.assertEqual(get_pick_list(COMPANY_A, order)["lines"], [remaining])
            self.assertEqual(confirm_pick({**base, "picked": [{**{key: remaining[key] for key in keys}, "quantity": 1}]})["status"], "picked")
            self.assertEqual(staging_bin(), (5, 5))

    def test_an_unreserved_order_cannot_be_picked(self):
        with signed_in_as(ADMINISTRATOR):
            frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)
            run("P-2\ti1\t2026-12-01\tRAM-001\t1")
            order = list_orders(COMPANY_A)["orders"][0]["order_id"]
            self.assertEqual(code(self, lambda: confirm_pick({"company_id": COMPANY_A, "order_id": order})), "order_state")
            self.assertEqual(code(self, lambda: get_pick_list(COMPANY_A, order)), "order_state")

    def test_other_roles_cannot_pick(self):
        for actor in (OWNER, VIEWER, SINGLE_RECEIVER):
            with signed_in_as(actor):
                self.assertEqual(code(self, lambda: confirm_pick({"company_id": COMPANY_A, "order_id": LOCATION_A1_A01})), "permission_denied")
                self.assertEqual(code(self, lambda: get_pick_list(COMPANY_A, LOCATION_A1_A01)), "permission_denied")

    def test_assigned_employee_fixture_preview_is_read_only_and_rechecks_assignment(self):
        from smartstock.access import get_context
        from smartstock.assigned_pick_preview import FLAG, preview
        from smartstock.test_invitations import acting_as

        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, {FLAG: 0}):
            (order,) = reserved_orders("FLOOR-PREVIEW\ti1\t2026-12-01\tRAM-001\t1")
            before = (balance(), frappe.db.count("Stock Entry"), frappe.db.count("Delivery Note"))
            request = {"company_id": COMPANY_A, "order_id": order}
            with acting_as(SINGLE_RECEIVER):
                self.assertNotIn("assigned_pick_preview", get_context(COMPANY_A))
                self.assertEqual(code(self, lambda: preview(COMPANY_A, order)), "permission_denied")
            with patch.dict(frappe.conf, {FLAG: 1}):
                with acting_as(SINGLE_RECEIVER):
                    self.assertTrue(get_context(COMPANY_A)["assigned_pick_preview"])
                    self.assertEqual(preview(COMPANY_A, order), {"order_id": order, "lines": [
                        {"sku": "RAM-001", "shelf": "A-01", "quantity": 1},
                    ]})
                    self.assertEqual(code(self, lambda: confirm_pick(request)), "permission_denied")
                    self.assertEqual(code(self, lambda: dispatch_order(request)), "permission_denied")
                    frappe.db.set_value("SmartStock Order", order, "marketplace_hold", "fixture hold")
                    self.assertEqual(code(self, lambda: preview(COMPANY_A, order)), "not_found")
                    frappe.db.set_value("SmartStock Order", order, "marketplace_hold", "")
                with acting_as(VIEWER):
                    self.assertNotIn("assigned_pick_preview", get_context(COMPANY_A))
                    self.assertEqual(code(self, lambda: preview(COMPANY_A, order)), "permission_denied")
                membership = frappe.db.get_value("SmartStock Company Membership", {"company": COMPANY_A,
                                                                                 "user": SINGLE_RECEIVER}, "name")
                frappe.db.delete("SmartStock Warehouse Assignment", {"membership": membership})
                with acting_as(SINGLE_RECEIVER):
                    self.assertEqual(code(self, lambda: preview(COMPANY_A, order)), "not_found")
            self.assertEqual(before, (balance(), frappe.db.count("Stock Entry"), frappe.db.count("Delivery Note")))

    def test_fixture_pick_reference_can_be_typed_but_does_not_grant_access(self):
        from smartstock.access import get_context
        from smartstock.assigned_pick_preview import FLAG
        from smartstock.assigned_pick_reference import _key, _normalize, issue, read
        from smartstock.test_invitations import acting_as

        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, {FLAG: 1}):
            self.assertTrue(get_context(COMPANY_A)["assigned_pick_reference_issuance"])
            with patch.dict(frappe.conf, {FLAG: 0}):
                self.assertNotIn("assigned_pick_reference_issuance", get_context(COMPANY_A))
            (order,) = reserved_orders("FLOOR-REFERENCE\ti1\t2026-12-01\tRAM-001\t1")
            before = (balance(), frappe.db.count("Stock Entry"), frappe.db.count("Delivery Note"))
            data = issue({"company_id": COMPANY_A, "order_id": order})
            reference = data["reference"]
            try:
                with acting_as(SINGLE_RECEIVER):
                    self.assertNotIn("assigned_pick_reference_issuance", get_context(COMPANY_A))
                    expected = {"reference": reference, "lines": [{"sku": "RAM-001", "shelf": "A-01", "quantity": 1}]}
                    self.assertEqual(read(COMPANY_A, reference), expected)
                    self.assertEqual(read(COMPANY_A, reference.lower().replace("-", "")), expected)
                    self.assertEqual(code(self, lambda: issue({"company_id": COMPANY_A, "order_id": order})), "permission_denied")
                with acting_as(VIEWER):
                    self.assertNotIn("assigned_pick_reference_issuance", get_context(COMPANY_A))
                    self.assertEqual(code(self, lambda: read(COMPANY_A, reference)), "permission_denied")
                membership = frappe.db.get_value("SmartStock Company Membership", {"company": COMPANY_A,
                                                                                 "user": SINGLE_RECEIVER}, "name")
                frappe.db.delete("SmartStock Warehouse Assignment", {"membership": membership})
                with acting_as(SINGLE_RECEIVER):
                    self.assertEqual(code(self, lambda: read(COMPANY_A, reference)), "not_found")
                self.assertEqual(before, (balance(), frappe.db.count("Stock Entry"), frappe.db.count("Delivery Note")))
            finally:
                frappe.cache.delete_value(_key(COMPANY_A, _normalize(reference)))

    def test_fixture_phone_preview_accepts_two_shelves_in_one_warehouse(self):
        from smartstock.assigned_pick_preview import FLAG, preview
        from smartstock.test_invitations import acting_as

        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, {FLAG: 1}):
            frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)
            put_stock(1)
            put_stock(1, LOCATION_A1_B03)
            run("FLOOR-SAME-PARENT\ti1\t2026-12-01\tRAM-001\t2")
            order = next(row["order_id"] for row in list_orders(COMPANY_A)["orders"]
                         if row["external_order_id"] == "FLOOR-SAME-PARENT")
            self.assertEqual(confirm_order({"company_id": COMPANY_A, "order_id": order})["status"], "confirmed")
            with acting_as(SINGLE_RECEIVER):
                expected = [{"sku": "RAM-001", "shelf": shelf, "quantity": 1} for shelf in ("A-01", "B-03")]
                received = preview(COMPANY_A, order)
                self.assertEqual(received["order_id"], order)
                self.assertCountEqual(received["lines"], expected)

    def test_fixture_phone_preview_does_not_mix_parent_warehouses(self):
        from smartstock.assigned_pick_preview import FLAG, preview
        from smartstock.assigned_pick_reference import _key, _normalize, issue, read
        from smartstock.test_invitations import acting_as

        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, {FLAG: 1}):
            frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)
            put_stock(1)
            put_stock(1, LOCATION_A2_A01)
            run("FLOOR-MIXED-PARENT\ti1\t2026-12-01\tRAM-001\t2")
            order = next(row["order_id"] for row in list_orders(COMPANY_A)["orders"]
                         if row["external_order_id"] == "FLOOR-MIXED-PARENT")
            base = {"company_id": COMPANY_A, "order_id": order}
            self.assertEqual(confirm_order(base)["status"], "confirmed")
            lines = get_pick_list(COMPANY_A, order)["lines"]
            expected = {(LOCATION_A1_A01, "A-01", "RAM-001", 1), (LOCATION_A2_A01, "A-01", "RAM-001", 1)}

            def allocations():
                return {(line["location_id"], line["location_code"], line["sku"], line["quantity"])
                        for line in get_pick_list(COMPANY_A, order)["lines"]}

            def balances_and_documents():
                return (balance(), balance(LOCATION_A2_A01), staging_bin(),
                        *(frappe.db.count(dt) for dt in ("Stock Entry", "Delivery Note", "Stock Reservation Entry")))

            self.assertEqual(len(lines), 2)
            self.assertEqual(allocations(), expected)
            membership = frappe.db.get_value("SmartStock Company Membership",
                                             {"company": COMPANY_A, "user": BOTH_RECEIVER, "active": 1}, "name")
            assigned = set(frappe.get_all("SmartStock Warehouse Assignment", {"membership": membership}, pluck="warehouse"))
            self.assertTrue({WAREHOUSE_A1, WAREHOUSE_A2} <= assigned)
            before = balances_and_documents()
            reference = issue(base)["reference"]
            try:
                with acting_as(BOTH_RECEIVER):
                    self.assertEqual(code(self, lambda: preview(COMPANY_A, order)), "not_found")
                    self.assertEqual(code(self, lambda: read(COMPANY_A, reference)), "not_found")
                self.assertEqual(balances_and_documents(), before)
                self.assertEqual(allocations(), expected)
                self.assertEqual(frappe.db.get_value("SmartStock Order", order, "status"), "confirmed")
            finally:
                frappe.cache.delete_value(_key(COMPANY_A, _normalize(reference)))

    def test_fixture_expired_pick_code_requires_a_fresh_scoped_reference(self):
        from smartstock.access import AccessError
        from smartstock.assigned_pick_preview import FLAG
        from smartstock.assigned_pick_reference import TTL_SECONDS, _key, _normalize, issue, read
        from smartstock.test_invitations import acting_as

        def rejected(action):
            with self.assertRaises(AccessError) as denied:
                action()
            error = denied.exception
            return error.code, error.status, str(error)

        with (
            signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, {FLAG: 1}),
            patch("smartstock.assigned_pick_reference.time") as clock,
        ):
            (order,) = reserved_orders("FLOOR-EXPIRED\ti1\t2026-12-01\tRAM-001\t1")
            run("FLOOR-NOT-RESERVED\ti1\t2026-12-01\tRAM-001\t1")
            draft = next(o["order_id"] for o in list_orders(COMPANY_A)["orders"]
                         if o["external_order_id"] == "FLOOR-NOT-RESERVED")
            body = {"company_id": COMPANY_A, "order_id": order}

            def snapshot():
                return (balance(), frappe.db.count("Stock Entry"), frappe.db.count("Delivery Note"),
                        frappe.db.get_value("SmartStock Order", order, "status"))

            before = snapshot()
            clock.time.return_value = 1000
            issued = issue(body)
            old, replacement = issued["reference"], None
            try:
                self.assertEqual(issued["expires_in"], TTL_SECONDS)
                with acting_as(SINGLE_RECEIVER):
                    self.assertEqual(read(COMPANY_A, old)["lines"], [{"sku": "RAM-001", "shelf": "A-01", "quantity": 1}])
                    clock.time.return_value += TTL_SECONDS
                    expired = rejected(lambda: read(COMPANY_A, old))
                    self.assertEqual(expired[:2], ("not_found", 404))
                    unissued = ("B" if old[0] == "A" else "A") + old[1:]
                    self.assertEqual(expired, rejected(lambda: read(COMPANY_A, unissued)))
                self.assertEqual(rejected(lambda: issue({**body, "order_id": draft}))[:2], ("not_found", 404))
                replacement = issue(body)["reference"]
                self.assertNotEqual(replacement, old)
                with acting_as(SINGLE_RECEIVER):
                    self.assertEqual(expired, rejected(lambda: read(COMPANY_A, old)))
                    self.assertEqual(read(COMPANY_A, replacement), {"reference": replacement,
                        "lines": [{"sku": "RAM-001", "shelf": "A-01", "quantity": 1}]})
                membership = frappe.db.get_value("SmartStock Company Membership", {"company": COMPANY_A,
                                                                                   "user": SINGLE_RECEIVER}, "name")
                frappe.db.delete("SmartStock Warehouse Assignment", {"membership": membership})
                with acting_as(SINGLE_RECEIVER):
                    self.assertEqual(expired, rejected(lambda: read(COMPANY_A, replacement)))
                self.assertEqual(before, snapshot())
            finally:
                for reference in filter(None, (old, replacement)):
                    frappe.cache.delete_value(_key(COMPANY_A, _normalize(reference)))

    def test_dispatch_takes_the_staged_piece_out_and_a_repeat_changes_nothing(self):
        with signed_in_as(ADMINISTRATOR), patch.dict(frappe.conf, {"smartstock_require_assembly_inspection": {COMPANY_A: True}}):
            (order,) = reserved_orders("D-1\ti1\t2026-12-01\tRAM-001\t1")
            self.assertEqual(code(self, lambda: dispatch_order({"company_id": COMPANY_A, "order_id": order})), "order_state")
            confirm_pick({"company_id": COMPANY_A, "order_id": order})
            result = dispatch_order({"company_id": COMPANY_A, "order_id": order})
            self.assertEqual(result["status"], "dispatched")
            self.assertEqual(frappe.db.get_value("Delivery Note", result["delivery_note"], "docstatus"), 1)
            self.assertEqual(balance(), ("4", "0", "4"))
            self.assertEqual(staging_bin(), (0, 0))
            notes = frappe.db.count("Delivery Note")
            self.assertEqual(dispatch_order({"company_id": COMPANY_A, "order_id": order}), result)
            self.assertEqual(frappe.db.count("Delivery Note"), notes)
            self.assertEqual(staging_bin(), (0, 0))
            self.assertEqual(code(self, lambda: cancel_order({"company_id": COMPANY_A, "order_id": order})), "order_state")

    def test_cancel_after_pick_keeps_the_piece_unavailable_until_the_return_is_confirmed(self):
        with signed_in_as(ADMINISTRATOR):
            second, first = reserved_orders("R-1\ti1\t2026-12-01\tRAM-001\t1", "R-2\ti1\t2026-12-01\tRAM-001\t2")
            confirm_pick({"company_id": COMPANY_A, "order_id": first})
            self.assertEqual(balance(), ("4", "2", "2"))
            self.assertEqual(cancel_order({"company_id": COMPANY_A, "order_id": first})["status"], "return_pending")
            self.assertEqual(cancel_order({"company_id": COMPANY_A, "order_id": first})["status"], "return_pending")
            self.assertEqual(staging_bin(), (1, 1))
            self.assertEqual(balance(), ("4", "2", "2"))
            self.assertEqual(code(self, lambda: dispatch_order({"company_id": COMPANY_A, "order_id": first})), "order_state")
            result = confirm_return({"company_id": COMPANY_A, "order_id": first})
            self.assertEqual(result["status"], "cancelled")
            self.assertEqual(staging_bin(), (0, 0))
            self.assertEqual(balance(), ("5", "2", "3"))
            entries = frappe.db.count("Stock Entry")
            self.assertEqual(confirm_return({"company_id": COMPANY_A, "order_id": first})["status"], "cancelled")
            self.assertEqual(frappe.db.count("Stock Entry"), entries)
            self.assertEqual(code(self, lambda: confirm_return({"company_id": COMPANY_A, "order_id": second})), "order_state")

    def test_printouts_have_no_stock_effect_and_the_lieferschein_hides_shelves(self):
        with signed_in_as(ADMINISTRATOR):
            (order,) = reserved_orders("L-1\ti1\t2026-12-01\tRAM-001\t1")
            ref = {"company_id": COMPANY_A, "order_id": order}
            self.assertEqual(code(self, lambda: print_delivery_note(COMPANY_A, order)), "order_state")
            confirm_pick(ref)
            counts = lambda: (frappe.db.count("Stock Entry"), frappe.db.count("Delivery Note"), frappe.db.count("Stock Reservation Entry"), balance(), staging_bin())
            before = counts()
            pick_document = print_pick_list(COMPANY_A, order)
            self.assertEqual(pick_document["scope"], {"company_id": COMPANY_A, "order_id": order, "locale": "de"})
            internal = pick_document["html"]
            self.assertIn("Kommissionierliste", internal)
            self.assertIn("A-01", internal)
            self.assertEqual(counts(), before)
            dispatch_order(ref)
            before = counts()
            letter = print_delivery_note(COMPANY_A, order)["html"]
            self.assertIn("Lieferschein", letter)
            self.assertIn("RAM-001", letter)
            self.assertNotIn("A-01", letter)
            self.assertNotIn("Receiving", letter)
            self.assertIn("A-01", print_pick_list(COMPANY_A, order)["html"])
            self.assertEqual(print_delivery_note(COMPANY_A, order)["html"], letter)
            self.assertEqual(counts(), before)

    def test_the_delivery_note_and_its_print_show_the_recipient(self):
        with signed_in_as(ADMINISTRATOR):
            frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)
            put_stock(1)
            row = "L-2\ti1\t2026-12-01\tRAM-001\t1\tMax Mustermann\tHauptstr. 1\t\t\tBerlin\tBerlin\t10115\tDE"
            import_orders({"company_id": COMPANY_A, "seller_account": "Seller A", "marketplace": "DE", "file_text": f"{ADDRESS_HEADER}\n{row}"})
            order = list_orders(COMPANY_A)["orders"][0]["order_id"]
            ref = {"company_id": COMPANY_A, "order_id": order}
            confirm_order(ref)
            confirm_pick(ref)
            note = dispatch_order(ref)["delivery_note"]
            carried = frappe.db.get_value("Delivery Note", note, "shipping_address")
            self.assertIn("Max Mustermann", carried)
            self.assertIn("Hauptstr. 1", carried)
            self.assertIn("10115 Berlin", carried)
            letter = print_delivery_note(COMPANY_A, order)["html"]
            self.assertIn("Lieferadresse", letter)
            self.assertIn("Max Mustermann", letter)
            self.assertIn("Hauptstr. 1", letter)
            self.assertIn("10115 Berlin", letter)
            self.assertNotIn("A-01", letter)

    def test_shipping_refuses_inconsistent_staging_before_aggregating_or_posting(self):
        with signed_in_as(ADMINISTRATOR):
            (order,) = reserved_orders("STAGE-CHECK\ti1\t2026-12-01\tRAM-001\t3")
            scope = {"company_id": COMPANY_A, "order_id": order}
            self.assertEqual(confirm_pick(scope)["status"], "picked")
            item = frappe.db.get_value("SmartStock Company Product", PRODUCT_A, "item")
            request = {**scope, "operation_reference": "a31eead9-a89d-4f43-9d70-ed588794b9ed",
                       "lines": [{"item_code": item, "quantity": 1}]}
            staged = frappe._dict(item_code=item, voucher_detail_no="original-line", reserved_qty=3, delivered_qty=0)
            inconsistent = frappe._dict(item_code=item, voucher_detail_no="original-line", reserved_qty=1, delivered_qty=2)
            before = (staging_bin(), balance(), frappe.db.count("Delivery Note"), frappe.db.count("Stock Entry"))
            with patch.object(shipments, "open_reservations", return_value=[staged, inconsistent]):
                self.assertEqual(code(self, lambda: shipment_options(COMPANY_A, order)), "reservation_failed")
                self.assertEqual(code(self, lambda: dispatch_order(request)), "reservation_failed")
            self.assertEqual((staging_bin(), balance(), frappe.db.count("Delivery Note"), frappe.db.count("Stock Entry")), before)
            self.assertEqual(shipment_options(COMPANY_A, order)["lines"][0]["quantity"], 3)

    def test_open_staging_quantities_validate_each_row_before_summing(self):
        row = lambda reserved=3, delivered=0, detail="line": frappe._dict(
            reserved_qty=reserved, delivered_qty=delivered, voucher_detail_no=detail)
        self.assertEqual(dict(shipments.pending([row(3, 1), row(2, None), row(1, 1, "closed")], "voucher_detail_no")),
                         {"line": 4})
        self.assertEqual(dict(shipments.pending([row(3, 3)], "voucher_detail_no")), {})
        for invalid in (row(1, 2), row(1, -1), row("NaN", 0), row(3, "Infinity"), row("bad", 0), row(3, 1, None)):
            with self.subTest(invalid=invalid):
                self.assertEqual(code(self, lambda: shipments.pending([row(), invalid], "voucher_detail_no")),
                                 "reservation_failed")

    def test_fulfillment_line_evidence_keeps_same_sku_lines_and_open_quantities_distinct(self):
        item = "SYNTH-ITEM"
        order = [frappe._dict(name="line-a", item_code=item, stock_qty=5, conversion_factor=1),
                 frappe._dict(name="line-b", item_code=item, stock_qty=1, conversion_factor=1)]
        shelf = [frappe._dict(name="shelf-a", voucher_detail_no="line-a", item_code=item,
                              reserved_qty=1, delivered_qty=0),
                 frappe._dict(name="shelf-b", voucher_detail_no="line-b", item_code=item,
                              reserved_qty=1, delivered_qty=0)]
        staged = [frappe._dict(name="stage-a", voucher_detail_no="line-a", item_code=item,
                               reserved_qty=3, delivered_qty=2)]
        shipped = [frappe._dict(name="out-a", parent="DN-1", so_detail="line-a", item_code=item,
                                stock_qty=2, conversion_factor=1)]
        self.assertEqual(shipments.line_quantity_evidence(order, shelf, staged, shipped, ["DN-1"]), {
            "line-a": {"item_code": item, "ordered": 5, "shelf_reserved": 1,
                       "staged": 1, "shipped": 2, "unclassified": 1},
            "line-b": {"item_code": item, "ordered": 1, "shelf_reserved": 1,
                       "staged": 0, "shipped": 0, "unclassified": 0},
        })
        for bad_shelf, bad_outbound, notes in [
            (shelf + [staged[0]], shipped, ["DN-1"]),
            (shelf, shipped * 2, ["DN-1"]),
            (shelf, shipped, ["OTHER-NOTE"]),
            (shelf, shipped, ["DN-1", "DN-1"]),
            (shelf, [frappe._dict(shipped[0], so_detail="line-b")], ["DN-1"]),
            (shelf, [frappe._dict(shipped[0], stock_qty=4)], ["DN-1"]),
        ]:
            with self.subTest(notes=notes, outbound=bad_outbound):
                self.assertEqual(code(self, lambda: shipments.line_quantity_evidence(
                    order, bad_shelf, staged, bad_outbound, notes)), "order_state")

    def test_ss08_current_shortage_and_partial_handoff_boundaries(self):
        """Characterize the current policy, not the future 5/4/3/2 acceptance."""
        with signed_in_as(ADMINISTRATOR):
            frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)
            put_stock(4)
            run("SS08-SHORT\ti1\t2026-12-01\tRAM-001\t5")
            ids = lambda: {row["external_order_id"]: row["order_id"] for row in list_orders(COMPANY_A)["orders"]}
            scope = {"company_id": COMPANY_A, "order_id": ids()["SS08-SHORT"]}
            counts = lambda: tuple(frappe.db.count(dt) for dt in
                                   ("Sales Order", "Stock Reservation Entry", "Stock Entry", "Delivery Note"))
            before = counts()
            short = confirm_order(scope)
            self.assertEqual((short["status"], short["shortages"][0]["missing"]), ("shortage", 1))
            self.assertEqual(counts(), before)
            self.assertEqual(balance(), ("4", "0", "4"))
            self.assertEqual(staging_bin(), (0, 0))

            run("SS08-CONTROL\ti1\t2026-12-01\tRAM-001\t4")
            control = {"company_id": COMPANY_A, "order_id": ids()["SS08-CONTROL"]}
            self.assertEqual(confirm_order(control)["status"], "confirmed")
            self.assertEqual(balance(), ("4", "4", "0"))
            (reservation,) = get_pick_list(COMPANY_A, control["order_id"])["lines"]
            pick = {key: reservation[key] for key in ("reservation_id", "location_id", "sku")}
            self.assertEqual(confirm_pick({**control, "picked": [{**pick, "quantity": 3}]})["status"], "picking")
            self.assertEqual(balance(), ("1", "1", "0"))
            self.assertEqual(staging_bin(), (3, 3))
            before_evidence = counts()
            open_evidence = _order_line_quantity_evidence(COMPANY_A, control["order_id"])
            self.assertEqual((open_evidence["company_id"], open_evidence["order_id"]), (COMPANY_A, control["order_id"]))
            (open_line,) = open_evidence["lines"].values()
            self.assertEqual(tuple(open_line[key] for key in ("ordered", "shelf_reserved", "staged", "shipped", "unclassified")),
                             (4, 1, 3, 0, 0))
            self.assertEqual(counts(), before_evidence)

            item = frappe.db.get_value("SmartStock Company Product", PRODUCT_A, "item")
            handoff = {**control, "operation_reference": "badb9425-9ad9-42b3-8424-f305c3702473",
                       "lines": [{"item_code": item, "quantity": 2}]}
            before = counts()
            self.assertEqual(code(self, lambda: dispatch_order(handoff)), "order_state")
            self.assertEqual(counts(), before)
            unchanged = get_pick_list(COMPANY_A, control["order_id"])
            self.assertEqual([line["quantity"] for line in unchanged["lines"]], [1])
            self.assertEqual([line["quantity"] for line in unchanged["picked"]], [3])
            self.assertEqual(balance(), ("1", "1", "0"))
            self.assertEqual(staging_bin(), (3, 3))

            # The current path only allows the two-unit handoff once all four
            # have been staged. It cannot cancel just the remaining two.
            self.assertEqual(confirm_pick(control)["status"], "picked")
            self.assertEqual(staging_bin(), (4, 4))
            before_notes = frappe.db.count("Delivery Note")
            posted = dispatch_order(handoff)
            self.assertEqual(posted["status"], "partially_dispatched")
            self.assertEqual(frappe.db.count("Delivery Note"), before_notes + 1)
            note = frappe.get_doc("Delivery Note", posted["delivery_note"])
            self.assertEqual(note.docstatus, 1)
            self.assertEqual([(line.item_code, int(line.stock_qty)) for line in note.items], [(item, 2)])
            self.assertEqual(staging_bin(), (2, 2))
            before = counts()
            self.assertEqual(dispatch_order(handoff)["delivery_note"], note.name)
            self.assertEqual(code(self, lambda: cancel_order(control)), "order_state")
            self.assertEqual(counts(), before)
            self.assertEqual(staging_bin(), (2, 2))
            self.assertEqual(frappe.db.get_value("Delivery Note", note.name, "docstatus"), 1)

            native_order = frappe.get_doc("Sales Order", note.items[0].against_sales_order)
            stage_rows = frappe.get_all("Stock Reservation Entry", {
                "voucher_type": "Sales Order", "voucher_no": native_order.name,
                "warehouse": note.items[0].warehouse, "docstatus": 1,
            }, ["name", "voucher_detail_no", "item_code", "reserved_qty", "delivered_qty"])
            observed = shipments.line_quantity_evidence(native_order.items, [], stage_rows, note.items, [note.name])
            self.assertEqual(observed, {native_order.items[0].name: {
                "item_code": item, "ordered": 4, "shelf_reserved": 0, "staged": 2, "shipped": 2, "unclassified": 0,
            }})
            self.assertEqual(_order_line_quantity_evidence(COMPANY_A, control["order_id"])["lines"], observed)
            self.assertEqual(counts(), before)
            with patch.dict(frappe.conf, {FULFILLMENT_REHEARSAL_PROFILE: {COMPANY_A: False}}):
                self.assertEqual(code(self, lambda: order_fulfillment_rehearsal(COMPANY_A, control["order_id"])),
                                 "order_state")
            with patch.dict(frappe.conf, {FULFILLMENT_REHEARSAL_PROFILE: {COMPANY_A: True}}):
                self.assertFalse(_fulfillment_rehearsal_enabled(COMPANY_A, "erp.smartstock.localhost"))
                self.assertFalse(_fulfillment_rehearsal_enabled(COMPANY_A, "fixture-ci-b.smartstock.localhost"))
                self.assertEqual(order_fulfillment_rehearsal(COMPANY_A, control["order_id"]), {
                    "company_id": COMPANY_A, "order_id": control["order_id"], "lines": [
                        {"line_number": 1, "sku": "RAM-001", "ordered": 4, "shelf_reserved": 0,
                         "staged": 2, "shipped": 2, "unclassified": 0},
                    ],
                })
                self.assertEqual(counts(), before)
                # Keep the authorization check inside this test's transaction.
                with acting_as(VIEWER):
                    self.assertEqual(code(self, lambda: _order_line_quantity_evidence(COMPANY_A, control["order_id"])),
                                     "permission_denied")
                    self.assertEqual(code(self, lambda: order_fulfillment_rehearsal(COMPANY_A, control["order_id"])),
                                     "permission_denied")

    def test_fulfillment_rehearsal_context_requires_selected_company_fixture_and_manager(self):
        capability = "order_fulfillment_rehearsal"
        with signed_in_as(ADMINISTRATOR):
            self.assertNotIn(capability, get_context(None))
            with patch.dict(frappe.conf, {FULFILLMENT_REHEARSAL_PROFILE: {COMPANY_A: False}}):
                self.assertNotIn(capability, get_context(COMPANY_A))
            with patch.dict(frappe.conf, {FULFILLMENT_REHEARSAL_PROFILE: {"another-company": True}}):
                self.assertNotIn(capability, get_context(COMPANY_A))
            with patch.dict(frappe.conf, {FULFILLMENT_REHEARSAL_PROFILE: {COMPANY_A: True}}):
                self.assertNotIn(capability, get_context(None))
                self.assertIs(get_context(COMPANY_A)[capability], True)
                with patch("smartstock.picking._fulfillment_rehearsal_enabled", wraps=_fulfillment_rehearsal_enabled) as allowed:
                    with acting_as(VIEWER):
                        self.assertNotIn(capability, get_context(COMPANY_A))
                    allowed.assert_not_called()

    def test_a_short_pick_keeps_the_missing_piece_reserved_and_blocks_dispatch(self):
        with signed_in_as(ADMINISTRATOR):
            (order,) = reserved_orders("S-1\ti1\t2026-12-01\tRAM-001\t3")
            ref = {"company_id": COMPANY_A, "order_id": order}
            (line,) = get_pick_list(COMPANY_A, order)["lines"]
            for bad in ([{"location_id": line["location_id"], "sku": "RAM-001", "quantity": 4}], [{"location_id": line["location_id"], "sku": "RAM-001", "quantity": 0}], [{"location_id": "x", "sku": "RAM-001", "quantity": 1}]):
                self.assertEqual(code(self, lambda bad=bad: confirm_pick({**ref, "picked": bad})), "validation_error")
            short = confirm_pick({**ref, "picked": [{"location_id": line["location_id"], "sku": "RAM-001", "quantity": 2}]})
            self.assertEqual(short["status"], "picking")
            self.assertEqual([l["quantity"] for l in short["lines"]], [1])
            self.assertEqual([l["quantity"] for l in short["picked"]], [2])
            self.assertEqual(balance(), ("3", "1", "2"))
            self.assertEqual(staging_bin(), (2, 2))
            self.assertEqual(code(self, lambda: dispatch_order(ref)), "order_state")
            shown = get_pick_list(COMPANY_A, order)
            self.assertEqual(([l["quantity"] for l in shown["lines"]], [l["quantity"] for l in shown["picked"]]), ([1], [2]))
            done = confirm_pick(ref)
            self.assertEqual(done["status"], "picked")
            self.assertEqual(sorted(l["quantity"] for l in done["lines"]), [1, 2])
            self.assertEqual(balance(), ("2", "0", "2"))
            self.assertEqual(staging_bin(), (3, 3))
            self.assertEqual(dispatch_order(ref)["status"], "dispatched")
            self.assertEqual(balance(), ("2", "0", "2"))
            self.assertEqual(staging_bin(), (0, 0))

    def test_cancelling_a_short_pick_returns_only_what_was_collected(self):
        with signed_in_as(ADMINISTRATOR):
            (order,) = reserved_orders("S-2\ti1\t2026-12-01\tRAM-001\t3")
            ref = {"company_id": COMPANY_A, "order_id": order}
            (line,) = get_pick_list(COMPANY_A, order)["lines"]
            confirm_pick({**ref, "picked": [{"location_id": line["location_id"], "sku": "RAM-001", "quantity": 1}]})
            self.assertEqual(cancel_order(ref)["status"], "return_pending")
            self.assertEqual(balance(), ("4", "2", "2"))
            self.assertEqual(confirm_return(ref)["status"], "cancelled")
            self.assertEqual(balance(), ("5", "0", "5"))
            self.assertEqual(staging_bin(), (0, 0))

    def test_the_printouts_can_be_made_as_pdf(self):
        with signed_in_as(ADMINISTRATOR):
            (order,) = reserved_orders("F-1\ti1\t2026-12-01\tRAM-001\t1")
            ref = {"company_id": COMPANY_A, "order_id": order}
            confirm_pick(ref)
            dispatch_order(ref)
            import base64

            for make in (print_pick_list, print_delivery_note):
                result = make(COMPANY_A, order, "pdf")
                self.assertTrue(base64.b64decode(result["pdf_base64"]).startswith(b"%PDF"))
            self.assertEqual(code(self, lambda: print_pick_list(COMPANY_A, order, "docx")), "validation_error")
