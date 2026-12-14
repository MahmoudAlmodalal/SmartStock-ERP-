"""Assembly tests. Run on a fixture site: bench run-tests --app smartstock."""

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.assembly import (
    assemble_order,
    cancel_build,
    complete_build,
    confirm_build_return,
    pick_build,
    print_build_pick_list,
    release_build,
)
from smartstock.assembly_parts import FAILED, REPLACED, change_component
from smartstock.catalog import create_product
from smartstock.fixture_data import (
    ADMINISTRATOR,
    COMPANY_A,
    LOCATION_A1_A01,
    OWNER,
    PRODUCT_A,
    VIEWER,
)
from smartstock.orders import cancel_order, list_orders
from smartstock.picking import confirm_return, dispatch_order
from smartstock.test_orders import balance, code, put_stock, run
from smartstock.test_receiving import signed_in_as


def make_bom(per_device: int = 2, device: str = "SS-DEVICE-1", *, produces=1, child_bom=None) -> str:
    component = frappe.db.get_value("SmartStock Company Product", PRODUCT_A, "item")
    shelf = frappe.db.get_value("SmartStock Location", LOCATION_A1_A01, "erpnext_warehouse")
    company = frappe.db.get_value("Warehouse", shelf, "company")
    item = frappe.get_doc({"doctype": "Item", "item_code": device, "item_name": "Assembled device", "item_group": "All Item Groups", "stock_uom": "Nos", "is_stock_item": 1})
    item.flags.ignore_permissions = True
    if not frappe.db.exists("Item", item.item_code):
        item.insert()
    if child_bom:
        component = frappe.db.get_value("BOM", child_bom, "item")
    bom = frappe.get_doc({"doctype": "BOM", "item": device, "quantity": produces, "company": company,
                          "items": [{"item_code": component, "qty": per_device, "rate": 10, "bom_no": child_bom}]})
    bom.flags.ignore_permissions = True
    bom.insert()
    bom.submit()
    return bom.name


