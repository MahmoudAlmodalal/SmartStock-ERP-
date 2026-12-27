import copy
import hashlib
import json
import unittest

from smartstock.acceptance_archive_custody_verification_wiring import (
    AcceptanceArchiveCustodyVerificationError,
    build_acceptance_archive_custody_verifier,
)
from smartstock.acceptance_archive_custody_wiring import (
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


def custodied(**kwargs):
    text, manifest = archive(**kwargs)
    records = []
    custodian = build_acceptance_archive_custodian(
        lambda: {
            "smartstock_acceptance_archive_custody": {
                "enabled": True
            }
        },
        lambda record: records.append(record) or True,
    )
    custodian.receive(text, manifest)
    return text, manifest, records[0]


def enabled():
    return lambda: {
        "smartstock_acceptance_archive_custody_verification": {
            "enabled": True
        }
    }


class CustodyVerificationTests(unittest.TestCase):
    def verifier(self, loaded=None, config=None, loader=None):
        if loader is None:
            text, manifest, _ = custodied()
            loaded = loaded or {"text": text, "manifest": manifest}
            loader = lambda: copy.deepcopy(loaded)
        return build_acceptance_archive_custody_verifier(
            config or enabled(), loader
        )

    def test_verify_held_archive(self):
        _, _, receipt = custodied()
        result = self.verifier().verify(receipt)
        self.assertTrue(result["verified"])
        self.assertEqual(result["outcome"], "approved")
        self.assertEqual(result["approvals"], 2)
        self.assertFalse(result["launch_authorised"])
        self.assertTrue(result["human_acceptance_required"])
        self.assertNotIn("export_digest", result)

    def test_verify_rejected_archive(self):
        text, manifest, receipt = custodied(
            outcome="rejected", approvals=1
        )
        verifier = self.verifier(
            {"text": text, "manifest": manifest}
        )
        self.assertEqual(
            verifier.verify(receipt)["outcome"], "rejected"
        )

    def test_reverify_counts_each_time(self):
        _, _, receipt = custodied()
        verifier = self.verifier()
        verifier.verify(receipt)
        verifier.verify(dict(receipt))
        status = verifier.status()
        self.assertEqual(status["state"], "verified")
        self.assertEqual(status["verifications"], 2)

    def test_different_receipt_conflicts_after_pin(self):
        _, _, receipt = custodied()
        _, _, other = custodied(duration_ms=1300)
        verifier = self.verifier()
        verifier.verify(receipt)
        with self.assertRaises(
            AcceptanceArchiveCustodyVerificationError
        ) as ctx:
            verifier.verify(other)
        self.assertTrue(ctx.exception.code.endswith(
            "_receipt_conflict"
        ))

    def test_receipt_pin_includes_the_approval_count(self):
        _, _, receipt = custodied()
        verifier = self.verifier()
        verifier.verify(receipt)
        receipt["approvals"] += 1
        with self.assertRaisesRegex(AcceptanceArchiveCustodyVerificationError, "_receipt_conflict$"):
            verifier.verify(receipt)
        self.assertEqual(verifier.status()["state"], "verified")

    def test_loader_cannot_swap_receipt_and_archive_together(self):
        text, manifest, receipt = custodied()
        other_text, other_manifest, other = custodied(duration_ms=1300)
        original = receipt.copy()

        def load():
            if not loaded:
                loaded.append(True)
                return {"text": text, "manifest": manifest}
            receipt.update(other)
            return {"text": other_text, "manifest": other_manifest}

        loaded = []
        verifier = self.verifier(loader=load)
        verifier.verify(receipt)
        with self.assertRaisesRegex(AcceptanceArchiveCustodyVerificationError, "_integrity_failed$"):
            verifier.verify(receipt)
        with self.assertRaisesRegex(AcceptanceArchiveCustodyVerificationError, "_receipt_conflict$"):
            verifier.verify(other)
        self.assertNotEqual(receipt, original)

    def test_manifest_requires_matching_scalar_types(self):
        text, manifest, receipt = custodied()
        for key, value in (("version", True), ("launch_authorised", 0), ("approvals", 2.0)):
            with self.subTest(key=key):
                verifier = self.verifier({"text": text, "manifest": {**manifest, key: value}})
                with self.assertRaisesRegex(AcceptanceArchiveCustodyVerificationError, "_integrity_failed$"):
                    verifier.verify(receipt)

    def test_swapped_archive_integrity_failure(self):
        _, _, receipt = custodied()
        other_text, other_manifest = archive(duration_ms=1300)
        verifier = self.verifier(
            {"text": other_text, "manifest": other_manifest}
        )
        with self.assertRaises(
            AcceptanceArchiveCustodyVerificationError
        ) as ctx:
            verifier.verify(receipt)
        self.assertTrue(ctx.exception.code.endswith(
            "_integrity_failed"
        ))
        self.assertEqual(
            verifier.status()["state"], "integrity_failed"
        )

    def test_tampered_archive_integrity_failure(self):
        text, manifest, receipt = custodied()
        tampered = text.replace(
            '"duration_ms":1200', '"duration_ms":1201'
        )
        verifier = self.verifier(
            {"text": tampered, "manifest": manifest}
        )
        with self.assertRaises(
            AcceptanceArchiveCustodyVerificationError
        ):
            verifier.verify(receipt)

    def test_manifest_mismatch_integrity_failure(self):
        text, manifest, receipt = custodied()
        verifier = self.verifier({
            "text": text,
            "manifest": dict(manifest, approvals=3),
        })
        with self.assertRaises(
            AcceptanceArchiveCustodyVerificationError
        ):
            verifier.verify(receipt)

    def test_integrity_failure_recovers_on_good_archive(self):
        text, manifest, receipt = custodied()
        held = {"text": text.replace("1200", "1201"),
                "manifest": manifest}
        verifier = self.verifier(loader=lambda: dict(held))
        with self.assertRaises(
            AcceptanceArchiveCustodyVerificationError
        ):
            verifier.verify(receipt)
        held["text"] = text
        self.assertTrue(verifier.verify(receipt)["verified"])
        status = verifier.status()
        self.assertEqual(status["state"], "verified")
        self.assertEqual(status["integrity_failures"], 1)

    def test_invalid_receipt_refused_loader_not_called(self):
        _, _, receipt = custodied()
        calls = []
        verifier = self.verifier(
            loader=lambda: calls.append(1) or {}
        )
        for bad in (
            None, {}, dict(receipt, extra=1), dict(receipt, version=1.0),
            dict(receipt, launch_authorised=True),
            dict(receipt, export_digest="zz" * 32),
            dict(receipt, byte_length=True),
            dict(receipt, outcome="maybe"),
            {k: v for k, v in receipt.items()
             if k != "approvals"},
        ):
            with self.assertRaises(
                AcceptanceArchiveCustodyVerificationError
            ) as ctx:
                verifier.verify(bad)
            self.assertTrue(ctx.exception.code.endswith(
                "_receipt_invalid"
            ))
        self.assertEqual(calls, [])

    def test_loader_failure_leaves_state_for_retry(self):
        text, manifest, receipt = custodied()
        attempts = []

        def flaky():
            attempts.append(1)
            if len(attempts) == 1:
                raise RuntimeError("disk")
            return {"text": text, "manifest": manifest}

        verifier = self.verifier(loader=flaky)
        with self.assertRaises(
            AcceptanceArchiveCustodyVerificationError
        ) as ctx:
            verifier.verify(receipt)
        self.assertTrue(ctx.exception.code.endswith(
            "_load_failed"
        ))
        self.assertEqual(verifier.status()["state"], "unverified")
        self.assertTrue(verifier.verify(receipt)["verified"])

    def test_loader_malformed_shape_refused(self):
        _, _, receipt = custodied()
        for loaded in (None, {}, {"text": "x"},
                       {"text": "x", "manifest": {}, "extra": 1}):
            verifier = self.verifier(
                loader=lambda v=loaded: v
            )
            with self.assertRaises(
                AcceptanceArchiveCustodyVerificationError
            ):
                verifier.verify(receipt)

    def test_config_fail_closed_loader_not_called(self):
        _, _, receipt = custodied()
        calls = []
        for config in (
            lambda: {},
            lambda: {
                "smartstock_acceptance_archive_custody"
                "_verification": {"enabled": False}
            },
            lambda: {
                "smartstock_acceptance_archive_custody"
                "_verification": {"enabled": True, "extra": 1}
            },
            lambda: {
                "smartstock_acceptance_archive_custody"
                "_verification": {"enabled": 1}
            },
            lambda: None,
        ):
            verifier = self.verifier(
                config=config,
                loader=lambda: calls.append(1) or {},
            )
            with self.assertRaises(
                AcceptanceArchiveCustodyVerificationError
            ):
                verifier.verify(receipt)
        self.assertEqual(calls, [])

    def test_config_read_fresh_each_verify(self):
        _, _, receipt = custodied()
        state = {"enabled": True}
        verifier = self.verifier(config=lambda: {
            "smartstock_acceptance_archive_custody_verification":
            dict(state)
        })
        verifier.verify(receipt)
        state["enabled"] = False
        with self.assertRaises(
            AcceptanceArchiveCustodyVerificationError
        ):
            verifier.verify(receipt)

    def test_builder_requires_callables(self):
        for config, loader in (
            (None, lambda: {}), (enabled(), None),
        ):
            with self.assertRaises(
                AcceptanceArchiveCustodyVerificationError
            ):
                build_acceptance_archive_custody_verifier(
                    config, loader
                )

    def test_status_counts_only_no_digest(self):
        _, _, receipt = custodied()
        verifier = self.verifier()
        self.assertEqual(verifier.status()["state"], "unverified")
        verifier.verify(receipt)
        status = verifier.status()
        self.assertEqual(status["outcome"], "approved")
        self.assertNotIn("export_digest", status)
        self.assertFalse(status["launch_authorised"])
        self.assertTrue(status["human_acceptance_required"])


if __name__ == "__main__":
    unittest.main()
