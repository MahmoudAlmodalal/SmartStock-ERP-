"""SS-14 (#50): German fiscal, DATEV and e-invoicing."""

import unittest
from datetime import date

from smartstock.fiscal_policy import (
    DatevBatch,
    DatevDocument,
    EInvoice,
    FiscalError,
    QualificationGate,
    TaxLine,
    certification_claim,
    complete_fiscal,
    correct_einvoice,
    export_datev_batch,
    issue_einvoice,
    mark_interrupted,
    match_incoming_einvoice,
    payload_fingerprint,
    prepare_register_export,
    reconcile_datev,
    record_datev_import,
    recover_fiscal,
    require_paid_activation,
    require_receipt_evidence,
    resolve_quarantine,
    start_fiscal,
    validate_einvoice,
    verify_export_file,
)

HASH = "a" * 64
QUALIFIED = QualificationGate(True, True, True, True)
LINES = (TaxLine(1900, 10000, 1900), TaxLine(700, 10000, 700))


def sale(**kw):
    return start_fiscal(gate=QUALIFIED, business_ref="SALE-1", kind="sale",
                        tax_lines=LINES, mode="commercial", **kw)


def completed_sale():
    return complete_fiscal(sale(), provider_ref="tse-1", evidence_ref="ev-1")


def batch(**kw):
    docs = (DatevDocument("INV-1", "invoice", "4400", 11900, 1900),
            DatevDocument("CR-1", "credit", "4400", -1190, -190),
            DatevDocument("GL-1", "gl_movement", "1200", 5000, 0))
    return DatevBatch("B-1", docs, HASH, **kw)


def einvoice(**kw):
    kw.setdefault("format", "xrechnung")
    kw.setdefault("direction", "outgoing")
    kw.setdefault("net_cents", 10000)
    kw.setdefault("tax_cents", 1900)
    kw.setdefault("total_cents", 11900)
    return EInvoice("RE-1", seller_tax_id="DE111", buyer_tax_id="DE222",
                    original_payload_hash=HASH, **kw)


class QualificationTest(unittest.TestCase):
    def test_commercial_blocked_until_fully_qualified(self):
        for gate in (QualificationGate(), QualificationGate(True, True, True),
                     QualificationGate(True, True, False, True)):
            with self.assertRaises(FiscalError):
                start_fiscal(gate=gate, business_ref="S-1", kind="sale",
                             tax_lines=LINES, mode="commercial")
        self.assertEqual(QualificationGate().missing,
                         ("provider_approved", "tax_profile_approved",
                          "test_import_evidence",
                          "specialist_acceptance_recorded"))
        # Test mode is allowed while qualifying; commercial once qualified.
        start_fiscal(gate=QualificationGate(), business_ref="S-1", kind="sale",
                     tax_lines=LINES, mode="test")
        self.assertEqual(sale().status, "pending")

    def test_no_certification_claim_no_paid_activation_by_default(self):
        with self.assertRaises(FiscalError):
            certification_claim()
        with self.assertRaises(FiscalError):  # qualified != paid approved
            require_paid_activation(QUALIFIED)
        self.assertTrue(require_paid_activation(
            QualificationGate(True, True, True, True, True)))


