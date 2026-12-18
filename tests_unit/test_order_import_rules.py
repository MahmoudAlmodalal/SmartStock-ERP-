import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import conftest  # noqa: F401

from smartstock import order_import_rules as rules
from smartstock import orders
from smartstock.access import AccessError

HEADER = "order-id\torder-item-id\tpurchase-date\tsku\tquantity-purchased\tbuyer-name"


class TestImportModeValidation(unittest.TestCase):
    def test_header_only_files_are_refused_before_looking_up_the_company(self):
        payload = {
            "company_id": "0c1b32d8-e466-454c-ad2b-a31f448d0ced", "seller_account": "Fixture Seller", "marketplace": "DE",
        }
        with patch.object(orders, "_manager", side_effect=AssertionError("empty file reached company lookup")):
            for mode in ("0", "1"):
                for blank_rows in ("", "\n,,,,\n"):
                    with self.subTest(mode=mode, blank_rows=blank_rows):
                        with self.assertRaises(AccessError) as error:
                            orders.import_orders({**payload, "dry_run": mode, "file_text": ",".join(rules.REQUIRED) + blank_rows})
                        self.assertEqual(error.exception.code, "import_empty_rows")

    def test_unknown_modes_are_rejected_before_opening_the_company_for_import(self):
        payload = {
            "company_id": "0c1b32d8-e466-454c-ad2b-a31f448d0ced",
            "seller_account": "Fixture Seller",
            "marketplace": "DE",
            "file_text": "order-id,order-item-id,purchase-date,sku,quantity-purchased\n9,1,2026-12-01,A,3",
        }
        with patch.object(orders, "_manager", side_effect=AssertionError("invalid mode reached import")):
            for mode in ("preview", "", "2", -1, 1.0, None, ["1"]):
                with self.subTest(mode=mode):
                    with self.assertRaises(AccessError) as caught:
                        orders.import_orders({**payload, "dry_run": mode})
                    self.assertEqual(caught.exception.code, "validation_error")
                    self.assertIn("dry_run", caught.exception.fields)


