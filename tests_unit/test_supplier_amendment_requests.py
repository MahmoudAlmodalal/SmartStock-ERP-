import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import supplier_amendment_requests as requests
from smartstock.fixture_data import COMPANY_A, PRODUCT_A


class TestSupplierAmendmentRequests(unittest.TestCase):
    def setUp(self):
        self.order = "11111111-1111-4111-8111-111111111111"
        self.reference = "22222222-2222-4222-8222-222222222222"
        self.payload = {"company_id": COMPANY_A, "order_id": self.order, "product_id": PRODUCT_A,
                        "operation_reference": self.reference, "expected_currency": "EUR", "expected_open_units": 4,
                        "expected_unit_rate": "100.00", "proposed_unit_rate": "110.00", "expected_price_revision": 1,
                        "reason": " Supplier confirmation "}
        self.access = Row(company_id=COMPANY_A, actor="buyer@example.invalid", membership="Member A",
                          capabilities=("manage_catalog", "manage_invoices"))
        self.db = Mock()
        self.db.get_value.return_value = None
        self.db.exists.return_value = True
        self.db.get_values.return_value = [Row(name="line-1", quantity=10, agreed_unit_rate="100", price_revision=1)]
        self.doc = Mock(side_effect=lambda found: Row(insert=lambda **_: Row(name="proposal-1", **found)))
        self.audit = Mock()
        self.received = Mock(return_value={PRODUCT_A: 6})
        self.config = {requests.PROPOSAL_PROFILE: {COMPANY_A: True}}
        for shim in (patch.object(requests, "require_company_access", return_value=self.access),
                     patch.object(requests.frappe, "db", self.db, create=True), patch.object(requests.frappe, "conf", self.config, create=True),
                     patch.object(requests.frappe, "get_doc", self.doc, create=True), patch.object(requests, "_record_audit", self.audit),
                     patch.object(requests, "_received", self.received), patch.object(requests, "_price_agreement_currency", return_value="EUR"),
                     patch.object(requests, "_locked_order", return_value=Row(name=self.order, agreed_currency="EUR", status="partial"))):
            shim.start()
            self.addCleanup(shim.stop)

    def test_proposes_only_outstanding_units_and_never_updates_a_price_or_stock(self):
        result = requests.propose_outstanding_price(self.payload)
        self.assertEqual(result, {"proposal_id": "proposal-1", "order_id": self.order, "product_id": PRODUCT_A,
                                 "currency": "EUR", "open_units": 4, "current_unit_rate": "100",
                                 "proposed_unit_rate": "110", "price_revision": 1, "status": "pending"})
        self.assertEqual(self.doc.call_args.args[0]["doctype"], requests.PROPOSAL)
        self.assertEqual(self.doc.call_args.args[0]["proposed_by"], self.access.actor)
        self.assertEqual(self.doc.call_args.args[0]["reason"], "Supplier confirmation")
        self.received.assert_called_once_with(self.order, for_update=True)
        self.db.set_value.assert_not_called()
        self.db.commit.assert_not_called()
        self.audit.assert_called_once()

    def test_snapshot_is_scoped_read_only_and_returns_the_revision_the_maker_must_send(self):
        self.db.get_value.return_value = Row(name=self.order, status="partial", agreed_currency="EUR")
        self.assertEqual(requests.supplier_price_snapshot(COMPANY_A, self.order, PRODUCT_A), {
            "order_id": self.order, "product_id": PRODUCT_A, "currency": "EUR", "open_units": 4, "unit_rate": "100", "price_revision": 1,
        })
        self.assertEqual(self.db.get_value.call_args_list[0].args[1], {"name": self.order, "company": COMPANY_A})
        self.received.assert_called_once_with(self.order, for_update=False)
        self.doc.assert_not_called()
        self.audit.assert_not_called()

    def test_new_reference_cannot_create_a_second_pending_proposal_for_same_snapshot(self):
        self.db.get_value.side_effect = lambda doctype, filters, *_, **__: (
            "proposal-1" if doctype == requests.PROPOSAL and "order_line_id" in filters else None)
        with self.assertRaises(requests.AccessError) as failure:
            requests.propose_outstanding_price(self.payload)
        self.assertEqual(failure.exception.code, "supplier_price_proposal_exists")
        self.doc.assert_not_called()

    def test_another_received_unit_blocks_a_proposal_based_on_old_quantity(self):
        self.received.return_value = {PRODUCT_A: 7}
        with self.assertRaises(requests.AccessError) as problem:
            requests.propose_outstanding_price(self.payload)
        self.assertEqual(problem.exception.code, "stale_price_proposal")
        self.doc.assert_not_called()
        self.audit.assert_not_called()

    def test_same_price_at_a_different_revision_is_still_stale(self):
        self.db.get_values.return_value[0].price_revision = 2
        with self.assertRaises(requests.AccessError) as problem:
            requests.propose_outstanding_price(self.payload)
        self.assertEqual(problem.exception.code, "stale_price_proposal")
        self.doc.assert_not_called()

    def test_warehouse_staff_and_disabled_profile_cannot_start_a_proposal(self):
        self.config.clear()
        with self.assertRaises(requests.AccessError):
            requests.propose_outstanding_price(self.payload)
        self.config[requests.PROPOSAL_PROFILE] = {COMPANY_A: True}
        self.access.capabilities = ("view_catalog",)
        with self.assertRaises(requests.AccessError):
            requests.propose_outstanding_price(self.payload)
        self.doc.assert_not_called()

    def test_retry_uses_the_identical_pending_request_even_after_a_receipt_or_toggle_off(self):
        self.config.clear()
        self.received.return_value = {PRODUCT_A: 8}
        self.db.get_value.side_effect = lambda doctype, *_, **__: Row(name="proposal-1", supplier_order=self.order,
            product=PRODUCT_A, open_units=4, currency="EUR", old_unit_rate="100", new_unit_rate="110",
            reason="Supplier confirmation", proposed_by=self.access.actor, price_revision=1) if doctype == requests.PROPOSAL else None
        self.assertEqual(requests.propose_outstanding_price(self.payload)["proposal_id"], "proposal-1")
        with self.assertRaises(requests.AccessError) as problem:
            requests.propose_outstanding_price({**self.payload, "proposed_unit_rate": "111.00"})
        self.assertEqual(problem.exception.code, "idempotency_conflict")
        self.doc.assert_not_called()
        self.audit.assert_not_called()
