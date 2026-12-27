"""Order import tests. Run on a fixture site: bench run-tests --app smartstock."""

import uuid

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.access import AccessError
from smartstock.catalog import create_product, update_product
from smartstock.fixture_data import (
    ADMINISTRATOR,
    COMPANY_A,
    COMPANY_B,
    LOCATION_A1_A01,
    OWNER,
    PRODUCT_A,
    SINGLE_RECEIVER,
    VIEWER,
)
from smartstock.members import AUDIT
from smartstock.orders import (
    ORDER,
    REVIEW,
    cancel_order,
    confirm_order,
    import_orders,
    list_import_reviews,
    list_orders,
    resolve_import_review,
)
from smartstock.test_invitations import acting_as
from smartstock.test_receiving import signed_in_as


def put_stock(quantity: int, location_id=LOCATION_A1_A01) -> None:
    """Put stock on the fixture shelf with a Material Receipt, inside the test transaction."""
    shelf = frappe.db.get_value("SmartStock Location", location_id, "erpnext_warehouse")
    item = frappe.db.get_value("SmartStock Company Product", PRODUCT_A, "item")
    company = frappe.db.get_value("Warehouse", shelf, "company")
    entry = frappe.get_doc(
        {
            "doctype": "Stock Entry",
            "stock_entry_type": "Material Receipt",
            "company": company,
            "to_warehouse": shelf,
            "items": [{"item_code": item, "qty": quantity, "t_warehouse": shelf, "basic_rate": 10, "set_basic_rate_manually": 1}],
        }
    )
    entry.flags.ignore_permissions = True
    entry.insert()
    entry.submit()


def balance(location_id=LOCATION_A1_A01):
    shelf = frappe.db.get_value("SmartStock Location", location_id, "erpnext_warehouse")
    item = frappe.db.get_value("SmartStock Company Product", PRODUCT_A, "item")
    bin_ = frappe.db.get_value("Bin", {"warehouse": shelf, "item_code": item}, ["actual_qty", "reserved_stock"], as_dict=True)
    on_hand, reserved = int(bin_.actual_qty), int(bin_.reserved_stock or 0)
    return str(on_hand), str(reserved), str(on_hand - reserved)


HEADER = "order-id\torder-item-id\tpurchase-date\tsku\tquantity-purchased"
ADDRESS_HEADER = HEADER + "\tbuyer-name\tship-address-1\tship-address-2\tship-address-3\tship-city\tship-state\tship-postal-code\tship-country"


def code(test, call):
    with test.assertRaises(AccessError) as caught:
        call()
    return caught.exception.code


def run(*rows, seller="Seller A", marketplace="DE", **extra):
    text = "\n".join([HEADER, *rows])
    return import_orders({"company_id": COMPANY_A, "seller_account": seller, "marketplace": marketplace, "file_text": text, **extra})


def run_address(*rows, **extra):
    text = "\n".join([ADDRESS_HEADER, *rows])
    return import_orders({"company_id": COMPANY_A, "seller_account": "Seller A", "marketplace": "DE", "file_text": text, **extra})


