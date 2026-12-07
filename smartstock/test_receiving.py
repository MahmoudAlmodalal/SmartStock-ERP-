from contextlib import contextmanager

import frappe
from frappe.permissions import get_roles
from frappe.sessions import Session, delete_session
from frappe.tests import IntegrationTestCase
from frappe.utils.password import has_password
from werkzeug.wrappers import Request

from smartstock.access import AccessError
from smartstock.fixture_data import (
    BOTH_RECEIVER,
    COMPANY_A,
    COMPANY_B,
    ITEM_A,
    ITEM_B,
    OWNER,
    PRODUCT_A,
    PRODUCT_B,
    REVOKED,
    SINGLE_RECEIVER,
    VIEWER,
    WAREHOUSE_A1,
    WAREHOUSE_A2,
    WAREHOUSE_B,
)
from smartstock.posting import POSTING_ENTRY_TYPE, POSTING_ROLE, POSTING_USER
from smartstock.receiving import authorize_receiving, resolve_company_product


@contextmanager
def signed_in_as(actor: str):
    previous = {
        key: getattr(frappe.local, key, None)
        for key in ("session", "session_obj", "request", "request_ip", "form_dict")
    }
    frappe.local.form_dict = frappe._dict()
    frappe.local.request_ip = "127.0.0.1"
    session = Session(actor)
    try:
        frappe.local.session_obj = session
        frappe.local.request = Request.from_values(
            base_url=f"https://{frappe.local.site}",
            headers={"Cookie": f"sid={session.sid}"},
        )
        yield
    finally:
        frappe.db.rollback()
        delete_session(session.sid, reason="Receiving integration test complete")
        for key, value in previous.items():
            setattr(frappe.local, key, value)