class TestAssembly(IntegrationTestCase):
    def setUp(self):
        frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)

    def test_exception_posting_account_is_scoped_to_assembly(self):
        from smartstock import assembly_posting

        assembly_posting.check_identity()
        for doctype, action in (("Item", "write"), ("Stock Entry", "cancel"), ("Sales Order", "submit")):
            self.assertFalse(frappe.has_permission(doctype, action, user=assembly_posting.USER))
        previous = frappe.session.user
        wo = frappe._dict(name="WO", company="Fixture", wip_warehouse="Assembly")
        with self.assertRaises(frappe.PermissionError), assembly_posting.posting(wo):
            self.assertEqual(frappe.session.user, assembly_posting.USER)
            assembly_posting.restrict(frappe._dict(doctype="Stock Entry", company="Fixture",
                                                   stock_entry_type="Material Receipt"), "before_validate")
        self.assertEqual(frappe.session.user, previous)

    def test_release_reserves_every_component_and_a_shortage_reserves_nothing(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(5)
            bom = make_bom(2)
            short = release_build({"company_id": COMPANY_A, "bom": bom, "quantity": 3})
            self.assertEqual((short["status"], short["work_order"]), ("awaiting_stock", None))
            self.assertEqual(short["shortages"][0]["missing"], 1)
            self.assertEqual(balance(), ("5", "0", "5"))
            before = frappe.db.count("Work Order")
            done = release_build({"company_id": COMPANY_A, "bom": bom, "quantity": 2})
            self.assertEqual(done["status"], "released")
            self.assertEqual(balance(), ("5", "4", "1"))
            self.assertEqual(frappe.db.count("Work Order"), before + 1)
            self.assertEqual(frappe.db.get_value("Work Order", done["work_order"], "docstatus"), 1)
            # The last component piece cannot be claimed twice.
            late = release_build({"company_id": COMPANY_A, "bom": bom, "quantity": 1})
            self.assertEqual(late["status"], "awaiting_stock")
            self.assertEqual(balance(), ("5", "4", "1"))

    def test_only_an_approved_bom_of_the_company_and_a_valid_quantity(self):
        with signed_in_as(ADMINISTRATOR):
            self.assertEqual(code(self, lambda: release_build({"company_id": COMPANY_A, "bom": "BOM-NOPE", "quantity": 1})), "bom_not_approved")
            bom = make_bom(1)
            for quantity in (0, -1, True, "2", 10**6):
                self.assertEqual(code(self, lambda q=quantity: release_build({"company_id": COMPANY_A, "bom": bom, "quantity": q})), "validation_error")

    def test_other_roles_cannot_release_a_build(self):
        for actor in (OWNER, VIEWER):
            with signed_in_as(actor):
                self.assertEqual(code(self, lambda: release_build({"company_id": COMPANY_A, "bom": "x", "quantity": 1})), "permission_denied")

    def test_a_multilevel_bom_scales_batch_sizes_and_consumes_the_leaf_components(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(8)
            child = make_bom(6, "SS-SUBASSEMBLY", produces=3)
            parent = make_bom(4, "SS-FINAL-DEVICE", produces=2, child_bom=child)
            result = release_build({"company_id": COMPANY_A, "bom": parent, "quantity": 2})
            self.assertEqual(result["status"], "released")
            self.assertEqual([row["quantity"] for row in result["reservations"]], [8])
            self.assertEqual(balance(), ("8", "8", "0"))
            build = {"company_id": COMPANY_A, "work_order": result["work_order"]}
            pick_build({**build, "operation_reference": "nested-pick"})
            complete_build({**build, "operation_reference": "nested-complete"})
            self.assertEqual(device_qty("SS-SUBASSEMBLY"), 0)
            self.assertEqual(device_qty("SS-FINAL-DEVICE"), 2)
            self.assertEqual(balance(), ("0", "0", "0"))


def shelf_and_wip(work_order):
    wip = frappe.db.get_value("Work Order", work_order, "wip_warehouse")
    item = frappe.db.get_value("SmartStock Company Product", PRODUCT_A, "item")
    bin_ = frappe.db.get_value("Bin", {"warehouse": wip, "item_code": item}, ["actual_qty", "reserved_stock"], as_dict=True)
    return (int(bin_.actual_qty), int(bin_.reserved_stock or 0)) if bin_ else (0, 0)


def device_qty(item="SS-DEVICE-1"):
    return int(frappe.db.sql("select coalesce(sum(actual_qty),0) from `tabBin` where item_code=%s", item)[0][0])


class TestAssemblyFlow(IntegrationTestCase):
    def setUp(self):
        frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)

    def test_pick_then_complete_consumes_once_and_receives_one_device(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(5)
            built = release_build({"company_id": COMPANY_A, "bom": make_bom(2), "quantity": 2})
            wo = built["work_order"]
            self.assertEqual(code(self, lambda: complete_build({"company_id": COMPANY_A, "work_order": wo, "operation_reference": "c-1"})), "work_order_state")
            picked = pick_build({"company_id": COMPANY_A, "work_order": wo, "operation_reference": "p-1"})
            self.assertEqual(picked["status"], "picked")
            self.assertEqual(balance(), ("1", "0", "1"))
            self.assertEqual(shelf_and_wip(wo), (4, 4))
            self.assertEqual(pick_build({"company_id": COMPANY_A, "work_order": wo, "operation_reference": "p-1"})["status"], "picked")
            self.assertEqual(shelf_and_wip(wo), (4, 4))
            done = complete_build({"company_id": COMPANY_A, "work_order": wo, "operation_reference": "c-1"})
            self.assertEqual((done["status"], done["produced"]), ("completed", 2))
            self.assertEqual(shelf_and_wip(wo), (0, 0))
            self.assertEqual(device_qty(), 2)
            entries = frappe.db.count("Stock Entry")
            again = complete_build({"company_id": COMPANY_A, "work_order": wo, "operation_reference": "c-1"})
            self.assertEqual(again, done)
            self.assertEqual(frappe.db.count("Stock Entry"), entries)
            self.assertEqual(device_qty(), 2)
            self.assertEqual(balance(), ("1", "0", "1"))

    def test_cancel_before_pick_frees_the_part_for_a_waiting_build(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(2)
            bom = make_bom(2)
            first = release_build({"company_id": COMPANY_A, "bom": bom, "quantity": 1})
            waiting = release_build({"company_id": COMPANY_A, "bom": bom, "quantity": 1})
            self.assertEqual(waiting["status"], "awaiting_stock")
            self.assertEqual(cancel_build({"company_id": COMPANY_A, "work_order": first["work_order"]})["status"], "cancelled")
            self.assertEqual(balance(), ("2", "0", "2"))
            self.assertEqual(release_build({"company_id": COMPANY_A, "bom": bom, "quantity": 1})["status"], "released")

    def test_cancel_after_pick_frees_the_part_only_after_the_return(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(2)
            bom = make_bom(2)
            wo = release_build({"company_id": COMPANY_A, "bom": bom, "quantity": 1})["work_order"]
            pick_build({"company_id": COMPANY_A, "work_order": wo, "operation_reference": "p-2"})
            self.assertEqual(cancel_build({"company_id": COMPANY_A, "work_order": wo})["status"], "return_pending")
            self.assertEqual(release_build({"company_id": COMPANY_A, "bom": bom, "quantity": 1})["status"], "awaiting_stock")
            self.assertEqual(code(self, lambda: complete_build({"company_id": COMPANY_A, "work_order": wo, "operation_reference": "c-2"})), "work_order_state")
            self.assertEqual(confirm_build_return({"company_id": COMPANY_A, "work_order": wo, "inspected": True})["status"], "cancelled")
            self.assertEqual(balance(), ("2", "0", "2"))
            self.assertEqual(shelf_and_wip(wo), (0, 0))
            self.assertEqual(release_build({"company_id": COMPANY_A, "bom": bom, "quantity": 1})["status"], "released")


class TestAssemblyToOrder(IntegrationTestCase):
    def setUp(self):
        frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)

    def device_order(self, quantity=1):
        product = create_product({"company_id": COMPANY_A, "sku": "DEV-001", "name": "Assembled PC", "unit_code": "pcs"})
        device = frappe.db.get_value("SmartStock Company Product", product["product_id"], "item")
        bom = make_bom(2, device)
        run(f"A-1\ti1\t2026-12-01\tDEV-001\t{quantity}")
        order = list_orders(COMPANY_A)["orders"][0]["order_id"]
        return order, bom, device

    def test_quarantined_part_stays_unavailable_through_supervised_cancellation(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(2)
            order, bom, _ = self.device_order()
            wo = assemble_order({"company_id": COMPANY_A, "order_id": order, "bom": bom})["work_order"]
            build = {"company_id": COMPANY_A, "work_order": wo}
            pick_build({**build, "operation_reference": "pick"})
            item = frappe.db.get_value("SmartStock Company Product", PRODUCT_A, "item")
            fail = {**build, "item_code": item, "serial": "", "reason": "damaged", "operation_reference": "failure"}
            paused = change_component(fail, FAILED)
            self.assertEqual(paused["status"], "paused")
            sheet = print_build_pick_list(COMPANY_A, wo, locale="en")["html"]
            self.assertIn("Replacement needed", sheet)
            self.assertNotIn("<td>2</td>", sheet)
            self.assertEqual(paused["shortages"], [{"item_code": item, "missing": 1}])
            self.assertEqual(paused["components"], [{"item_code": item, "serials": [], "quantity": 1}])
            self.assertEqual(list_orders(COMPANY_A)["orders"][0]["build"], paused)
            self.assertEqual(change_component(fail, FAILED), paused)
            self.assertEqual(code(self, lambda: change_component({**fail, "reason": "changed"}, FAILED)), "work_order_state")
            self.assertEqual(code(self, lambda: complete_build({**build, "operation_reference": "stop"})), "work_order_state")
            replace = {**build, "item_code": item, "serial": "", "operation_reference": "replacement"}
            self.assertEqual(code(self, lambda: change_component(replace, REPLACED)), "work_order_state")
            self.assertEqual(shelf_and_wip(wo), (1, 1))
            self.assertEqual(cancel_build(build)["status"], "return_pending")
            self.assertEqual(code(self, lambda: confirm_build_return(build)), "validation_error")
            self.assertEqual(balance(), ("0", "0", "0"))
            for _ in range(2):
                self.assertEqual(confirm_build_return({**build, "inspected": True})["status"], "cancelled")
            self.assertEqual(list_orders(COMPANY_A)["orders"][0]["status"], "cancelled")
            self.assertEqual(balance(), ("1", "0", "1"))
            self.assertEqual(shelf_and_wip(wo), (0, 0))
        with signed_in_as(VIEWER):
            self.assertEqual(code(self, lambda: cancel_build(build)), "permission_denied")
            self.assertEqual(code(self, lambda: change_component(fail, FAILED)), "permission_denied")

    def test_damage_found_during_return_is_quarantined_once(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(2)
            order, bom, _ = self.device_order()
            wo = assemble_order({"company_id": COMPANY_A, "order_id": order, "bom": bom})["work_order"]
            build = {"company_id": COMPANY_A, "work_order": wo}
            pick_build({**build, "operation_reference": "pick"})
            cancel_build(build)
            item = frappe.db.get_value("SmartStock Company Product", PRODUCT_A, "item")
            failure = {**build, "item_code": item, "reason": "damaged on removal", "operation_reference": "inspection"}
            for _ in range(2):
                result = change_component(failure, FAILED)
                self.assertEqual(result["status"], "return_pending")
                self.assertEqual(len(result["failures"]), 1)
            self.assertEqual(shelf_and_wip(wo), (1, 1))
            confirm_build_return({**build, "inspected": True})
            self.assertEqual(balance(), ("1", "0", "1"))
            self.assertEqual(shelf_and_wip(wo), (0, 0))

    def test_failed_gpu_replaced_by_serial_and_consumed_once(self):
        from uuid import uuid4

        from smartstock.fixture_data import BOTH_RECEIVER, COMPANY_B, WAREHOUSE_A1
        from smartstock.receipts import post_receipt
        from smartstock.stock_reads import QUARANTINE
        from smartstock.test_invitations import acting_as

        with signed_in_as(ADMINISTRATOR):
            frappe.db.set_single_value("Stock Settings", "enable_serial_and_batch_no_for_item", 1)
            frappe.db.set_single_value("Stock Settings", "auto_create_serial_and_batch_bundle_for_outward", 1)
            product = create_product({"company_id": COMPANY_A, "sku": "BUILD-GPU", "name": "GPU",
                                      "tracking": "serial", "unit_code": "pcs", "approved_rate": "10.00"})
            item = frappe.db.get_value("SmartStock Company Product", product["product_id"], "item")
            device = create_product({"company_id": COMPANY_A, "sku": "BUILD-PC", "name": "PC",
                                     "tracking": "serial", "unit_code": "pcs"})
            pc = frappe.db.get_value("SmartStock Company Product", device["product_id"], "item")
            shelf = frappe.db.get_value("SmartStock Location", LOCATION_A1_A01, "erpnext_warehouse")
            company = frappe.db.get_value("Warehouse", shelf, "company")
            ram = frappe.db.get_value("SmartStock Company Product", PRODUCT_A, "item")
            put_stock(2)
            bom = frappe.get_doc({"doctype": "BOM", "item": pc, "quantity": 1, "company": company,
                                  "items": [{"item_code": item, "qty": 1, "rate": 10},
                                            {"item_code": ram, "qty": 2, "rate": 10}]})
            bom.flags.ignore_permissions = True
            bom.insert()
            bom.submit()

            def receive(serial):
                with acting_as(BOTH_RECEIVER):
                    post_receipt({"company_id": COMPANY_A, "product_id": product["product_id"],
                                  "warehouse_id": WAREHOUSE_A1, "location_id": LOCATION_A1_A01,
                                  "operation_ref": str(uuid4()), "quantity": "1", "expected_unit_code": "pcs",
                                  "serial_numbers": [serial]})

            receive("GPU-OLD")
            run("BUILD-01\ti1\t2026-12-01\tBUILD-PC\t1")
            order = list_orders(COMPANY_A)["orders"][0]["order_id"]
            wo = assemble_order({"company_id": COMPANY_A, "order_id": order, "bom": bom.name})["work_order"]
            build = {"company_id": COMPANY_A, "work_order": wo}
            self.assertEqual(code(self, lambda: release_build({"company_id": COMPANY_A, "bom": bom.name,
                                                               "quantity": 2})), "validation_error")
            self.assertIn("GPU-OLD", print_build_pick_list(COMPANY_A, wo)["html"])
            self.assertEqual(list_orders(COMPANY_A)["orders"][0]["build"]["reserved_serials"], ["GPU-OLD"])
            pick = {**build, "operation_reference": "pick"}
            for scans in ([], ["GPU-WRONG"], ["GPU-OLD", "GPU-OLD"]):
                self.assertEqual(code(self, lambda: pick_build({**pick, "serial_numbers": scans})), "validation_error")
            pick_build({**pick, "serial_numbers": ["GPU-OLD"]})
            fail = {**build, "item_code": item, "serial": "GPU-OLD", "reason": "bad port", "operation_reference": "fail"}
            foreign = {**fail, "company_id": COMPANY_B}
            self.assertEqual(code(self, lambda: change_component(foreign, FAILED)), "permission_denied")
            self.assertEqual(code(self, lambda: cancel_build({**build, "company_id": COMPANY_B})), "permission_denied")
            self.assertEqual(code(self, lambda: change_component({**fail, "serial": "GPU-OTHER"}, FAILED)), "validation_error")
            self.assertEqual(change_component(fail, FAILED)["status"], "paused")
            self.assertEqual(shelf_and_wip(wo), (2, 2))
            quarantine = frappe.db.get_value("Warehouse", {"company": company, "warehouse_name": QUARANTINE})
            self.assertTrue(quarantine)
            self.assertEqual(frappe.db.get_value("Serial No", "GPU-OLD", "warehouse"), quarantine)
            receive("GPU-NEW")
            replacement = {**build, "item_code": item, "serial": "GPU-NEW", "operation_reference": "replace"}
            self.assertEqual(code(self, lambda: change_component({**replacement, "serial": "GPU-OLD"}, REPLACED)), "work_order_state")
            for _ in range(2):
                self.assertEqual(change_component(replacement, REPLACED)["status"], "picked")
            wip = frappe.db.get_value("Work Order", wo, "wip_warehouse")
            self.assertEqual(frappe.db.get_value("Serial No", "GPU-NEW", "warehouse"), wip)
            self.assertEqual(frappe.db.get_value("Bin", {"warehouse": wip, "item_code": item}, "reserved_stock"), 1)
            self.assertEqual(shelf_and_wip(wo), (2, 2))
            complete_build({**build, "operation_reference": "complete"})
            result = list_orders(COMPANY_A)["orders"][0]["build"]
            self.assertEqual(result["status"], "completed")
            self.assertEqual(len(result["finished_serials"]), 1)
            self.assertEqual(result["failures"], [{"item_code": item, "serial": "GPU-OLD", "reason": "bad port",
                                                   "replacement_serial": "GPU-NEW"}])
            self.assertIn({"item_code": item, "quantity": 1, "serials": ["GPU-NEW"]}, result["components"])
            self.assertEqual(frappe.db.get_value("Serial No", "GPU-OLD", "warehouse"), quarantine)
            self.assertFalse(frappe.db.get_value("Serial No", "GPU-NEW", "warehouse"))
            dispatch_order({"company_id": COMPANY_A, "order_id": order})
            self.assertFalse(frappe.db.get_value("Serial No", result["finished_serials"][0], "warehouse"))

    def test_an_assembled_device_goes_from_component_pick_through_dispatch(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(5)
            order, bom, device = self.device_order()
            started = assemble_order({"company_id": COMPANY_A, "order_id": order, "bom": bom})
            self.assertEqual(started["status"], "assembling")
            wo = started["work_order"]
            self.assertEqual(assemble_order({"company_id": COMPANY_A, "order_id": order, "bom": bom})["work_order"], wo)
            self.assertEqual(code(self, lambda: dispatch_order({"company_id": COMPANY_A, "order_id": order})), "order_state")
            self.assertEqual(code(self, lambda: cancel_order({"company_id": COMPANY_A, "order_id": order})), "order_state")
            pick_build({"company_id": COMPANY_A, "work_order": wo, "operation_reference": "p"})
            complete_build({"company_id": COMPANY_A, "work_order": wo, "operation_reference": "c"})
            self.assertEqual(list_orders(COMPANY_A)["orders"][0]["status"], "picked")
            sales_order = frappe.db.get_value("SmartStock Order", order, "sales_order")
            self.assertTrue(sales_order)
            shipped = dispatch_order({"company_id": COMPANY_A, "order_id": order})
            self.assertEqual(shipped["status"], "dispatched")
            self.assertEqual(device_qty(device), 0)
            self.assertEqual(balance(), ("3", "0", "3"))
            note = frappe.get_doc("Delivery Note", shipped["delivery_note"])
            self.assertEqual((note.items[0].item_code, int(note.items[0].qty), note.items[0].against_sales_order), (device, 1, sales_order))
            self.assertEqual(int(frappe.db.get_value("Work Order", wo, "produced_qty")), 1)

    def test_a_short_build_leaves_the_order_imported_and_a_wrong_bom_is_refused(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(1)
            order, bom, device = self.device_order()
            short = assemble_order({"company_id": COMPANY_A, "order_id": order, "bom": bom})
            self.assertEqual((short["status"], short["work_order"]), ("imported", None))
            self.assertEqual(short["skus"][short["shortages"][0]["item_code"]], "RAM-001")
            self.assertEqual(balance(), ("1", "0", "1"))
            put_stock(4)
            other = make_bom(1, "SS-OTHER-1")
            self.assertEqual(code(self, lambda: assemble_order({"company_id": COMPANY_A, "order_id": order, "bom": other})), "bom_mismatch")
            self.assertEqual(balance(), ("5", "0", "5"))
            self.assertEqual(assemble_order({"company_id": COMPANY_A, "order_id": order, "bom": bom})["status"], "assembling")

    def test_cancelling_after_the_build_releases_the_finished_unit_for_sale(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(2)
            order, bom, device = self.device_order()
            wo = assemble_order({"company_id": COMPANY_A, "order_id": order, "bom": bom})["work_order"]
            pick_build({"company_id": COMPANY_A, "work_order": wo, "operation_reference": "p"})
            complete_build({"company_id": COMPANY_A, "work_order": wo, "operation_reference": "c"})
            self.assertEqual(cancel_order({"company_id": COMPANY_A, "order_id": order})["status"], "return_pending")
            self.assertEqual(confirm_return({"company_id": COMPANY_A, "order_id": order})["status"], "cancelled")
            self.assertEqual(device_qty(device), 1)
            reserved = frappe.db.sql("select coalesce(sum(reserved_stock),0) from `tabBin` where item_code=%s", device)[0][0]
            self.assertEqual(int(reserved), 0)
            self.assertEqual(balance(), ("0", "0", "0"))

    def test_without_a_bom_the_default_approved_one_of_the_product_is_used(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(5)
            order, bom, device = self.device_order()
            started = assemble_order({"company_id": COMPANY_A, "order_id": order})
            self.assertEqual(started["status"], "assembling")
            self.assertEqual(frappe.db.get_value("Work Order", started["work_order"], "bom_no"), bom)

    def test_a_product_without_a_default_bom_cannot_be_assembled(self):
        with signed_in_as(ADMINISTRATOR):
            create_product({"company_id": COMPANY_A, "sku": "DEV-002", "name": "No BOM", "unit_code": "pcs"})
            run("N-1\ti1\t2026-12-01\tDEV-002\t1")
            order = list_orders(COMPANY_A)["orders"][0]["order_id"]
            self.assertEqual(code(self, lambda: assemble_order({"company_id": COMPANY_A, "order_id": order})), "bom_not_found")


class TestBuildPickList(IntegrationTestCase):
    def setUp(self):
        frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)

    def test_the_parts_list_shows_shelf_sku_and_quantity_before_and_after_picking_and_changes_no_stock(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(5)
            wo = release_build({"company_id": COMPANY_A, "bom": make_bom(2), "quantity": 2})["work_order"]
            entries = frappe.db.count("Stock Entry")
            before = print_build_pick_list(COMPANY_A, wo)["html"]
            for text in ("Kommissionierliste Montage", "A-01", "RAM-001", "<td>4</td>"):
                self.assertIn(text, before)
            self.assertEqual(balance(), ("5", "4", "1"))
            pick_build({"company_id": COMPANY_A, "work_order": wo, "operation_reference": "p"})
            after = print_build_pick_list(COMPANY_A, wo)["html"]
            self.assertIn("A-01", after)
            self.assertIn("<td>4</td>", after)
            self.assertEqual(frappe.db.count("Stock Entry"), entries + 1)
            self.assertEqual(print_build_pick_list(COMPANY_A, wo, "pdf")["document"], "build_pick_list")
            self.assertEqual(code(self, lambda: print_build_pick_list(COMPANY_A, wo, "doc")), "validation_error")

    def test_other_roles_cannot_print_it(self):
        for actor in (OWNER, VIEWER):
            with signed_in_as(actor):
                self.assertEqual(code(self, lambda: print_build_pick_list(COMPANY_A, "x")), "permission_denied")