class TestOrders(IntegrationTestCase):
    def test_ss07_native_unreserved_line_does_not_require_site_wide_partial_reservations(self):
        """Characterize native Sales Order rows only, not SmartStock partial confirmation."""
        from smartstock.orders import _as_erpnext, _manager, _order_customer

        with signed_in_as(ADMINISTRATOR):
            frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)
            frappe.db.set_single_value("Stock Settings", "allow_partial_reservation", 0)
            frappe.db.set_single_value("Stock Settings", "auto_reserve_stock", 0)
            put_stock(4)
            run("SS07-NATIVE-SPLIT\ti1\t2026-12-01\tRAM-001\t5")
            source = next(row for row in list_orders(COMPANY_A)["orders"]
                          if row["external_order_id"] == "SS07-NATIVE-SPLIT")
            order = frappe.get_doc(ORDER, source["order_id"])
            access = _manager(COMPANY_A)
            item = frappe.db.get_value("SmartStock Company Product", PRODUCT_A, "item")
            shelf = frappe.db.get_value("SmartStock Location", LOCATION_A1_A01, "erpnext_warehouse")
            today = frappe.utils.nowdate()
            due = frappe.utils.add_days(today, 7)
            stock_before = frappe.db.count("Stock Entry")
            outbound_before = frappe.db.count("Delivery Note")
            so = frappe.get_doc({
                "doctype": "Sales Order",
                "company": access.erpnext_company,
                "customer": _order_customer(access, order),
                "transaction_date": today,
                "delivery_date": due,
                "po_no": order.external_order_id,
                "reserve_stock": 1,
                "ignore_pricing_rule": 1,
                "selling_price_list": frappe.db.get_single_value("Selling Settings", "selling_price_list") or "Standard Selling",
                "items": [
                    {"item_code": item, "qty": qty, "warehouse": shelf, "rate": 10,
                     "reserve_stock": reserve, "delivery_date": due}
                    for qty, reserve in ((4, 1), (1, 0))
                ],
            })
            with _as_erpnext():
                so.flags.ignore_permissions = True
                so.insert()
                so.submit()
            so.reload()
            self.assertEqual(so.docstatus, 1)
            allocated, open_demand = so.items
            self.assertEqual(
                [(row.item_code, row.stock_qty, row.rate) for row in so.items],
                [(item, 4, 10), (item, 1, 10)],
            )
            self.assertNotEqual(allocated.name, open_demand.name)
            entries = frappe.get_all("Stock Reservation Entry", {
                "voucher_type": "Sales Order", "voucher_no": so.name, "docstatus": 1,
            }, ["voucher_detail_no", "item_code", "warehouse", "voucher_qty", "reserved_qty"])
            self.assertEqual(
                [(row.voucher_detail_no, row.item_code, row.warehouse, row.voucher_qty, row.reserved_qty)
                 for row in entries],
                [(allocated.name, item, shelf, 4, 4)],
            )
            self.assertEqual(balance(), ("4", "4", "0"))
            self.assertEqual(frappe.db.count("Stock Entry"), stock_before)
            self.assertEqual(frappe.db.count("Delivery Note"), outbound_before)
            self.assertFalse(frappe.db.get_value(ORDER, order.name, "sales_order"))
            self.assertFalse(frappe.db.get_single_value("Stock Settings", "allow_partial_reservation"))

            run("SS07-NATIVE-COMPETITOR\ti1\t2026-12-01\tRAM-001\t1")
            competing_order = next(row for row in list_orders(COMPANY_A)["orders"]
                                   if row["external_order_id"] == "SS07-NATIVE-COMPETITOR")
            native_counts = tuple(frappe.db.count(kind) for kind in
                                  ("Sales Order", "Stock Reservation Entry", "Stock Entry", "Delivery Note"))
            shortage = confirm_order({"company_id": COMPANY_A, "order_id": competing_order["order_id"]})
            self.assertEqual((shortage["status"], shortage["shortages"][0]["missing"]), ("shortage", 1))
            self.assertIsNone(shortage["sales_order"])
            self.assertEqual(tuple(frappe.db.count(kind) for kind in
                                   ("Sales Order", "Stock Reservation Entry", "Stock Entry", "Delivery Note")),
                             native_counts)
            self.assertEqual(balance(), ("4", "4", "0"))

    def test_changed_file_holds_original_until_review(self):
        with signed_in_as(ADMINISTRATOR):
            original = "A-111\ti1\t2026-12-01\tRAM-001\t1"
            changed = original[:-1] + "2"
            run(original)
            self.assertEqual(run(changed, dry_run="1")["orders_review"], 1)
            self.assertEqual(list_import_reviews(COMPANY_A)["reviews"], [])
            for _ in range(2):
                self.assertEqual(run(changed)["orders_duplicate"], 0)
            review, = list_import_reviews(COMPANY_A)["reviews"]
            self.assertEqual(review["reason"], "changed_order")
            order, = list_orders(COMPANY_A)["orders"]
            self.assertEqual(order["lines"][0]["quantity"], 1)
            payload = {"company_id": COMPANY_A, "order_id": order["order_id"]}
            self.assertEqual(code(self, lambda: confirm_order(payload)), "marketplace_hold")
            resolve_import_review({"company_id": COMPANY_A, "review_id": review["review_id"]})
            self.assertEqual(run(original)["orders_duplicate"], 1)
            self.assertEqual(list_import_reviews(COMPANY_A)["reviews"], [])

    def test_the_same_file_twice_gives_one_order(self):
        with signed_in_as(ADMINISTRATOR):
            rows = ("111-1\ti1\t2026-12-01\tram-001\t2", "111-1\ti2\t2026-12-01\tRAM-001\t1")
            first = run(*rows)
            self.assertEqual((first["orders_new"], first["orders_duplicate"], first["lines_new"]), (1, 0, 2))
            second = run(*rows)
            self.assertEqual((second["orders_new"], second["orders_duplicate"]), (0, 1))
            orders = list_orders(COMPANY_A)["orders"]
            self.assertEqual(len(orders), 1)
            self.assertEqual([line["quantity"] for line in orders[0]["lines"]], [2, 1])
            self.assertEqual(orders[0]["external_order_id"], "111-1")

    def test_repeated_file_item_goes_to_review_without_importing_partial_order(self):
        with signed_in_as(ADMINISTRATOR):
            first = "REPEAT-1\ti1\t2026-12-01\tRAM-001\t1"
            other = first.replace("REPEAT-1", "REPEAT-2")
            repeated = first.removesuffix("1") + "2"
            preview = run(first, other, repeated, dry_run="1")
            self.assertEqual((preview["orders_new"], preview["orders_review"], preview["lines_new"]), (1, 1, 1))
            self.assertEqual(list_orders(COMPANY_A)["orders"], [])
            self.assertEqual(list_import_reviews(COMPANY_A)["reviews"], [])
            result = run(first, other, repeated)
            self.assertEqual((result["orders_new"], result["orders_review"], result["lines_new"]), (1, 1, 1))
            (order,) = list_orders(COMPANY_A)["orders"]
            self.assertEqual(order["external_order_id"], "REPEAT-2")
            (problem,) = result["problems"]
            self.assertEqual((problem["row"], problem["reason"], problem["detail"]),
                             (3, "malformed", "This order item ID repeats data row 1."))
            self.assertEqual(len(list_import_reviews(COMPANY_A)["reviews"]), 1)
            self.assertEqual(run(first)["orders_new"], 1)
            self.assertEqual(list_import_reviews(COMPANY_A)["reviews"], [])

    def test_short_row_blocks_its_order_instead_of_importing_the_remaining_lines(self):
        with signed_in_as(ADMINISTRATOR):
            result = run(
                "CAT-12\ti1\t2026-12-01\tRAM-001\t1",
                "CAT-34\ti1\t2026-12-01\tRAM-001\t1",
                "CAT-12\ti2",
            )
            self.assertEqual((result["orders_new"], result["orders_review"], result["lines_new"]), (1, 1, 1))
            (order,) = list_orders(COMPANY_A)["orders"]
            self.assertEqual(order["external_order_id"], "CAT-34")
            (problem,) = result["problems"]
            self.assertEqual((problem["order_id"], problem["row"], problem["reason"]), ("CAT-12", 3, "malformed"))

    def test_broken_quoting_rejects_the_file_before_writing_any_orders_or_reviews(self):
        with signed_in_as(ADMINISTRATOR):
            before = (frappe.db.count(ORDER), frappe.db.count(REVIEW), frappe.db.count(AUDIT))
            result = code(self, lambda: run_address(
                "QUOTE-1\ti1\t2026-12-01\tRAM-001\t1\tSample Person\tSample Street\t\t\tBerlin\tBerlin\t10115\tDE",
                'QUOTE-2\ti1\t2026-12-01\tRAM-001\t1\t"Unclosed name\tSample Street\t\t\tBerlin\tBerlin\t10115\tDE',
            ))
            self.assertEqual(result, "validation_error")
            self.assertEqual((frappe.db.count(ORDER), frappe.db.count(REVIEW), frappe.db.count(AUDIT)), before)

    def test_duplicate_quantity_header_rejects_the_file_without_writes(self):
        with signed_in_as(ADMINISTRATOR):
            before = (frappe.db.count(ORDER), frappe.db.count(REVIEW), frappe.db.count(AUDIT))
            result = code(self, lambda: import_orders({
                "company_id": COMPANY_A, "seller_account": "Seller A", "marketplace": "DE",
                "file_text": f"{HEADER}\t Quantity-Purchased \nHEADER-1\ti1\t2026-12-01\tRAM-001\t1\t50",
            }))
            self.assertEqual(result, "validation_error")
            self.assertEqual((frappe.db.count(ORDER), frappe.db.count(REVIEW), frappe.db.count(AUDIT)), before)

    def test_surplus_column_blocks_only_the_affected_order(self):
        with signed_in_as(ADMINISTRATOR):
            result = run(
                "WIDE-1\ti1\t2026-12-01\tRAM-001\t1",
                "WIDE-1\ti2\t2026-12-01\tRAM-001\t1\tspare field",
                "WIDE-2\ti1\t2026-12-01\tRAM-001\t1",
            )
            self.assertEqual((result["orders_new"], result["orders_review"], result["lines_new"]), (1, 1, 1))
            (order,) = list_orders(COMPANY_A)["orders"]
            self.assertEqual(order["external_order_id"], "WIDE-2")
            (problem,) = result["problems"]
            self.assertEqual((problem["order_id"], problem["detail"]), ("WIDE-1", "The row has too many columns."))

    def test_impossible_purchase_date_holds_only_its_order_for_review(self):
        with signed_in_as(ADMINISTRATOR):
            result = run(
                "BAD-DATE\ti1\t2026-04-30\tRAM-001\t1",
                "BAD-DATE\ti2\t2026-04-31\tRAM-001\t1",
                "GOOD-DATE\ti1\t2024-02-29T12:30:00+01:00\tRAM-001\t1",
            )
            self.assertEqual((result["orders_new"], result["orders_review"], result["lines_new"]), (1, 1, 1))
            (order,) = list_orders(COMPANY_A)["orders"]
            self.assertEqual(order["external_order_id"], "GOOD-DATE")
            (problem,) = result["problems"]
            self.assertEqual((problem["order_id"], problem["row"]), ("BAD-DATE", 2))
            self.assertEqual(frappe.db.get_value(ORDER, order["order_id"], "purchased_at"), "2024-02-29T12:30:00+01:00")

    def test_an_import_keeps_the_recipient_and_the_same_file_stays_one_order(self):
        with signed_in_as(ADMINISTRATOR):
            row = "AD-1\ti1\t2026-12-01\tRAM-001\t1\tMax Mustermann\tHauptstr. 1\t\t\tBerlin\tBerlin\t10115\tDE"
            self.assertEqual(run_address(row)["orders_new"], 1)
            (order,) = list_orders(COMPANY_A)["orders"]
            self.assertEqual(order["recipient_name"], "Max Mustermann")
            self.assertEqual(order["shipping_address"], "Max Mustermann\nHauptstr. 1\n10115 Berlin\nBerlin\nDE")
            self.assertEqual(run_address(row)["orders_duplicate"], 1)
            self.assertEqual(len(list_orders(COMPANY_A)["orders"]), 1)

    def test_two_orders_with_different_recipients_stay_separate(self):
        with signed_in_as(ADMINISTRATOR):
            run_address(
                "AD-2\ti1\t2026-12-01\tRAM-001\t1\tMax Mustermann\tHauptstr. 1\t\t\tBerlin\tBerlin\t10115\tDE",
                "AD-3\ti1\t2026-12-01\tRAM-001\t1\tErika Musterfrau\tNebenweg 2\t\t\tHamburg\tHamburg\t20095\tDE",
            )
            orders = sorted(list_orders(COMPANY_A)["orders"], key=lambda o: o["external_order_id"])
            self.assertEqual([(o["external_order_id"], o["recipient_name"]) for o in orders], [("AD-2", "Max Mustermann"), ("AD-3", "Erika Musterfrau")])
            self.assertNotIn("Hamburg", orders[0]["shipping_address"])
            self.assertNotIn("Berlin", orders[1]["shipping_address"])

    def test_an_old_file_without_address_still_imports_without_a_recipient(self):
        with signed_in_as(ADMINISTRATOR):
            run("OLD-1\ti1\t2026-12-01\tRAM-001\t1")
            (order,) = list_orders(COMPANY_A)["orders"]
            self.assertEqual((order["recipient_name"], order["shipping_address"]), ("", ""))

    def test_confirm_carries_the_recipient_to_the_sales_order(self):
        with signed_in_as(ADMINISTRATOR):
            frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)
            put_stock(1)
            run_address("AD-4\ti1\t2026-12-01\tRAM-001\t1\tMax Mustermann\tHauptstr. 1\t\t\tBerlin\tBerlin\t10115\tDE")
            order = list_orders(COMPANY_A)["orders"][0]["order_id"]
            sales_order = confirm_order({"company_id": COMPANY_A, "order_id": order})["sales_order"]
            address = frappe.db.get_value("Sales Order", sales_order, "shipping_address")
            self.assertIn("Max Mustermann", address)
            self.assertIn("Hauptstr. 1", address)
            self.assertIn("10115 Berlin", address)

    def test_another_seller_or_marketplace_is_a_separate_order(self):
        with signed_in_as(ADMINISTRATOR):
            row = "222-2\ti1\t2026-12-01\tRAM-001\t1"
            run(row)
            self.assertEqual(run(row, seller="Seller B")["orders_new"], 1)
            self.assertEqual(run(row, marketplace="FR")["orders_new"], 1)
            self.assertEqual(frappe.db.count(ORDER, {"company": COMPANY_A}), 3)

    def test_unmapped_archived_and_malformed_rows_go_to_review_without_an_order(self):
        with signed_in_as(ADMINISTRATOR):
            archived = create_product({"company_id": COMPANY_A, "sku": "old-1", "name": "Old", "unit_code": "pcs"})
            update_product({"company_id": COMPANY_A, "product_id": archived["product_id"], "active": 0})
            result = run(
                "333-3\ti1\t2026-12-01\tRAM-001\t1", "333-3\ti2\t2026-12-01\tNOPE-9\t1",
                "444-4\ti1\t2026-12-01\tOLD-1\t1",
                "555-5\ti1\tyesterday\tRAM-001\t1",
                "666-6\ti1\t2026-12-01\tRAM-001\t1",
            )
            self.assertEqual((result["orders_new"], result["orders_review"]), (1, 3))
            self.assertEqual(sorted(p["reason"] for p in result["problems"]), ["archived_sku", "malformed", "unmapped_sku"])
            self.assertEqual([o["external_order_id"] for o in list_orders(COMPANY_A)["orders"]], ["666-6"])
            self.assertEqual(len(list_import_reviews(COMPANY_A)["reviews"]), 3)
            # A repeat does not pile up the same open review items.
            run("333-3\ti1\t2026-12-01\tRAM-001\t1", "333-3\ti2\t2026-12-01\tNOPE-9\t1")
            self.assertEqual(frappe.db.count(REVIEW, {"company": COMPANY_A, "status": "open", "reason": "unmapped_sku"}), 1)

    def test_empty_template_does_not_create_any_import_audit(self):
        with signed_in_as(ADMINISTRATOR):
            scope = {"company": COMPANY_A, "action": "orders_imported"}
            before = frappe.db.count(AUDIT, scope)
            for mode in ("0", "1"):
                self.assertEqual(code(self, lambda mode=mode: run(dry_run=mode)), "import_empty_rows")
            self.assertEqual(frappe.db.count(AUDIT, scope), before)
            self.assertEqual(list_orders(COMPANY_A)["orders"], [])
            self.assertEqual(list_import_reviews(COMPANY_A)["reviews"], [])

    def test_open_review_pages_keep_exact_scope_and_totals_after_resolution(self):
        with signed_in_as(ADMINISTRATOR):
            run(*(f"REVIEW-PAGE-{i}\ti1\t2026-12-01\tNOPE-9\t1" for i in range(3)))
            pages = [list_import_reviews(COMPANY_A, page=p, page_size=1) for p in (1, 2, 3)]
            self.assertEqual([(r["page"], r["page_size"], r["total"]) for r in pages], [(1, 1, 3), (2, 1, 3), (3, 1, 3)])
            self.assertEqual({r["reviews"][0]["external_order_id"] for r in pages}, {"REVIEW-PAGE-0", "REVIEW-PAGE-1", "REVIEW-PAGE-2"})
            self.assertEqual(code(self, lambda: list_import_reviews(COMPANY_B, page=1)), "permission_denied")
            self.assertEqual(code(self, lambda: list_import_reviews(COMPANY_A, page_size=101)), "validation_error")
            resolve_import_review({"company_id": COMPANY_A, "review_id": pages[-1]["reviews"][0]["review_id"]})
            self.assertEqual(list_import_reviews(COMPANY_A, page=3, page_size=1), {"reviews": [], "page": 3, "page_size": 1, "total": 2})
            self.assertEqual(list_import_reviews(COMPANY_A, "resolved")["total"], 1)

    def test_fixing_the_catalog_lets_the_order_in_and_closes_its_review(self):
        with signed_in_as(ADMINISTRATOR):
            row = "777-7\ti1\t2026-12-01\tNEW-77\t4"
            self.assertEqual(run(row)["orders_review"], 1)
            create_product({"company_id": COMPANY_A, "sku": "new-77", "name": "Seventy-seven", "unit_code": "pcs"})
            self.assertEqual(run(row)["orders_new"], 1)
            self.assertEqual(list_import_reviews(COMPANY_A)["reviews"], [])
            self.assertEqual(len(list_import_reviews(COMPANY_A, "resolved")["reviews"]), 1)

    def test_a_review_can_be_resolved_by_hand_with_an_audit_entry(self):
        with signed_in_as(ADMINISTRATOR):
            run("R-9\ti1\t2026-12-01\tNOPE\t1")
            (review,) = list_import_reviews(COMPANY_A)["reviews"]
            self.assertEqual(resolve_import_review({"company_id": COMPANY_A, "review_id": review["review_id"]})["status"], "resolved")
            self.assertEqual(list_import_reviews(COMPANY_A)["reviews"], [])
            self.assertEqual(resolve_import_review({"company_id": COMPANY_A, "review_id": review["review_id"]})["status"], "resolved")
            self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "action": "review_resolved"}), 1)
            self.assertEqual(code(self, lambda: resolve_import_review({"company_id": COMPANY_A, "review_id": str(uuid.uuid4())})), "review_not_found")
            with acting_as(VIEWER):
                self.assertEqual(code(self, lambda: resolve_import_review({"company_id": COMPANY_A, "review_id": review["review_id"]})), "permission_denied")

    def test_large_preview_counts_duplicates_across_query_batches_without_writing(self):
        with signed_in_as(ADMINISTRATOR):
            rows = [f"BATCH-PREVIEW-{i}\ti1\t2026-12-01\tRAM-001\t1" for i in range(205)]
            self.assertEqual(run(rows[0], rows[-1])["orders_new"], 2)
            before = frappe.db.count(AUDIT, {"company": COMPANY_A, "action": "orders_imported"})
            preview = run(*rows, dry_run="1")
            self.assertEqual((preview["orders_new"], preview["orders_duplicate"], preview["orders_review"]), (203, 2, 0))
            self.assertEqual(frappe.db.count(ORDER, {"company": COMPANY_A}), 2)
            self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "action": "orders_imported"}), before)

    def test_a_preview_writes_nothing(self):
        with signed_in_as(ADMINISTRATOR):
            def counts():
                return frappe.db.count(ORDER), frappe.db.count(REVIEW), frappe.db.count(AUDIT)

            before = counts()
            rows = ("888-8\ti1\t2026-12-01\tRAM-001\t1", "999-9\ti1\t2026-12-01\tNOPE\t1")
            for mode in (True, 1, "1", " TRUE "):
                with self.subTest(mode=mode):
                    result = run(*rows, dry_run=mode)
                    self.assertEqual((result["dry_run"], result["orders_new"], result["orders_review"]), (True, 1, 1))
                    self.assertEqual(counts(), before)
            with self.assertRaises(AccessError) as caught:
                run(*rows, dry_run="preview")
            self.assertEqual(caught.exception.code, "validation_error")
            self.assertIn("dry_run", caught.exception.fields)
            self.assertEqual(counts(), before)
            committed = run(*rows, dry_run=False)
            self.assertEqual((committed["dry_run"], committed["orders_new"], committed["orders_review"]), (False, 1, 1))
            self.assertEqual(counts(), tuple(value + 1 for value in before))

    def test_roles_and_bad_input(self):
        for actor in (OWNER, VIEWER, SINGLE_RECEIVER):
            with signed_in_as(actor):
                self.assertEqual(code(self, lambda: run("1\ti\t2026-12-01\tRAM-001\t1")), "permission_denied")
                self.assertEqual(code(self, lambda: list_orders(COMPANY_A)), "permission_denied")
        with signed_in_as(ADMINISTRATOR):
            self.assertEqual(code(self, lambda: import_orders({"company_id": COMPANY_A, "seller_account": "S", "marketplace": "DE", "file_text": "sku\n1"})), "validation_error")
            self.assertEqual(code(self, lambda: run("1\ti\t2026-12-01\tRAM-001\t1", marketplace="d e")), "validation_error")
            self.assertEqual(code(self, lambda: run("1\ti\t2026-12-01\tRAM-001\t1", surprise=1)), "validation_error")

    def test_confirm_reserves_one_of_five_and_cancel_gives_it_back(self):
        with signed_in_as(ADMINISTRATOR):
            frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)
            put_stock(5)
            run("A-1\ti1\t2026-12-01\tRAM-001\t1")
            order = list_orders(COMPANY_A)["orders"][0]["order_id"]
            result = confirm_order({"company_id": COMPANY_A, "order_id": order})
            self.assertEqual(result["status"], "confirmed")
            self.assertTrue(result["sales_order"])
            self.assertEqual([r["quantity"] for r in result["reservations"]], ["1"])
            self.assertEqual(frappe.db.get_value("Sales Order", result["sales_order"], "po_no"), "A-1")
            self.assertEqual(balance(), ("5", "1", "4"))
            self.assertEqual(code(self, lambda: confirm_order({"company_id": COMPANY_A, "order_id": order})), "order_state")
            cancelled = cancel_order({"company_id": COMPANY_A, "order_id": order})
            self.assertEqual(cancelled["status"], "cancelled")
            self.assertEqual(balance(), ("5", "0", "5"))
            self.assertEqual(cancel_order({"company_id": COMPANY_A, "order_id": order})["status"], "cancelled")

    def test_a_shortage_reserves_nothing_and_a_retry_works_once_stock_arrives(self):
        with signed_in_as(ADMINISTRATOR):
            frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)
            put_stock(2)
            run("S-1\ti1\t2026-12-01\tRAM-001\t3")
            order = list_orders(COMPANY_A)["orders"][0]["order_id"]
            result = confirm_order({"company_id": COMPANY_A, "order_id": order})
            self.assertEqual((result["status"], result["shortages"][0]["missing"]), ("shortage", 1))
            self.assertEqual(list_orders(COMPANY_A)["orders"][0]["shortages"][0]["missing"], 1)
            self.assertEqual(balance(), ("2", "0", "2"))
            put_stock(1)
            self.assertEqual(confirm_order({"company_id": COMPANY_A, "order_id": order})["status"], "confirmed")
            self.assertEqual(balance(), ("3", "3", "0"))

    def test_two_orders_cannot_reserve_the_same_piece(self):
        with signed_in_as(ADMINISTRATOR):
            frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)
            put_stock(1)
            run("T-1\ti1\t2026-12-01\tRAM-001\t1", "T-2\ti1\t2026-12-01\tRAM-001\t1")
            ids = [o["order_id"] for o in list_orders(COMPANY_A)["orders"]]
            statuses = sorted(confirm_order({"company_id": COMPANY_A, "order_id": i})["status"] for i in ids)
            self.assertEqual(statuses, ["confirmed", "shortage"])
            self.assertEqual(balance(), ("1", "1", "0"))

    def test_other_roles_cannot_confirm(self):
        for actor in (OWNER, VIEWER, SINGLE_RECEIVER):
            with signed_in_as(actor):
                self.assertEqual(code(self, lambda: confirm_order({"company_id": COMPANY_A, "order_id": LOCATION_A1_A01})), "permission_denied")

    def test_the_same_order_id_in_two_companies_stays_separate(self):
        with signed_in_as(ADMINISTRATOR):
            row = "A-77\ti1\t2026-12-01\tRAM-001\t1"
            text = f"{HEADER}\n{row}"
            payload = {"seller_account": "Seller A", "marketplace": "DE", "file_text": text}
            # No membership in company B yet: refused, and nothing is written there.
            self.assertEqual(code(self, lambda: import_orders({"company_id": COMPANY_B, **payload})), "permission_denied")
            self.assertEqual(code(self, lambda: list_orders(COMPANY_B)), "permission_denied")
            self.assertEqual(frappe.db.count(ORDER, {"company": COMPANY_B}), 0)
            frappe.get_doc(
                {"doctype": "SmartStock Company Membership", "company": COMPANY_B, "user": ADMINISTRATOR, "role": "Administrator", "active": 1, "can_receive": 0}
            ).insert(ignore_permissions=True)
            self.assertEqual(run(row)["orders_new"], 1)
            self.assertEqual(import_orders({"company_id": COMPANY_B, **payload})["orders_new"], 1)
            self.assertEqual(import_orders({"company_id": COMPANY_B, **payload})["orders_duplicate"], 1)
            a, b = list_orders(COMPANY_A)["orders"], list_orders(COMPANY_B)["orders"]
            self.assertEqual((len(a), len(b)), (1, 1))
            self.assertNotEqual(a[0]["order_id"], b[0]["order_id"])
            self.assertNotEqual(a[0]["lines"][0]["product_id"], b[0]["lines"][0]["product_id"])
            for company, expected in ((COMPANY_A, a[0]), (COMPANY_B, b[0])):
                ref = expected["external_order_id"]
                page = list_orders(company, page=1, page_size=1, order_reference=f" {ref} ")
                self.assertEqual((page["total"], page["orders"]), (1, [expected]))
                self.assertEqual(list_orders(company, page=2, page_size=1, order_reference=ref)["orders"], [])
                self.assertEqual(list_orders(company, order_reference=ref[:-1])["total"], 0)
                self.assertEqual(list_orders(company, order_reference=ref, status="imported")["orders"], [expected])
                self.assertEqual(list_orders(company, order_reference=ref, status="confirmed")["total"], 0)
                self.assertEqual(code(self, lambda company=company: list_orders(company, status="unknown")), "validation_error")
                self.assertEqual(code(self, lambda company=company: list_orders(company, order_reference="A" * 61)), "validation_error")
            for company, expected, other in ((COMPANY_A, a[0], b[0]), (COMPANY_B, b[0], a[0])):
                exact = list_orders(company, page_size=1, order_id=expected["order_id"])
                self.assertEqual((exact["total"], exact["orders"]), (1, [expected]))
                self.assertEqual(list_orders(company, order_id=other["order_id"])["orders"], [])
                self.assertEqual(list_orders(company, order_id=other["order_id"], stage="waiting", search="A-77")["orders"], [])
                self.assertEqual(code(self, lambda: list_orders(company, order_id="not-an-id")), "validation_error")
            self.assertEqual(run(row, seller="Seller Second")["orders_new"], 1)
            same_reference = list_orders(COMPANY_A, order_reference="A-77")["orders"]
            self.assertEqual({order["seller_account"] for order in same_reference}, {"Seller A", "Seller Second"})
            self.assertEqual(list_orders(COMPANY_A, order_id=a[0]["order_id"])["orders"], a)
            from smartstock.notifications import inbox
            expected_a_ids = {order["order_id"] for order in same_reference}
            # Inbox labels carry the public portal reference (main); the exact
            # record/source pair still identifies each same-reference order.
            events_a = [event for event in inbox(COMPANY_A)["events"]
                        if event["view"] == "orders" and event["record"] in expected_a_ids]
            events_b = [event for event in inbox(COMPANY_B)["events"]
                        if event["view"] == "orders" and event["record"] == b[0]["order_id"]]
            self.assertEqual({event["record"] for event in events_a}, expected_a_ids)
            self.assertEqual({event["record"] for event in events_b}, {b[0]["order_id"]})
            self.assertEqual({event["source"] for event in events_a}, {"Seller A · DE", "Seller Second · DE"})
            self.assertEqual(len(events_a), 2)
            # An order of company A cannot be confirmed through company B.
            self.assertEqual(code(self, lambda: confirm_order({"company_id": COMPANY_B, "order_id": a[0]["order_id"]})), "order_not_found")
