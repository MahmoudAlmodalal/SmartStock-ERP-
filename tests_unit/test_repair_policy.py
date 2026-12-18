"""SS-10 (#46): repairs, warranty and customer device custody."""

import unittest
from datetime import date

from smartstock.repair_policy import (
    CustodyRecord,
    CoverageChange,
    Estimate,
    EstimateLine,
    InstalledPart,
    RepairError,
    RepairJob,
    ServiceReport,
    TrialComponent,
    WarrantyCoverage,
    add_custody_to_inventory,
    apply_coverage_change,
    approve_estimate,
    check_warranty,
    declined_charge_cents,
    device_history_for_technician,
    dispose_abandoned_device,
    handover,
    overdue_custody,
    record_diagnosis,
    record_warranty_replacement,
    reconcile_trial_component,
    reject_estimate,
    remove_trial_component,
    require_authorization,
    require_financial_posting_permission,
    require_work_authorized,
    revise_estimate,
    transition,
)

EUR = 100
D = date(2026, 12, 1)


def custody(**overrides):
    fields = dict(
        custody_id="CUST-1", customer_id="cust-1", device_id="DEV-1",
        serial="SN-DEV-1", branch_id="branch-1", received_by="svc-1",
        received_on=D, reported_fault="no power",
        condition_notes="scratches on lid, screen intact",
        accessories=("charger", "bag"), photo_refs=("photo-1", "photo-2"),
        diagnosis_authorized=True, diagnostic_fee_cents=25 * EUR)
    fields.update(overrides)
    return CustodyRecord(**fields)


def estimate(total_lines=None, **overrides):
    fields = dict(estimate_id="EST-1", custody_id="CUST-1",
                  customer_id="cust-1", version=1,
                  lines=total_lines or (
                      EstimateLine("labor", 50 * EUR),
                      EstimateLine("psu", 80 * EUR, "part")))
    fields.update(overrides)
    return Estimate(**fields)


class CustodyIntakeTest(unittest.TestCase):
    def test_custody_is_not_saleable_inventory(self):
        record = custody()
        self.assertFalse(record.is_saleable_inventory)
        self.assertFalse(record.available_for_sale)
        self.assertEqual(record.ownership, "customer")
        with self.assertRaisesRegex(RepairError, "not_saleable"):
            add_custody_to_inventory(record)
        with self.assertRaisesRegex(RepairError, "customer_owned"):
            custody(ownership="company")

    def test_intake_requires_condition_accessories_photos(self):
        record = custody()
        self.assertEqual(record.accessories, ("charger", "bag"))
        self.assertEqual(len(record.photo_refs), 2)
        with self.assertRaises(RepairError):
            custody(condition_notes="  ")
        with self.assertRaisesRegex(RepairError, "missing_photo_refs"):
            custody(photo_refs=())
        # Explicit empty accessories is a valid declaration.
        self.assertEqual(custody(accessories=()).accessories, ())
        with self.assertRaisesRegex(RepairError, "duplicate_accessories"):
            custody(accessories=("charger", "charger"))

    def test_consent_gates_diagnosis_data_destructive(self):
        record = custody()
        self.assertTrue(require_authorization(record, "diagnosis"))
        with self.assertRaisesRegex(RepairError, "data_access"):
            require_authorization(record, "data_access")
        with self.assertRaisesRegex(RepairError, "destructive"):
            require_authorization(record, "destructive")
        self.assertTrue(require_authorization(
            custody(data_access_authorized=True), "data_access"))
        with self.assertRaisesRegex(RepairError, "fee_without"):
            custody(diagnosis_authorized=False)

    def test_state_machine_order(self):
        record = custody()
        record = transition(record, "diagnosis")
        record = transition(record, "estimate_pending")
        record = transition(record, "approved")
        record = transition(record, "in_repair")
        record = transition(record, "testing")
        record = transition(record, "ready_for_pickup", on=date(2026, 12, 5))
        self.assertEqual(record.ready_since, date(2026, 12, 5))
        with self.assertRaisesRegex(RepairError, "invalid_transition"):
            transition(custody(), "handed_over")
        with self.assertRaisesRegex(RepairError, "invalid_transition"):
            transition(record, "in_repair")


