"""SS-14 wiring: qualification gate from site config (fail closed),
fiscal start/complete/interrupt/recover, receipt evidence, register
export, DATEV export/reconcile/import/quarantine and e-invoice
validate/issue/match/correct previews against fiscal_policy."""

import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import fiscal_wiring as wiring
from smartstock.access import AccessError

COMPANY = "11111111-1111-4111-8111-111111111111"
BASE = {"company_id": COMPANY}
HASH = "a" * 64
QUALIFIED = {"provider_approved": True, "tax_profile_approved": True,
             "test_import_evidence": True,
             "specialist_acceptance_recorded": True}


def access(capabilities=("manage_orders",)):
    return Row(actor="ops@example.com", company_id=COMPANY,
               capabilities=capabilities)


class WiringCase(unittest.TestCase):
    def run_wiring(self, func, payload, qualification=None,
                   capabilities=("manage_orders",)):
        config = {}
        if qualification is not None:
            config["smartstock_fiscal_qualification"] = qualification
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


def tx_row(**overrides):
    row = {"business_ref": "SALE-1", "kind": "sale", "mode": "test",
           "status": "pending",
           "tax_lines": [{"rate_bps": 1900, "net_cents": 10000,
                          "tax_cents": 1900}]}
    row.update(overrides)
    return row


def completed_row(**overrides):
    row = tx_row(status="completed", provider_ref="PROV-1",
                 evidence_ref="EV-1")
    row.update(overrides)
    return row


def batch_row(**overrides):
    row = {"batch_id": "DATEV-1", "file_hash": HASH, "status": "prepared",
           "documents": [
               {"document_id": "INV-1", "kind": "invoice",
                "account": "8400", "amount_cents": 11900,
                "tax_cents": 1900},
               {"document_id": "CR-1", "kind": "credit",
                "account": "8400", "amount_cents": -1190,
                "tax_cents": -190}]}
    row.update(overrides)
    return row


def einvoice_row(**overrides):
    row = {"invoice_number": "E-1", "format": "xrechnung",
           "direction": "outgoing", "seller_tax_id": "DE111",
           "buyer_tax_id": "DE222", "net_cents": 10000,
           "tax_cents": 1900, "total_cents": 11900,
           "original_payload_hash": HASH, "status": "draft"}
    row.update(overrides)
    return row


class GateTests(WiringCase):
    def test_unconfigured_gate_fails_closed_for_commercial(self):
        result = self.run_wiring(wiring.preview_qualification, dict(BASE))
        self.assertFalse(result["gate"]["qualified_for_commercial"])
        self.assertEqual(len(result["gate"]["missing"]), 4)
        self.assertFalse(result["gate"]["certification_claimed"])
        self.assertEqual(self.refused(
            wiring.preview_qualification, {**BASE, "mode": "commercial"}),
            "not_qualified_for_commercial_operation")

    def test_qualified_gate_allows_commercial_not_paid_activation(self):
        result = self.run_wiring(wiring.preview_qualification,
                                 {**BASE, "mode": "commercial"},
                                 qualification=QUALIFIED)
        self.assertTrue(result["gate"]["qualified_for_commercial"])
        self.assertEqual(self.refused(
            wiring.preview_paid_activation, dict(BASE),
            qualification=QUALIFIED), "paid_activation_not_approved")
        paid = self.run_wiring(
            wiring.preview_paid_activation, dict(BASE),
            qualification={**QUALIFIED, "paid_activation_approved": True})
        self.assertTrue(paid["paid_activation_allowed"])

    def test_per_company_gate_and_non_bool_flags_unproven(self):
        config = {COMPANY: {**QUALIFIED, "provider_approved": "yes"}}
        self.assertEqual(self.refused(
            wiring.preview_qualification, {**BASE, "mode": "commercial"},
            qualification=config), "not_qualified_for_commercial_operation")
        star = {"*": QUALIFIED}
        result = self.run_wiring(wiring.preview_qualification,
                                 {**BASE, "mode": "commercial"},
                                 qualification=star)
        self.assertTrue(result["gate"]["qualified_for_commercial"])

    def test_capability_required(self):
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(wiring.preview_qualification, dict(BASE),
                            capabilities=())
        self.assertEqual(caught.exception.status, 403)