class TestImportCompanyLock(unittest.TestCase):
    def test_order_preview_does_not_take_the_company_write_lock(self):
        company = "0c1b32d8-e466-454c-ad2b-a31f448d0ced"
        file = ",".join(rules.REQUIRED) + "\nFIXTURE-9,i1,2026-12-01,RAM-001,1"
        payload = {"company_id": company, "seller_account": "Fixture Seller", "marketplace": "DE", "file_text": file}
        for mode in ("1", "0"):
            with self.subTest(dry_run=mode):
                database = Mock()
                database.get_value.side_effect = lambda _doctype, _key, field, **_opts: 5 if field == "max_line_quantity" else None
                database.exists.return_value = False
                available = SimpleNamespace(name="p1", sku="RAM-001", active=True)
                with (
                    patch.object(orders, "_manager", return_value=SimpleNamespace(company_id=company, actor="fixture")),
                    patch.object(orders.frappe, "db", database, create=True),
                    patch.object(orders.frappe, "get_all", side_effect=[[available], []], create=True),
                    patch.object(orders.frappe, "get_doc", create=True) as new_document,
                    patch.object(orders, "_record_audit") as audit,
                ):
                    result = orders.import_orders({**payload, "dry_run": mode})
                self.assertEqual(result["orders_new"], 1)
                reads = database.get_value.call_args_list
                locking_reads = [call for call in reads if call.kwargs.get("for_update")]
                if mode == "1":
                    self.assertEqual(locking_reads, [])
                    new_document.assert_not_called()
                    audit.assert_not_called()
                else:
                    self.assertEqual(len(locking_reads), 2)
                    self.assertEqual(locking_reads[0].args, (orders.COMPANY, company, "name"))
                    self.assertEqual(locking_reads[1].args[0], orders.ORDER)
                    self.assertEqual(locking_reads[1].args[1]["company"], company)
                    new_document.return_value.insert.assert_called_once()
                    audit.assert_called_once()


    def test_preview_reads_a_thousand_order_keys_in_five_company_scoped_batches(self):
        company = "0c1b32d8-e466-454c-ad2b-a31f448d0ced"
        refs = [f"PREVIEW-{i}" for i in range(1000)]
        file = "\n".join([",".join(rules.REQUIRED), *(f"{ref},i1,2026-12-01,RAM-001,1" for ref in refs)])
        payload = {"company_id": company, "seller_account": "Fixture Seller", "marketplace": "DE", "dry_run": "1", "file_text": file}
        expected_keys = [rules.dedupe_key(company, "Fixture Seller", "DE", ref) for ref in refs]
        existing = {expected_keys[0], expected_keys[-1]}
        batches = []
        database = Mock()
        database.get_value.return_value = 5
        database.exists.side_effect = AssertionError("read one order at a time")

        def read(doctype, *args, filters=None, fields=None):
            if doctype == orders.PRODUCT:
                filters, fields = args
            else:
                self.assertFalse(args, "Use named filters with named fields in Frappe")
            self.assertEqual(filters["company"], company)
            if doctype == orders.PRODUCT:
                return [SimpleNamespace(name="p1", sku="RAM-001", active=True)]
            self.assertEqual((doctype, fields), (orders.ORDER, ["dedupe_key", "seller_fingerprint"]))
            operation, batch = filters["dedupe_key"]
            self.assertEqual(operation, "in")
            batches.append(batch)
            fingerprint = rules.order_fingerprint(rules.parse(file).orders[refs[0]])
            return [SimpleNamespace(dedupe_key=key, seller_fingerprint=fingerprint) for key in batch if key in existing]

        with (
            patch.object(orders, "_manager", return_value=SimpleNamespace(company_id=company, actor="fixture")),
            patch.object(orders.frappe, "db", database, create=True),
            patch.object(orders.frappe, "get_all", side_effect=read, create=True),
            patch.object(orders.frappe, "get_doc", side_effect=AssertionError("preview wrote an order"), create=True),
        ):
            result = orders.import_orders(payload)
        self.assertEqual((result["orders_new"], result["orders_duplicate"], result["orders_review"]), (998, 2, 0))
        self.assertEqual(result["preview_missing_order_refs"], refs[1:26])
        self.assertEqual([len(batch) for batch in batches], [200] * 5)
        self.assertEqual([key for batch in batches for key in batch], expected_keys)

    def test_concurrent_save_reads_latest_committed_order_and_review(self):
        company = "0c1b32d8-e466-454c-ad2b-a31f448d0ced"
        file = ",".join(rules.REQUIRED) + "\nSAVED-1,i1,2026-12-01,RAM-001,1\nREVIEW-1,i1,2026-12-01,NOPE,1"
        payload = {"company_id": company, "seller_account": "Fixture Seller", "marketplace": "DE", "file_text": file}
        saved = rules.dedupe_key(company, "Fixture Seller", "DE", "SAVED-1")
        already_reviewed = rules.dedupe_key(company, "Fixture Seller", "DE", "REVIEW-1")
        available = SimpleNamespace(name="p1", sku="RAM-001", active=True)
        database = Mock()
        database.exists.return_value = False  # An old transaction snapshot predates the concurrent save.

        def read(doctype, key, field, *, for_update=False, as_dict=False):
            if doctype == orders.COMPANY:
                return "fixture-company" if for_update else 5
            if for_update and doctype == orders.ORDER and key["dedupe_key"] == saved:
                return SimpleNamespace(name="just-committed-order", seller_fingerprint=rules.order_fingerprint(rules.parse(file).orders["SAVED-1"]))
            if for_update and doctype == orders.REVIEW and key["dedupe_key"] == already_reviewed:
                return "just-committed-review"
            return None

        database.get_value.side_effect = read
        with (
            patch.object(orders, "_manager", return_value=SimpleNamespace(company_id=company, actor="fixture")),
            patch.object(orders.frappe, "db", database, create=True),
            patch.object(orders.frappe, "get_all", side_effect=[[available], []], create=True),
            patch.object(orders.frappe, "get_doc", create=True) as new_document,
            patch.object(orders, "_record_audit"),
        ):
            result = orders.import_orders(payload)

        self.assertEqual((result["orders_new"], result["orders_duplicate"], result["orders_review"]), (0, 1, 1))
        self.assertNotIn("preview_missing_order_refs", result)
        new_document.assert_not_called()
        database.exists.assert_not_called()


    def test_changed_or_unverifiable_replay_holds_fulfillment_without_overwriting_order(self):
        company = "0c1b32d8-e466-454c-ad2b-a31f448d0ced"
        file = HEADER + "\nA\ti1\t2026-12-01\tRAM\t1\tBuyer\nA\ti2\t2026-12-01\tCPU\t2\tBuyer"
        payload = {"company_id": company, "seller_account": "Fixture", "marketplace": "DE", "file_text": file}
        key = rules.dedupe_key(company, "Fixture", "DE", "A")
        order = SimpleNamespace(company=company, dedupe_key=key, marketplace_hold=None,
                                seller_fingerprint=rules.order_fingerprint(rules.parse(file).orders["A"]))
        db = Mock()
        db.get_value.side_effect = lambda table, *a, **kw: order if table == orders.ORDER else None
        with (
            patch.object(orders, "_manager", return_value=SimpleNamespace(company_id=company, actor="fixture")),
            patch.object(orders.frappe, "db", db, create=True),
            patch.object(orders.frappe, "get_all", side_effect=lambda table, *a, **kw: [order] if table == orders.ORDER else [], create=True),
            patch.object(orders.frappe, "get_doc", create=True) as document,
            patch.object(orders, "_record_audit"),
        ):
            header, first, second = file.splitlines()
            replay = orders.import_orders(dict(payload, file_text=f"{header}\n{second}\n{first}"))
            self.assertEqual(replay["orders_duplicate"], 1)
            for change in (("RAM", "SSD"), ("i2", "i3"), ("Buyer", "Other"), ("\t2\t", "\t3\t")):
                preview = orders.import_orders(dict(payload, dry_run=True, file_text=file.replace(*change)))
                self.assertEqual((preview["orders_review"], preview["orders_duplicate"]), (1, 0))
            document.assert_not_called()
            changed = orders.import_orders(dict(payload, file_text=file.replace("RAM", "SSD")))
            self.assertEqual(changed["orders_new"], 0)
            document.assert_called_once()
            review = document.call_args.args[0]
            self.assertEqual((review["doctype"], review["reason"], review["dedupe_key"]), (orders.REVIEW, "changed_order", key))
            db.set_value.assert_not_called()
            order.seller_fingerprint = None
            self.assertEqual(orders.import_orders(dict(payload, dry_run=True))["orders_review"], 1)
            db.get_value.side_effect = None
            db.get_value.return_value = "open-review"
            with self.assertRaises(AccessError):
                orders.require_marketplace_clearance(order)
            db.get_value.return_value = None
            orders.require_marketplace_clearance(order)


