"""SS-09 wiring: build quote/reserve, substitution, QC finish, cancelled
return and replacement previews against assembly_policy."""

import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import assembly_wiring as wiring
from smartstock.access import AccessError
from smartstock.assembly_policy import COMPONENT_TYPES, REQUIRED_TESTS

COMPANY = "11111111-1111-4111-8111-111111111111"


def access(capabilities=("configure_pc", "assemble_pc")):
    return Row(actor="tech@example.com", company_id=COMPANY,
               capabilities=capabilities)


class WiringCase(unittest.TestCase):
    def run_wiring(self, func, payload, supervisors=("boss@example.com",),
                   capabilities=("configure_pc", "assemble_pc")):
        config = {"smartstock_assembly_supervisors": list(supervisors)}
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


def components(**overrides):
    rows = [
        {"component_type": "cpu", "sku": "CPU-1", "unit_cost_cents": 30000,
         "socket": "AM5", "power_draw_w": 105},
        {"component_type": "motherboard", "sku": "MB-1",
         "unit_cost_cents": 18000, "socket": "AM5", "memory_type": "DDR5",
         "power_draw_w": 40},
        {"component_type": "memory", "sku": "RAM-1", "unit_cost_cents": 9000,
         "memory_type": "DDR5", "power_draw_w": 10},
        {"component_type": "storage", "sku": "SSD-1", "unit_cost_cents": 8000,
         "power_draw_w": 8},
        {"component_type": "gpu", "sku": "GPU-1", "unit_cost_cents": 55000,
         "power_draw_w": 220, "length_mm": 300},
        {"component_type": "psu", "sku": "PSU-1", "unit_cost_cents": 9000,
         "psu_capacity_w": 750},
        {"component_type": "case", "sku": "CASE-1", "unit_cost_cents": 7000,
         "max_gpu_length_mm": 340, "max_cooler_height_mm": 165},
        {"component_type": "cooler", "sku": "COOL-1", "unit_cost_cents": 4000,
         "power_draw_w": 5, "height_mm": 155},
    ]
    for row in rows:
        row.update(overrides.get(row["component_type"], {}))
    return rows


def body(**overrides):
    payload = {"company_id": COMPANY, "build_id": "BUILD-1",
               "customer_id": "CUST-1", "labor_cents": 5000,
               "components": components()}
    payload.update(overrides)
    return payload


def stock_rows(missing=()):
    return [{"sku": row["sku"], "available_qty": 2}
            for row in components() if row["component_type"] not in missing]


def serial_rows():
    return [{"component_type": row["component_type"], "sku": row["sku"],
             "serial": f"SN-{row['component_type'].upper()}"}
            for row in components()]


def assembly_test_rows(sequence=1, result="pass", checks=REQUIRED_TESTS):
    return [{"check": check, "result": result,
             "evidence_reference": f"EV-{check}",
             "technician": "tech@example.com", "sequence": sequence}
            for check in checks]


class ConfigParsing(unittest.TestCase):
    def test_supervisors_list_dict_and_fail_closed(self):
        self.assertEqual(
            wiring.parse_supervisors(["boss", "boss", ""], COMPANY), ("boss",))
        self.assertEqual(
            wiring.parse_supervisors({COMPANY: ["lead"]}, COMPANY), ("lead",))
        self.assertEqual(wiring.parse_supervisors({"*": ["any"]}, COMPANY),
                         ("any",))
        self.assertEqual(wiring.parse_supervisors(None, COMPANY), ())
        self.assertEqual(wiring.parse_supervisors("boss", COMPANY), ())


class BuildPreview(WiringCase):
    def test_compatible_quote_and_reserve_all(self):
        result = self.run_wiring(wiring.preview_build, body(
            stock=stock_rows(), reserve=True))
        self.assertTrue(result["compatible"])
        self.assertEqual(result["total_power_draw_w"], 388)
        self.assertEqual(result["required_psu_w"], 485)
        self.assertEqual(result["quote"]["total_cents"], 145000)
        self.assertTrue(result["quote"]["all_available"])
        self.assertEqual(len(result["reservations"]), 8)

    def test_socket_mismatch_not_quoted(self):
        result = self.run_wiring(wiring.preview_build, body(
            components=components(cpu={"socket": "LGA1700"}),
            stock=stock_rows()))
        self.assertFalse(result["compatible"])
        self.assertEqual(result["issues"], ["socket_mismatch"])
        self.assertIsNone(result["quote"])

    def test_missing_gpu_blocks_reservation(self):
        reason = self.refused(wiring.preview_build, body(
            stock=stock_rows(missing=("gpu",)), reserve=True))
        self.assertEqual(reason, "component_unavailable:gpu")

    def test_strict_ints_and_capability(self):
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(wiring.preview_build, body(
                components=components(cpu={"unit_cost_cents": 300.5})))
        self.assertEqual(caught.exception.status, 400)
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(wiring.preview_build, body(),
                            capabilities=("assemble_pc",))
        self.assertEqual(caught.exception.status, 403)


class SubstitutionPreview(WiringCase):
    def alternative(self, **overrides):
        row = {"component_type": "gpu", "sku": "GPU-2",
               "unit_cost_cents": 61000, "power_draw_w": 220,
               "length_mm": 310}
        row.update(overrides)
        return row

    def test_approved_substitution_price_diff(self):
        result = self.run_wiring(wiring.preview_substitution, body(
            alternative=self.alternative(), decision="approved",
            decision_customer_id="CUST-1"))
        self.assertEqual(result["price_diff_cents"], 6000)
        self.assertEqual(result["new_total_cents"], 151000)

    def test_rejected_and_wrong_customer_block(self):
        self.assertEqual(self.refused(wiring.preview_substitution, body(
            alternative=self.alternative(), decision="rejected",
            decision_customer_id="CUST-1")), "rejected_substitution_blocks")
        self.assertEqual(self.refused(wiring.preview_substitution, body(
            alternative=self.alternative(), decision="approved",
            decision_customer_id="OTHER")),
            "substitution_customer_mismatch")


