import unittest
from decimal import Decimal
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import supplier_purchase_receipt_evidence as evidence


class TestProspectiveNativeSupplierReceiptEvidence(unittest.TestCase):
    def setUp(self):
        self.access = Row(company_id="smartstock-a", erpnext_company="Native A")
        self.header = Row(supplier="vendor", currency="EUR", docstatus=1, is_return=0, conversion_rate=1)
        self.item = Row(has_serial_no=0, has_batch_no=0)
        self.row = Row(name="receipt-line", item_code="ITEM-A", warehouse="A-01", qty=2, received_qty=2, stock_qty=2, rejected_qty=0,
                       conversion_factor=1, base_net_rate="10.0000")
        self.db = Mock()
        self.expected = [evidence.ExpectedReceiptLine("product-a", 2, Decimal("10.00"))]
        self.db.get_value.side_effect = lambda kind, *_, **__: {
            "Company": "EUR", "Purchase Receipt": self.header, "SmartStock Company Product": "ITEM-A", "Item": self.item,
        }[kind]
        self.db.exists.return_value = True
        self.db.get_values.return_value = [self.row]
        shim = patch.object(evidence.frappe, "db", self.db, create=True)
        shim.start()
        self.addCleanup(shim.stop)
        self.movement = Row(voucher_detail_no="receipt-line", company="Native A", warehouse="A-01", item_code="ITEM-A",
                            actual_qty=2)
        ledger = patch.object(evidence.frappe, "get_all", return_value=[self.movement], create=True)
        self.ledger = ledger.start()
        self.addCleanup(ledger.stop)

    def read(self):
        return evidence.verified_native_receipt_lines(self.access, "receipt-1", "vendor", "A-01", self.expected)

    def test_the_result_names_the_original_child_and_not_a_new_stock_movement(self):
        self.assertEqual(self.read(), (evidence.NativeReceiptLine("receipt-1", "receipt-line", "product-a", 2, Decimal(10)),))
        self.assertEqual(self.db.get_value.call_args_list[1].args[1], {"name": "receipt-1", "company": "Native A"})
        self.db.set_value.assert_not_called()
        self.db.commit.assert_not_called()

    def test_wrong_shelf_converted_units_rejections_or_changed_rate_do_not_qualify(self):
        for key, value in (("warehouse", "wrong shelf"), ("stock_qty", 1), ("rejected_qty", 1), ("conversion_factor", 2),
                           ("base_net_rate", "10.01"), ("name", "")):
            self.db.get_values.return_value = [Row(**{**vars(self.row), key: value})]
            with self.subTest(key=key), self.assertRaises(evidence.AccessError) as refused:
                self.read()
            self.assertEqual(refused.exception.code, "native_receipt_evidence_unverified")

    def test_received_total_must_match_even_when_no_rejections_are_recorded(self):
        for total in (3, 1, None, "NaN"):
            with self.subTest(total=total):
                self.db.get_values.return_value = [Row(**{**vars(self.row), "received_qty": total})]
                with self.assertRaises(evidence.AccessError) as refused:
                    self.read()
                self.assertEqual(refused.exception.code, "native_receipt_evidence_unverified")
        self.db.set_value.assert_not_called()
        self.db.commit.assert_not_called()

    def test_submitted_document_cannot_substitute_for_exact_active_ledger_movement(self):
        self.read()
        self.ledger.assert_called_once_with(
            "Stock Ledger Entry", {"voucher_type": "Purchase Receipt", "voucher_no": "receipt-1", "is_cancelled": 0},
            ["voucher_detail_no", "company", "warehouse", "item_code", "actual_qty"],
        )
        for altered in ([], [self.movement, self.movement]):
            with self.subTest(ledger=altered):
                self.ledger.return_value = altered
                with self.assertRaises(evidence.AccessError):
                    self.read()
        for key, value in (("voucher_detail_no", "other-child"), ("company", "Native B"), ("warehouse", "B-03"),
                           ("item_code", "OTHER"), ("actual_qty", -2), ("actual_qty", 1), ("actual_qty", "NaN")):
            self.ledger.return_value = [Row(**{**vars(self.movement), key: value})]
            with self.subTest(key=key, value=value):
                with self.assertRaises(evidence.AccessError) as refused:
                    self.read()
                self.assertEqual(refused.exception.code, "native_receipt_evidence_unverified")

    def test_partial_native_line_coverage_cannot_substitute_for_exact_items(self):
        for source in ([], [self.row, self.row]):
            self.db.get_values.return_value = source
            with self.assertRaises(evidence.AccessError):
                self.read()
        self.db.get_values.return_value = [self.row]
        self.item.has_serial_no = 1
        with self.assertRaises(evidence.AccessError):
            self.read()