class DiagnosisEstimateTest(unittest.TestCase):
    def test_technician_diagnoses_without_financial_posting(self):
        diagnosis = record_diagnosis(
            custody(), actor_id="tech-1", actor_role="technician",
            findings="psu dead", recommended_work="replace psu")
        self.assertFalse(diagnosis.financial_posting)
        with self.assertRaisesRegex(RepairError, "technician_financial"):
            require_financial_posting_permission("technician")
        self.assertTrue(require_financial_posting_permission("finance"))
        with self.assertRaisesRegex(RepairError, "diagnosis_role"):
            record_diagnosis(custody(), actor_id="c", actor_role="customer",
                             findings="x", recommended_work="y")

    def test_diagnosis_needs_customer_authorization(self):
        with self.assertRaisesRegex(RepairError, "authorization_required"):
            record_diagnosis(
                custody(diagnosis_authorized=False, diagnostic_fee_cents=0),
                actor_id="tech-1", actor_role="technician",
                findings="x", recommended_work="y")

    def test_technician_sees_device_history(self):
        class Event:
            device_id = "DEV-1"
        class Other:
            device_id = "DEV-9"
        history = device_history_for_technician(
            custody(), [Event(), Other()], actor_role="technician")
        self.assertEqual(len(history), 1)
        with self.assertRaises(RepairError):
            device_history_for_technician(custody(), [], actor_role="customer")

    def test_estimate_approval_fixes_limit_only_owner(self):
        est = estimate()
        self.assertEqual(est.total_cents, 130 * EUR)
        with self.assertRaisesRegex(RepairError, "customer_mismatch"):
            approve_estimate(est, customer_id="cust-2")
        approved = approve_estimate(est, customer_id="cust-1")
        self.assertEqual(approved.approved_limit_cents, 130 * EUR)
        self.assertTrue(require_work_authorized(
            approved, actual_cost_cents=130 * EUR))

    def test_unapproved_or_rejected_estimate_blocks_work(self):
        with self.assertRaisesRegex(RepairError, "not_approved"):
            require_work_authorized(estimate(), actual_cost_cents=1)
        rejected = reject_estimate(estimate(), customer_id="cust-1")
        with self.assertRaisesRegex(RepairError, "declined"):
            require_work_authorized(rejected, actual_cost_cents=1)
        with self.assertRaisesRegex(RepairError, "rejected_estimate"):
            approve_estimate(rejected, customer_id="cust-1")

    def test_cost_increase_needs_revised_estimate_reapproval(self):
        approved = approve_estimate(estimate(), customer_id="cust-1")
        with self.assertRaisesRegex(RepairError, "revised_estimate"):
            require_work_authorized(approved, actual_cost_cents=131 * EUR)
        superseded, revised = revise_estimate(
            approved, new_estimate_id="EST-2",
            lines=(EstimateLine("labor", 50 * EUR),
                   EstimateLine("psu", 110 * EUR, "part")))
        self.assertEqual(superseded.status, "superseded")
        self.assertEqual(superseded.version, 1)  # version preserved
        self.assertEqual((revised.version, revised.total_cents), (2, 160 * EUR))
        self.assertEqual(revised.status, "pending")
        with self.assertRaisesRegex(RepairError, "not_approved"):
            require_work_authorized(revised, actual_cost_cents=160 * EUR)
        reapproved = approve_estimate(revised, customer_id="cust-1")
        self.assertTrue(require_work_authorized(
            reapproved, actual_cost_cents=160 * EUR))

    def test_declined_repair_charges_only_authorized_diagnosis(self):
        self.assertEqual(declined_charge_cents(custody()), 25 * EUR)
        self.assertEqual(declined_charge_cents(
            custody(), authorized_work_cents=10 * EUR), 35 * EUR)
        self.assertEqual(declined_charge_cents(custody(
            diagnosis_authorized=False, diagnostic_fee_cents=0)), 0)
        with self.assertRaisesRegex(RepairError, "unauthorized_work"):
            declined_charge_cents(custody(), unauthorized_work_cents=1)