class FinishPreview(WiringCase):
    def finish_body(self, **overrides):
        payload = body(
            device_id="DEV-1", serials=serial_rows(),
            reservations=[{"component_type": row["component_type"],
                           "sku": row["sku"]} for row in components()],
            tests=assembly_test_rows(), technician="tech@example.com",
            labor_minutes=90)
        payload.update(overrides)
        return payload

    def test_finish_device_identity_and_labor(self):
        result = self.run_wiring(wiring.preview_finish, self.finish_body())
        self.assertEqual(result["device_id"], "DEV-1")
        self.assertEqual(result["changed_types"], [])
        self.assertEqual(len(result["serials"]), 8)
        self.assertEqual(result["total_labor_minutes"], 90)

    def test_failed_qc_and_stale_retest_block(self):
        tests = assembly_test_rows()
        tests[0] = dict(tests[0], result="fail")
        self.assertIn("qc_not_passed", self.refused(
            wiring.preview_finish, self.finish_body(tests=tests)))
        # Passes recorded before the correction no longer count.
        self.assertIn("qc_not_passed", self.refused(
            wiring.preview_finish,
            self.finish_body(correction_sequence=1)))
        result = self.run_wiring(wiring.preview_finish, self.finish_body(
            tests=assembly_test_rows(sequence=2), correction_sequence=1))
        self.assertEqual(result["device_id"], "DEV-1")

    def test_quarantined_serial_and_unreserved_block(self):
        self.assertEqual(self.refused(wiring.preview_finish, self.finish_body(
            quarantined_serials=["SN-GPU"])),
            "quarantined_part_must_not_be_used")
        reservations = [{"component_type": row["component_type"],
                         "sku": row["sku"]} for row in components()
                        if row["component_type"] != "gpu"]
        self.assertEqual(self.refused(wiring.preview_finish, self.finish_body(
            reservations=reservations)), "component_not_reserved:gpu")


class CancelledReturnPreview(WiringCase):
    def cancel_body(self, **overrides):
        payload = body(
            serials=serial_rows(), supervisor="boss@example.com",
            inspections=[{"serial": row["serial"],
                          "result": "fail" if row["component_type"] == "gpu"
                          else "pass",
                          "inspector": "boss@example.com",
                          "evidence_reference": f"INSP-{row['serial']}"}
                         for row in serial_rows()])
        payload.update(overrides)
        return payload

    def test_inspected_return_and_failed_quarantine(self):
        result = self.run_wiring(wiring.preview_cancelled_return,
                                 self.cancel_body())
        self.assertEqual(len(result["return_to_stock"]), 7)
        self.assertEqual([q["serial"] for q in result["quarantine"]],
                         ["SN-GPU"])
        self.assertFalse(result["quarantine"][0]["return_to_stock_allowed"])

    def test_unconfigured_supervisor_fails_closed(self):
        self.assertEqual(self.refused(
            wiring.preview_cancelled_return, self.cancel_body(),
            supervisors=()), "supervisor_not_configured")
        inspections = self.cancel_body()["inspections"][:-1]
        self.assertIn("cancelled_inspection_required", self.refused(
            wiring.preview_cancelled_return,
            self.cancel_body(inspections=inspections)))


class ReplacementPreview(WiringCase):
    def replacement_event(self, **overrides):
        event = {"kind": "replacement", "event_id": "EVT-1",
                 "alternative": {"component_type": "gpu", "sku": "GPU-2",
                                 "unit_cost_cents": 61000,
                                 "power_draw_w": 220, "length_mm": 310},
                 "new_serial": "SN-GPU-2", "technician": "tech@example.com",
                 "labor_minutes": 30, "reason": "failed_gpu",
                 "quarantine_old": True}
        event.update(overrides)
        return event

    def test_replacement_replay_and_reconstruction(self):
        event = self.replacement_event()
        result = self.run_wiring(wiring.preview_replacement, body(
            device_id="DEV-1", serials=serial_rows(),
            events=[event, dict(event)]))
        self.assertEqual(result["changed_types"], ["gpu"])
        self.assertFalse(result["outcomes"][0]["replayed"])
        self.assertTrue(result["outcomes"][1]["replayed"])
        self.assertEqual(result["outcomes"][0]["price_diff_cents"], 6000)
        self.assertEqual([q["serial"] for q in result["quarantine"]],
                         ["SN-GPU"])
        self.assertEqual(result["total_labor_minutes"], 30)
        original = {c["component_type"]: c["sku"]
                    for c in result["original_components"]}
        self.assertEqual(original["gpu"], "GPU-1")

    def test_disassembly_needs_configured_supervisor_not_self(self):
        event = {"kind": "disassembly", "event_id": "EVT-9",
                 "technician": "tech@example.com",
                 "supervisor": "boss@example.com", "reason": "upgrade"}
        result = self.run_wiring(wiring.preview_replacement, body(
            device_id="DEV-1", serials=serial_rows(), events=[event]))
        self.assertEqual(result["outcomes"][0]["kind"], "disassembly")
        self.assertEqual(self.refused(wiring.preview_replacement, body(
            device_id="DEV-1", serials=serial_rows(),
            events=[dict(event, supervisor="tech@example.com")])),
            "supervisor_not_configured")
        self.assertEqual(self.refused(wiring.preview_replacement, body(
            device_id="DEV-1", serials=serial_rows(),
            events=[dict(event, technician="boss@example.com")])),
            "self_approval_forbidden")


if __name__ == "__main__":
    unittest.main()
