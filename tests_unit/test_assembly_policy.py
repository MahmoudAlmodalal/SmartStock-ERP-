"""SS-09 (#45): custom PC assembly, compatibility, reservation and QC."""

import unittest
from dataclasses import replace

from smartstock.assembly_policy import (
    COMPONENT_TYPES,
    REQUIRED_TESTS,
    AssemblyError,
    ComponentSpec,
    Configuration,
    InspectionRecord,
    SerialRecord,
    TestResult as AssemblyTestResult,
    apply_substitution,
    check_compatibility,
    evaluate_qc,
    finish_build,
    plan_cancelled_return,
    propose_substitution,
    quarantine_failed_part,
    quote_build,
    require_not_quarantined,
    require_reserved_before_work,
    reserve_all,
    validate_serials,
)

EUR = 100


def components(**overrides):
    specs = {
        "cpu": ComponentSpec("cpu", "CPU-7600", 200 * EUR, socket="AM5",
                             power_draw_w=65),
        "motherboard": ComponentSpec("motherboard", "MB-B650", 180 * EUR,
                                     socket="AM5", memory_type="DDR5",
                                     power_draw_w=30),
        "memory": ComponentSpec("memory", "RAM-32-D5", 120 * EUR,
                                memory_type="DDR5", power_draw_w=10),
        "storage": ComponentSpec("storage", "SSD-1TB", 90 * EUR,
                                 power_draw_w=8),
        "gpu": ComponentSpec("gpu", "GPU-4070", 600 * EUR, power_draw_w=200,
                             length_mm=244),
        "psu": ComponentSpec("psu", "PSU-650", 80 * EUR, psu_capacity_w=650),
        "case": ComponentSpec("case", "CASE-ATX", 70 * EUR,
                              max_gpu_length_mm=320, max_cooler_height_mm=165),
        "cooler": ComponentSpec("cooler", "COOL-AIR", 40 * EUR,
                                power_draw_w=5, height_mm=155),
    }
    specs.update(overrides)
    return tuple(specs[t] for t in COMPONENT_TYPES)


def configuration(**overrides):
    return Configuration("build-1", "cust-1", components(**overrides),
                         labor_cents=60 * EUR)


def full_stock(config=None):
    config = config or configuration()
    return {c.sku: 2 for c in config.components}


def serials(config=None):
    config = config or configuration()
    return [SerialRecord(c.component_type, c.sku, f"SN-{c.component_type.upper()}-1")
            for c in config.components]


def qc_results(start=1, result="pass", technician="tech-a"):
    return [AssemblyTestResult(check, result, f"EV-{check}", technician, start + i)
            for i, check in enumerate(REQUIRED_TESTS)]


def finished(config=None):
    config = config or configuration()
    return finish_build(
        "DEV-0001", config, reservations=reserve_all(config, full_stock(config)),
        serial_records=serials(config), test_results=qc_results(),
        technician="tech-a", labor_minutes=90)


class ConfigurationCompatibilityTest(unittest.TestCase):
    def test_eight_component_types_exactly_one_each(self):
        self.assertEqual(len(COMPONENT_TYPES), 8)
        config = configuration()
        self.assertEqual(tuple(c.component_type for c in config.components),
                         COMPONENT_TYPES)
        with self.assertRaisesRegex(AssemblyError, "missing_component:gpu"):
            Configuration("b", "c", [c for c in components()
                                     if c.component_type != "gpu"])
        with self.assertRaisesRegex(AssemblyError, "duplicate_component:cpu"):
            Configuration("b", "c", components() + components()[:1])

    def test_compatible_build_power_headroom_arithmetic(self):
        report = check_compatibility(configuration())
        self.assertTrue(report.compatible, report.issues)
        self.assertEqual(report.total_power_draw_w, 318)  # 65+30+10+8+200+5
        self.assertEqual(report.required_psu_w, 398)  # ceil(318 * 1.25)
        self.assertEqual(report.psu_capacity_w, 650)

    def test_socket_and_memory_mismatch_block(self):
        bad_socket = configuration(cpu=replace(components()[0], socket="LGA1700"))
        self.assertIn("socket_mismatch", check_compatibility(bad_socket).issues)
        bad_memory = configuration(
            memory=replace(configuration().component("memory"), memory_type="DDR4"))
        self.assertIn("memory_type_mismatch",
                      check_compatibility(bad_memory).issues)
        with self.assertRaises(AssemblyError):
            quote_build(bad_socket, full_stock(bad_socket))

    def test_missing_specs_fail_closed(self):
        no_socket = configuration(cpu=replace(components()[0], socket=None))
        self.assertIn("missing_socket_spec", check_compatibility(no_socket).issues)
        no_dims = configuration(case=replace(configuration().component("case"),
                                             max_gpu_length_mm=0))
        self.assertIn("missing_gpu_dimension_spec",
                      check_compatibility(no_dims).issues)

    def test_power_and_dimensions_block(self):
        weak_psu = configuration(psu=replace(configuration().component("psu"),
                                             psu_capacity_w=397))
        self.assertIn("psu_capacity_insufficient",
                      check_compatibility(weak_psu).issues)
        long_gpu = configuration(gpu=replace(configuration().component("gpu"),
                                             length_mm=321))
        self.assertIn("gpu_too_long_for_case",
                      check_compatibility(long_gpu).issues)
        tall_cooler = configuration(cooler=replace(
            configuration().component("cooler"), height_mm=166))
        self.assertIn("cooler_too_tall_for_case",
                      check_compatibility(tall_cooler).issues)