class TestTrackedHeldSerialCardRead(unittest.TestCase):
    def setUp(self):
        from smartstock.tracked_putaway_match import Identity, ReceiptIdentityEvidence, ReceiptLine

        self.first = Identity("SER-01", "LOT-1", 1)
        self.second = Identity("SER-02", "LOT-1", 1)
        self.scope = ReceiptLine("smart-a", "zone-a", "native-hold", "receipt", "receipt-child", "product-a")
        self.receipt = ReceiptIdentityEvidence(self.scope, "serial_batch", (self.first, self.second))
        self.db = Mock()
        self.db.get_value.side_effect = lambda kind, *_, **__: {
            "SmartStock Company": "Native A", "SmartStock Company Product": "ITEM-A",
            "SmartStock Warehouse": "Native group",
        }[kind]
        self.db.exists.side_effect = lambda kind, *_: kind == "Warehouse"
        self.card = Row(name=self.second.serial, company="Native A", item_code="ITEM-A", warehouse="native-hold",
                        status="Active", batch_no=evidence.batch_name("ITEM-A", self.second.lot))
        self.cards = Mock(return_value=[self.card])
        self.enterContext(patch.object(evidence.frappe, "db", self.db, create=True))
        self.enterContext(patch.object(evidence.frappe, "get_all", self.cards, create=True))

    def test_current_read_only_returns_serials_still_at_the_exact_unmapped_hold(self):
        self.assertEqual(evidence.read_current_native_receipt_serials(self.receipt).rows, (self.second,))
        self.cards.assert_called_once_with(
            "Serial No", {"name": ["in", ["SER-01", "SER-02"]], "company": "Native A", "item_code": "ITEM-A",
                          "warehouse": "native-hold", "status": "Active"},
            ["name", "company", "item_code", "warehouse", "status", "batch_no"],
        )
        self.db.set_value.assert_not_called()
        self.db.commit.assert_not_called()

    def test_empty_is_not_replaced_by_a_receipt_or_batch_quantity(self):
        self.cards.return_value = []
        self.assertEqual(evidence.read_current_native_receipt_serials(self.receipt).rows, ())

    def test_mapped_or_wrong_parent_hold_is_refused_before_reading_serials(self):
        for exists in (lambda *_: False, lambda *_: True):
            self.db.exists.side_effect = exists
            with self.assertRaises(evidence.IdentityReviewRequired):
                evidence.read_current_native_receipt_serials(self.receipt)
        self.cards.assert_not_called()

    def test_refuses_duplicate_or_conflicting_card_including_exact_native_batch_mismatch(self):
        for key, value in (("name", "SER-03"), ("company", "Other Co"), ("warehouse", "Quarantine"),
                           ("item_code", "OTHER"), ("batch_no", "LOT-1"), ("status", "Inactive")):
            self.cards.return_value = [Row(**{**vars(self.card), key: value})]
            with self.subTest(key=key), self.assertRaises(evidence.IdentityReviewRequired):
                evidence.read_current_native_receipt_serials(self.receipt)
        self.cards.return_value = [self.card, self.card]
        with self.assertRaises(evidence.IdentityReviewRequired):
            evidence.read_current_native_receipt_serials(self.receipt)