class FiscalTransactionTests(WiringCase):
    def test_start_and_complete_sale(self):
        started = self.run_wiring(wiring.preview_start_fiscal, {
            **BASE, "business_ref": "SALE-1", "kind": "sale",
            "tax_lines": tx_row()["tax_lines"]})
        self.assertEqual(started["transaction"]["total_cents"], 11900)
        self.assertEqual(started["transaction"]["idempotency_key"],
                         "SALE-1:sale")
        done = self.run_wiring(wiring.preview_complete_fiscal, {
            **BASE, "transaction": tx_row(), "provider_ref": "PROV-1",
            "evidence_ref": "EV-1"})
        self.assertEqual(done["transaction"]["status"], "completed")
        evidence = self.run_wiring(wiring.preview_receipt_evidence, {
            **BASE, "transaction": completed_row()})
        self.assertEqual(evidence["evidence_ref"], "EV-1")

    def test_commercial_start_refused_unqualified(self):
        self.assertEqual(self.refused(wiring.preview_start_fiscal, {
            **BASE, "business_ref": "SALE-1", "kind": "sale",
            "mode": "commercial", "tax_lines": tx_row()["tax_lines"]}),
            "not_qualified_for_commercial_operation")

    def test_cancellation_needs_completed_original(self):
        self.assertEqual(self.refused(wiring.preview_start_fiscal, {
            **BASE, "business_ref": "CXL-1", "kind": "cancellation",
            "tax_lines": tx_row()["tax_lines"],
            "original": tx_row()}), "original_sale_not_completed")
        started = self.run_wiring(wiring.preview_start_fiscal, {
            **BASE, "business_ref": "CXL-1", "kind": "cancellation",
            "tax_lines": tx_row()["tax_lines"],
            "original": completed_row()})
        self.assertEqual(started["transaction"]["original_business_ref"],
                         "SALE-1")

    def test_interrupt_and_recovery_never_duplicates(self):
        held = self.run_wiring(wiring.preview_interrupt_fiscal, {
            **BASE, "transaction": tx_row(), "lost_acknowledgement": True})
        self.assertEqual(held["transaction"]["status"], "uncertain")
        uncertain = tx_row(status="uncertain")
        unknown = self.run_wiring(wiring.preview_recover_fiscal, {
            **BASE, "transaction": uncertain, "provider_state": "unknown"})
        self.assertEqual(unknown["action"], "quarantine")
        retry = self.run_wiring(wiring.preview_recover_fiscal, {
            **BASE, "transaction": uncertain,
            "provider_state": "not_found"})
        self.assertEqual(retry["action"], "safe_retry")
        self.assertEqual(retry["idempotency_key"], "SALE-1:sale")
        self.assertEqual(retry["transaction"]["attempts"], 2)
        found = self.run_wiring(wiring.preview_recover_fiscal, {
            **BASE, "transaction": uncertain, "provider_state": "found",
            "provider_ref": "PROV-1", "evidence_ref": "EV-1"})
        self.assertEqual(found["action"], "already_completed")

    def test_strict_parsing_rejects_floats_and_bools(self):
        with self.assertRaises(AccessError) as caught:
            self.run_wiring(wiring.preview_start_fiscal, {
                **BASE, "business_ref": "SALE-1", "kind": "sale",
                "tax_lines": [{"rate_bps": 1900, "net_cents": 100.5,
                               "tax_cents": 1900}]})
        self.assertEqual(caught.exception.status, 400)
        with self.assertRaises(AccessError):
            self.run_wiring(wiring.preview_interrupt_fiscal, {
                **BASE, "transaction": tx_row(),
                "lost_acknowledgement": "yes"})


class ExportTests(WiringCase):
    def export_payload(self, **overrides):
        payload = {**BASE, "export_id": "EXP-1",
                   "transactions": [completed_row()],
                   "period_start": "2026-12-01", "period_end": "2026-12-31",
                   "file_hash": HASH}
        payload.update(overrides)
        return payload

    def test_register_export_and_duplicate_refused(self):
        result = self.run_wiring(wiring.preview_register_export,
                                 self.export_payload())
        self.assertEqual(result["total_cents"], 11900)
        self.assertEqual(result["business_refs"], ["SALE-1"])
        self.assertEqual(self.refused(
            wiring.preview_register_export,
            self.export_payload(seen_export_ids=["EXP-1"])),
            "duplicate_export")

    def test_uncompleted_transaction_never_exported(self):
        self.assertEqual(self.refused(
            wiring.preview_register_export,
            self.export_payload(transactions=[tx_row()])),
            "fiscal_evidence_missing")

    def test_changed_export_file_is_hard_stop(self):
        ok = self.run_wiring(wiring.preview_verify_export_file,
                             self.export_payload(actual_file_hash=HASH))
        self.assertTrue(ok["file_unchanged"])
        self.assertEqual(self.refused(
            wiring.preview_verify_export_file,
            self.export_payload(actual_file_hash="b" * 64)),
            "export_file_changed")


