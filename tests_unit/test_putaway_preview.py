import unittest
from decimal import Decimal
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import putaway_preview as preview
from smartstock.access import AccessError


COMPANY = "a0000000-0000-4000-8000-000000000001"
KEY = "9c1b8f27-15bc-4844-aeb8-6116ab791dd4"
REVIEW = "d9734581-4834-4191-bf49-4333fb7c72b7"


class TestPutAwayPreview(unittest.TestCase):
    def setUp(self):
        self.access = Row(erpnext_company="Fixture Company A", company_id=COMPANY, warehouse_id="warehouse", actor="employee",
                          erpnext_warehouse="private-erpnext-parent", product=Row(product_id="product", erpnext_item="item", sku="SKU-1"))
        self.route = Row(access=self.access, incoming_hold="hold", shelf="shelf", location_id="location")
        self.local = Row(site="fixture-ci-a.smartstock.localhost")
        self.source = {"product": "product", "receipt": "native-receipt", "detail": "receipt-line", "supplier": "private-supplier",
                       "accepted_quantity": 4, "unit_rate": "10.00"}
        self.warehouse_name = "Assigned North Warehouse"
        self.item = Row(has_serial_no=0, has_batch_no=0)
        self.bins = {"hold": Row(actual_qty=7, reserved_stock=0), "shelf": Row(actual_qty=3, reserved_stock=1)}
        self.db = Mock()
        self.db.get_value.side_effect = self.read
        shims = [
            patch.object(preview.frappe, "in_test", True, create=True),
            patch.object(preview.frappe, "local", self.local, create=True),
            patch.object(preview.frappe, "conf", {preview.SOURCE_PROFILE: {COMPANY: {"warehouse": {KEY: self.source}}}}, create=True),
            patch.object(preview.frappe, "db", self.db, create=True),
            patch.object(preview.frappe, "get_all", return_value=[Row(location="location", operation_ref="move", quantity=2)], create=True),
            patch.object(preview, "resolve_putaway_route", return_value=self.route),
            patch.object(preview, "verified_native_receipt_lines", return_value=[
                Row(receipt="native-receipt", receipt_line_id="receipt-line", product_id="product", quantity=4),
            ]),
            patch.object(preview, "recover_registered_putaway", return_value=Row(quantity=2)),
        ]
        for shim in shims:
            shim.start()
            self.addCleanup(shim.stop)

    def read(self, kind, filters, _fields, **_kwargs):
        if kind == "Item":
            self.assertEqual((filters, _fields), ({"name": "item", "is_stock_item": 1}, ["has_serial_no", "has_batch_no"]))
            return self.item
        if kind == "Bin":
            return self.bins[filters["warehouse"]]
        if kind == "Warehouse":
            self.assertEqual(filters, {"name": "private-erpnext-parent", "company": "Fixture Company A",
                                       "disabled": 0, "is_group": 1})
            self.assertEqual(_fields, "warehouse_name")
            return self.warehouse_name
        self.assertEqual(filters, {"name": "location", "warehouse": "warehouse", "active": 1})
        return "A-01"

    def assert_only_item_policy_read(self):
        self.assertTrue(self.db.get_value.call_args_list)
        for args, kwargs in self.db.get_value.call_args_list:
            self.assertEqual(args, ("Item", {"name": "item", "is_stock_item": 1}, ["has_serial_no", "has_batch_no"]))
            self.assertEqual(kwargs, {"as_dict": True})

    def resolve(self, key=KEY):
        return preview.putaway_fixture_preview(COMPANY, "warehouse", "product", "location", source_key=key, review_key=REVIEW)

    def test_separates_receipt_remainder_from_physical_hold_and_redacts_native_evidence(self):
        result = self.resolve()
        self.assertEqual(result, {"companyId": COMPANY, "warehouseId": "warehouse", "locationId": "location",
                                  "productId": "product", "viewerKey": "employee", "receiptLineKey": KEY, "reviewKey": REVIEW,
                                  "heldQuantity": 7, "receiptRemaining": 2, "shelfAvailable": 2, "sku": "SKU-1",
                                  "shelfCode": "A-01", "warehouseName": "Assigned North Warehouse"})
        self.assertNotIn("private-erpnext-parent", repr(result))
        preview.verified_native_receipt_lines.assert_called_once_with(
            self.access, "native-receipt", "private-supplier", "hold",
            [preview.ExpectedReceiptLine("product", 4, Decimal("10.00"))],
        )
        self.db.set_value.assert_not_called()
        self.db.commit.assert_not_called()

    def test_private_source_choices_show_only_the_verified_selected_product_in_its_scope(self):
        config = preview.frappe.conf[preview.SOURCE_PROFILE][COMPANY]["warehouse"]
        config[REVIEW] = {**self.source, "product": "other", "detail": "sibling-child"}
        result = preview.list_putaway_fixture_sources(COMPANY, "warehouse", "product", "location")
        self.assertEqual(result, {"companyId": COMPANY, "warehouseId": "warehouse", "locationId": "location",
                                  "viewerKey": "employee", "choices": [
                                      {"receiptLineKey": KEY, "productId": "product", "sku": "SKU-1"},
                                  ]})
        self.assertNotIn("native-receipt", repr(result))
        self.assertNotIn("receipt-line", repr(result))
        self.assertNotIn("private-supplier", repr(result))
        preview.resolve_putaway_route.assert_called_once_with(COMPANY, "warehouse", "product", "location")
        preview.verified_native_receipt_lines.assert_called_once()
        self.assert_only_item_policy_read()
        self.db.set_value.assert_not_called()
        self.db.commit.assert_not_called()

    def test_source_choices_reject_duplicate_entries_for_one_native_line(self):
        config = preview.frappe.conf[preview.SOURCE_PROFILE][COMPANY]["warehouse"]
        config[REVIEW] = dict(self.source)
        with self.assertRaisesRegex(AccessError, "incoming receipt"):
            preview.list_putaway_fixture_sources(COMPANY, "warehouse", "product", "location")
        self.assert_only_item_policy_read()
        self.db.set_value.assert_not_called()

    def test_source_choices_recheck_warehouse_assignment_before_any_native_evidence_read(self):
        preview.resolve_putaway_route.side_effect = AccessError("permission_denied", 403, "Unassigned warehouse.")
        with self.assertRaises(AccessError) as blocked:
            preview.list_putaway_fixture_sources(COMPANY, "other-warehouse", "product", "location")
        self.assertEqual(blocked.exception.code, "permission_denied")
        preview.resolve_putaway_route.assert_called_once_with(COMPANY, "other-warehouse", "product", "location")
        preview.verified_native_receipt_lines.assert_not_called()
        self.db.get_value.assert_not_called()

    def test_source_choices_reject_noncanonical_or_oversized_server_manifest(self):
        config = preview.frappe.conf[preview.SOURCE_PROFILE][COMPANY]["warehouse"]
        config[KEY.upper()] = config.pop(KEY)
        with self.assertRaises(AccessError):
            preview.list_putaway_fixture_sources(COMPANY, "warehouse", "product", "location")
        config.update({str(idx): self.source for idx in range(preview.MAX_FIXTURE_SOURCES)})
        with self.assertRaises(AccessError):
            preview.list_putaway_fixture_sources(COMPANY, "warehouse", "product", "location")
        preview.verified_native_receipt_lines.assert_not_called()
        self.assert_only_item_policy_read()

    def test_source_choices_are_refused_outside_the_disposable_fixture(self):
        self.local.site = "production.invalid"
        with self.assertRaises(AccessError) as blocked:
            preview.list_putaway_fixture_sources(COMPANY, "warehouse", "product", "location")
        self.assertEqual(blocked.exception.code, "permission_denied")
        preview.resolve_putaway_route.assert_not_called()
        preview.verified_native_receipt_lines.assert_not_called()

    def test_operator_reads_require_explicit_disposable_site_opt_in_before_resolving_any_scope(self):
        cases = [
            ("production.example.com", COMPANY, 1, 1),
            ("fixture-ci-b.smartstock.localhost", COMPANY, 1, 1),
            ("fixture-ci-a.smartstock.localhost", REVIEW, 1, 1),
            ("fixture-ci-a.smartstock.localhost", COMPANY, 0, 1),
            ("fixture-ci-a.smartstock.localhost", COMPANY, 1, "1"),
            ("fixture-ci-a.smartstock.localhost", COMPANY, 1, None),
        ]
        for site, company, allow_tests, enabled in cases:
            self.local.site = site
            preview.frappe.conf.update({"allow_tests": allow_tests, preview.READ_API_FLAG: enabled})
            for read in (
                lambda: preview.list_putaway_operator_fixture_sources(company, "warehouse", "product", "location"),
                lambda: preview.putaway_operator_fixture_preview(company, "warehouse", "product", "location",
                                                                 source_key=KEY, review_key=REVIEW),
            ):
                with self.subTest(site=site, company=company, allowed=allow_tests, enabled=enabled), self.assertRaises(AccessError) as failure:
                    read()
                self.assertEqual(failure.exception.code, "permission_denied")
        preview.resolve_putaway_route.assert_not_called()
        self.db.get_value.assert_not_called()

    def test_opted_in_operator_reads_share_exact_scope_without_requiring_process_test_mode(self):
        preview.frappe.conf.update({"allow_tests": 1, preview.READ_API_FLAG: True})
        with patch.object(preview.frappe, "in_test", False):
            with self.assertRaises(AccessError):
                self.resolve()
            choices = preview.list_putaway_operator_fixture_sources(COMPANY, "warehouse", "product", "location")
            result = preview.putaway_operator_fixture_preview(COMPANY, "warehouse", "product", "location",
                                                               source_key=KEY, review_key=REVIEW)
        self.assertEqual(choices["choices"], [{"receiptLineKey": KEY, "productId": "product", "sku": "SKU-1"}])
        self.assertEqual((result["receiptLineKey"], result["receiptRemaining"], result["shelfAvailable"]), (KEY, 2, 2))
        # Source listing, current preview, then the previously recorded move's route.
        self.assertEqual(preview.resolve_putaway_route.call_count, 3)
        self.assertTrue(all(args == (COMPANY, "warehouse", "product", "location")
                            for args, _kwargs in preview.resolve_putaway_route.call_args_list))
        self.db.set_value.assert_not_called()
        self.db.commit.assert_not_called()

    def test_multi_product_preview_uses_only_the_selected_native_child_and_public_fields(self):
        self.source["manifest"] = [
            {"product": "other", "accepted_quantity": 3, "unit_rate": "18"},
            {"product": "product", "accepted_quantity": 4, "unit_rate": "10"},
        ]
        preview.verified_native_receipt_lines.return_value = [
            Row(receipt="native-receipt", receipt_line_id="other-child", product_id="other", quantity=3),
            Row(receipt="native-receipt", receipt_line_id="receipt-line", product_id="product", quantity=4),
        ]
        result = self.resolve()
        self.assertEqual((result["heldQuantity"], result["receiptRemaining"], result["shelfAvailable"]), (7, 2, 2))
        self.assertEqual(result["receiptLineKey"], KEY)
        self.assertNotIn("other", repr(result))
        self.assertNotIn("private-supplier", repr(result))
        preview.frappe.get_all.assert_called_once_with(
            preview.DOCTYPE, filters={"company": COMPANY, "source_receipt": "native-receipt", "source_detail": "receipt-line"},
            fields=["location", "operation_ref", "quantity"],
        )
        self.source["detail"] = "other-child"
        with self.assertRaisesRegex(AccessError, "incoming receipt"):
            self.resolve()
        self.assertEqual(preview.frappe.get_all.call_count, 1)
        self.db.set_value.assert_not_called()

    def test_manifest_must_include_the_selected_expected_line(self):
        for bad in (None, [], [{"product": "product", "accepted_quantity": 4, "unit_rate": "NaN"}],
                    [{"product": "product", "accepted_quantity": 2, "unit_rate": "10"}]):
            self.source["manifest"] = bad
            with self.subTest(manifest=bad), self.assertRaises(AccessError):
                self.resolve()
        preview.verified_native_receipt_lines.assert_not_called()
        self.assert_only_item_policy_read()

    def test_rejects_unknown_or_retargeted_source_before_any_ledger_reads(self):
        for key in (REVIEW, KEY):
            if key == KEY:
                self.source["product"] = "other"
            with self.subTest(key=key), self.assertRaises(AccessError):
                self.resolve(key)
        preview.verified_native_receipt_lines.assert_not_called()
        self.assert_only_item_policy_read()

    def test_tracked_stock_never_reaches_the_quantity_only_receipt_or_ledger_reader(self):
        preview.frappe.conf.update({"allow_tests": True, preview.READ_API_FLAG: True})
        for serial, batch in ((1, 0), (0, 1), (1, 1)):
            self.item = Row(has_serial_no=serial, has_batch_no=batch)
            for read in (
                lambda: preview.list_putaway_operator_fixture_sources(COMPANY, "warehouse", "product", "location"),
                lambda: preview.putaway_operator_fixture_preview(COMPANY, "warehouse", "product", "location",
                                                                 source_key=KEY, review_key=REVIEW),
            ):
                with self.subTest(serial=serial, batch=batch), self.assertRaises(AccessError) as blocked:
                    read()
                self.assertEqual((blocked.exception.code, blocked.exception.status), ("putaway_identity_review_required", 409))
        preview.verified_native_receipt_lines.assert_not_called()
        preview.frappe.get_all.assert_not_called()
        self.assert_only_item_policy_read()
        self.db.set_value.assert_not_called()
        self.db.commit.assert_not_called()

    def test_unknown_tracking_metadata_does_not_fall_back_to_ordinary_stock(self):
        for item in (None, Row(has_serial_no=None, has_batch_no=0), Row(has_serial_no=0, has_batch_no="0")):
            self.item = item
            with self.subTest(item=item), self.assertRaises(AccessError) as blocked:
                self.resolve()
            self.assertEqual(blocked.exception.code, "putaway_preview_unavailable")
        preview.verified_native_receipt_lines.assert_not_called()
        preview.frappe.get_all.assert_not_called()
        self.assert_only_item_policy_read()

    def test_rejects_unknown_history_or_invalid_native_bins(self):
        preview.recover_registered_putaway.return_value = None
        with self.assertRaises(AccessError):
            self.resolve()
        preview.recover_registered_putaway.return_value = Row(quantity=2)
        for values in ((-1, 0), (4, 1), (1.5, 0), ("NaN", 0)):
            self.bins["hold"] = Row(actual_qty=values[0], reserved_stock=values[1])
            with self.subTest(values=values), self.assertRaises(AccessError):
                self.resolve()

    def test_refuses_an_unlabelled_destination_without_exposing_native_identifiers(self):
        for missing in (None, "", "   "):
            self.warehouse_name = missing
            with self.subTest(missing=missing), self.assertRaises(AccessError) as blocked:
                self.resolve()
            self.assertEqual(blocked.exception.code, "putaway_preview_unavailable")
        self.db.set_value.assert_not_called()

    def test_refuses_nonfixture_before_even_resolving_employee_scope(self):
        self.local.site = "production.invalid"
        with self.assertRaises(AccessError) as blocked:
            self.resolve()
        self.assertEqual(blocked.exception.code, "permission_denied")
        preview.resolve_putaway_route.assert_not_called()