class TestReceiving(IntegrationTestCase):
    def test_receipt_access_preserves_actor_and_resolves_erpnext_item(self):
        with signed_in_as(SINGLE_RECEIVER):
            access = authorize_receiving(COMPANY_A, WAREHOUSE_A1, PRODUCT_A)

        self.assertEqual(access.actor, SINGLE_RECEIVER)
        self.assertEqual(access.posting_user, POSTING_USER)
        self.assertEqual(access.warehouse_id, WAREHOUSE_A1)
        self.assertEqual(access.product.erpnext_item, ITEM_A)

    def test_receiving_scope_requires_an_assignment_even_for_the_owner(self):
        for actor in (SINGLE_RECEIVER, OWNER):
            with self.subTest(actor=actor), signed_in_as(actor):
                self.assertEqual(
                    authorize_receiving(COMPANY_A, WAREHOUSE_A1, PRODUCT_A).actor, actor
                )
                with self.assertRaises(AccessError) as denied:
                    authorize_receiving(COMPANY_A, WAREHOUSE_A2, PRODUCT_A)
                self.assertEqual(denied.exception.code, "permission_denied")

    def test_receiver_with_both_assignments_can_use_each_warehouse(self):
        with signed_in_as(BOTH_RECEIVER):
            first = authorize_receiving(COMPANY_A, WAREHOUSE_A1, PRODUCT_A)
            second = authorize_receiving(COMPANY_A, WAREHOUSE_A2, PRODUCT_A)

        self.assertNotEqual(first.erpnext_warehouse, second.erpnext_warehouse)

    def test_viewer_and_revoked_member_cannot_receive(self):
        for actor in (VIEWER, REVOKED):
            with self.subTest(actor=actor), signed_in_as(actor):
                with self.assertRaises(AccessError) as denied:
                    authorize_receiving(COMPANY_A, WAREHOUSE_A1, PRODUCT_A)
                self.assertEqual(denied.exception.code, "permission_denied")

    def test_receiving_rechecks_membership_after_revocation_in_the_same_session(self):
        with signed_in_as(SINGLE_RECEIVER):
            authorize_receiving(COMPANY_A, WAREHOUSE_A1, PRODUCT_A)
            frappe.db.set_value(
                "SmartStock Company Membership",
                {"company": COMPANY_A, "user": SINGLE_RECEIVER},
                "active",
                0,
            )
            with self.assertRaises(AccessError) as denied:
                authorize_receiving(COMPANY_A, WAREHOUSE_A1, PRODUCT_A)
            self.assertEqual(denied.exception.code, "permission_denied")

    def test_receiving_rechecks_user_and_company_activity(self):
        with signed_in_as(SINGLE_RECEIVER):
            frappe.db.set_value("SmartStock Company", COMPANY_A, "active", 0)
            with self.assertRaises(AccessError) as denied:
                authorize_receiving(COMPANY_A, WAREHOUSE_A1, PRODUCT_A)
            self.assertEqual(denied.exception.code, "company_inactive")

        with signed_in_as(SINGLE_RECEIVER):
            frappe.db.set_value("User", SINGLE_RECEIVER, "enabled", 0)
            with self.assertRaises(AccessError) as denied:
                authorize_receiving(COMPANY_A, WAREHOUSE_A1, PRODUCT_A)
            self.assertEqual(denied.exception.code, "authentication_required")

    def test_receiving_rejects_warehouse_and_product_ids_from_another_company(self):
        with signed_in_as(OWNER):
            with self.assertRaises(AccessError) as warehouse_denied:
                authorize_receiving(COMPANY_A, WAREHOUSE_B, PRODUCT_A)
            self.assertEqual(warehouse_denied.exception.code, "permission_denied")

            with self.assertRaises(AccessError) as product_denied:
                authorize_receiving(COMPANY_A, WAREHOUSE_A1, PRODUCT_B)
            self.assertEqual(product_denied.exception.code, "product_not_found")

    def test_same_sku_maps_to_distinct_company_products_and_items(self):
        with signed_in_as(OWNER):
            first = resolve_company_product(COMPANY_A, sku="RAM-001")
            second = resolve_company_product(COMPANY_B, sku="RAM-001")
            self.assertEqual(
                resolve_company_product(COMPANY_B, product_id=PRODUCT_B), second
            )
            with self.assertRaises(AccessError) as denied:
                resolve_company_product(COMPANY_B, product_id=PRODUCT_A)
            self.assertEqual(denied.exception.code, "product_not_found")
            with self.assertRaises(AccessError) as denied:
                resolve_company_product(COMPANY_A, sku="RÁM-001")
            self.assertEqual(denied.exception.code, "product_not_found")

        self.assertEqual((first.product_id, first.erpnext_item), (PRODUCT_A, ITEM_A))
        self.assertEqual((second.product_id, second.erpnext_item), (PRODUCT_B, ITEM_B))
        self.assertNotEqual(first.product_id, second.product_id)
        self.assertNotEqual(first.erpnext_item, second.erpnext_item)

    def test_inactive_product_error_identifies_the_requested_reference(self):
        with signed_in_as(OWNER):
            frappe.db.set_value("SmartStock Company Product", PRODUCT_A, "active", 0)
            for key, value in (("sku", "RAM-001"), ("product_id", PRODUCT_A)):
                with self.subTest(field=key), self.assertRaises(AccessError) as denied:
                    resolve_company_product(COMPANY_A, **{key: value})
                self.assertEqual(denied.exception.code, "validation_error")
                self.assertEqual(denied.exception.fields, {key: "unavailable"})

    def test_posting_identity_has_only_receipt_permissions(self):
        account = frappe.get_doc("User", POSTING_USER)
        self.assertFalse(account.get("enabled"))
        self.assertFalse(account.get("api_key"))
        self.assertFalse(account.get("api_secret"))
        self.assertFalse(has_password(POSTING_USER))
        self.assertEqual(get_roles(POSTING_USER, with_standard=False), [POSTING_ROLE])
        for action in ("read", "write", "create", "submit"):
            self.assertTrue(
                frappe.has_permission("Stock Entry", action, user=POSTING_USER), action
            )
        for action in ("cancel", "amend", "delete", "share"):
            self.assertFalse(
                frappe.has_permission("Stock Entry", action, user=POSTING_USER), action
            )
        self.assertFalse(frappe.has_permission("Item", "write", user=POSTING_USER))

    def test_posting_identity_rejects_stock_entries_for_other_purposes(self):
        company = frappe.db.get_value("SmartStock Company", COMPANY_A, "company")
        stock_entry = frappe.new_doc(
            "Stock Entry",
            company=company,
            stock_entry_type=POSTING_ENTRY_TYPE,
            purpose="Material Issue",
        )
        self.addCleanup(frappe.set_user, frappe.session.user or "Guest")
        frappe.set_user(POSTING_USER)
        with self.assertRaisesRegex(
            frappe.PermissionError, "can only create Material Receipts"
        ):
            # Link validation would replace the conflicting purpose before the guard.
            stock_entry.insert(ignore_links=True)

    def test_posting_identity_accepts_receipt_type_without_explicit_purpose(self):
        company = frappe.db.get_value("SmartStock Company", COMPANY_A, "company")
        stock_entry = frappe.new_doc(
            "Stock Entry", company=company, stock_entry_type=POSTING_ENTRY_TYPE
        )
        stock_entry.set("purpose", None)
        self.addCleanup(frappe.set_user, frappe.session.user or "Guest")
        frappe.set_user(POSTING_USER)

        self.assertIsNone(stock_entry.get("purpose"))
        stock_entry.run_method("before_validate")
        with self.assertRaisesRegex(frappe.MandatoryError, "items"):
            stock_entry.insert()
        self.assertEqual(stock_entry.get("purpose"), POSTING_ENTRY_TYPE)