class TestParse(unittest.TestCase):
    def test_download_template_contains_only_the_current_required_columns(self):
        template = Path(__file__).resolve().parents[1] / "frontend/src/order-import-template.csv"
        contents = template.read_text(encoding="utf-8-sig")
        self.assertEqual(contents.splitlines(), [",".join(rules.REQUIRED)])
        self.assertEqual(rules.parse(contents).rows, 0)
        sample = rules.parse(contents + "FIXTURE-1,i1,2026-12-01,RAM-001,1\n")
        self.assertEqual(sample.malformed, [])
        self.assertEqual(sample.orders["FIXTURE-1"][0].quantity, 1)

    def test_groups_rows_by_order_and_ignores_extra_columns(self):
        header = "order-id\torder-item-id\tpurchase-date\tsku\tquantity-purchased\tgift-message"
        text = f"{header}\n111-1\ti1\t2026-12-01T10:00:00Z\tram-001\t2\thello\n111-1\ti2\t2026-12-01T10:00:00Z\tCAB-9\t1\thello\n222-2\ti1\t2026-12-02\tram-001\t1\tx"
        parsed = rules.parse(text)
        self.assertEqual(parsed.rows, 3)
        self.assertEqual({k: len(v) for k, v in parsed.orders.items()}, {"111-1": 2, "222-2": 1})
        self.assertEqual(parsed.malformed, [])

    def test_repeated_item_id_in_one_order_is_malformed_even_if_quantity_changes(self):
        first = "111-1\ti1\t2026-12-01\tSKU-A\t1\tx"
        other_order = first.replace("111-1", "222-2")
        for repeated in (first, first.replace("\t1\tx", "\t3\tx").replace("\ti1\t", "\t i1 \t")):
            with self.subTest(repeated=repeated):
                parsed = rules.parse(f"{HEADER}\n{first}\n{other_order}\n{repeated}")
                self.assertEqual({key: len(rows) for key, rows in parsed.orders.items()}, {"111-1": 1, "222-2": 1})
                self.assertEqual(parsed.malformed, [(3, "111-1", "This order item ID repeats data row 1.")])

    def test_comma_files_and_bom_work(self):
        parsed = rules.parse("\ufefforder-id,order-item-id,purchase-date,sku,quantity-purchased\n9,1,2026-12-01,A,3\n")
        self.assertEqual(parsed.orders["9"][0].quantity, 3)

    def test_bad_rows_are_reported_not_dropped(self):
        text = f"{HEADER}\n111-1\ti1\t2026-12-01\tA\t0\tx\n\ti1\t2026-12-01\tA\t1\tx\n333\ti1\tyesterday\tA\t1\tx\n444\ti1\t2026-12-01\t\t1\tx\n555\ti1\t2026-12-01\tA\t1.5\tx\n666\ti1"
        parsed = rules.parse(text)
        self.assertEqual(parsed.orders, {})
        self.assertEqual([m[0] for m in parsed.malformed], [1, 2, 3, 4, 5, 6])

    def test_short_rows_keep_only_recognizable_order_ids(self):
        parsed = rules.parse(f"{HEADER}\nABC-1\ti1\n invalid id \ti1\nABC-1\ti2\t2026-12-01\tA\t1\tx")
        self.assertEqual(parsed.malformed, [
            (1, "ABC-1", "The row has too few columns."),
            (2, "", "The row has too few columns."),
        ])
        self.assertEqual(len(parsed.orders["ABC-1"]), 1)
        reordered = HEADER.replace("order-id\torder-item-id", "order-item-id\torder-id")
        parsed = rules.parse(f"{reordered}\ni1")
        self.assertEqual(parsed.malformed, [(1, "", "The row has too few columns.")])

    def test_broken_quoted_field_rejects_the_file_instead_of_swallowing_rows(self):
        for delimiter in ("\t", ","):
            header = HEADER.replace("\t", delimiter)
            good = delimiter.join(("A-1", "i1", "2026-12-01", "SKU-A", "1", "Person"))
            for invalid in ('"Unclosed field', '"Closed field"junk'):
                bad = delimiter.join(("A-2", "i2", "2026-12-01", "SKU-A", "1", invalid))
                with (
                    self.subTest(delimiter=delimiter, invalid=invalid),
                    self.assertRaisesRegex(rules.FileError, "The file could not be read as CSV or TSV"),
                ):
                    rules.parse(f"{header}\n{good}\n{bad}\n{good}\n")

    def test_valid_multiline_quoted_fields_keep_their_data_row_number(self):
        first = 'A-1\ti1\t2026-12-01\tSKU-A\t1\t"First ""Nickname""\nLast"'
        second = "A-2\ti1\t2026-12-01\tSKU-A\t2\tOther Person"
        parsed = rules.parse(f"{HEADER}\n{first}\n{second}\n")
        self.assertEqual(parsed.orders["A-1"][0].recipient.name, 'First "Nickname"\nLast')
        self.assertEqual(parsed.orders["A-2"][0].row, 2)

    def test_duplicate_required_header_is_rejected_after_normalization(self):
        for delimiter in ("\t", ","):
            header = HEADER.replace("\t", delimiter) + delimiter + " Quantity-Purchased "
            with self.subTest(delimiter=delimiter), self.assertRaisesRegex(rules.FileError, "Duplicate required columns: quantity-purchased"):
                rules.parse(header)

    def test_surplus_columns_are_not_silently_ignored_but_named_columns_are(self):
        header = HEADER + "\tgift-message"
        valid = 'WIDE-1\ti1\t2026-12-01\tA\t1\tName\t"gift\twith tab"'
        for extra in ("\tunexpected", "\t"):
            row = valid.replace("i1", "i2") + extra
            with self.subTest(extra=extra):
                parsed = rules.parse(f"{header}\n{valid}\n{row}")
                self.assertEqual(len(parsed.orders["WIDE-1"]), 1)
                self.assertEqual(parsed.malformed, [(2, "WIDE-1", "The row has too many columns.")])

    def test_purchase_date_rejects_impossible_calendar_clock_and_offset_values(self):
        for bad in ("2026-02-29", "2026-04-31", "0000-01-01", "2026-13-01", "2026-12-01T24:00",
                    "2026-12-01T23:60", "2026-12-01T23:59:60Z", "2026-12-01T10:00+24:00", "2026-12-01T10:00-0160"):
            with self.subTest(bad=bad):
                parsed = rules.parse(f"{HEADER}\nA-1\ti1\t{bad}\tSKU-A\t1\tx")
                self.assertEqual(parsed.orders, {})
                self.assertEqual(parsed.malformed, [(1, "A-1", "The purchase date is not a valid ISO date or time.")])

    def test_supported_valid_purchase_dates_are_preserved(self):
        for valid in ("2024-02-29", "2026-12-01T09:00", "2026-12-01T09:00:30Z",
                      "2026-12-01T09:00+05:30", "2026-12-01T09:00:30-0430"):
            with self.subTest(valid=valid):
                parsed = rules.parse(f"{HEADER}\nA-1\ti1\t{valid}\tSKU-A\t1\tx")
                self.assertEqual(parsed.malformed, [])
                self.assertEqual(parsed.orders["A-1"][0].purchased_at, valid)

    def test_unreadable_files_are_rejected(self):
        for text in ("", "sku\tquantity\n1\t2"):
            with self.assertRaises(rules.FileError):
                rules.parse(text)

    def test_dedupe_key_separates_every_part(self):
        base = ("c1", "Seller A", "DE", "111-1")
        key = rules.dedupe_key(*base)
        self.assertEqual(key, rules.dedupe_key("c1", "seller a", "DE", "111-1"))
        for other in (("c2", "Seller A", "DE", "111-1"), ("c1", "Seller B", "DE", "111-1"), ("c1", "Seller A", "FR", "111-1"), ("c1", "Seller A", "DE", "111-2")):
            self.assertNotEqual(key, rules.dedupe_key(*other))


