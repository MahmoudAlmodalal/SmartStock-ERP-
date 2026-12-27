import json
from pathlib import Path
from types import SimpleNamespace as Row
import unittest
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import putaway_register as register
from smartstock.access import AccessError
from smartstock.putaway_movement import PutAwayMovement
from smartstock.putaway_route import PutAwayRoute


COMPANY = "a0000000-0000-4000-8000-000000000001"
REF = "184c8456-5b69-4e9f-abb4-bcf62e3a4acf"


class TestPutAwayRegister(unittest.TestCase):
    def setUp(self):
        access = Row(company_id=COMPANY, warehouse_id="public-warehouse", product=Row(product_id="public-product"))
        self.route = PutAwayRoute(access, "hold", "location", "shelf")
        self.key = f"{COMPANY}:{REF}"
        self.fields = {
            "company": COMPANY, "operation_ref": REF, "operation_key": self.key, "product": "public-product",
            "warehouse": "public-warehouse", "location": "location", "incoming_hold": "hold", "shelf": "shelf",
            "source_receipt": "receipt", "source_detail": "source-line", "quantity": 2,
            "stock_entry": "movement", "stock_entry_detail": "movement-line",
        }
        db = Mock()
        db.get_value.return_value = Row(**self.fields)
        self.db = db
        one = patch.object(register.frappe, "db", db, create=True)
        one.start()
        self.addCleanup(one.stop)
        check = patch.object(register, "verified_putaway_movement", return_value=PutAwayMovement("movement", "movement-line", 2))
        self.verify = check.start()
        self.addCleanup(check.stop)

    def recover(self):
        return register.recover_registered_putaway(self.route, REF, "receipt", "source-line", 2)

    def test_compound_key_is_company_specific_and_canonical(self):
        self.assertEqual(register.operation_key(COMPANY.upper(), REF.upper()), self.key)
        other = "a0000000-0000-4000-8000-000000000002"
        self.assertNotEqual(register.operation_key(other, REF), self.key)
        with self.assertRaises(AccessError):
            register.operation_key(COMPANY, "human label")

    def test_schema_has_no_granted_access_and_unique_reference_and_stock_voucher(self):
        file = (Path(__file__).resolve().parents[1] / "smartstock/smartstock/doctype"
                / "smartstock_putaway_rehearsal_record/smartstock_putaway_rehearsal_record.json")
        record = json.loads(file.read_text())
        self.assertEqual(record["permissions"], [])
        by_name = {field["fieldname"]: field for field in record["fields"]}
        for name in ("operation_key", "stock_entry"):
            self.assertEqual((by_name[name]["reqd"], by_name[name]["unique"]), (1, 1))

    def test_matching_receipt_and_route_recheck_saved_voucher_without_writing(self):
        self.assertEqual(self.recover(), PutAwayMovement("movement", "movement-line", 2))
        self.db.get_value.assert_called_once_with(register.DOCTYPE, {"company": COMPANY, "operation_key": self.key},
                                                   list(register.FIELDS), as_dict=True)
        self.verify.assert_called_once_with(self.route, "movement", 2)
        self.db.set_value.assert_not_called()
        self.db.commit.assert_not_called()

    def test_locked_register_recovery_verifies_native_movement_in_the_same_current_snapshot(self):
        move = register.recover_registered_putaway(self.route, REF, "receipt", "source-line", 2, for_update=True)
        self.assertEqual(move, PutAwayMovement("movement", "movement-line", 2))
        self.db.get_value.assert_called_once_with(
            register.DOCTYPE, {"company": COMPANY, "operation_key": self.key}, list(register.FIELDS),
            as_dict=True, for_update=True,
        )
        self.verify.assert_called_once_with(self.route, "movement", 2, for_update=True)

    def test_unknown_key_is_not_a_verified_transfer(self):
        self.db.get_value.return_value = None
        self.assertIsNone(self.recover())
        self.verify.assert_not_called()

    def test_cannot_reuse_reference_with_changed_scope_or_quantity(self):
        for key, changed in (("product", "other"), ("stock_entry_detail", "different"), ("shelf", "another"),
                             ("source_detail", "other"), ("quantity", 3), ("company", "another")):
            with self.subTest(key=key):
                self.db.get_value.return_value = Row(**{**self.fields, key: changed})
                self.verify.reset_mock()
                with self.assertRaises(AccessError) as refused:
                    self.recover()
                self.assertEqual(refused.exception.code, "putaway_movement_unverified" if key == "stock_entry_detail" else "idempotency_conflict")
                if key != "stock_entry_detail":
                    self.verify.assert_not_called()