class TestTrackedReceivingFixtureCounts(unittest.TestCase):
    def setUp(self):
        self.company = Row(company_id=COMPANY, erpnext_company="Fixture Company A")
        self.source = {"hold": "private-hold", "order": "private-order", "line": "private-line",
                       "product": "private-product", "supplier": "private-supplier",
                       "physically_seen": 8, "verified": ["PRIVATE-SERIAL"]}
        self.reviews = {KEY: self.source}
        conf = {preview.TRACKED_COUNT_PROFILE: {COMPANY: {"warehouse-a": self.reviews}}}
        self.enterContext(patch.object(preview.frappe, "in_test", True, create=True))
        self.enterContext(patch.object(preview.frappe, "local", Row(site="fixture-ci-a.smartstock.localhost"), create=True))
        self.enterContext(patch.object(preview.frappe, "conf", conf, create=True))
        self.access = self.enterContext(patch.object(preview, "receiving_warehouse_scope",
                                                     return_value=(self.company, "warehouse-a", Row(active=1))))
        from smartstock.receipt_rules import SerialReceivingCounts

        self.read = self.enterContext(patch.object(preview, "review_native_tracked_purchase_line",
                                                   return_value=SerialReceivingCounts(3, 2, 1, 0)))

    def test_exact_server_observation_only_returns_counts(self):
        result = preview.tracked_receiving_fixture_counts(COMPANY, "warehouse-a", review_key=KEY)
        self.assertEqual(result, {"remaining_on_order": 3, "physically_missing": 2,
                                  "unidentified_on_hold": 1, "identified_unposted": 0})
        self.access.assert_called_once_with(COMPANY, "warehouse-a")
        scope, supplier, seen = self.read.call_args.args
        self.assertEqual((scope.purchase_order, scope.line, supplier), ("private-order", "private-line", "private-supplier"))
        self.assertEqual(seen, preview.TrackedDeliveryObservation(scope, 8, ("PRIVATE-SERIAL",)))

    def test_unknown_key_or_other_warehouse_never_reads_native_records(self):
        with self.assertRaises(AccessError) as unknown:
            preview.tracked_receiving_fixture_counts(COMPANY, "warehouse-a", review_key=REVIEW)
        self.assertEqual(unknown.exception.code, "putaway_preview_unavailable")
        self.access.return_value = self.company, "warehouse-b", Row(active=1)
        with self.assertRaises(AccessError):
            preview.tracked_receiving_fixture_counts(COMPANY, "warehouse-b", review_key=KEY)
        self.read.assert_not_called()

    def test_non_fixture_and_unassigned_actor_never_read_counts(self):
        with patch.object(preview.frappe, "in_test", False):
            with self.assertRaises(AccessError):
                preview.tracked_receiving_fixture_counts(COMPANY, "warehouse-a", review_key=KEY)
            self.access.assert_not_called()
        self.access.side_effect = AccessError("permission_denied", 403, "Not assigned")
        with self.assertRaises(AccessError) as denied:
            preview.tracked_receiving_fixture_counts(COMPANY, "warehouse-a", review_key=KEY)
        self.assertEqual(denied.exception.code, "permission_denied")
        self.read.assert_not_called()


    def test_http_counts_require_their_own_flag_and_a_disposable_site(self):
        counted = lambda: preview.tracked_receiving_operator_fixture_counts(COMPANY, "warehouse-a", review_key=KEY)
        with patch.dict(preview.frappe.conf, {"allow_tests": 1, preview.READ_API_FLAG: 1}):
            with self.assertRaises(AccessError):
                counted()
        with patch.dict(preview.frappe.conf, {"allow_tests": 1, preview.TRACKED_COUNT_READ_FLAG: "1"}):
            with self.assertRaises(AccessError):
                counted()
        with patch.dict(preview.frappe.conf, {preview.TRACKED_COUNT_READ_FLAG: 1}):
            with self.assertRaises(AccessError):
                counted()
        with patch.dict(preview.frappe.conf, {"allow_tests": 1, preview.TRACKED_COUNT_READ_FLAG: 1}):
            with patch.object(preview.frappe.local, "site", "shop.example.com"):
                with self.assertRaises(AccessError):
                    counted()
            self.access.assert_not_called()
            self.read.assert_not_called()
            with patch.object(preview.frappe, "in_test", False):
                self.assertEqual(counted(), {"remaining_on_order": 3, "physically_missing": 2,
                                             "unidentified_on_hold": 1, "identified_unposted": 0})
        self.read.assert_called_once()