class TestAddress(unittest.TestCase):
    ADDRESS_HEADER = HEADER + "\tship-address-1\tship-address-2\tship-address-3\tship-city\tship-state\tship-postal-code\tship-country"
    ADDRESS_ROW = "333-3\ti1\t2026-12-01\tram-001\t1\tMax Mustermann\tHauptstr. 1\tHinterhaus\t\tBerlin\tBerlin\t10115\tDE"

    def test_old_files_without_address_columns_have_no_recipient(self):
        parsed = rules.parse("order-id,order-item-id,purchase-date,sku,quantity-purchased\n9,1,2026-12-01,A,3\n")
        self.assertIsNone(parsed.orders["9"][0].recipient)
        self.assertEqual(parsed.malformed, [])

    def test_address_columns_are_read_and_kept(self):
        parsed = rules.parse(f"{self.ADDRESS_HEADER}\n{self.ADDRESS_ROW}")
        recipient = parsed.orders["333-3"][0].recipient
        self.assertEqual(
            (recipient.name, recipient.address1, recipient.address2, recipient.address3, recipient.city, recipient.state, recipient.postal_code, recipient.country),
            ("Max Mustermann", "Hauptstr. 1", "Hinterhaus", "", "Berlin", "Berlin", "10115", "DE"),
        )
        self.assertEqual(recipient.as_text(), "Max Mustermann\nHauptstr. 1\nHinterhaus\n10115 Berlin\nBerlin\nDE")
        self.assertEqual(parsed.malformed, [])

    def test_recipient_name_is_accepted_as_the_name_header(self):
        header = self.ADDRESS_HEADER.replace("buyer-name", "recipient-name")
        parsed = rules.parse(f"{header}\n{self.ADDRESS_ROW}")
        self.assertEqual(parsed.orders["333-3"][0].recipient.name, "Max Mustermann")

    def test_two_orders_with_different_recipients_stay_separate(self):
        other = self.ADDRESS_ROW.replace("333-3", "444-4").replace("Max Mustermann", "Erika Musterfrau").replace("Hauptstr. 1", "Nebenweg 2")
        parsed = rules.parse(f"{self.ADDRESS_HEADER}\n{self.ADDRESS_ROW}\n{other}")
        self.assertEqual(parsed.orders["333-3"][0].recipient.name, "Max Mustermann")
        self.assertEqual(parsed.orders["444-4"][0].recipient.name, "Erika Musterfrau")

    def test_values_are_validated_and_never_truncated(self):
        long_name = self.ADDRESS_ROW.replace("Max Mustermann", "M" * 141)
        long_address = self.ADDRESS_ROW.replace("Hauptstr. 1", "H" * 141)
        no_name = self.ADDRESS_ROW.replace("\tMax Mustermann", "\t")
        for row, detail in (
            (long_name, "The recipient name is longer than 140 characters."),
            (long_address, "The address line 1 is longer than 140 characters."),
            (no_name, "The recipient name is missing."),
        ):
            parsed = rules.parse(f"{self.ADDRESS_HEADER}\n{row}")
            self.assertEqual(parsed.orders, {})
            self.assertEqual([m[2] for m in parsed.malformed], [detail])

    def test_an_address_without_a_name_header_is_reported(self):
        header = self.ADDRESS_HEADER.replace("\tbuyer-name", "")
        row = self.ADDRESS_ROW.replace("\tMax Mustermann", "")
        parsed = rules.parse(f"{header}\n{row}")
        self.assertEqual(parsed.orders, {})
        self.assertEqual(parsed.malformed[0][2], "The recipient name is missing.")

    def test_two_name_columns_must_agree(self):
        header = self.ADDRESS_HEADER + "\trecipient-name"
        same = self.ADDRESS_ROW + "\tMax Mustermann"
        self.assertEqual(rules.parse(f"{header}\n{same}").orders["333-3"][0].recipient.name, "Max Mustermann")
        different = self.ADDRESS_ROW + "\tErika Musterfrau"
        parsed = rules.parse(f"{header}\n{different}")
        self.assertEqual(parsed.orders, {})
        self.assertEqual(parsed.malformed[0][2], "The recipient name appears in two columns with different values.")

    def test_lines_of_one_order_cannot_disagree_on_the_recipient(self):
        other_line = self.ADDRESS_ROW.replace("i1", "i2").replace("Max Mustermann", "Erika Musterfrau")
        parsed = rules.parse(f"{self.ADDRESS_HEADER}\n{self.ADDRESS_ROW}\n{other_line}")
        self.assertEqual(len(parsed.orders["333-3"]), 1)
        self.assertEqual(parsed.malformed[0][1:], ("333-3", "The recipient address differs from another line of the same order."))


if __name__ == "__main__":
    unittest.main()