class TrialLaborPartsTest(unittest.TestCase):
    def test_trial_component_inspected_before_availability(self):
        trial = TrialComponent("RAM-16", "SN-TRIAL-1", "tech-1")
        self.assertFalse(trial.available)
        removed = remove_trial_component(trial)
        with self.assertRaisesRegex(RepairError, "inspection_required"):
            reconcile_trial_component(removed)
        passed = reconcile_trial_component(
            removed, inspection_result="pass", inspector="tech-2")
        self.assertTrue(passed.available)
        failed = reconcile_trial_component(
            removed, inspection_result="fail", inspector="tech-2")
        self.assertEqual(failed.status, "quarantined")
        self.assertFalse(failed.available)

    def test_repeated_labor_submission_idempotent(self):
        job = RepairJob(custody())
        first = job.record_labor("evt-1", technician="tech-1", minutes=45,
                                 description="diagnosis", amount_cents=50 * EUR)
        again = job.record_labor("evt-1", technician="tech-1", minutes=45,
                                 description="diagnosis", amount_cents=50 * EUR)
        self.assertIs(first, again)
        self.assertEqual(job.total_labor_minutes, 45)
        self.assertEqual(len(job.labor_entries), 1)
        with self.assertRaisesRegex(RepairError, "idempotency_conflict"):
            job.record_labor("evt-1", technician="tech-1", minutes=46,
                             description="diagnosis")

    def test_invoice_actual_authorized_work_unverified_blocks(self):
        job = RepairJob(custody())
        job.record_labor("evt-1", technician="tech-1", minutes=60,
                         description="replace psu", amount_cents=50 * EUR)
        job.install_part(InstalledPart("PSU-650", "SN-PSU-1", 80 * EUR,
                                       verified=False),
                         component_type="psu")
        approved = approve_estimate(estimate(), customer_id="cust-1")
        with self.assertRaisesRegex(RepairError, "unverified_installation"):
            job.invoice_total_cents(approved)
        job2 = RepairJob(custody())
        job2.record_labor("evt-1", technician="tech-1", minutes=60,
                          description="replace psu", amount_cents=50 * EUR)
        job2.install_part(InstalledPart("PSU-650", "SN-PSU-1", 80 * EUR,
                                        verified=True),
                          component_type="psu")
        self.assertEqual(job2.invoice_total_cents(approved), 130 * EUR)

    def test_original_vs_current_configuration_preserved(self):
        job = RepairJob(custody(), original_components={
            "psu": ("PSU-500", "SN-OLD"), "gpu": ("GPU-1", "SN-GPU")})
        job.install_part(InstalledPart("PSU-650", "SN-NEW", 80 * EUR,
                                       verified=True), component_type="psu")
        self.assertEqual(job.original_configuration["psu"], ("PSU-500", "SN-OLD"))
        self.assertEqual(job.current_configuration["psu"], ("PSU-650", "SN-NEW"))
        self.assertEqual(job.current_configuration["gpu"], ("GPU-1", "SN-GPU"))


