from datetime import datetime, time, timedelta
from uuid import uuid4

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.assembly import complete_build, pick_build
from smartstock.catalog import create_product
from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, PRODUCT_A, VIEWER
from smartstock.manufacturing import list_boms, overview, schedule_build
from smartstock.orders import _as_erpnext
from smartstock.test_assembly import make_bom
from smartstock.test_invitations import acting_as
from smartstock.test_orders import code, put_stock
from smartstock.test_receiving import signed_in_as


class TestManufacturing(IntegrationTestCase):
    def test_overview_uses_posted_component_cost_and_planned_workstation_minutes(self):
        with signed_in_as(ADMINISTRATOR):
            frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)
            put_stock(5)
            day = frappe.utils.getdate()
            scheduled = {"company_id": COMPANY_A, "bom": make_bom(2), "quantity": 1,
                         "operation_reference": str(uuid4()), "planned_start": f"{day}T08:00"}
            build = schedule_build(scheduled)
            work_order = build["work_order"]
            self.assertEqual({key: build[key] for key in scheduled}, scheduled)
            self.assertEqual(schedule_build(scheduled), build)
            self.assertEqual(code(self, lambda: schedule_build({**scheduled, "quantity": 2})), "idempotency_conflict")
            payload = {"company_id": COMPANY_A, "work_order": work_order}
            pick_build({**payload, "operation_reference": "overview-pick"})
            complete_build({**payload, "operation_reference": "overview-complete"})

            midnight = datetime.combine(day, time.min)
            station = frappe.get_doc({"doctype": "Workstation", "name": "Fixture planning bench", "workstation_name": "Fixture planning bench",
                                      "total_working_hours": 8, "production_capacity": 2})
            station.db_insert()
            job = frappe.get_doc({"doctype": "Job Card", "name": "FIXTURE-PLAN-JOB", "company": "Fixture Company A",
                                  "work_order": work_order, "workstation": station.name, "operation": "Fixture assembly"})
            job.db_insert()
            slot = job.append("scheduled_time_logs", {"name": frappe.generate_hash(length=12), "from_time": midnight + timedelta(hours=8),
                                                    "to_time": midnight + timedelta(hours=9, minutes=30)})
            slot.db_insert()

            result = overview(COMPANY_A, str(day), str(day))
            (row,) = result["work_orders"]
            self.assertEqual((row["work_order"], row["produced_quantity"], row["actual_material"]), (work_order, "1", "20"))
            self.assertIsNotNone(row["planned_material"])
            self.assertEqual(row["operations"][0]["job_card"], job.name)
            self.assertEqual(result["capacity"], [{"workstation": station.name, "date": str(day),
                                                  "scheduled_minutes": "90", "capacity_minutes": "960"}])
            tomorrow = str(day + timedelta(days=1))
            self.assertEqual(overview(COMPANY_A, tomorrow, tomorrow)["work_orders"], [])
            with acting_as(VIEWER):
                self.assertEqual(code(self, lambda: overview(COMPANY_A, str(day), str(day))), "permission_denied")

    def test_approved_bom_operations_create_native_job_cards_at_release(self):
        with signed_in_as(ADMINISTRATOR):
            frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)
            frappe.db.set_single_value("Manufacturing Settings", "enable_operations_and_job_cards", 1)
            put_stock(5)
            product = create_product({"company_id": COMPANY_A, "sku": "MFG-SCHED", "name": "Schedule device", "unit_code": "pcs"})
            device = frappe.db.get_value("SmartStock Company Product", product["product_id"], "item")
            component = frappe.db.get_value("SmartStock Company Product", PRODUCT_A, "item")
            with _as_erpnext():
                station = frappe.get_doc({"doctype": "Workstation", "workstation_name": "SmartStock Fixture Workstation",
                                          "working_hours": [{"start_time": "08:00:00", "end_time": "16:00:00", "enabled": 1}]}).insert()
                task = frappe.get_doc({"doctype": "Operation", "name": "Fixture Mounting", "workstation": station.name}).insert()
                bom = frappe.get_doc({"doctype": "BOM", "company": "Fixture Company A", "item": device, "quantity": 1,
                                      "items": [{"item_code": component, "qty": 2, "rate": 10}], "with_operations": 1,
                                      "operations": [{"operation": task.name, "workstation": station.name, "time_in_mins": 30,
                                                      "hour_rate": 60}]}).insert()
                bom.submit()
            self.assertIn(bom.name, [r.name for r in list_boms(COMPANY_A, "Schedule device")["boms"]])
            self.assertEqual([r.name for r in list_boms(COMPANY_A, f"  {bom.name}  ")["boms"]], [bom.name])
            frappe.db.set_value("BOM", bom.name, "is_active", 0)
            self.assertNotIn(bom.name, [r.name for r in list_boms(COMPANY_A, bom.name)["boms"]])
            frappe.db.set_value("BOM", bom.name, "is_active", 1)
            with acting_as(VIEWER):
                self.assertEqual(code(self, lambda: list_boms(COMPANY_A, bom.name)), "permission_denied")
            day = frappe.utils.add_days(frappe.utils.getdate(), 1)
            result = schedule_build({"company_id": COMPANY_A, "bom": bom.name, "quantity": 1,
                                     "operation_reference": str(uuid4()), "planned_start": f"{day}T09:00"})
            self.assertEqual(result["status"], "released")
            jobs = frappe.get_all("Job Card", {"work_order": result["work_order"], "company": "Fixture Company A"}, ["name", "operation", "workstation"])
            self.assertEqual([(job.operation, job.workstation) for job in jobs], [(task.name, station.name)])
            report = overview(COMPANY_A, str(day), str(day))
            self.assertEqual(report["work_orders"][0]["work_order"], result["work_order"])
            self.assertTrue(report["work_orders"][0]["operations"])
