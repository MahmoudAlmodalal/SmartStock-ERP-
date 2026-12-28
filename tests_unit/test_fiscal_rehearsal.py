"""SS-14 local provider and transaction journal, synthetic evidence only."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from smartstock.fiscal_policy import FiscalError, TaxLine, require_receipt_evidence
from smartstock.fiscal_rehearsal import FiscalRehearsal, LocalTSE

LINES = (TaxLine(1900, 10000, 1900), TaxLine(700, 10000, 700))


class RegisterTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.register = self.open()

    def open(self, company="retail", register="A", **options):
        return FiscalRehearsal(
            self.path / "journal.db",
            LocalTSE(self.path / "provider.db", **options),
            company=company,
            register=register,
            actor="staff-1",
        )

    def test_fiscal_receipt_is_durable_bound_to_register_and_replay_safe(self):
        sale = self.register.start("sale-1", LINES)
        with self.assertRaisesRegex(FiscalError, "evidence_missing"):
            require_receipt_evidence(sale)
        completed = self.register.finish("sale-1")
        self.assertEqual(
            ("test", "completed", 22600), (completed.mode, completed.status, completed.total_cents)
        )
        self.assertTrue(require_receipt_evidence(completed).startswith("SYNTHETIC-"))
        self.assertEqual(completed, self.open().finish("sale-1"))
        self.assertEqual(completed, self.open().start("sale-1", LINES))
        with self.assertRaisesRegex(FiscalError, "conflict"):
            self.register.start("sale-1", LINES[:1])
        for register in (self.open("other"), self.open(register="B")):
            with self.assertRaisesRegex(FiscalError, "not_found"):
                register.read("sale-1")

    def test_lost_acknowledgement_quarantines_when_offline_then_adopts_original(self):
        client = self.open(lose_ack=True)
        client.start("sale-1", LINES)
        self.assertEqual("uncertain", client.finish("sale-1").status)
        with self.assertRaisesRegex(FiscalError, "recovery_required"):
            self.open().finish("sale-1")
        held = self.open(offline=True).recover("sale-1")
        self.assertEqual("quarantined", held.status)
        self.assertEqual("quarantined", self.open().read("sale-1").status)
        recovered = self.open().recover("sale-1")
        self.assertEqual(("completed", 1), (recovered.status, recovered.attempts))
        self.assertEqual(recovered, self.open().finish("sale-1"))

    def test_outage_requires_confirmed_absence_before_retry(self):
        client = self.open(offline=True)
        client.start("sale-2", LINES)
        self.assertEqual("uncertain", client.finish("sale-2").status)
        ready = self.register.recover("sale-2")
        self.assertEqual(("pending", 2), (ready.status, ready.attempts))
        self.assertEqual(2, self.register.finish("sale-2").attempts)

    def test_returns_reserve_by_rate_before_completion_and_cancellations_replay(self):
        self.register.start("sale", LINES)
        with self.assertRaisesRegex(FiscalError, "original_sale_not_completed"):
            self.register.cancel("void", "sale")
        self.register.finish("sale")
        self.register.refund("refund-1", "sale", LINES[:1])
        with self.assertRaisesRegex(FiscalError, "exceeds_original"):
            self.register.refund("refund-2", "sale", LINES[:1])
        with self.assertRaisesRegex(FiscalError, "exceeds_original"):
            self.register.cancel("void", "sale")
        returned = self.register.finish("refund-1")
        self.assertEqual(("returned", -11900), (returned.status, returned.total_cents))
        self.register.start("sale-2", LINES)
        self.register.finish("sale-2")
        self.register.cancel("void", "sale-2")
        cancelled = self.register.finish("void")
        self.assertEqual(("cancelled", -22600), (cancelled.status, cancelled.total_cents))
        self.assertEqual(cancelled, self.open().cancel("void", "sale-2"))

    def test_register_export_reconciles_each_original_against_provider_and_erp(self):
        from datetime import date

        self.register.start("S", LINES)
        self.register.finish("S")
        self.register.refund("R", "S", LINES[:1])
        totals = {"S": 22600, "R": -11900}
        period = {"period_start": date(2020, 1, 1), "period_end": date(2100, 1, 1)}
        with self.assertRaisesRegex(FiscalError, "unresolved"):
            self.register.export("X", erp_totals=totals, **period)
        self.register.finish("R")
        with self.assertRaisesRegex(FiscalError, "erp_mismatch"):
            self.register.export("X", erp_totals={"S": 22601, "R": -11901}, **period)
        export = self.register.export("X", erp_totals=totals, **period)
        self.assertEqual(10700, export.manifest.total_cents)
        self.assertEqual(export.payload, self.open().archived_export("X"))
        self.assertIn(b"SYNTHETIC", export.payload)
        self.assertTrue(export.verify(export.payload))
        with self.assertRaisesRegex(FiscalError, "file_changed"):
            export.verify(export.payload + b" ")
        with self.assertRaisesRegex(FiscalError, "duplicate_export"):
            self.register.export("X", erp_totals=totals, **period)

    def test_recovery_refuses_an_empty_replacement_provider_after_lost_ack(self):
        client = self.open(lose_ack=True)
        client.start("sale", LINES)
        client.finish("sale")
        (self.path / "provider.db").rename(self.path / "old.db")
        with self.assertRaisesRegex(FiscalError, "provider_changed"):
            self.open().recover("sale")
