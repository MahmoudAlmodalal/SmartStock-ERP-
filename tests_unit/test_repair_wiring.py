"""SS-10 wiring: custody intake, diagnosis, estimate decisions, repair
job labor/parts/trials, warranty and handover previews against
repair_policy."""

import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import repair_wiring as wiring
from smartstock.access import AccessError

COMPANY = "11111111-1111-4111-8111-111111111111"


def access(capabilities=("manage_orders",)):
    return Row(actor="service@example.com", company_id=COMPANY,
               capabilities=capabilities)


class WiringCase(unittest.TestCase):
    def run_wiring(self, func, payload, overdue_days=None,
                   capabilities=("manage_orders",)):
        config = {}
        if overdue_days is not None:
            config["smartstock_repair_overdue_days"] = overdue_days
        with (
            patch.object(wiring, "require_company_access",
                         return_value=access(capabilities)),
            patch.object(wiring.frappe, "conf",
                         Mock(get=lambda key: config.get(key)), create=True),
        ):
            return func(payload)

    def refused(self, func, payload, **kwargs):
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(func, payload, **kwargs)
        self.assertEqual(caught.exception.status, 409)
        return caught.exception.fields["reason"]


def custody(**overrides):
    row = {"custody_id": "CUSTODY-1", "customer_id": "CUST-1",
           "device_id": "DEV-1", "serial": "SN-1", "branch_id": "BR-1",
           "received_by": "service@example.com",
           "received_on": "2026-12-10", "reported_fault": "No boot",
           "condition_notes": "Scratches on lid",
           "accessories": ["charger", "bag"],
           "photo_refs": ["photo-1"],
           "diagnosis_authorized": True, "diagnostic_fee_cents": 2500}
    row.update(overrides)
    return row


def estimate(**overrides):
    row = {"estimate_id": "EST-1", "custody_id": "CUSTODY-1",
           "customer_id": "CUST-1", "version": 1,
           "lines": [{"description": "Labor", "amount_cents": 8000,
                      "kind": "labor"},
                     {"description": "SSD", "amount_cents": 7000,
                      "kind": "part"}]}
    row.update(overrides)
    return row


def body(**overrides):
    payload = {"company_id": COMPANY, "custody": custody()}
    payload.update(overrides)
    return payload


class IntakeDiagnosisTests(WiringCase):
    def test_intake_never_saleable_and_transition(self):
        result = self.run_wiring(wiring.preview_intake,
                                 body(next_status="diagnosis"))
        self.assertEqual(result["status"], "diagnosis")
        self.assertFalse(result["is_saleable_inventory"])
        self.assertFalse(result["available_for_sale"])

    def test_intake_without_photo_refused(self):
        reason = self.refused(wiring.preview_intake,
                              body(custody=custody(photo_refs=[])))
        self.assertIn("photo_refs", reason)

    def test_diagnosis_ok_but_technician_cannot_post_money(self):
        payload = body(actor_id="tech@example.com", actor_role="technician",
                       findings="Dead SSD", recommended_work="Replace SSD")
        result = self.run_wiring(wiring.preview_diagnosis, payload)
        self.assertFalse(result["financial_posting"])
        reason = self.refused(wiring.preview_diagnosis,
                              dict(payload, financial_posting_role="technician"))
        self.assertEqual(reason, "technician_financial_posting_forbidden")

    def test_diagnosis_without_authorization_refused(self):
        reason = self.refused(
            wiring.preview_diagnosis,
            body(custody=custody(diagnosis_authorized=False,
                                 diagnostic_fee_cents=0),
                 actor_id="tech@example.com", actor_role="technician",
                 findings="x", recommended_work="y"))
        self.assertEqual(reason, "customer_authorization_required:diagnosis")


class EstimateTests(WiringCase):
    def test_approve_fixes_limit_and_over_limit_refused(self):
        result = self.run_wiring(wiring.preview_estimate, body(
            estimate=estimate(), decision="approve", customer_id="CUST-1"))
        self.assertEqual(result["estimate"]["approved_limit_cents"], 15000)
        approved = estimate(status="approved", approved_limit_cents=15000)
        reason = self.refused(wiring.preview_estimate, body(
            estimate=approved, decision="check_work",
            actual_cost_cents=15001))
        self.assertEqual(reason, "revised_estimate_approval_required")

    def test_approve_by_other_customer_refused(self):
        reason = self.refused(wiring.preview_estimate, body(
            estimate=estimate(), decision="approve", customer_id="CUST-2"))
        self.assertEqual(reason, "estimate_customer_mismatch")

    def test_revise_preserves_old_and_new_unapproved(self):
        result = self.run_wiring(wiring.preview_estimate, body(
            estimate=estimate(status="approved", approved_limit_cents=15000),
            decision="revise", new_estimate_id="EST-2",
            new_lines=[{"description": "Labor+", "amount_cents": 20000,
                        "kind": "labor"}]))
        self.assertEqual(result["superseded"]["status"], "superseded")
        self.assertEqual(result["estimate"]["version"], 2)
        self.assertEqual(result["estimate"]["status"], "pending")
        self.assertIsNone(result["estimate"]["approved_limit_cents"])

    def test_declined_charges_only_authorized(self):
        result = self.run_wiring(wiring.preview_estimate, body(
            estimate=estimate(), decision="reject", customer_id="CUST-1",
            authorized_work_cents=1000))
        self.assertEqual(result["declined_charge_cents"], 3500)
        reason = self.refused(wiring.preview_estimate, body(
            estimate=estimate(), decision="reject", customer_id="CUST-1",
            unauthorized_work_cents=500))
        self.assertEqual(reason, "unauthorized_work_must_not_be_charged")