class TestOriginalNativeTrackedReceipt(unittest.TestCase):
    def setUp(self):
        TestTrackedHeldSerialCardRead.setUp(self)
        lookup = self.db.get_value.side_effect
        self.line = Row(qty=1, received_qty=1, stock_qty=1, rejected_qty=0, conversion_factor=1,
                        serial_and_batch_bundle="correct-bundle", uom="Nos", stock_uom="Nos")
        self.db.get_value.side_effect = lambda kind, *a, **kw: {
            "Item": lambda: Row(has_serial_no=1, has_batch_no=1, stock_uom="Nos"),
            "Purchase Receipt Item": lambda: self.line,
        }.get(kind, lambda: lookup(kind, *a, **kw))()
        self.reciprocal = True
        self.db.exists.side_effect = lambda kind, *_: kind in ("Warehouse", "Purchase Receipt") or (
            kind == "Serial and Batch Bundle" and self.reciprocal
        )
        self.legs = [Row(warehouse="native-hold", actual_qty=1, serial_and_batch_bundle="correct-bundle")]
        entry = Row(serial_no=self.second.serial, batch_no=self.card.batch_no, qty=1)
        self.responses = {"Serial No": [self.card], "Stock Ledger Entry": self.legs, "Serial and Batch Entry": [entry]}
        self.cards.side_effect = lambda kind, *_a, **_kw: self.responses[kind]

    def test_historical_identity_comes_from_the_child_and_ledger_bundle(self):
        record = evidence.read_original_native_receipt_serials(self.scope, "vendor")
        self.assertEqual(record.rows, (self.second,))
        self.assertEqual(record.scope, self.scope)
        self.db.set_value.assert_not_called()
        self.db.commit.assert_not_called()

    def test_disagreed_child_bundle_or_cancelled_bundle_does_not_supply_proof(self):
        self.legs[0].serial_and_batch_bundle = "other-receipt-bundle"
        with self.assertRaises(evidence.IdentityReviewRequired):
            evidence.read_original_native_receipt_serials(self.scope, "vendor")
        self.legs[0].serial_and_batch_bundle = "correct-bundle"
        self.reciprocal = False
        with self.assertRaises(evidence.IdentityReviewRequired):
            evidence.read_original_native_receipt_serials(self.scope, "vendor")

    def test_unaccepted_or_ambiguous_receipt_item_does_not_supply_proof(self):
        for field, value in (("conversion_factor", 2), ("rejected_qty", 1), ("stock_qty", "NaN"),
                             ("qty", 2), ("serial_and_batch_bundle", None), ("uom", "Carton"), ("stock_uom", "Pack")):
            with self.subTest(field=field):
                with patch.object(self.line, field, value), self.assertRaises(evidence.IdentityReviewRequired):
                    evidence.read_original_native_receipt_serials(self.scope, "vendor")

    def test_combined_review_uses_fresh_current_evidence_and_no_writes(self):
        self.assertEqual(evidence.review_native_incoming_serial_scan(self.scope, "vendor", (self.second,)), 1)
        self.responses["Serial No"] = []
        with self.assertRaises(evidence.IdentityReviewRequired):
            evidence.review_native_incoming_serial_scan(self.scope, "vendor", (self.second,))
        self.db.set_value.assert_not_called()
        self.db.commit.assert_not_called()

    def test_unrelated_scan_does_not_query_the_current_serial_cards(self):
        with self.assertRaises(evidence.IdentityReviewRequired):
            evidence.review_native_incoming_serial_scan(self.scope, "vendor", (self.first,))
        self.assertNotIn("Serial No", [call.args[0] for call in self.cards.call_args_list])


