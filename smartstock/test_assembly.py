"""Assembly tests. Run on a fixture site: bench run-tests --app smartstock."""

from uuid import uuid4
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from smartstock import assembly_inspections, inventory_trace, repairs
from smartstock.assembly_quality_rules import REQUIRED_PC_CHECKS
from smartstock.test_invitations import acting_as
from smartstock.assembly import (
    assemble_order,
    cancel_build,
    complete_build,
    completion_options,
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
    COMPANY_B,
    LOCATION_A1_A01,
    OWNER,
    PRODUCT_A,
    VIEWER,
)
from smartstock.orders import cancel_order, list_orders
from smartstock.picking import confirm_return, dispatch_order, get_pick_list
from smartstock.quotes import create_customer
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
            # Enabling the revision requirement for another company must not affect this client.
            with patch.dict(frappe.conf, {"smartstock_require_build_return_revision": {COMPANY_B: True}}):
                self.assertEqual(
                    confirm_build_return({"company_id": COMPANY_A, "work_order": wo, "inspected": True})["status"],
                    "cancelled",
                )
            self.assertEqual(balance(), ("2", "0", "2"))
            self.assertEqual(shelf_and_wip(wo), (0, 0))
            self.assertEqual(release_build({"company_id": COMPANY_A, "bom": bom, "quantity": 1})["status"], "released")


