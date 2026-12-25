import copy
import hashlib
import json
import unittest

from smartstock.acceptance_bundle_export_wiring import (
    AcceptanceBundleExportError,
    build_acceptance_bundle_exporter,
    import_acceptance_bundle,
)


def digest(value):
    canonical = json.dumps(
        value, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def bundle(outcome="approved", approvals=2, duration_ms=1200):
    evidence = {
        "kind": "acceptance_rehearsal",
        "outcome": "passed",
        "failed_phase": None,
        "failure_code": None,
        "duration_ms": duration_ms,
        "launch_authorised": False,
        "human_acceptance_required": True,
    }
    decision = {
        "kind": "acceptance_signoff",
        "outcome": outcome,
        "evidence_digest": digest(evidence),
        "approvals": approvals,
        "launch_authorised": False,
        "human_acceptance_required": True,
    }
    return {
        "kind": "acceptance_evidence_bundle",
        "version": 1,
        "evidence": evidence,
        "decision": decision,
        "bundle_digest": digest(
            {"evidence": evidence, "decision": decision}
        ),
        "launch_authorised": False,
        "human_acceptance_required": True,
    }


def enabled():
    return lambda: {
        "smartstock_acceptance_bundle_export": {"enabled": True}
    }


class AcceptanceBundleExportTests(unittest.TestCase):
    def exporter(self, config=None):
        return build_acceptance_bundle_exporter(
            config or enabled()
        )

    def test_export_is_canonical_with_manifest(self):
        result = self.exporter().export(bundle())
        expected = json.dumps(
            bundle(), sort_keys=True, separators=(",", ":"),
        ) + "\n"
        self.assertEqual(result["text"], expected)
        manifest = result["manifest"]
        self.assertEqual(
            manifest["export_digest"],
            hashlib.sha256(expected.encode()).hexdigest(),
        )
        self.assertEqual(
            manifest["byte_length"], len(expected.encode())
        )
        self.assertEqual(manifest["outcome"], "approved")
        self.assertEqual(manifest["approvals"], 2)
        self.assertFalse(result["launch_authorised"])
        self.assertTrue(result["human_acceptance_required"])

    def test_import_roundtrip(self):
        exported = self.exporter().export(bundle())
        imported = import_acceptance_bundle(exported["text"])
        self.assertEqual(imported["bundle"], bundle())
        self.assertEqual(
            imported["manifest"], exported["manifest"]
        )
        self.assertTrue(imported["valid"])
        self.assertFalse(imported["launch_authorised"])

    def test_rejected_bundle_exports_and_imports(self):
        rejected = bundle(outcome="rejected", approvals=1)
        exported = self.exporter().export(rejected)
        self.assertEqual(
            exported["manifest"]["outcome"], "rejected"
        )
        imported = import_acceptance_bundle(exported["text"])
        self.assertEqual(imported["bundle"], rejected)

    def test_export_replay_identical(self):
        exporter = self.exporter()
        first = exporter.export(bundle())
        second = exporter.export(bundle())
        self.assertEqual(first, second)
        status = exporter.status()
        self.assertEqual(status["exports"], 1)
        self.assertEqual(status["replays"], 1)

    def test_export_different_bundle_conflicts(self):
        exporter = self.exporter()
        exporter.export(bundle())
        with self.assertRaises(AcceptanceBundleExportError) as ctx:
            exporter.export(bundle(duration_ms=1300))
        self.assertEqual(
            ctx.exception.code,
            "acceptance_bundle_export_already_exported",
        )
        self.assertEqual(exporter.status()["exports"], 1)

    def test_export_invalid_bundle_refused_no_state(self):
        exporter = self.exporter()
        bad = bundle()
        bad["decision"]["approvals"] = 1  # approved needs >= 2
        with self.assertRaises(AcceptanceBundleExportError):
            exporter.export(bad)
        self.assertEqual(
            exporter.status()["state"], "awaiting_bundle"
        )
        exporter.export(bundle())  # still usable afterwards

    def test_export_config_fail_closed(self):
        for config in (
            lambda: {},
            lambda: {
                "smartstock_acceptance_bundle_export": {
                    "enabled": False
                }
            },
            lambda: {
                "smartstock_acceptance_bundle_export": {
                    "enabled": True, "extra": 1,
                }
            },
            lambda: None,
        ):
            with self.assertRaises(AcceptanceBundleExportError):
                self.exporter(config).export(bundle())

    def test_export_config_loader_raising(self):
        def broken():
            raise RuntimeError("boom")

        with self.assertRaises(AcceptanceBundleExportError) as ctx:
            self.exporter(broken).export(bundle())
        self.assertEqual(
            ctx.exception.code,
            "acceptance_bundle_export_not_configured",
        )

    def test_config_read_fresh_each_export(self):
        state = {"enabled": True}
        exporter = self.exporter(lambda: {
            "smartstock_acceptance_bundle_export": dict(state)
        })
        exporter.export(bundle())
        state["enabled"] = False
        with self.assertRaises(AcceptanceBundleExportError):
            exporter.export(bundle())

    def test_import_tampered_refused(self):
        text = self.exporter().export(bundle())["text"]
        tampered = text.replace(
            '"duration_ms":1200', '"duration_ms":1201'
        )
        self.assertNotEqual(tampered, text)
        with self.assertRaises(AcceptanceBundleExportError):
            import_acceptance_bundle(tampered)

    def test_import_non_canonical_refused(self):
        pretty = json.dumps(bundle(), indent=2) + "\n"
        with self.assertRaises(AcceptanceBundleExportError) as ctx:
            import_acceptance_bundle(pretty)
        self.assertEqual(
            ctx.exception.code,
            "acceptance_bundle_export_not_canonical",
        )
        no_newline = self.exporter().export(bundle())["text"][:-1]
        with self.assertRaises(AcceptanceBundleExportError):
            import_acceptance_bundle(no_newline)

    def test_import_duplicate_keys_refused(self):
        text = self.exporter().export(bundle())["text"]
        duplicated = text.replace(
            '"version":1', '"version":1,"version":1', 1
        )
        with self.assertRaises(AcceptanceBundleExportError):
            import_acceptance_bundle(duplicated)

    def test_import_shape_and_size_refused(self):
        for bad in (None, b"{}", "", "[]\n", "not json\n",
                    "x" * 65_537):
            with self.assertRaises(AcceptanceBundleExportError):
                import_acceptance_bundle(bad)

    def test_status_counts_only_no_digest(self):
        exporter = self.exporter()
        self.assertEqual(
            exporter.status()["state"], "awaiting_bundle"
        )
        exporter.export(bundle())
        status = exporter.status()
        self.assertEqual(status["state"], "exported")
        self.assertEqual(status["outcome"], "approved")
        self.assertNotIn("export_digest", status)
        self.assertFalse(status["launch_authorised"])
        self.assertTrue(status["human_acceptance_required"])

    def test_export_does_not_mutate_bundle(self):
        original = bundle()
        snapshot = copy.deepcopy(original)
        self.exporter().export(original)
        self.assertEqual(original, snapshot)


if __name__ == "__main__":
    unittest.main()
