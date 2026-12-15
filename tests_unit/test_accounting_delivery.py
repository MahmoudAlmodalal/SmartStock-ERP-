"""Exercise the connector against an in-memory transfer and a synthetic destination."""

import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import conftest  # noqa: F401
import frappe


class AccountingDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(sys.modules, {
            "frappe.utils": SimpleNamespace(add_to_date=None, now_datetime=None),
            "smartstock.inventory_trace": SimpleNamespace(delivery_identities=None),
        }))
        import smartstock.accounting as connector

        self.connector = connector
        self.row = SimpleNamespace(status="pending", payload='{"invoice":"A"}', external_reference=None)
        self.destination = Mock(idempotent=False)
        self.enterContext(patch.object(connector, "_destination", return_value=self.destination))
        self.enterContext(patch.object(connector, "_locked", return_value=self.row))
        self.enterContext(patch.object(frappe, "log_error", create=True))
        db = self.enterContext(patch.object(frappe, "db", create=True))

        def update(table, key, field, value=None):
            self.assertEqual((table, key), (connector.TRANSFER, "transfer-A"))
            vars(self.row).update(field if isinstance(field, dict) else {field: value})

        db.set_value.side_effect = update

    def test_invalid_acknowledgement_cannot_confirm_or_trigger_unverified_resend(self):
        for value in (None, False, "", "   ", {}, "X" * 141):
            with self.subTest(value=value):
                self.row.status = "pending"
                self.destination.reset_mock()
                self.destination.return_value = value
                self.assertEqual(self.connector.deliver("transfer-A"), "needs_reconciliation")
                self.assertIsNone(self.row.external_reference)
                self.assertEqual(self.connector.deliver("transfer-A"), "skipped")
                self.destination.assert_called_once()

    def test_rejection_details_are_safe_and_cleared_on_uncertain_retry(self):
        for reason, expected in [("closed_period", "closed_period"), ("sensitive message", "destination_rejected")]:
            self.row.status = "pending"
            self.row.destination = "default"
            frappe.db.get_value.return_value = self.row
            self.destination.side_effect = [self.connector.DeliveryRejected(reason), TimeoutError()]
            self.assertEqual(self.connector.deliver("transfer-A"), "pending")
            self.assertEqual(self.connector.transfer_state("transfer-A")["last_failure_code"], expected)
            self.assertEqual(self.connector.deliver("transfer-A"), "needs_reconciliation")
            self.assertIsNone(self.row.last_failure_code)
            self.assertNotIn("last_failure_code", self.connector.transfer_state("transfer-A"))

    def test_rejected_mapping_then_corrected_retry(self):
        self.destination.side_effect = [self.connector.DeliveryRejected("missing_account_mapping"), " EXT-A "]
        self.assertEqual(self.connector.deliver("transfer-A"), "pending")
        self.assertEqual(self.row.last_failure_code, "missing_account_mapping")
        self.assertEqual(self.connector.deliver("transfer-A"), "confirmed")
        self.assertIsNone(self.row.last_failure_code)
        self.assertEqual(self.row.external_reference, "EXT-A")
        self.assertEqual(self.connector.deliver("transfer-A"), "skipped")
        self.assertEqual(self.destination.call_count, 2)
        self.assertEqual(self.destination.call_args_list[0], self.destination.call_args_list[1])

    def test_timeout_after_posting_requires_finance_to_link_prior_result(self):
        self.destination.side_effect = TimeoutError()
        self.assertEqual(self.connector.deliver("transfer-A"), "needs_reconciliation")
        self.assertEqual(self.connector.deliver("transfer-A"), "skipped")
        access = SimpleNamespace(company_id="a0000000-0000-4000-8000-000000000001", actor="finance")
        with (
            patch.object(self.connector, "_finance", return_value=access),
            patch.object(self.connector, "_record_audit") as audit,
            patch.object(frappe, "conf", {}, create=True),
            patch.object(frappe, "get_all", return_value=["transfer-A"], create=True),
        ):
            self.row.destination = "test"
            frappe.db.get_value.side_effect = lambda table, key, field, **kw: self.row if kw else self.row.status
            result = self.connector.retry_transfer({
                "company_id": access.company_id, "invoice": "A", "operation_reference": "check-A",
                "earlier_posting": "posted", "external_reference": "EXT-A",
            })
            self.assertEqual((result["status"], result["external_reference"]), ("confirmed", "EXT-A"))
            audit.assert_called_once()
        self.destination.assert_called_once()