class TestAssemblyToOrder(IntegrationTestCase):
    def setUp(self):
        frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)

    def device_order(self, quantity=1, tracking="none"):
        product = create_product({"company_id": COMPANY_A, "sku": "DEV-001", "name": "Assembled PC",
                                  "unit_code": "pcs", "tracking": tracking})
        device = frappe.db.get_value("SmartStock Company Product", product["product_id"], "item")
        bom = make_bom(2, device)
        run(f"A-1\ti1\t2026-12-01\tDEV-001\t{quantity}")
        order = list_orders(COMPANY_A)["orders"][0]["order_id"]
        return order, bom, device

    def test_supervised_return_releases_uncollected_spare(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(3)
            order, bom, _ = self.device_order()
            wo = assemble_order({"company_id": COMPANY_A, "order_id": order, "bom": bom})["work_order"]
            build = {"company_id": COMPANY_A, "work_order": wo}
            pick_build({**build, "operation_reference": "pick"})
            item = frappe.db.get_value("SmartStock Company Product", PRODUCT_A, "item")
            paused = change_component({**build, "item_code": item, "serial": "", "reason": "fault",
                                       "operation_reference": "failure"}, FAILED)
            spare = paused["replacement"]["reservation"]
            cancel_build(build)
            self.assertEqual(frappe.db.get_value("Stock Reservation Entry", spare, "docstatus"), 1)
            confirm_build_return({**build, "inspected": True})
            self.assertEqual(frappe.db.get_value("Stock Reservation Entry", spare, "docstatus"), 2)

    def test_competing_custom_orders_cannot_reserve_the_last_part_twice(self):
        with signed_in_as(ADMINISTRATOR):
            frappe.db.set_single_value("Stock Settings", "enable_serial_and_batch_no_for_item", 1)
            put_stock(1)
            device = create_product({"company_id": COMPANY_A, "sku": "CUSTOM-ONE", "name": "Custom PC",
                                     "tracking": "serial", "unit_code": "pcs"})
            pc = frappe.db.get_value("SmartStock Company Product", device["product_id"], "item")
            for reference in ("FIRST", "SECOND"):
                run(f"{reference}\ti1\t2026-12-01\tCUSTOM-ONE\t1")
            first, second = list_orders(COMPANY_A)["orders"]
            spec = {"company_id": COMPANY_A, "components": [{"product_id": PRODUCT_A, "quantity": 1}]}
            self.assertTrue(assemble_order({**spec, "order_id": first["order_id"]})["work_order"])
            self.assertFalse(frappe.db.get_value("Item", pc, "default_bom"))
            short = assemble_order({**spec, "order_id": second["order_id"]})
            self.assertIsNone(short["work_order"])
            self.assertEqual(short["shortages"][0]["available"], 0)
            self.assertEqual(frappe.db.count("BOM", {"item": pc}), 1)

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
            printed = print_build_pick_list(COMPANY_A, wo, locale="en")
            self.assertEqual(printed["scope"], {"company_id": COMPANY_A, "work_order": wo, "locale": "en"})
            sheet = printed["html"]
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
            old_revision = list_orders(COMPANY_A)["orders"][0]["build"]["return_revision"]
            item = frappe.db.get_value("SmartStock Company Product", PRODUCT_A, "item")
            failure = {**build, "item_code": item, "reason": "damaged on removal", "operation_reference": "inspection"}
            for _ in range(2):
                result = change_component(failure, FAILED)
                self.assertEqual(result["status"], "return_pending")
                self.assertEqual(len(result["failures"]), 1)
            self.assertEqual(shelf_and_wip(wo), (1, 1))
            current_revision = list_orders(COMPANY_A)["orders"][0]["build"]["return_revision"]
            self.assertNotEqual(current_revision, old_revision)
            self.assertEqual(result["return_revision"], current_revision)
            return_entries = {"remarks": ["like", f"SmartStock return of {wo} by %"], "docstatus": 1}
            before = frappe.db.count("Stock Entry", return_entries)
            self.assertEqual(code(self, lambda: confirm_build_return({
                **build, "inspected": True, "return_revision": old_revision,
            })), "build_return_changed")
            self.assertEqual(frappe.db.count("Stock Entry", return_entries), before)
            self.assertEqual(shelf_and_wip(wo), (1, 1))

            with patch.dict(frappe.conf, {"smartstock_require_build_return_revision": {COMPANY_A: True}}):
                self.assertEqual(code(self, lambda: confirm_build_return({**build, "inspected": True})),
                                 "build_return_changed")
                self.assertEqual(frappe.db.count("Stock Entry", return_entries), before)
                self.assertEqual(shelf_and_wip(wo), (1, 1))
                for _ in range(2):
                    self.assertEqual(confirm_build_return({
                        **build, "inspected": True, "return_revision": current_revision,
                    })["status"], "cancelled")
            self.assertEqual(frappe.db.count("Stock Entry", return_entries), before + 1)
            self.assertEqual(balance(), ("1", "0", "1"))
            self.assertEqual(shelf_and_wip(wo), (0, 0))

    def test_dynamic_build_reserves_spare_and_traces_replacement(self):
        self._gpu_swap(custom=True)

    def test_failed_gpu_replaced_by_serial_and_consumed_once(self):
        self._gpu_swap(custom=False)

    def _gpu_swap(self, custom):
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

            if custom:
                receive("GPU-OLD")
            else:
                from smartstock import suppliers

                supplier = suppliers.add_supplier({"company_id": COMPANY_A, "name": "GPU Vendor"})
                purchase = suppliers.create_supplier_order({
                    "company_id": COMPANY_A, "supplier_id": supplier["supplier_id"],
                    "product_id": product["product_id"], "quantity": 1,
                })
                receipt = suppliers.receive_supplier_order({
                    "company_id": COMPANY_A, "order_id": purchase["order_id"],
                    "reference": "GPU receipt", "location_id": LOCATION_A1_A01,
                    "lines": [{"product_id": product["product_id"], "quantity": 1, "serial_numbers": ["GPU-OLD"]}],
                })
            if custom:
                from smartstock.pc_builds import create_order
                from smartstock.members import update_member
                customer = create_customer({"company_id": COMPANY_A, "display_name": "Test PC buyer",
                                            "shipping_address": "10 Test Street", "destination_country": "DE"})
                frappe.db.set_value("SmartStock Company Product", device["product_id"], "sales_rate", 950)
                frappe.db.set_value("Item", pc, "warranty_period", 365)
                frappe.db.set_value("Item", item, "warranty_period", 730)
                create = {"company_id": COMPANY_A, "customer_id": customer["customer_id"],
                          "product_id": device["product_id"], "operation_ref": str(uuid4())}
                update_member({"company_id": COMPANY_A, "user": BOTH_RECEIVER, "configure_pc": 1})
                with acting_as(BOTH_RECEIVER):
                    order = create_order(create)["order_id"]
                    self.assertEqual(create_order(create)["order_id"], order)
            else:
                run("BUILD-01\ti1\t2026-12-01\tBUILD-PC\t1")
                order = list_orders(COMPANY_A)["orders"][0]["order_id"]
            spec = {"company_id": COMPANY_A, "order_id": order, "bom": bom.name}
            if custom:
                from smartstock.pc_builds import workspace
                self.assertEqual(workspace(COMPANY_A)["orders"][0]["sku"], "BUILD-PC")
                del spec["bom"]
                spec["components"] = [{"product_id": product["product_id"], "quantity": 1},
                                      {"product_id": PRODUCT_A, "quantity": 3}]
                self.assertEqual(assemble_order(spec)["shortages"][0]["missing"], 1)
                self.assertEqual(frappe.db.count("BOM", {"item": pc}), 1)
                spec["components"][1]["quantity"] = 2
            if custom:
                with acting_as(BOTH_RECEIVER):
                    self.assertEqual(assemble_order({**spec, "save_only": True})["status"], "saved")
                    wo = assemble_order(spec)["work_order"]
                    self.assertEqual(code(self, lambda: pick_build({"company_id": COMPANY_A,
                        "work_order": wo, "operation_reference": "denied"})), "permission_denied")
                self.assertEqual(frappe.db.get_value("Item", pc, "default_bom"), bom.name)
                update_member({"company_id": COMPANY_A, "user": BOTH_RECEIVER, "configure_pc": 0, "assemble_pc": 1})
            else:
                wo = assemble_order(spec)["work_order"]
            build = {"company_id": COMPANY_A, "work_order": wo}
            self.assertEqual(code(self, lambda: release_build({"company_id": COMPANY_A, "bom": bom.name,
                                                               "quantity": 2})), "validation_error")
            self.assertIn("GPU-OLD", print_build_pick_list(COMPANY_A, wo)["html"])
            self.assertEqual(list_orders(COMPANY_A)["orders"][0]["build"]["reserved_serials"], ["GPU-OLD"])
            pick = {**build, "operation_reference": "pick"}
            for scans in ([], ["GPU-WRONG"], ["GPU-OLD", "GPU-OLD"]):
                self.assertEqual(code(self, lambda: pick_build({**pick, "serial_numbers": scans})), "validation_error")
            with acting_as(BOTH_RECEIVER if custom else ADMINISTRATOR):
                pick_build({**pick, "serial_numbers": ["GPU-OLD"]})
            fail = {**build, "item_code": item, "serial": "GPU-OLD", "reason": "bad port", "operation_reference": "fail"}
            foreign = {**fail, "company_id": COMPANY_B}
            self.assertEqual(code(self, lambda: change_component(foreign, FAILED)), "permission_denied")
            self.assertEqual(code(self, lambda: cancel_build({**build, "company_id": COMPANY_B})), "permission_denied")
            self.assertEqual(code(self, lambda: change_component({**fail, "serial": "GPU-OTHER"}, FAILED)), "validation_error")
            if custom:
                receive("GPU-NEW")
            paused = change_component(fail, FAILED)
            self.assertEqual(paused["status"], "paused")
            if custom:
                self.assertEqual(paused["replacement"]["serial"], "GPU-NEW")
                self.assertEqual(frappe.db.get_value("Bin", {"warehouse": shelf, "item_code": item}, "reserved_stock"), 1)
            self.assertEqual(shelf_and_wip(wo), (2, 2))
            quarantine = frappe.db.get_value("Warehouse", {"company": company, "warehouse_name": QUARANTINE})
            self.assertTrue(quarantine)
            self.assertEqual(frappe.db.get_value("Serial No", "GPU-OLD", "warehouse"), quarantine)
            from smartstock.stock_reads import list_shelf_contents
            from smartstock.supplier_rma import advance

            def isolated():
                return list_shelf_contents(COMPANY_A, search="GPU-OLD")["supplier_rmas"][0]

            case = isolated()
            self.assertEqual(case["status"], "isolated")
            key = case["unit_key"]
            self.assertEqual(code(self, lambda: advance(COMPANY_A, key, "sent", "wrong")), "validation_error")
            if custom:
                self.assertFalse(case["options"])
            else:
                self.assertEqual(code(self, lambda: advance(COMPANY_A, key, "credited")), "rma_state")
                with acting_as(VIEWER):
                    self.assertEqual(code(self, lambda: advance(COMPANY_A, key, "sent")), "permission_denied")
                advance(COMPANY_A, key, "sent", receipt["receipt_stock_entry"])
                self.assertEqual(isolated()["supplier_name"], "GPU Vendor")
                self.assertEqual(isolated()["status"], "sent")
                advance(COMPANY_A, key, "replaced")
                self.assertEqual(isolated()["status"], "replaced")
                self.assertEqual(code(self, lambda: advance(COMPANY_A, key, "credited")), "rma_state")
                receive("GPU-NEW")
            replacement = {**build, "item_code": item, "serial": "GPU-NEW", "operation_reference": "replace"}
            self.assertEqual(code(self, lambda: change_component({**replacement, "serial": "GPU-OLD"}, REPLACED)), "work_order_state")
            for _ in range(2):
                self.assertEqual(change_component(replacement, REPLACED)["status"], "picked")
            wip = frappe.db.get_value("Work Order", wo, "wip_warehouse")
            self.assertEqual(frappe.db.get_value("Serial No", "GPU-NEW", "warehouse"), wip)
            self.assertEqual(frappe.db.get_value("Bin", {"warehouse": wip, "item_code": item}, "reserved_stock"), 1)
            self.assertEqual(shelf_and_wip(wo), (2, 2))
            complete_build({**build, "operation_reference": "complete", "device_serial": "BUILD-PC-001"})
            result = list_orders(COMPANY_A)["orders"][0]["build"]
            self.assertEqual(result["status"], "completed")
            self.assertEqual(result["finished_serials"], ["BUILD-PC-001"])
            self.assertEqual(result["failures"], [{"item_code": item, "serial": "GPU-OLD", "reason": "bad port",
                                                   "replacement_serial": "GPU-NEW"}])
            self.assertIn({"item_code": item, "quantity": 1, "serials": ["GPU-NEW"]}, result["components"])
            self.assertEqual(frappe.db.get_value("Serial No", "GPU-OLD", "warehouse"), quarantine)
            self.assertFalse(frappe.db.get_value("Serial No", "GPU-NEW", "warehouse"))
            dispatch_order({"company_id": COMPANY_A, "order_id": order})
            self.assertFalse(frappe.db.get_value("Serial No", result["finished_serials"][0], "warehouse"))
            if custom:
                from smartstock.warranty import lookup
                from smartstock.invoice import issue_invoice
                billed = issue_invoice({"company_id": COMPANY_A, "order_id": order, "operation_reference": "pc-sale"})
                frappe.db.set_value("Item", item, "warranty_period", 10)
                trace = lookup(COMPANY_A, "GPU-NEW")
                self.assertEqual(trace["device"], "BUILD-PC-001")
                self.assertEqual(trace["sales"][0].name, billed["invoice"])
                self.assertEqual(trace["sales"][0].days, 730)
                self.assertEqual(lookup(COMPANY_A, "BUILD-PC-001")["sales"][0].days, 365)
                self.assertEqual(lookup(COMPANY_A, "GPU-OLD")["sales"], [])
                self.assertEqual(code(self, lambda: lookup(COMPANY_B, "GPU-NEW")), "permission_denied")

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

    def test_component_estimates_follow_membership_and_configuration_access(self):
        from smartstock.fixture_data import BOTH_RECEIVER
        from smartstock.pc_builds import workspace

        # End the transaction before the next browser session can commit these grants.
        with signed_in_as(ADMINISTRATOR):
            for user in (BOTH_RECEIVER, OWNER):
                frappe.db.set_value("SmartStock Company Membership", {"company": COMPANY_A, "user": user},
                                    "configure_pc", 1)
            for user in (ADMINISTRATOR, OWNER, BOTH_RECEIVER):
                with acting_as(user):
                    products = workspace(COMPANY_A)["products"]
                    self.assertTrue(products)
                    for product in products:
                        self.assertEqual("cost" in product, user != BOTH_RECEIVER)

    def test_finished_device_inspection_preserves_failed_result_and_separate_retest(self):
        with signed_in_as(ADMINISTRATOR):
            put_stock(5)
            order, bom, device = self.device_order()
            wo = assemble_order({"company_id": COMPANY_A, "order_id": order, "bom": bom})["work_order"]
            checks = [{"check": name, "result": "fail" if name == "memory" else "pass", "evidence_reference": f"FIX-{name}"}
                      for name in REQUIRED_PC_CHECKS]
            request = {"company_id": COMPANY_A, "order_id": order, "operation_reference": str(uuid4()),
                       "device_serial": "FIXTURE-DEVICE-001", "checks": checks}
            self.assertEqual(code(self, lambda: assembly_inspections.record(request)), "assembly_inspection_state")
            pick_build({"company_id": COMPANY_A, "work_order": wo, "operation_reference": "p"})
            build = complete_build({"company_id": COMPANY_A, "work_order": wo, "operation_reference": "c"})
            before = {table: frappe.db.count(table) for table in ("Delivery Note", "Stock Entry", "Stock Ledger Entry")}
            with acting_as(VIEWER):
                self.assertEqual(code(self, lambda: assembly_inspections.record(request)), "permission_denied")
                self.assertEqual(code(self, lambda: assembly_inspections.latest(COMPANY_A, order)), "permission_denied")
            self.assertEqual(assembly_inspections.latest(COMPANY_A, order), {"work_order": wo, "can_record": True, "latest": None})
            self.assertEqual(code(self, lambda: assembly_inspections.record({**request, "checks": checks[:-1]})), "validation_error")
            failed = assembly_inspections.record(request)
            self.assertFalse(failed["passed"])
            visible = assembly_inspections.latest(COMPANY_A, order)["latest"]
            self.assertEqual(visible["inspection_id"], failed["inspection_id"])
            self.assertFalse(visible["passed"])
            self.assertEqual(visible["checks"][2]["result"], "fail")
            self.assertEqual(assembly_inspections.record({**request, "checks": list(reversed(checks))}), failed)
            corrected = [{**check, "result": "pass", "evidence_reference": f"RETEST-{check['check']}"} for check in checks]
            self.assertEqual(code(self, lambda: assembly_inspections.record({**request, "checks": corrected})), "idempotency_conflict")
            self.assertEqual(code(self, lambda: assembly_inspections.record({**request, "checks": corrected,
                                                                            "operation_reference": str(uuid4()),
                                                                            "device_serial": "OTHER-DEVICE-001"})),
                             "assembly_inspection_serial")
            passed = assembly_inspections.record({**request, "checks": corrected, "operation_reference": str(uuid4())})
            self.assertTrue(passed["passed"])
            self.assertNotEqual(passed["inspection_id"], failed["inspection_id"])
            visible = assembly_inspections.latest(COMPANY_A, order)["latest"]
            self.assertEqual(visible["inspection_id"], passed["inspection_id"])
            self.assertTrue(visible["passed"])
            # A manually captured label on an untracked fixture must never be called native verification.
            self.assertEqual(visible["serial_status"], "unverified")
            original = frappe.get_doc(assembly_inspections.INSPECTION, failed["inspection_id"])
            self.assertEqual((original.technician, original.manufacturing_entry, original.work_order),
                             (ADMINISTRATOR, build["stock_entry"], wo))
            self.assertFalse(original.passed)
            self.assertEqual(frappe.db.count(assembly_inspections.INSPECTION, {"order": order}), 2)
            self.assertEqual({table: frappe.db.count(table) for table in before}, before)
            self.assertEqual(device_qty(device), 1)
            with patch.dict(frappe.conf, {"smartstock_require_assembly_inspection": {COMPANY_A: False}}):
                self.assertTrue(list_orders(COMPANY_A)["orders"][0]["ready_for_pickup"])
            with patch.dict(frappe.conf, {"smartstock_require_assembly_inspection": {COMPANY_A: True}}):
                self.assertFalse(list_orders(COMPANY_A)["orders"][0]["ready_for_pickup"])
                self.assertEqual(code(self, lambda: dispatch_order({"company_id": COMPANY_A, "order_id": order})),
                                 "assembly_dispatch_serial")
            self.assertEqual({table: frappe.db.count(table) for table in before}, before)

    def test_one_serial_tracked_build_posts_and_reserves_the_exact_serial(self):
        with signed_in_as(ADMINISTRATOR):
            frappe.db.set_single_value("Stock Settings", "enable_serial_and_batch_no_for_item", 1)
            put_stock(5)
            order, bom, item = self.device_order(tracking="serial")
            work = assemble_order({"company_id": COMPANY_A, "order_id": order, "bom": bom})["work_order"]
            pick_build({"company_id": COMPANY_A, "work_order": work, "operation_reference": "tracked-pick"})
            request = {"company_id": COMPANY_A, "work_order": work, "operation_reference": "tracked-completion"}
            self.assertEqual(completion_options(COMPANY_A, work), {"serial_mode": "serial"})
            before = frappe.db.count("Stock Entry")
            self.assertEqual(code(self, lambda: complete_build(request)), "validation_error")
            self.assertEqual(frappe.db.count("Stock Entry"), before)
            serial = "FIXTURE-FINISHED-PC-001"
            finished = complete_build({**request, "device_serial": serial})
            self.assertEqual(finished["device_serial"], serial)
            self.assertEqual(complete_build({**request, "device_serial": serial}), finished)
            self.assertEqual(code(self, lambda: complete_build({**request, "device_serial": "DIFFERENT-FINISHED-PC"})),
                             "idempotency_conflict")
            self.assertEqual(frappe.db.count("Stock Entry"), before + 1)
            self.assertEqual(frappe.db.get_value("Serial No", serial, "item_code"), item)
            self.assertEqual(device_qty(item), 1)
            product = frappe.db.get_value("SmartStock Company Product", {"company": COMPANY_A, "item": item}, "name")
            component = frappe.db.get_value("SmartStock Company Product", PRODUCT_A, "item")
            wip = frappe.db.get_value("Work Order", work, "wip_warehouse")
            original = {"work_order": work, "stock_entry": finished["stock_entry"], "components": [
                {"item_code": component, "warehouse": wip, "quantity": "2", "serial_numbers": [], "batch_numbers": []},
            ]}
            ledger_before_trace = frappe.db.count("Stock Ledger Entry")
            trace = inventory_trace.trace(COMPANY_A, product, "serial", serial)
            self.assertEqual(trace["original_assembly"], original)
            with acting_as(VIEWER):
                self.assertEqual(code(self, lambda: inventory_trace.trace(COMPANY_A, product, "serial", serial)),
                                 "permission_denied")
            self.assertEqual(code(self, lambda: inventory_trace.trace(COMPANY_B, product, "serial", serial)),
                             "permission_denied")
            self.assertEqual(frappe.db.count("Stock Ledger Entry"), ledger_before_trace)
            self.assertIsNone(inventory_trace.trace(COMPANY_A, product, "serial", "OTHER-DEVICE")["original_assembly"])
            unrelated = inventory_trace.trace(COMPANY_A, PRODUCT_A, "serial", serial)
            self.assertIsNone(unrelated["original_assembly"])
            self.assertIsNone(unrelated["repair_history"])
            self.assertEqual(trace["repair_history"], {"visits": [], "has_more": False})

            sales_order = frappe.db.get_value("SmartStock Order", order, "sales_order")
            reservation = frappe.db.get_value("Stock Reservation Entry", {
                "voucher_type": "Sales Order", "voucher_no": sales_order, "docstatus": 1,
            }, "name")
            self.assertTrue(reservation)
            serials = frappe.get_all("Serial and Batch Entry", {"parent": reservation, "parenttype": "Stock Reservation Entry"},
                                     pluck="serial_no")
            self.assertEqual(serials, [serial])
            inspection = {"company_id": COMPANY_A, "order_id": order, "operation_reference": str(uuid4()),
                          "device_serial": serial, "checks": [{"check": name, "result": "pass", "evidence_reference": f"PASS-{name}"}
                                                             for name in REQUIRED_PC_CHECKS]}
            self.assertEqual(code(self, lambda: assembly_inspections.record({**inspection, "device_serial": "WRONG-PC"})),
                             "assembly_inspection_serial")
            shipment = {"company_id": COMPANY_A, "order_id": order, "operation_reference": str(uuid4()),
                        "lines": [{"item_code": item, "quantity": 1}]}
            native_counts = {table: frappe.db.count(table) for table in ("Delivery Note", "Stock Ledger Entry")}
            with patch.dict(frappe.conf, {"smartstock_require_assembly_inspection": {COMPANY_A: True}}):
                self.assertEqual(code(self, lambda: dispatch_order(shipment)), "assembly_dispatch_inspection")
                failed = [{"check": row["check"], "result": "fail" if row["check"] == "memory" else "pass",
                           "evidence_reference": "FIXTURE-FIRST-INSPECTION"} for row in inspection["checks"]]
                assembly_inspections.record({**inspection, "operation_reference": str(uuid4()), "checks": failed})
                self.assertEqual(code(self, lambda: dispatch_order(shipment)), "assembly_dispatch_inspection")
                stale = [dict(check, result="pass") for check in failed]
                second_failure = [dict(check, evidence_reference="FIXTURE-SECOND-FAILURE") for check in failed]
                assembly_inspections.record({**inspection, "operation_reference": str(uuid4()), "checks": second_failure})
                self.assertEqual(code(self, lambda: assembly_inspections.record(
                    {**inspection, "checks": stale})), "validation_error")
                self.assertFalse(assembly_inspections.latest(COMPANY_A, order)["latest"]["passed"])
                self.assertEqual(code(self, lambda: dispatch_order(shipment)), "assembly_dispatch_inspection")
                self.assertEqual({table: frappe.db.count(table) for table in native_counts}, native_counts)
                result = assembly_inspections.record(inspection)
                self.assertEqual(assembly_inspections.latest(COMPANY_A, order)["latest"]["serial_status"], "matched")
                self.assertTrue(result["passed"])
                delivery = dispatch_order(shipment)
                self.assertEqual(dispatch_order(shipment), delivery)
                self.assertEqual(delivery["status"], "dispatched")
                posted = frappe.get_doc("Delivery Note", delivery["delivery_note"])
                identities = inventory_trace.delivery_identities(posted.company, posted.name)
                self.assertEqual([value for row in identities.values() for value in row["serial_numbers"]], [serial])
                self.assertEqual(frappe.db.count("Delivery Note"), native_counts["Delivery Note"] + 1)
                self.assertEqual(device_qty(item), 0)
                self.assertEqual(inventory_trace.trace(COMPANY_A, product, "serial", serial, page=2)["original_assembly"], original)
            customer = create_customer({"company_id": COMPANY_A, "display_name": "Fixture custody customer",
                                        "shipping_address": "Fixture address, Berlin", "destination_country": "DE"})
            visit_request = {"company_id": COMPANY_A, "customer_id": customer["customer_id"], "device": "Fixture unit",
                             "intake_condition": "Private fixture note, must not be copied into the Catalog"}
            prefix_visit = repairs.intake({**visit_request, "serial_number": serial + "-OTHER", "operation_reference": str(uuid4())})
            visit = repairs.intake({**visit_request, "serial_number": serial, "operation_reference": str(uuid4())})
            # A different tenant's matching label must not count as this device's visit.
            frappe.get_doc({"doctype": repairs.REPAIR, "company": COMPANY_B, "device": "Other fixture unit",
                            "serial_number": serial, "status": "received"}).insert(ignore_permissions=True)
            frappe.get_doc({"doctype": repairs.REPAIR, "company": COMPANY_A, "device": "Different label case",
                            "serial_number": serial.lower(), "status": "returned"}).insert(ignore_permissions=True)
            actual = inventory_trace.trace(COMPANY_A, product, "serial", serial)
            self.assertEqual(actual["original_assembly"], original)
            summary = actual["repair_history"]
            self.assertFalse(summary["has_more"])
            self.assertEqual(len(summary["visits"]), 1)
            row = summary["visits"][0]
            self.assertEqual(set(row), {"repair_id", "display_code", "received_date", "status"})
            self.assertEqual(row["display_code"], visit["display_code"])
            self.assertEqual((row["repair_id"], row["status"]), (visit["repair_id"], "received"))
            self.assertNotEqual(row["repair_id"], prefix_visit["repair_id"])
            for _ in range(5):
                frappe.get_doc({"doctype": repairs.REPAIR, "company": COMPANY_A, "device": "Older fixture visit",
                                "serial_number": serial, "status": "returned"}).insert(ignore_permissions=True)
            bounded = inventory_trace.trace(COMPANY_A, product, "serial", serial)["repair_history"]
            self.assertTrue(bounded["has_more"])
            self.assertEqual(len(bounded["visits"]), 5)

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