class RepairJobTests(WiringCase):
    def job_body(self, **overrides):
        payload = body(
            custody=custody(status="in_repair"),
            original_components=[{"component_type": "storage",
                                  "sku": "SSD-OLD", "serial": "OLD-1"}],
            labor=[{"event_id": "L1", "technician": "tech@example.com",
                    "minutes": 60, "description": "Replace SSD",
                    "amount_cents": 8000},
                   {"event_id": "L1", "technician": "tech@example.com",
                    "minutes": 60, "description": "Replace SSD",
                    "amount_cents": 8000}],
            parts=[{"sku": "SSD-1", "serial": "NEW-1", "amount_cents": 7000,
                    "verified": True, "component_type": "storage"}],
            estimate=estimate(status="approved",
                              approved_limit_cents=15000))
        payload.update(overrides)
        return payload

    def test_labor_idempotent_invoice_and_configuration(self):
        result = self.run_wiring(wiring.preview_repair_job, self.job_body())
        self.assertEqual(result["total_labor_minutes"], 60)
        self.assertEqual(result["invoice_total_cents"], 15000)
        self.assertEqual(result["original_configuration"]["storage"],
                         ["SSD-OLD", "OLD-1"])
        self.assertEqual(result["current_configuration"]["storage"],
                         ["SSD-1", "NEW-1"])

    def test_unverified_part_blocks_invoice(self):
        reason = self.refused(wiring.preview_repair_job, self.job_body(
            parts=[{"sku": "SSD-1", "serial": "NEW-1", "amount_cents": 7000,
                    "verified": False, "component_type": "storage"}]))
        self.assertIn("unverified_installation_blocks_invoice", reason)

    def test_trial_needs_inspection_before_availability(self):
        trial = {"sku": "RAM-1", "serial": "TRIAL-1",
                 "installed_by": "tech@example.com", "removed": True}
        reason = self.refused(wiring.preview_repair_job,
                              self.job_body(trials=[trial], estimate=None))
        self.assertEqual(
            reason, "trial_inspection_required_before_availability")
        passed = dict(trial, inspection_result="pass",
                      inspector="boss@example.com")
        result = self.run_wiring(wiring.preview_repair_job,
                                 self.job_body(trials=[passed],
                                               estimate=None))
        self.assertEqual(result["trials"][0]["status"], "returned_available")
        self.assertTrue(result["trials"][0]["available"])


class WarrantyHandoverTests(WiringCase):
    def coverages(self):
        return [
            {"coverage_id": "COV-C", "device_id": "DEV-1", "kind": "customer",
             "starts_on": "2026-01-01", "ends_on": "2027-01-01",
             "covered_components": []},
            {"coverage_id": "COV-S", "device_id": "DEV-1", "kind": "supplier",
             "starts_on": "2026-01-01", "ends_on": "2026-06-01",
             "covered_components": ["storage"]}]

    def test_warranty_kinds_independent_and_replacement_no_restart(self):
        result = self.run_wiring(wiring.preview_warranty, body(
            coverages=self.coverages(), on="2026-12-10",
            component_type="storage",
            replacement={"device_id": "DEV-1", "component_type": "storage",
                         "old_serial": "OLD-1", "new_serial": "NEW-1"}))
        self.assertTrue(result["customer_covered"])
        self.assertFalse(result["supplier_covered"])
        self.assertEqual(result["replacement"]["device_warranty_ends_on"],
                         "2027-01-01")
        self.assertEqual(result["replacement"]["linked_coverage_ids"],
                         ["COV-C", "COV-S"])

    def test_coverage_change_explicit(self):
        result = self.run_wiring(wiring.preview_warranty, body(
            coverages=self.coverages(), on="2026-12-10",
            coverage_change={"coverage_id": "COV-C", "reason": "Goodwill",
                             "approved_by": "boss@example.com",
                             "new_ends_on": "2027-06-01"}))
        self.assertEqual(result["coverage_change"]["ends_on"], "2027-06-01")
        self.assertEqual(result["coverage_change"]["starts_on"], "2026-01-01")

    def handover_body(self, **overrides):
        payload = body(
            custody=custody(status="ready_for_pickup",
                            ready_since="2026-12-01"),
            collected_by="CUST-1", collected_on="2026-12-18",
            accessories_returned=["charger", "bag"],
            report={"custody_id": "CUSTODY-1", "device_id": "DEV-1",
                    "serial": "SN-1", "work_summary": "SSD replaced",
                    "parts_serials": ["NEW-1"], "total_cents": 15000})
        payload.update(overrides)
        return payload

    def test_handover_and_overdue_fail_closed_threshold(self):
        rows = [custody(status="ready_for_pickup", ready_since="2026-12-01"),
                custody(custody_id="CUSTODY-2", status="ready_for_pickup",
                        ready_since="2026-12-17")]
        result = self.run_wiring(wiring.preview_handover, self.handover_body(
            custody_rows=rows, today="2026-12-18"))
        self.assertEqual(result["report_total_cents"], 15000)
        self.assertEqual(result["overdue_threshold_days"], 1)
        self.assertEqual(result["overdue_custody_ids"], ["CUSTODY-1"])
        configured = self.run_wiring(
            wiring.preview_handover,
            self.handover_body(custody_rows=rows, today="2026-12-18"),
            overdue_days=30)
        self.assertEqual(configured["overdue_custody_ids"], [])

    def test_handover_wrong_collector_and_missing_accessory_refused(self):
        reason = self.refused(wiring.preview_handover,
                              self.handover_body(collected_by="CUST-2"))
        self.assertEqual(reason, "pickup_identity_not_authorized")
        reason = self.refused(wiring.preview_handover, self.handover_body(
            accessories_returned=["charger"]))
        self.assertIn("accessories_not_returned:bag", reason)


if __name__ == "__main__":
    unittest.main()