class WarrantyTest(unittest.TestCase):
    def coverages(self):
        return (
            WarrantyCoverage("W-CUST", "DEV-1", "customer",
                             date(2026, 1, 1), date(2027, 12, 31)),
            WarrantyCoverage("W-SUP", "DEV-1", "supplier",
                             date(2026, 1, 1), date(2026, 6, 30),
                             covered_components=("psu",)),
        )

    def test_customer_and_supplier_coverage_independent(self):
        coverages = self.coverages()
        on = date(2026, 12, 1)  # supplier expired, customer still active
        self.assertTrue(check_warranty(coverages, kind="customer", on=on))
        self.assertFalse(check_warranty(
            coverages, kind="supplier", on=on, component_type="psu"))
        self.assertTrue(check_warranty(
            coverages, kind="supplier", on=date(2026, 3, 1),
            component_type="psu"))
        self.assertFalse(check_warranty(
            coverages, kind="supplier", on=date(2026, 3, 1),
            component_type="gpu"))

    def test_replacement_preserves_coverage_no_auto_restart(self):
        record = record_warranty_replacement(
            self.coverages(), device_id="DEV-1", component_type="psu",
            old_serial="SN-OLD", new_serial="SN-NEW", on=date(2026, 12, 1))
        self.assertEqual(record.device_warranty_ends_on, date(2027, 12, 31))
        self.assertIn("W-CUST", record.linked_coverage_ids)
        self.assertIn("W-CUST", record.preserved_coverage_ids)
        with self.assertRaisesRegex(RepairError, "no_warranty_history"):
            record_warranty_replacement(
                self.coverages(), device_id="DEV-9", component_type="psu",
                old_serial="A", new_serial="B", on=date(2026, 12, 1))

    def test_coverage_change_is_explicit_record(self):
        coverage = self.coverages()[0]
        changed = apply_coverage_change(coverage, CoverageChange(
            "W-CUST", "goodwill extension", "mgr-1", date(2028, 6, 30)))
        self.assertEqual(changed.ends_on, date(2028, 6, 30))
        self.assertEqual(coverage.ends_on, date(2027, 12, 31))
        with self.assertRaisesRegex(RepairError, "mismatch"):
            apply_coverage_change(coverage, CoverageChange(
                "W-OTHER", "x", "mgr-1", date(2028, 1, 1)))


class HandoverOverdueTest(unittest.TestCase):
    def ready(self):
        record = custody()
        for state in ("diagnosis", "estimate_pending", "approved",
                      "in_repair", "testing"):
            record = transition(record, state)
        return transition(record, "ready_for_pickup", on=date(2026, 12, 5))

    def report(self):
        return ServiceReport("CUST-1", "DEV-1", "SN-DEV-1",
                             "psu replaced, tested", ("SN-PSU-1",), 130 * EUR)

    def test_handover_receipt_and_report(self):
        receipt = handover(
            self.ready(), collected_by="cust-1",
            collected_on=date(2026, 12, 6),
            accessories_returned=("charger", "bag"), report=self.report())
        self.assertEqual(receipt.report.work_summary, "psu replaced, tested")
        self.assertEqual(receipt.accessories_returned, ("charger", "bag"))

    def test_pickup_identity_and_accessories_enforced(self):
        with self.assertRaisesRegex(RepairError, "pickup_identity"):
            handover(self.ready(), collected_by="stranger",
                     collected_on=date(2026, 12, 6),
                     accessories_returned=("charger", "bag"),
                     report=self.report())
        receipt = handover(
            self.ready(), collected_by="spouse-1",
            collected_on=date(2026, 12, 6),
            accessories_returned=("charger", "bag"), report=self.report(),
            authorized_collector="spouse-1")
        self.assertEqual(receipt.collected_by, "spouse-1")
        with self.assertRaisesRegex(RepairError, "accessories_not_returned:bag"):
            handover(self.ready(), collected_by="cust-1",
                     collected_on=date(2026, 12, 6),
                     accessories_returned=("charger",), report=self.report())
        with self.assertRaisesRegex(RepairError, "handover_not_ready"):
            handover(custody(), collected_by="cust-1",
                     collected_on=date(2026, 12, 6),
                     accessories_returned=("charger", "bag"),
                     report=self.report())

    def test_uncollected_overdue_no_automatic_disposal(self):
        ready = self.ready()
        self.assertEqual(overdue_custody(
            [ready, custody()], today=date(2026, 12, 20), threshold_days=14),
            (ready,))
        self.assertEqual(overdue_custody(
            [ready], today=date(2026, 12, 10), threshold_days=14), ())
        with self.assertRaisesRegex(RepairError, "disposal_forbidden"):
            dispose_abandoned_device(ready)


if __name__ == "__main__":
    unittest.main()
