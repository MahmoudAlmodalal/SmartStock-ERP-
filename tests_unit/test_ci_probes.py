"""Release checks must identify omissions as well as successful probes."""
import unittest

from tools.ci_probes import flags, report


class ReleaseProbes(unittest.TestCase):
    def test_ordinary_push_never_opts_in_from_commit_text(self):
        tag = "[pilot-width-ci]"
        self.assertEqual(flags("push", "main", tag, ""), "")
        self.assertEqual(flags("push", "dot/smartstock-hardening", tag, ""), tag)
        self.assertEqual(flags("pull_request", "main", tag, "release"), "")

    def test_release_runs_inventory_and_races_without_reusing_mutated_sites(self):
        probes = flags("workflow_dispatch", "v1", "", "release")
        for probe in ("putaway-race-restore", "putaway-split", "tracked-counts-https",
                      "partial-bill-race", "partial-bill-replay", "pilot-overlap-smoke"):
            self.assertIn(f"[{probe}-ci]", probes)
        self.assertNotIn("[partial-bill-multi-rate-ci]", probes)
        self.assertNotIn("[pilot-sale-ci]", probes)
        for profile in ("seed", "sale", "width", "rates", "mobile", "register"):
            self.assertTrue(flags("workflow_dispatch", "v1", "", profile))
        with self.assertRaises(ValueError):
            flags("workflow_dispatch", "v1", "", "custom")

    def test_summary_never_exposes_outputs_or_turns_skip_into_pass(self):
        steps = {"native": {"outcome": "skipped", "outputs": {"password": "private"}},
                 "restore": {"outcome": "failure", "conclusion": "success"}}
        summary = report(steps, "a"*40, "manifest_digest=sha256:" + "b"*64)
        self.assertEqual(summary["checks"], {"native": "skipped", "restore": "failure"})
        self.assertEqual(summary["digest"], "sha256:" + "b"*64)
        self.assertNotIn("private", str(summary))
        self.assertIsNone(report({}, "a"*40, "")["digest"])