class TestPostedOrderSerialEvidence(unittest.TestCase):
    def setUp(self):
        self.scope = evidence.TrackedPurchaseOrderLine("company", "warehouse", "bench", "PO-01", "PO-ITEM", "product")
        self.db = Mock()
        self.db.exists.return_value = True
        self.order = Row(qty=10, received_qty=2, conversion_factor=1, uom="Nos", stock_uom="Nos")
        self.tracking = Row(has_serial_no=1, has_batch_no=0, stock_uom="Nos")
        self.db.get_value.side_effect = lambda kind, *_a, **_kw: {
            "Item": self.tracking,
            "Purchase Order Item": self.order,
        }[kind]
        self.cards = Mock(return_value=[Row(parent="PR-1", name="PR-ITEM-1", item_code="sku", warehouse="bench"),
                                        Row(parent="PR-2", name="PR-ITEM-2", item_code="sku", warehouse="bench")])
        self.original = Mock(side_effect=[Row(rows=(evidence.Identity("SSD-01", None, 1),)),
                                         Row(rows=(evidence.Identity("SSD-02", None, 1),))])
        self.enterContext(patch.object(evidence, "_native_serial_scope", return_value=("native co", "sku", "bench")))
        self.enterContext(patch.object(evidence, "read_original_native_receipt_serials", self.original))
        self.enterContext(patch.object(evidence.frappe, "db", self.db, create=True))
        self.enterContext(patch.object(evidence.frappe, "get_all", self.cards, create=True))

    def test_exact_purchase_order_child_scopes_receipts_and_not_other_serial_cards(self):
        self.assertEqual(evidence.read_posted_native_order_serials(self.scope, "vendor"), (10, ("SSD-01", "SSD-02")))
        self.assertEqual(self.cards.call_args.args[1]["purchase_order"], "PO-01")
        self.assertEqual(self.cards.call_args.args[1]["purchase_order_item"], "PO-ITEM")
        self.assertEqual([(c.args[0].receipt, c.args[0].line, c.args[1]) for c in self.original.call_args_list],
                         [("PR-1", "PR-ITEM-1", "vendor"), ("PR-2", "PR-ITEM-2", "vendor")])
        self.db.set_value.assert_not_called()

    def test_duplicate_serial_across_receipts_and_unexplained_order_total_are_refused(self):
        self.original.side_effect = None
        self.original.return_value = Row(rows=(evidence.Identity("SSD-01", None, 1),))
        with self.assertRaises(evidence.IdentityReviewRequired):
            evidence.read_posted_native_order_serials(self.scope, "vendor")
        self.cards.return_value = self.cards.return_value[:1]
        with self.assertRaises(evidence.IdentityReviewRequired):
            evidence.read_posted_native_order_serials(self.scope, "vendor")

    def test_unsupported_child_fails_before_looking_up_any_serials(self):
        for field, value in (("conversion_factor", 20), ("uom", "Carton"), ("stock_uom", "Pack")):
            with self.subTest(field=field), patch.object(self.order, field, value):
                with self.assertRaises(evidence.IdentityReviewRequired):
                    evidence.read_posted_native_order_serials(self.scope, "vendor")
        self.cards.assert_not_called()

    def test_an_empty_order_line_still_requires_actual_serial_tracking(self):
        self.order.received_qty = 0
        self.cards.return_value = []
        for unsupported in (None, Row(has_serial_no=0, has_batch_no=0), Row(has_serial_no=0, has_batch_no=1)):
            with self.subTest(tracking=unsupported), patch.object(self, "tracking", unsupported):
                with self.assertRaises(evidence.IdentityReviewRequired):
                    evidence.read_posted_native_order_serials(self.scope, "vendor")
        self.cards.assert_not_called()
        self.original.assert_not_called()
        self.assertEqual(evidence.read_posted_native_order_serials(self.scope, "vendor"), (10, ()))
        self.db.set_value.assert_not_called()


    def test_physical_observation_from_another_order_or_line_never_reads_receipts(self):
        for order, child in (("PO-02", self.scope.line), (self.scope.purchase_order, "PO-ITEM-02")):
            with self.subTest(order=order, child=child):
                other = evidence.TrackedPurchaseOrderLine("company", "warehouse", "bench", order, child, "product")
                observation = evidence.TrackedDeliveryObservation(other, 2, ("SSD-01", "SSD-02"))
                with self.assertRaises(evidence.IdentityReviewRequired):
                    evidence.review_native_tracked_purchase_line(self.scope, "vendor", observation)
        self.db.get_value.assert_not_called()
        self.cards.assert_not_called()
        self.original.assert_not_called()

    def test_physical_reconciliation_on_exact_order_does_not_write(self):
        observation = evidence.TrackedDeliveryObservation(self.scope, 3, ("SSD-01", "SSD-02"))
        self.assertEqual(evidence.review_native_tracked_purchase_line(self.scope, "vendor", observation),
                         evidence.SerialReceivingCounts(8, 7, 1, 0))
        self.db.set_value.assert_not_called()
        self.db.commit.assert_not_called()


    def test_receiving_assignment_is_checked_before_reading_observation_evidence(self):
        observation = evidence.TrackedDeliveryObservation(self.scope, 3, ("SSD-01", "SSD-02"))
        denied = evidence.AccessError("permission_denied", 403, "Not assigned.")
        with patch.object(evidence, "receiving_warehouse_scope", side_effect=denied) as assignment:
            with self.assertRaises(evidence.AccessError):
                evidence.review_assigned_tracked_purchase_line(self.scope, "vendor", observation)
        assignment.assert_called_once_with("company", "warehouse")
        with patch.object(evidence, "receiving_warehouse_scope", return_value=(None, "warehouse", Row(active=0))):
            with self.assertRaises(evidence.IdentityReviewRequired):
                evidence.review_assigned_tracked_purchase_line(self.scope, "vendor", observation)
        self.db.get_value.assert_not_called()
        self.cards.assert_not_called()
        self.original.assert_not_called()

    def test_assigned_receiver_uses_exact_observation_and_leaves_stock_unchanged(self):
        observation = evidence.TrackedDeliveryObservation(self.scope, 3, ("SSD-01", "SSD-02"))
        with patch.object(evidence, "receiving_warehouse_scope", return_value=(None, "warehouse", Row(active=1))):
            self.assertEqual(evidence.review_assigned_tracked_purchase_line(self.scope, "vendor", observation),
                             evidence.SerialReceivingCounts(8, 7, 1, 0))
        self.db.set_value.assert_not_called()
        self.db.commit.assert_not_called()
