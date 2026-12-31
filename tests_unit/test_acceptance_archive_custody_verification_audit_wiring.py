"""Tests for the custody verification audit wiring (#35)."""

import unittest

from smartstock.acceptance_archive_custody_verification_audit_wiring import (  # noqa: E501
    AcceptanceArchiveCustodyVerificationAuditError,
    build_acceptance_archive_custody_verification_auditor,
)

ENABLED = {
    "smartstock_acceptance_archive_custody_verification_audit": {
        "enabled": True
    }
}
SUCCESS = {
    "verified": True,
    "outcome": "approved",
    "approvals": 2,
    "byte_length": 512,
    "launch_authorised": False,
    "human_acceptance_required": True,
}


class FakeVerifier:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    def verify(self, receipt):
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class CodedError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


class AuditTests(unittest.TestCase):
    def make(self, outcomes, config="enabled", recorder=None):
        self.recorded = []
        if recorder is None:
            def recorder(entry):
                self.recorded.append(entry)
                return True
        verifier = FakeVerifier(outcomes)
        auditor = (
            build_acceptance_archive_custody_verification_auditor(
                lambda: ENABLED if config == "enabled" else config,
                verifier,
                recorder,
            )
        )
        return auditor, verifier

    def test_verified_run_records_sequence_one(self):
        auditor, verifier = self.make([dict(SUCCESS)])
        result = auditor.run({"receipt": "opaque"})
        self.assertEqual(result["sequence"], 1)
        self.assertEqual(result["result"], "verified")
        self.assertIsNone(result["code"])
        self.assertFalse(result["launch_authorised"])
        self.assertTrue(result["human_acceptance_required"])
        self.assertEqual(verifier.calls, 1)
        self.assertEqual(self.recorded[0]["outcome"], "approved")
        self.assertEqual(self.recorded[0]["approvals"], 2)
        self.assertNotIn("byte_length", self.recorded[0])

    def test_sequences_are_monotonic_without_gaps(self):
        auditor, _ = self.make([dict(SUCCESS), dict(SUCCESS)])
        self.assertEqual(auditor.run({})["sequence"], 1)
        self.assertEqual(auditor.run({})["sequence"], 2)
        self.assertEqual(
            [e["sequence"] for e in auditor.entries()], [1, 2]
        )
        status = auditor.status()
        self.assertEqual(status["verified"], 2)
        self.assertEqual(status["next_sequence"], 3)

    def test_disabled_config_refuses_before_verifier(self):
        for config in (
            {},
            {"smartstock_acceptance_archive_custody"
             "_verification_audit": {"enabled": 1}},
            {"smartstock_acceptance_archive_custody"
             "_verification_audit": {"enabled": True, "x": 1}},
            None,
        ):
            auditor, verifier = self.make(
                [dict(SUCCESS)], config=config
            )
            with self.assertRaises(
                AcceptanceArchiveCustodyVerificationAuditError
            ) as ctx:
                auditor.run({})
            self.assertTrue(
                ctx.exception.code.endswith("_not_enabled")
            )
            self.assertEqual(verifier.calls, 0)
            self.assertEqual(self.recorded, [])

    def test_config_read_fresh_each_run(self):
        state = {"config": dict(ENABLED)}
        verifier = FakeVerifier([dict(SUCCESS)])
        auditor = (
            build_acceptance_archive_custody_verification_auditor(
                lambda: state["config"],
                verifier,
                lambda entry: True,
            )
        )
        auditor.run({})
        state["config"] = {}
        with self.assertRaises(
            AcceptanceArchiveCustodyVerificationAuditError
        ):
            auditor.run({})
        self.assertEqual(verifier.calls, 1)

    def test_known_verifier_code_recorded_as_failure(self):
        code = (
            "acceptance_archive_custody_verification"
            "_integrity_failed"
        )
        auditor, _ = self.make([CodedError(code)])
        result = auditor.run({})
        self.assertEqual(result["result"], "failed")
        self.assertEqual(result["code"], code)
        self.assertEqual(auditor.status()["failed"], 1)
        self.assertIsNone(auditor.entries()[0]["outcome"])

    def test_unknown_exception_text_never_recorded(self):
        auditor, _ = self.make(
            [RuntimeError("secret host detail")]
        )
        result = auditor.run({})
        self.assertEqual(result["result"], "failed")
        self.assertTrue(
            result["code"].endswith("_verifier_failed")
        )
        self.assertNotIn("secret", repr(auditor.entries()))

    def test_malformed_success_recorded_as_failure(self):
        bad = dict(SUCCESS, launch_authorised=True)
        auditor, _ = self.make([bad])
        result = auditor.run({})
        self.assertEqual(result["result"], "failed")
        self.assertTrue(
            result["code"].endswith("_verifier_result_invalid")
        )

    def test_approved_with_one_approval_not_trusted(self):
        auditor, _ = self.make([dict(SUCCESS, approvals=1)])
        result = auditor.run({})
        self.assertEqual(result["result"], "failed")

    def test_rejected_outcome_is_verified_entry(self):
        auditor, _ = self.make(
            [dict(SUCCESS, outcome="rejected", approvals=0)]
        )
        result = auditor.run({})
        self.assertEqual(result["result"], "verified")
        self.assertEqual(
            auditor.entries()[0]["outcome"], "rejected"
        )

    def test_record_failure_pends_and_blocks_run(self):
        attempts = []

        def recorder(entry):
            attempts.append(dict(entry))
            return len(attempts) > 1

        auditor, verifier = self.make(
            [dict(SUCCESS), dict(SUCCESS)], recorder=recorder
        )
        with self.assertRaises(
            AcceptanceArchiveCustodyVerificationAuditError
        ) as ctx:
            auditor.run({})
        self.assertTrue(
            ctx.exception.code.endswith("_record_failed")
        )
        self.assertEqual(auditor.status()["pending"], 1)
        with self.assertRaises(
            AcceptanceArchiveCustodyVerificationAuditError
        ) as ctx:
            auditor.run({})
        self.assertTrue(
            ctx.exception.code.endswith("_record_pending")
        )
        self.assertEqual(verifier.calls, 1)
        result = auditor.retry_record()
        self.assertEqual(result["sequence"], 1)
        self.assertEqual(attempts[0], attempts[1])
        self.assertEqual(auditor.run({})["sequence"], 2)

    def test_recorder_exception_and_non_true_pend(self):
        for recorder in (
            lambda entry: (_ for _ in ()).throw(OSError("x")),
            lambda entry: 1,
            lambda entry: None,
        ):
            auditor, _ = self.make(
                [dict(SUCCESS)], recorder=recorder
            )
            with self.assertRaises(
                AcceptanceArchiveCustodyVerificationAuditError
            ):
                auditor.run({})
            self.assertEqual(auditor.status()["recorded"], 0)
            self.assertEqual(auditor.status()["pending"], 1)

    def test_retry_without_pending_refused(self):
        auditor, _ = self.make([])
        with self.assertRaises(
            AcceptanceArchiveCustodyVerificationAuditError
        ) as ctx:
            auditor.retry_record()
        self.assertTrue(
            ctx.exception.code.endswith("_nothing_pending")
        )

    def test_construction_calls_nothing_and_validates(self):
        calls = []
        verifier = FakeVerifier([])
        build_acceptance_archive_custody_verification_auditor(
            lambda: calls.append(1),
            verifier,
            lambda entry: calls.append(2),
        )
        self.assertEqual(calls, [])
        self.assertEqual(verifier.calls, 0)
        for bad in (None, object(), lambda r: SUCCESS):
            with self.assertRaises(
                AcceptanceArchiveCustodyVerificationAuditError
            ):
                build_acceptance_archive_custody_verification_auditor(
                    lambda: ENABLED, bad, lambda entry: True
                )

    def test_entries_are_copies(self):
        auditor, _ = self.make([dict(SUCCESS)])
        auditor.run({})
        auditor.entries()[0]["result"] = "tampered"
        self.assertEqual(auditor.entries()[0]["result"], "verified")

    def test_real_verifier_chain_integrity_failure_audited(self):
        from smartstock.acceptance_archive_custody_verification_wiring import (  # noqa: E501
            build_acceptance_archive_custody_verifier,
        )

        verifier = build_acceptance_archive_custody_verifier(
            lambda: {
                "smartstock_acceptance_archive_custody"
                "_verification": {"enabled": True}
            },
            lambda: {"text": "not an archive", "manifest": {}},
        )
        recorded = []
        auditor = (
            build_acceptance_archive_custody_verification_auditor(
                lambda: ENABLED,
                verifier,
                lambda entry: recorded.append(entry) or True,
            )
        )
        receipt = {
            "kind": "acceptance_archive_custody_receipt",
            "version": 1,
            "export_digest": "a" * 64,
            "byte_length": 10,
            "outcome": "approved",
            "approvals": 2,
            "launch_authorised": False,
            "human_acceptance_required": True,
        }
        result = auditor.run(receipt)
        # Receipt shape may be refused or integrity may fail;
        # either way one coded failure entry, launch refused.
        self.assertEqual(result["result"], "failed")
        self.assertEqual(len(recorded), 1)
        self.assertFalse(recorded[0]["launch_authorised"])


if __name__ == "__main__":
    unittest.main()