class QuoteReservationTest(unittest.TestCase):
    def test_quote_availability_and_cost(self):
        config = configuration()
        quote = quote_build(config, full_stock(config))
        self.assertTrue(quote.all_available)
        self.assertEqual(quote.components_total_cents, 1380 * EUR)
        self.assertEqual(quote.total_cents, 1440 * EUR)  # + 60 labor
        self.assertEqual(len(quote.lines), 8)

    def test_missing_gpu_blocks_reservation_and_work(self):
        config = configuration()
        stock = full_stock(config)
        stock["GPU-4070"] = 0
        quote = quote_build(config, stock)
        self.assertEqual(quote.unavailable_types, ("gpu",))
        with self.assertRaisesRegex(AssemblyError, "component_unavailable:gpu"):
            reserve_all(config, stock)
        partial = [r for r in reserve_all(config, full_stock(config))
                   if r.component_type != "gpu"]
        with self.assertRaisesRegex(AssemblyError, "component_not_reserved:gpu"):
            require_reserved_before_work(config, partial)

    def test_reservation_sku_and_build_must_match(self):
        config = configuration()
        reservations = list(reserve_all(config, full_stock(config)))
        self.assertTrue(require_reserved_before_work(config, reservations))
        wrong = [replace(reservations[0], sku="CPU-OTHER")] + reservations[1:]
        with self.assertRaisesRegex(AssemblyError, "reserved_sku_mismatch:cpu"):
            require_reserved_before_work(config, wrong)


class SerialQuarantineSubstitutionTest(unittest.TestCase):
    def test_serials_recorded_unique_and_matching(self):
        config = configuration()
        records = validate_serials(config, list(reversed(serials(config))))
        self.assertEqual(tuple(r.component_type for r in records), COMPONENT_TYPES)
        with self.assertRaisesRegex(AssemblyError, "serial_not_recorded:gpu"):
            validate_serials(config, [r for r in serials(config)
                                       if r.component_type != "gpu"])
        dup = serials(config)
        dup[1] = replace(dup[1], serial=dup[0].serial)
        with self.assertRaisesRegex(AssemblyError, "duplicate_serial"):
            validate_serials(config, dup)

    def test_failed_part_quarantined_never_reused(self):
        gpu = [r for r in serials() if r.component_type == "gpu"][0]
        record = quarantine_failed_part(gpu, reason="no_display",
                                        technician="tech-a")
        self.assertEqual(record.status, "quarantined")
        self.assertFalse(record.return_to_stock_allowed)
        with self.assertRaises(AssemblyError):
            require_not_quarantined(gpu.serial, [record])

    def test_customer_approved_alternative_price_diff(self):
        config = configuration()
        alternative = replace(config.component("gpu"), sku="GPU-4070S",
                              unit_cost_cents=650 * EUR)
        substitution = propose_substitution(config, alternative,
                                            customer_id="cust-1",
                                            decision="approved")
        self.assertEqual(substitution.price_diff_cents, 50 * EUR)
        applied = apply_substitution(config, substitution)
        self.assertEqual(applied.configuration.component("gpu").sku, "GPU-4070S")
        self.assertEqual(applied.new_total_cents, 1490 * EUR)

    def test_rejected_or_pending_substitution_blocks(self):
        config = configuration()
        alternative = replace(config.component("gpu"), sku="GPU-4060",
                              unit_cost_cents=350 * EUR)
        for decision, reason in (("rejected", "rejected_substitution_blocks"),
                                 ("pending", "substitution_not_approved")):
            substitution = propose_substitution(config, alternative,
                                                customer_id="cust-1",
                                                decision=decision)
            self.assertEqual(substitution.price_diff_cents, -250 * EUR)
            with self.assertRaisesRegex(AssemblyError, reason):
                apply_substitution(config, substitution)

    def test_approved_but_incompatible_alternative_blocks(self):
        config = configuration()
        alternative = replace(config.component("gpu"), sku="GPU-HUGE",
                              length_mm=400)
        substitution = propose_substitution(config, alternative,
                                            customer_id="cust-1",
                                            decision="approved")
        with self.assertRaisesRegex(AssemblyError, "gpu_too_long_for_case"):
            apply_substitution(config, substitution)