class DatevTests(WiringCase):
    def test_export_and_duplicate_protection(self):
        result = self.run_wiring(wiring.preview_datev_export,
                                 {**BASE, "batch": batch_row()})
        self.assertEqual(result["batch"]["status"], "exported")
        self.assertEqual(result["batch"]["total_cents"], 10710)
        self.assertEqual(self.refused(wiring.preview_datev_export, {
            **BASE, "batch": batch_row(), "seen_batch_ids": ["DATEV-1"]}),
            "duplicate_export")
        self.assertEqual(self.refused(wiring.preview_datev_export, {
            **BASE, "batch": batch_row(),
            "seen_document_ids": ["INV-1"]}), "duplicate_document_export")

    def test_reconciliation(self):
        docs = batch_row()["documents"]
        result = self.run_wiring(wiring.preview_datev_reconciliation, {
            **BASE, "batch": batch_row(), "erp_documents": docs})
        self.assertTrue(result["reconciled"])
        short = self.run_wiring(wiring.preview_datev_reconciliation, {
            **BASE, "batch": batch_row(), "erp_documents": docs[:1]})
        self.assertFalse(short["reconciled"])
        self.assertEqual(short["missing_in_erp"], ["CR-1"])

    def test_partial_import_quarantine_and_resolution(self):
        exported = batch_row(status="exported")
        outcome = self.run_wiring(wiring.preview_datev_import, {
            **BASE, "batch": exported, "accepted_ids": ["INV-1"]})
        self.assertEqual(outcome["batch"]["status"], "partial_quarantined")
        self.assertEqual(outcome["unknown_ids"], ["CR-1"])
        resolved = self.run_wiring(
            wiring.preview_datev_quarantine_resolution, {
                **BASE, "batch": exported, "accepted_ids": ["INV-1"],
                "investigation_ref": "CASE-1", "resolved_ids": ["CR-1"]})
        self.assertEqual(resolved["batch"]["status"], "reconciled")
        self.assertEqual(resolved["quarantined_ids"], [])


class EInvoiceTests(WiringCase):
    def test_validate_issue_and_invalid_total(self):
        result = self.run_wiring(wiring.preview_einvoice_validation, {
            **BASE, "invoice": einvoice_row(), "validation_ref": "VAL-1"})
        self.assertTrue(result["valid"])
        issued = self.run_wiring(wiring.preview_einvoice_issue, {
            **BASE, "invoice": einvoice_row(status="valid",
                                            validation_ref="VAL-1")})
        self.assertEqual(issued["invoice"]["status"], "issued")
        bad = self.run_wiring(wiring.preview_einvoice_validation, {
            **BASE, "invoice": einvoice_row(total_cents=1),
            "validation_ref": "VAL-2"})
        self.assertFalse(bad["valid"])
        self.assertIn("total_mismatch", bad["errors"])

    def test_match_incoming_and_correction_keeps_original(self):
        matched = self.run_wiring(wiring.preview_einvoice_match, {
            **BASE, "invoice": einvoice_row(
                direction="incoming", status="valid",
                validation_ref="VAL-1"),
            "purchase_order_ref": "PO-1"})
        self.assertEqual(matched["invoice"]["status"], "matched")
        corrected = self.run_wiring(wiring.preview_einvoice_correction, {
            **BASE, "invoice": einvoice_row(status="issued",
                                            validation_ref="VAL-1"),
            "new_invoice_number": "E-2", "net_cents": 9000,
            "tax_cents": 1710, "total_cents": 10710,
            "original_payload_hash": "b" * 64})
        self.assertEqual(corrected["original"]["status"], "corrected")
        self.assertEqual(corrected["correction"]["correction_of"], "E-1")
        self.assertEqual(corrected["original"]["original_payload_hash"],
                         HASH)

    def test_payload_fingerprint(self):
        result = self.run_wiring(wiring.preview_payload_fingerprint,
                                 {**BASE, "payload": "<Invoice/>"})
        self.assertEqual(len(result["payload_hash"]), 64)


if __name__ == "__main__":
    unittest.main()
