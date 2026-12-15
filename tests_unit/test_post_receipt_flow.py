"""Flow tests for post_receipt with ERPNext replaced by a mock. Not an ERPNext test."""

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import conftest  # noqa: F401

sys.modules["frappe"].DuplicateEntryError = type(
    "DuplicateEntryError", (Exception,), {}
)
sys.modules["frappe"].get_doc = None
sys.modules["frappe"].db = None
sys.modules["frappe"].session = NS(user="staff@example.com", sid="real-sid", data={"k": 1})
sys.modules["frappe"].local = NS(form_dict={"company_id": "x"})


def _set_user(user):
    """Mimic frappe.set_user, which swaps the session ID and empties form_dict."""
    frappe = sys.modules["frappe"]
    frappe.session.user = user
    frappe.session.sid = user
    frappe.session.data = {}
    frappe.local.form_dict = {}


sys.modules["frappe"].set_user = _set_user

from smartstock import receipts
from smartstock.access import AccessError

ID = "a0000000-0000-4000-8000-000000000001"
PAYLOAD = dict(
    company_id=ID,
    product_id=ID,
    warehouse_id=ID,
    location_id=ID,
    operation_ref=ID,
    quantity="10",
    expected_unit_code="pcs",
)


def make(product_rate="10.00", unit="pcs", saved=None):
    access = NS(
        company_id=ID,
        warehouse_id=ID,
        actor="staff@example.com",
        erpnext_company="Co",
        product=NS(product_id=ID, erpnext_item="ITEM"),
    )
    location = NS(name=ID, erpnext_warehouse="WH", active=1)
    product = NS(unit_code=unit, approved_rate=product_rate)
    entry = mock.Mock()
    entry.name = "STE-1"
    docs = []

    def get_doc(data):
        doc = mock.Mock()
        doc.name = "STE-1"
        doc.doctype = data["doctype"]
        docs.append(data)
        return doc

    patches = [
        mock.patch.object(receipts.frappe, "get_cached_value", return_value="EUR", create=True),
        mock.patch.object(receipts.frappe, "get_precision", return_value=2, create=True),
        mock.patch.object(receipts, "authorize_receiving", return_value=access),
        mock.patch.object(receipts, "_location", return_value=location),
        mock.patch.object(receipts, "_saved_receipt", return_value=saved),
        mock.patch.object(receipts.frappe, "get_doc", side_effect=get_doc),
        mock.patch.object(receipts.frappe, "db", mock.Mock()),
    ]
    for p in patches:
        p.start()
        self_cleanup.append(p)
    def get_value(doctype, reference, fields, **kwargs):
        if doctype == "SmartStock Receiving Line":
            return None
        if doctype == receipts.PRODUCT:
            return product
        if doctype == "Item":
            return NS(has_serial_no=0, has_batch_no=0) if kwargs.get("as_dict") else "Nos"
        return NS(name="SLE-1", actual_qty=10, stock_value_difference=100, incoming_rate=10)

    receipts.frappe.db.get_value.side_effect = get_value
    return docs


self_cleanup: list = []


class PostReceiptFlow(unittest.TestCase):
    def tearDown(self):
        while self_cleanup:
            self_cleanup.pop().stop()

    def test_new_receipt_posts_once_with_the_server_rate(self):
        docs = make()
        status, body = receipts.post_receipt(dict(PAYLOAD))
        self.assertEqual(status, 201)
        self.assertEqual(body["movement_id"], "SLE-1")
        entry = [d for d in docs if d["doctype"] == "Stock Entry"]
        self.assertEqual(len(entry), 1)
        row = entry[0]["items"][0]
        self.assertEqual(
            (row["basic_rate"], row["qty"], row["t_warehouse"]), (10.0, 10.0, "WH")
        )

    def test_missing_rate_aborts_before_any_write(self):
        for rate in (None, 0, "0", -1):
            docs = make(product_rate=rate)
            with self.subTest(rate=rate), self.assertRaises(AccessError) as e:
                receipts.post_receipt(dict(PAYLOAD))
            self.assertEqual(e.exception.code, "receipt_rate_missing")
            self.assertEqual(docs, [])
            self.tearDown()

    def test_unit_mismatch_aborts_before_any_write(self):
        docs = make(unit="box")
        with self.assertRaises(AccessError) as e:
            receipts.post_receipt(dict(PAYLOAD))
        self.assertEqual((e.exception.code, e.exception.status), ("unit_mismatch", 409))
        self.assertEqual(docs, [])

    def test_replay_returns_saved_body_and_posts_nothing(self):
        from smartstock.receipt_rules import canonical_request, request_hash

        digest = request_hash(canonical_request(dict(PAYLOAD)))
        saved = NS(request_hash=digest, response=json.dumps({"movement_id": "OLD"}))
        docs = make(
            product_rate=None, unit="box", saved=saved
        )  # changed config is ignored
        self.assertEqual(
            receipts.post_receipt(dict(PAYLOAD)), (200, {"movement_id": "OLD"})
        )
        self.assertEqual(docs, [])

    def test_same_reference_with_other_input_conflicts(self):
        saved = NS(request_hash="different", response="{}")
        docs = make(saved=saved)
        with self.assertRaises(AccessError) as e:
            receipts.post_receipt(dict(PAYLOAD))
        self.assertEqual(
            (e.exception.code, e.exception.status), ("idempotency_conflict", 409)
        )
        self.assertEqual(docs, [])

    def test_caller_rate_is_rejected_before_access_is_checked(self):
        make()
        with self.assertRaises(AccessError) as e:
            receipts.post_receipt({**PAYLOAD, "rate": "1"})
        self.assertEqual(e.exception.code, "validation_error")
        receipts.authorize_receiving.assert_not_called()


if __name__ == "__main__":
    unittest.main()
