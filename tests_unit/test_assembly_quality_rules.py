import unittest

from smartstock.assembly_quality_rules import ChecklistError, REQUIRED_PC_CHECKS, parse_pc_checklist


class AssemblyQualityRulesTest(unittest.TestCase):
    def setUp(self):
        self.results = [
            {"check": check, "result": "pass", "evidence_reference": f"FIXTURE-{index}"}
            for index, check in enumerate(REQUIRED_PC_CHECKS)
        ]

    def test_complete_checklist_passes_in_canonical_order(self):
        inspection = parse_pc_checklist(list(reversed(self.results)))
        self.assertEqual(tuple(row.check for row in inspection.checks), REQUIRED_PC_CHECKS)
        self.assertTrue(inspection.passes)

    def test_a_failed_check_is_recordable_but_not_a_pass(self):
        self.results[2]["result"] = "fail"
        inspection = parse_pc_checklist(self.results)
        self.assertEqual(inspection.checks[2].result, "fail")
        self.assertFalse(inspection.passes)

    def test_passing_retest_needs_fresh_evidence_for_the_whole_machine(self):
        failed = parse_pc_checklist([{**self.results[0], "result": "fail"}, *self.results[1:]])
        fresh = [{**row, "evidence_reference": f"RETEST-{i}"} for i, row in enumerate(self.results)]
        parse_pc_checklist(fresh).validate_retest(failed)
        stale = [*fresh[:-1], {**fresh[-1], "evidence_reference": "fixture-3"}]
        with self.assertRaisesRegex(ChecklistError, "fresh"):
            parse_pc_checklist(stale).validate_retest(failed)
        # An adverse observation must not be suppressed by the evidence guard.
        parse_pc_checklist([{**stale[0], "result": "fail"}, *stale[1:]]).validate_retest(failed)

    def test_missed_or_duplicate_checks_are_refused(self):
        for rows in (self.results[:-1], self.results[1:] + self.results[1:2]):
            with self.subTest(rows=rows), self.assertRaises(ChecklistError):
                parse_pc_checklist(rows)

    def test_unrecognized_results_and_checks_are_refused(self):
        for change in ({"result": True}, {"result": ""}, {"check": "unrecognized"}, {"check": []}):
            rows = [{**self.results[0], **change}, *self.results[1:]]
            with self.subTest(change=change), self.assertRaises(ChecklistError):
                parse_pc_checklist(rows)

    def test_each_check_needs_an_opaque_reference(self):
        for reference in ("", "output: 10 MB", "person@example.invalid", "../private", "x" * 81):
            rows = [{**self.results[0], "evidence_reference": reference}, *self.results[1:]]
            with self.subTest(reference=reference), self.assertRaises(ChecklistError):
                parse_pc_checklist(rows)
