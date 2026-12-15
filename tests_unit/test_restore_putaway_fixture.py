"""Verify that snapshot queries use the Frappe v16 named-filter contract."""

from types import SimpleNamespace as Row
import unittest
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import restore_putaway_fixture as fixture


class TestRestorePutawayFixture(unittest.TestCase):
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
