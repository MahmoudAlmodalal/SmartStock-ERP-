import copy
import hashlib
import json
import unittest

from smartstock.acceptance_archive_custody_wiring import (
    AcceptanceArchiveCustodyError,
    build_acceptance_archive_custodian,
)
from smartstock.acceptance_bundle_export_wiring import (
    build_acceptance_bundle_exporter,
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


def archive(**kwargs):
    exporter = build_acceptance_bundle_exporter(lambda: {
        "smartstock_acceptance_bundle_export": {"enabled": True}
    })
    exported = exporter.export(bundle(**kwargs))
    return exported["text"], exported["manifest"]


def enabled():
    return lambda: {
        "smartstock_acceptance_archive_custody": {"enabled": True}
    }


class AcceptanceArchiveCustodyTests(unittest.TestCase):
    def custodian(self, config=None, recorder=None):
        self.records = []
        if recorder is None:
            def recorder(record):
                self.records.append(record)
                return True
        return build_acceptance_archive_custodian(
            config or enabled(), recorder
        )

    def test_receive_records_manifest_facts_only(self):
        text, manifest = archive()
        custodian = self.custodian()
        receipt = custodian.receive(text, manifest)
        self.assertTrue(receipt["received"])
        self.assertFalse(receipt["replay"])
        self.assertEqual(receipt["outcome"], "approved")
        self.assertEqual(receipt["approvals"], 2)
        self.assertFalse(receipt["launch_authorised"])
        self.assertTrue(receipt["human_acceptance_required"])
        self.assertEqual(len(self.records), 1)
        record = self.records[0]
        self.assertEqual(
            record["export_digest"], manifest["export_digest"]
        )
        self.assertNotIn("text", record)
        self.assertNotIn("bundle", record)
        self.assertFalse(record["launch_authorised"])

    def test_rejected_archive_can_be_received(self):
        text, manifest = archive(outcome="rejected", approvals=1)
        receipt = self.custodian().receive(text, manifest)
        self.assertEqual(receipt["outcome"], "rejected")

    def test_replay_does_not_record_again(self):
        text, manifest = archive()
        custodian = self.custodian()
        custodian.receive(text, manifest)
        receipt = custodian.receive(text, dict(manifest))
        self.assertTrue(receipt["replay"])
        self.assertEqual(len(self.records), 1)
        status = custodian.status()
        self.assertEqual(status["receipts"], 1)
        self.assertEqual(status["replays"], 1)

    def test_different_archive_conflicts(self):
        text, manifest = archive()
        other_text, other_manifest = archive(duration_ms=1300)
        custodian = self.custodian()
        custodian.receive(text, manifest)
        with self.assertRaises(
            AcceptanceArchiveCustodyError
        ) as ctx:
            custodian.receive(other_text, other_manifest)
        self.assertEqual(
            ctx.exception.code,
            "acceptance_archive_custody_already_received",
        )
        self.assertEqual(len(self.records), 1)

    def test_manifest_mismatch_refused_no_state(self):
        text, manifest = archive()
        custodian = self.custodian()
        for bad in (
            None, {}, dict(manifest, approvals=3),
            dict(manifest, outcome="rejected"),
            dict(manifest, extra=1),
            {k: v for k, v in manifest.items()
             if k != "byte_length"},
        ):
            with self.assertRaises(
                AcceptanceArchiveCustodyError
            ) as ctx:
                custodian.receive(text, bad)
            self.assertEqual(
                ctx.exception.code,
                "acceptance_archive_custody_manifest_mismatch",
            )
        self.assertEqual(
            custodian.status()["state"], "awaiting_archive"
        )
        custodian.receive(text, manifest)  # still usable

    def test_tampered_archive_refused_no_state(self):
        text, manifest = archive()
        tampered = text.replace(
            '"duration_ms":1200', '"duration_ms":1201'
        )
        custodian = self.custodian()
        with self.assertRaises(
            AcceptanceArchiveCustodyError
        ) as ctx:
            custodian.receive(tampered, manifest)
        self.assertEqual(
            ctx.exception.code,
            "acceptance_archive_custody_archive_invalid",
        )
        self.assertEqual(self.records, [])
        custodian.receive(text, manifest)

    def test_non_canonical_archive_refused(self):
        _, manifest = archive()
        pretty = json.dumps(bundle(), indent=2) + "\n"
        with self.assertRaises(AcceptanceArchiveCustodyError):
            self.custodian().receive(pretty, manifest)

    def test_config_fail_closed(self):
        text, manifest = archive()
        for config in (
            lambda: {},
            lambda: {
                "smartstock_acceptance_archive_custody": {
                    "enabled": False
                }
            },
            lambda: {
                "smartstock_acceptance_archive_custody": {
                    "enabled": True, "extra": 1,
                }
            },
            lambda: None,
        ):
            custodian = self.custodian(config)
            with self.assertRaises(AcceptanceArchiveCustodyError):
                custodian.receive(text, manifest)
            self.assertEqual(self.records, [])

    def test_config_loader_raising(self):
        def broken():
            raise RuntimeError("boom")

        text, manifest = archive()
        with self.assertRaises(
            AcceptanceArchiveCustodyError
        ) as ctx:
            self.custodian(broken).receive(text, manifest)
        self.assertEqual(
            ctx.exception.code,
            "acceptance_archive_custody_not_configured",
        )

    def test_config_read_fresh_each_receive(self):
        state = {"enabled": True}
        custodian = self.custodian(lambda: {
            "smartstock_acceptance_archive_custody": dict(state)
        })
        text, manifest = archive()
        custodian.receive(text, manifest)
        state["enabled"] = False
        with self.assertRaises(AcceptanceArchiveCustodyError):
            custodian.receive(text, manifest)

    def test_recorder_failure_leaves_awaiting_and_retries(self):
        text, manifest = archive()
        attempts = []

        def flaky(record):
            attempts.append(record)
            if len(attempts) == 1:
                raise RuntimeError("disk")
            return True

        custodian = self.custodian(recorder=flaky)
        with self.assertRaises(
            AcceptanceArchiveCustodyError
        ) as ctx:
            custodian.receive(text, manifest)
        self.assertEqual(
            ctx.exception.code,
            "acceptance_archive_custody_record_failed",
        )
        self.assertEqual(
            custodian.status()["state"], "awaiting_archive"
        )
        receipt = custodian.receive(text, manifest)
        self.assertFalse(receipt["replay"])
        self.assertEqual(len(attempts), 2)

    def test_recorder_must_return_exactly_true(self):
        text, manifest = archive()
        for value in (None, False, 1, "ok"):
            custodian = self.custodian(
                recorder=lambda record, v=value: v
            )
            with self.assertRaises(AcceptanceArchiveCustodyError):
                custodian.receive(text, manifest)
            self.assertEqual(
                custodian.status()["state"], "awaiting_archive"
            )

    def test_builder_requires_callables(self):
        for config, recorder in (
            (None, lambda record: True), (enabled(), None),
        ):
            with self.assertRaises(AcceptanceArchiveCustodyError):
                build_acceptance_archive_custodian(
                    config, recorder
                )

    def test_status_counts_only_no_digest(self):
        text, manifest = archive()
        custodian = self.custodian()
        self.assertEqual(
            custodian.status()["state"], "awaiting_archive"
        )
        custodian.receive(text, manifest)
        status = custodian.status()
        self.assertEqual(status["state"], "received")
        self.assertEqual(status["outcome"], "approved")
        self.assertNotIn("export_digest", status)
        self.assertFalse(status["launch_authorised"])
        self.assertTrue(status["human_acceptance_required"])

    def test_receive_does_not_mutate_manifest(self):
        text, manifest = archive()
        snapshot = copy.deepcopy(manifest)
        self.custodian().receive(text, manifest)
        self.assertEqual(manifest, snapshot)


if __name__ == "__main__":
    unittest.main()