class FiscalTransactionTest(unittest.TestCase):
    def test_completion_requires_provider_and_evidence(self):
        tx = sale()
        self.assertEqual(tx.total_cents, 22600)
        self.assertEqual(tx.idempotency_key, "SALE-1:sale")
        with self.assertRaises(FiscalError):
            complete_fiscal(tx, provider_ref="", evidence_ref="ev")
        with self.assertRaises(FiscalError):
            require_receipt_evidence(tx)  # pending: no receipt
        done = completed_sale()
        self.assertEqual(done.status, "completed")
        self.assertEqual(require_receipt_evidence(done), "ev-1")
        with self.assertRaises(FiscalError):  # cannot complete twice
            complete_fiscal(done, provider_ref="x", evidence_ref="y")

    def test_tax_line_must_match_rate(self):
        with self.assertRaises(FiscalError):
            TaxLine(1900, 10000, 500)

    def test_cancellation_and_return_need_completed_original(self):
        with self.assertRaises(FiscalError):
            start_fiscal(gate=QUALIFIED, business_ref="C-1",
                         kind="cancellation", tax_lines=LINES,
                         mode="commercial", original=sale())
        cancel = start_fiscal(gate=QUALIFIED, business_ref="C-1",
                              kind="cancellation", tax_lines=LINES,
                              mode="commercial", original=completed_sale())
        done = complete_fiscal(cancel, provider_ref="tse-2", evidence_ref="ev-2")
        self.assertEqual(done.status, "cancelled")
        self.assertEqual(done.original_business_ref, "SALE-1")

    def test_lost_ack_recovery_adopts_found_transaction(self):
        tx = mark_interrupted(sale(), lost_acknowledgement=True)
        decision = recover_fiscal(tx, provider_state="found",
                                  provider_ref="tse-1", evidence_ref="ev-1")
        self.assertEqual(decision.action, "already_completed")
        self.assertEqual(decision.transaction.status, "completed")
        self.assertEqual(decision.transaction.attempts, 1)  # nothing resent

    def test_not_found_retries_same_key_unknown_quarantines(self):
        tx = mark_interrupted(sale())
        retry = recover_fiscal(tx, provider_state="not_found")
        self.assertEqual(retry.action, "safe_retry")
        self.assertEqual(retry.idempotency_key, "SALE-1:sale")
        self.assertEqual(retry.transaction.attempts, 2)
        held = recover_fiscal(tx, provider_state="unknown")
        self.assertEqual(held.action, "quarantine")
        self.assertEqual(held.transaction.status, "quarantined")
        with self.assertRaises(FiscalError):
            recover_fiscal(sale(), provider_state="found",
                           provider_ref="x", evidence_ref="y")


class RegisterExportTest(unittest.TestCase):
    def test_export_only_completed_evidenced_no_duplicates(self):
        export = prepare_register_export(
            export_id="DS-1", transactions=(completed_sale(),),
            period_start=date(2026, 12, 1), period_end=date(2026, 12, 31),
            file_hash=HASH)
        self.assertEqual(export.total_cents, 22600)
        self.assertTrue(verify_export_file(export, actual_file_hash=HASH))
        with self.assertRaises(FiscalError):  # changed file
            verify_export_file(export, actual_file_hash="b" * 64)
        with self.assertRaises(FiscalError):  # pending tx cannot be exported
            prepare_register_export(
                export_id="DS-2", transactions=(sale(),),
                period_start=date(2026, 12, 1), period_end=date(2026, 12, 31),
                file_hash=HASH)
        with self.assertRaises(FiscalError):  # duplicate export id
            prepare_register_export(
                export_id="DS-1", transactions=(completed_sale(),),
                period_start=date(2026, 12, 1), period_end=date(2026, 12, 31),
                file_hash=HASH, seen_export_ids=("DS-1",))