class CancelledBuildTest(unittest.TestCase):
    def inspections(self, fail_type=None, skip_type=None):
        rows = []
        for record in serials():
            if record.component_type == skip_type:
                continue
            rows.append(InspectionRecord(
                record.serial,
                "fail" if record.component_type == fail_type else "pass",
                "inspector-1", f"INSP-{record.component_type}"))
        return rows

    def test_inspection_before_return_failed_part_quarantined(self):
        plan = plan_cancelled_return(configuration(), serials(),
                                     self.inspections(fail_type="storage"))
        self.assertEqual(len(plan.return_to_stock), 7)
        self.assertEqual([q.component_type for q in plan.quarantine], ["storage"])
        self.assertNotIn("SN-STORAGE-1",
                         [r.serial for r in plan.return_to_stock])

    def test_uninspected_part_blocks_return_to_stock(self):
        with self.assertRaisesRegex(AssemblyError,
                                    "cancelled_inspection_required:gpu"):
            plan_cancelled_return(configuration(), serials(),
                                  self.inspections(skip_type="gpu"))


class QcTest(unittest.TestCase):
    def test_seven_mandatory_tests_all_pass(self):
        self.assertEqual(REQUIRED_TESTS, (
            "power_on_self_test", "hardware_detection", "memory", "storage",
            "temperatures", "stability", "visual"))
        decision = evaluate_qc(qc_results())
        self.assertTrue(decision.passed)
        self.assertFalse(decision.retest_required)

    def test_missing_or_failed_test_blocks_finish(self):
        self.assertEqual(evaluate_qc(qc_results()[:-1]).missing_tests, ("visual",))
        failed = qc_results()
        failed[4] = replace(failed[4], result="fail")  # temperatures
        decision = evaluate_qc(failed)
        self.assertEqual(decision.failed_tests, ("temperatures",))
        self.assertTrue(decision.retest_required)
        config = configuration()
        with self.assertRaisesRegex(AssemblyError, "qc_not_passed"):
            finish_build("DEV-X", config,
                         reservations=reserve_all(config, full_stock(config)),
                         serial_records=serials(config), test_results=failed,
                         technician="tech-a", labor_minutes=90)

    def test_retest_after_correction_required_full_suite(self):
        before = qc_results(start=1)  # sequences 1..7, all pass pre-correction
        stale = evaluate_qc(before, correction_sequence=10)
        self.assertFalse(stale.passed)
        self.assertEqual(stale.missing_tests, REQUIRED_TESTS)
        self.assertTrue(stale.retest_required)
        partial_retest = before + qc_results(start=11)[:3]
        self.assertFalse(evaluate_qc(partial_retest,
                                     correction_sequence=10).passed)
        full_retest = before + qc_results(start=11)
        self.assertTrue(evaluate_qc(full_retest, correction_sequence=10).passed)


