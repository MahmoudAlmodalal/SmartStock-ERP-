"""Verify that snapshot queries use the Frappe v16 named-filter contract."""

from types import SimpleNamespace as Row
import unittest
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import restore_putaway_fixture as fixture


class TestRestorePutawayFixture(unittest.TestCase):
    def test_race_snapshot_only_applies_to_the_exact_source_and_restore(self):
        local = Row(site="fixture-ci-a.smartstock.localhost")
        read = Mock()
        with patch.object(fixture.frappe, "local", local, create=True), patch.object(fixture, "putaway_snapshot", read):
            for name in ("fixture-ci-a.smartstock.localhost", "production.invalid", "restore-another-race-1.smartstock.localhost"):
                local.site = name
                self.assertIsNone(fixture.putaway_race_snapshot())
        read.assert_not_called()

    def test_race_snapshot_validates_the_exact_winning_native_voucher(self):
        original = Row(operation_key=fixture.operation_key(fixture.COMPANY_A, fixture.REF), stock_entry="old",
                       source_receipt="receipt-a", source_detail="detail-a", incoming_hold="hold")
        winner = Row(operation_key="winner-key", operation_ref="winner-ref", stock_entry="transfer", stock_entry_detail="line",
                     source_receipt="receipt-a", source_detail="detail-a", incoming_hold="hold",
                     location=fixture.LOCATION_A1_A01, quantity=2)
        local = Row(site=fixture.RACE_SOURCE)
        access = Row(erpnext_company="Fixture Company A")
        with patch.object(fixture.frappe, "local", local, create=True), patch.object(
            fixture, "putaway_snapshot", return_value={"count": 1}
        ), patch.object(fixture, "_fixture_scope", return_value=(access, "shelf", "Nos")), patch.object(
            fixture.frappe, "get_all", return_value=[original, winner], create=True
        ) as query, patch.object(fixture, "recover_registered_putaway", return_value=Row(voucher="transfer", child="line")) as read, patch.object(
            fixture, "fingerprint_rows", return_value={"count": 1, "sha256": "winner-hash"}
        ):
            initial = fixture.putaway_race_snapshot()
            self.assertEqual(initial["winner"]["sha256"], "winner-hash")
            read.assert_called_once_with(fixture.PutAwayRoute(access, "hold", fixture.LOCATION_A1_A01, "shelf"),
                                         "winner-ref", "receipt-a", "detail-a", 2)
            self.assertEqual(query.call_args.kwargs["filters"], {"company": fixture.COMPANY_A})
            local.site = "restore-putaway-race-ci-abc123.smartstock.localhost"
            self.assertEqual(fixture.putaway_race_snapshot(), initial)
            winner.source_detail = "another-receipt-line"
            with self.assertRaisesRegex(ValueError, "original receipt"):
                fixture.putaway_race_snapshot()
            winner.source_detail = "detail-a"
            read.return_value = Row(voucher="transfer", child="different-line")
            with self.assertRaisesRegex(ValueError, "does not match its native movement"):
                fixture.putaway_race_snapshot()
            query.return_value.append(winner)
            with self.assertRaisesRegex(ValueError, "exactly one race winner"):
                fixture.putaway_race_snapshot()

    def test_query_passes_filters_as_keywords_on_both_disposable_sites(self):
        access = Row(erpnext_company="Fixture Company A", erpnext_warehouse="group",
                     product=Row(erpnext_item="item"))
        local = Row(site="")
        saved = {"company": fixture.COMPANY_A, "name": "fixture-record", "actor": fixture.SINGLE_RECEIVER}
        with patch.object(fixture, "_fixture_scope", return_value=(access, "shelf", "Nos")), patch.object(
            fixture.frappe, "local", local, create=True
        ):
            # Mirror Frappe v16's query signature: a positional argument after
            # doctype occupies 'fields', so filters cannot be given positionally.
            def get_all(doctype, fields=None, *, filters):
                self.assertEqual(doctype, fixture.DOCTYPE)
                self.assertEqual(filters, {"company": fixture.COMPANY_A,
                                           "operation_key": fixture.operation_key(fixture.COMPANY_A, fixture.REF)})
                self.assertIn("actor", fields)
                self.assertIn("stock_entry", fields)
                return [Row(**saved, incoming_hold="hold", source_receipt="receipt",
                            source_detail="receipt-line", stock_entry="transfer")]

            db = Mock()
            db.exists.return_value = False
            db.get_value.side_effect = ["group", "supplier", 2, "group", "supplier", 2]
            with patch.object(fixture.frappe, "db", db, create=True), patch.object(
                fixture.frappe, "get_all", get_all, create=True
            ), patch.object(fixture, "verified_native_receipt_lines", return_value=[Row(receipt_line_id="receipt-line")]), patch.object(
                fixture, "recover_registered_putaway", return_value=Row(voucher="transfer")
            ), patch.object(fixture, "fingerprint_rows", return_value={"count": 1, "sha256": "synthetic"}):
                for site in ("fixture-ci-a.smartstock.localhost", "restore-ci-abc.smartstock.localhost"):
                    local.site = site
                    self.assertEqual(fixture.putaway_snapshot()["count"], 1)
                local.site = "production.example.invalid"
                with self.assertRaisesRegex(ValueError, "disposable"):
                    fixture.putaway_snapshot()