class DatevTest(unittest.TestCase):
    def test_duplicate_batch_and_document_protection(self):
        exported = export_datev_batch(batch())
        self.assertEqual(exported.status, "exported")
        with self.assertRaises(FiscalError):
            export_datev_batch(batch(), seen_batch_ids=("B-1",))
        with self.assertRaises(FiscalError):  # document already transferred
            export_datev_batch(batch(), seen_document_ids=("INV-1",))
        with self.assertRaises(FiscalError):  # changed file before transfer
            export_datev_batch(batch(), actual_file_hash="b" * 64)
        with self.assertRaises(FiscalError):
            DatevDocument("X", "credit", "4400", 100)  # credit positive

    def test_reconciliation_exact_and_mismatches(self):
        b = batch()
        ok = reconcile_datev(b, erp_documents=b.documents)
        self.assertTrue(ok.reconciled)
        self.assertEqual(ok.difference_cents, 0)
        erp = (DatevDocument("INV-1", "invoice", "4400", 11900, 1900),
               DatevDocument("CR-1", "credit", "4400", -1000, -190),
               DatevDocument("GL-9", "gl_movement", "1200", 5000, 0))
        bad = reconcile_datev(b, erp_documents=erp)
        self.assertFalse(bad.reconciled)
        self.assertEqual(bad.missing_in_erp, ("GL-1",))
        self.assertEqual(bad.extra_in_erp, ("GL-9",))
        self.assertEqual(bad.amount_mismatches, ("CR-1",))
        self.assertEqual(bad.difference_cents, -190)

    def test_partial_failure_quarantine_and_resolution(self):
        exported = export_datev_batch(batch())
        outcome = record_datev_import(exported, accepted_ids=("INV-1",),
                                      rejected_ids=("CR-1",))
        # GL-1 unreported -> unknown -> quarantined, batch not reconciled.
        self.assertEqual(outcome.batch.status, "partial_quarantined")
        self.assertEqual(set(outcome.quarantined_ids), {"CR-1", "GL-1"})
        self.assertEqual(outcome.unknown_ids, ("GL-1",))
        with self.assertRaises(FiscalError):  # resolution needs investigation
            resolve_quarantine(outcome, investigation_ref="",
                               resolved_ids=("CR-1",))
        step = resolve_quarantine(outcome, investigation_ref="case-7",
                                  resolved_ids=("CR-1",))
        self.assertEqual(step.batch.status, "partial_quarantined")
        done = resolve_quarantine(step, investigation_ref="case-8",
                                  resolved_ids=("GL-1",))
        self.assertEqual(done.batch.status, "reconciled")
        self.assertEqual(done.quarantined_ids, ())

    def test_full_import_reconciles_and_bad_report_rejected(self):
        exported = export_datev_batch(batch())
        outcome = record_datev_import(
            exported, accepted_ids=("INV-1", "CR-1", "GL-1"))
        self.assertEqual(outcome.batch.status, "reconciled")
        with self.assertRaises(FiscalError):  # document reported twice
            record_datev_import(exported, accepted_ids=("INV-1",),
                                rejected_ids=("INV-1",))
        with self.assertRaises(FiscalError):  # unknown document in report
            record_datev_import(exported, accepted_ids=("NOPE",))


class EInvoiceTest(unittest.TestCase):
    def test_validation_states_and_issuance(self):
        result = validate_einvoice(einvoice(), validation_ref="val-1")
        self.assertTrue(result.valid)
        self.assertEqual(result.invoice.status, "valid")
        self.assertEqual(issue_einvoice(result.invoice).status, "issued")
        with self.assertRaises(FiscalError):  # draft cannot be issued
            issue_einvoice(einvoice())
        bad = validate_einvoice(einvoice(total_cents=99999),
                                validation_ref="val-2")
        self.assertFalse(bad.valid)
        self.assertIn("total_mismatch", bad.errors)
        self.assertEqual(bad.invoice.original_payload_hash, HASH)  # retained
        with self.assertRaises(FiscalError):
            issue_einvoice(bad.invoice)

    def test_zugferd_must_qualify_and_incoming_matching(self):
        basic = validate_einvoice(
            einvoice(format="zugferd", zugferd_profile="basic"),
            validation_ref="v")
        self.assertIn("zugferd_profile_not_qualifying", basic.errors)
        incoming = validate_einvoice(
            einvoice(direction="incoming", format="zugferd",
                     zugferd_profile="en16931"),
            validation_ref="v").invoice
        self.assertEqual(
            match_incoming_einvoice(incoming, purchase_order_ref="PO-1").status,
            "matched")
        with self.assertRaises(FiscalError):  # outgoing cannot be "matched"
            match_incoming_einvoice(
                validate_einvoice(einvoice(), validation_ref="v").invoice,
                purchase_order_ref="PO-1")

    def test_correction_links_and_retains_original(self):
        issued = issue_einvoice(
            validate_einvoice(einvoice(), validation_ref="v").invoice)
        original, correction = correct_einvoice(
            issued, new_invoice_number="RE-2", net_cents=9000, tax_cents=1710,
            total_cents=10710, original_payload_hash="c" * 64)
        self.assertEqual(original.status, "corrected")
        self.assertEqual(original.original_payload_hash, HASH)
        self.assertEqual(correction.correction_of, "RE-1")
        self.assertEqual(correction.status, "draft")  # must re-validate
        self.assertEqual(len(payload_fingerprint(b"<xml/>")), 64)
        with self.assertRaises(FiscalError):
            payload_fingerprint(b"")


if __name__ == "__main__":
    unittest.main()