class FinishedDeviceTest(unittest.TestCase):
    def test_permanent_identity_original_vs_current_reconstruction(self):
        ledger = finished()
        self.assertEqual(ledger.device_id, "DEV-0001")
        with self.assertRaisesRegex(AssemblyError, "permanent_identity_immutable"):
            ledger.change_device_id("DEV-9999")
        outcome = ledger.replace_component(
            "evt-1", replace(configuration().component("storage"),
                             sku="SSD-2TB", unit_cost_cents=140 * EUR),
            new_serial="SN-STORAGE-2", technician="tech-b", labor_minutes=25,
            reason="customer_upgrade")
        self.assertEqual(outcome.device_id, "DEV-0001")
        self.assertEqual(outcome.price_diff_cents, 50 * EUR)
        rebuilt = ledger.reconstruct()
        self.assertEqual(rebuilt.changed_types, ("storage",))
        self.assertEqual(rebuilt.original_components[3].sku, "SSD-1TB")
        self.assertEqual(rebuilt.current_components[3].sku, "SSD-2TB")
        self.assertEqual(rebuilt.original_serials[3].serial, "SN-STORAGE-1")
        self.assertEqual(rebuilt.current_serials[3].serial, "SN-STORAGE-2")

    def test_technician_labor_replacement_history(self):
        ledger = finished()
        ledger.record_labor("evt-labor", technician="tech-b", minutes=15,
                            detail="cable_management")
        ledger.replace_component(
            "evt-2", replace(configuration().component("memory"),
                             sku="RAM-64-D5", unit_cost_cents=220 * EUR),
            new_serial="SN-MEMORY-2", technician="tech-b", labor_minutes=20,
            reason="upgrade")
        self.assertEqual(ledger.technicians, ("tech-a", "tech-b"))
        self.assertEqual(ledger.total_labor_minutes, 90 + 15 + 20)
        self.assertEqual(len(ledger.replacement_history), 1)
        self.assertEqual(ledger.replacement_history[0].technician, "tech-b")

    def test_replacement_replay_idempotent_and_conflict_rejected(self):
        ledger = finished()
        alternative = replace(configuration().component("gpu"), sku="GPU-4070S",
                              unit_cost_cents=650 * EUR)
        first = ledger.replace_component(
            "evt-3", alternative, new_serial="SN-GPU-2", technician="tech-a",
            labor_minutes=30, reason="failed_part", quarantine_old=True)
        history_len, labor = len(ledger.history), ledger.total_labor_minutes
        replay = ledger.replace_component(
            "evt-3", alternative, new_serial="SN-GPU-2", technician="tech-a",
            labor_minutes=30, reason="failed_part", quarantine_old=True)
        self.assertFalse(first.replayed)
        self.assertTrue(replay.replayed)
        self.assertEqual(len(ledger.history), history_len)  # no duplicate
        self.assertEqual(ledger.total_labor_minutes, labor)  # no double labor
        self.assertEqual([q.serial for q in ledger.quarantine], ["SN-GPU-1"])
        with self.assertRaisesRegex(AssemblyError, "idempotency_conflict"):
            ledger.replace_component(
                "evt-3", alternative, new_serial="SN-GPU-3",
                technician="tech-a", labor_minutes=30, reason="failed_part",
                quarantine_old=True)

    def test_disassembly_only_supervisor_approved(self):
        ledger = finished()
        with self.assertRaisesRegex(AssemblyError, "supervisor_approval_required"):
            ledger.disassemble("evt-d1", technician="tech-a", reason="inspect")
        with self.assertRaisesRegex(AssemblyError, "self_approval_forbidden"):
            ledger.disassemble("evt-d1", technician="tech-a",
                               supervisor="tech-a", reason="inspect")
        event = ledger.disassemble("evt-d1", technician="tech-a",
                                   supervisor="sup-1", reason="inspect")
        self.assertEqual(event.kind, "disassembly")
        self.assertIn("sup-1", event.detail)

    def test_quarantined_serial_cannot_be_fitted_as_replacement(self):
        ledger = finished()
        ledger.replace_component(
            "evt-4", replace(configuration().component("gpu"), sku="GPU-4070S"),
            new_serial="SN-GPU-2", technician="tech-a", reason="failed_part",
            quarantine_old=True)
        with self.assertRaisesRegex(AssemblyError,
                                    "quarantined_part_must_not_be_used"):
            ledger.replace_component(
                "evt-5", replace(configuration().component("gpu"),
                                 sku="GPU-4070"),
                new_serial="SN-GPU-1", technician="tech-a", reason="refit")


if __name__ == "__main__":
    unittest.main()
