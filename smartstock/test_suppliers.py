"""Supplier list tests."""

from decimal import Decimal
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from smartstock.fixture_data import ADMINISTRATOR, COMPANY_A, SINGLE_RECEIVER, VIEWER
from smartstock.members import AUDIT
from smartstock.access import AccessError
from smartstock.fixture_data import LOCATION_A1_A01, LOCATION_A1_B03, PRODUCT_A
from smartstock.suppliers import add_supplier, create_supplier_order, list_supplier_orders, list_supplier_receipts, list_suppliers, receive_supplier_order, record_supplier_invoice, record_supplier_payment, reverse_supplier_order
from smartstock.orders import _as_erpnext
from smartstock.suppliers import SUPPLIER_BILL_PREVIEW_PROFILE, SUPPLIER_PRICE_AGREEMENT_PROFILE, preview_supplier_bill
from smartstock.test_invitations import acting_as
from smartstock.test_orders import code
from smartstock.test_receiving import signed_in_as


class TestSuppliers(IntegrationTestCase):
    def setUp(self):
        session = signed_in_as(ADMINISTRATOR)
        session.__enter__()
        self.addCleanup(session.__exit__, None, None, None)

    def test_adding_and_listing_suppliers_with_an_audit_entry(self):
        added = add_supplier({"company_id": COMPANY_A, "name": "Acme Parts", "email": "sales@acme.example"})
        self.assertEqual(added["name"], "Acme Parts")
        self.assertEqual([s["name"] for s in list_suppliers(COMPANY_A)["suppliers"]], ["Acme Parts"])
        self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "action": "supplier_added"}), 1)
        with acting_as(VIEWER):
            self.assertEqual(len(list_suppliers(COMPANY_A)["suppliers"]), 1)

    def test_duplicates_and_bad_values_are_rejected(self):
        add_supplier({"company_id": COMPANY_A, "name": "Acme Parts"})
        self.assertEqual(code(self, lambda: add_supplier({"company_id": COMPANY_A, "name": "Acme Parts"})), "validation_error")
        self.assertEqual(code(self, lambda: add_supplier({"company_id": COMPANY_A, "name": ""})), "validation_error")
        self.assertEqual(code(self, lambda: add_supplier({"company_id": COMPANY_A, "name": "x", "email": "nope"})), "validation_error")

    def test_other_roles_cannot_add(self):
        with acting_as(VIEWER):
            self.assertEqual(code(self, lambda: add_supplier({"company_id": COMPANY_A, "name": "Acme Parts"})), "permission_denied")
        self.assertEqual(list_suppliers(COMPANY_A)["suppliers"], [])


    def test_native_payables_cutoff_survives_a_later_payment_and_separate_advance(self):
        import re
        from uuid import uuid4

        from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
        from erpnext.accounts.report.accounts_payable.accounts_payable import execute
        from frappe.utils import add_days, nowdate

        from smartstock.operations_report import PAYABLES_CUTOFF_REHEARSAL_PROFILE, _supplier_payables_cutoff_preview
        from smartstock.restore_fixture import FIXTURE_SITE

        if not frappe.in_test or not re.fullmatch(FIXTURE_SITE, frappe.local.site):
            self.skipTest("This dated Accounts Payable test requires the disposable SmartStock fixture.")

        def money(value):
            return Decimal(str(value)).quantize(Decimal("0.01"))

        company = frappe.db.get_value("SmartStock Company", COMPANY_A, "company")
        self.assertEqual(company, "Fixture Company A")
        accounts = frappe.get_doc("Company", company)
        currency = accounts.default_currency
        item = frappe.db.get_value("SmartStock Company Product", {"company": COMPANY_A, "name": PRODUCT_A}, "item")
        self.assertTrue(currency and item and accounts.default_cash_account and accounts.default_payable_account
                        and accounts.stock_adjustment_account)
        later = nowdate()
        earlier = str(add_days(later, -1))
        seed = uuid4().hex[:12]
        internal = add_supplier({"company_id": COMPANY_A, "name": f"Synthetic mapped payable {seed}"})["supplier_id"]
        other = add_supplier({"company_id": COMPANY_A, "name": f"Synthetic unmapped payable {seed}"})["supplier_id"]
        stock_before = tuple(frappe.db.count(doctype, {"company": company})
                             for doctype in ("Stock Entry", "Stock Ledger Entry"))

        with _as_erpnext():
            supplier = frappe.get_doc({
                "doctype": "Supplier", "supplier_name": f"Synthetic dated payable {seed}",
                "supplier_group": frappe.db.get_value("Supplier Group", {"is_group": 0}, "name"),
                "supplier_type": "Company",
            }).insert(ignore_permissions=True)

            def bill(total, sequence):
                doc = frappe.get_doc({
                    "doctype": "Purchase Invoice", "company": company, "supplier": supplier.name,
                    "posting_date": earlier, "set_posting_time": 1, "due_date": earlier, "currency": currency,
                    "bill_date": earlier, "bill_no": f"SYNTH-DATED-PAYABLE-{seed}-{sequence}",
                    "update_stock": 0, "credit_to": accounts.default_payable_account,
                    "items": [{"item_code": item, "qty": 1, "rate": total, "expense_account": accounts.stock_adjustment_account}],
                })
                doc.flags.ignore_permissions = True
                doc.insert()
                doc.submit()
                self.assertEqual((doc.docstatus, doc.update_stock, money(doc.grand_total)), (1, 0, money(total)))
                self.assertEqual(money(frappe.db.get_value("Purchase Invoice", doc.name, "outstanding_amount")), money(total))
                return doc.name

            first, second = bill(90, 1), bill(60, 2)

            def read(cutoff):
                _, rows, *_ = execute({"company": company, "party_type": "Supplier", "party": [supplier.name],
                                       "report_date": cutoff, "ageing_based_on": "Due Date", "age_as_on": "Report Date",
                                       "show_future_payments": 0, "in_party_currency": 1})
                result = {}
                for row in rows:
                    if not row:
                        continue
                    self.assertEqual((row.party, row.account_currency), (supplier.name, currency))
                    identity = (row.voucher_type, row.voucher_no)
                    self.assertNotIn(identity, result)
                    result[identity] = (money(row.invoiced), money(row.paid), money(row.credit_note), money(row.outstanding))
                return result

            original = {
                ("Purchase Invoice", first): (money(90), money(0), money(0), money(90)),
                ("Purchase Invoice", second): (money(60), money(0), money(0), money(60)),
            }
            self.assertEqual(read(earlier), original)

            def outgoing(amount, reference, *, allocated):
                entry = get_payment_entry("Purchase Invoice", first, bank_account=accounts.default_cash_account,
                                          party_amount=amount, reference_date=later)
                entry.update({"posting_date": later, "reference_date": later, "reference_no": f"SYNTH-{seed}-{reference}"})
                self.assertEqual((entry.payment_type, entry.party), ("Pay", supplier.name))
                if not allocated:
                    entry.set("references", [])
                    entry.update({"paid_amount": amount, "received_amount": amount})
                entry.flags.ignore_permissions = True
                entry.insert()
                entry.submit()
                return entry

            payment = outgoing(30, "PAY", allocated=True)
            self.assertEqual([(row.reference_doctype, row.reference_name, money(row.allocated_amount)) for row in payment.references],
                             [("Purchase Invoice", first, money(30))])
            advance = outgoing(15, "ADVANCE", allocated=False)
            self.assertEqual((len(advance.references), money(advance.unallocated_amount)), (0, money(15)))
            self.assertEqual(read(earlier), original)
            self.assertEqual(read(later), {
                ("Purchase Invoice", first): (money(90), money(30), money(0), money(60)),
                ("Purchase Invoice", second): original[("Purchase Invoice", second)],
                ("Payment Entry", advance.name): (money(0), money(15), money(0), money(-15)),
            })
            self.assertEqual([money(frappe.db.get_value("Purchase Invoice", voucher, "outstanding_amount"))
                              for voucher in (first, second)], [money(60), money(60)])

        def preview(day, supplier_id=internal):
            return _supplier_payables_cutoff_preview(COMPANY_A, supplier_id, str(day))

        self.assertEqual(code(self, lambda: preview(earlier)), "payables_cutoff_unavailable")
        config = {
            PAYABLES_CUTOFF_REHEARSAL_PROFILE: {COMPANY_A: True},
            "smartstock_supplier_payables": {COMPANY_A: {"suppliers": {internal: supplier.name}}},
        }
        from smartstock.access import get_context
        from smartstock.api.v1 import supplier_payables_rehearsal, supplier_payables_rehearsal_options

        self.assertNotIn("payables_cutoff_rehearsal", get_context(COMPANY_A))
        with patch.dict(frappe.conf, config):
            self.assertIs(get_context(COMPANY_A)["payables_cutoff_rehearsal"], True)
            choices = supplier_payables_rehearsal_options(COMPANY_A, f"Synthetic mapped payable {seed}")
            self.assertEqual(choices, {"company_id": COMPANY_A, "business_date": str(later),
                                      "search": f"Synthetic mapped payable {seed}", "has_more": False,
                                      "suppliers": [{"supplier_id": internal, "display_name": f"Synthetic mapped payable {seed}"}]})
            self.assertEqual(supplier_payables_rehearsal_options(COMPANY_A, "Synthetic unmapped payable")["suppliers"], [])
            with acting_as(VIEWER):
                self.assertEqual(code(self, lambda: preview(later)), "permission_denied")
                self.assertNotIn("payables_cutoff_rehearsal", get_context(COMPANY_A))
            self.assertEqual(code(self, lambda: preview(later, other)), "supplier_not_found")

            def amounts(result):
                return {row["voucher"]: (row["currency"], row["due_date"], money(row["billed"]),
                                          money(row["allocated_payments"]), money(row["allocated_credits"]),
                                          money(row["outstanding"])) for row in result["invoices"]}

            before, after = preview(earlier), preview(later)
            self.assertEqual((before["company_id"], before["supplier_id"], before["as_of"]), (COMPANY_A, internal, earlier))
            self.assertEqual(after["as_of"], str(later))
            self.assertEqual(amounts(before), {first: (currency, earlier, money(90), money(0), money(0), money(90)),
                                               second: (currency, earlier, money(60), money(0), money(0), money(60))})
            self.assertEqual(amounts(after), {first: (currency, earlier, money(90), money(30), money(0), money(60)),
                                              second: amounts(before)[second]})
            self.assertEqual(before["unallocated_advances"], [])
            self.assertEqual([(row["voucher"], row["currency"], money(row["unused"])) for row in after["unallocated_advances"]],
                             [(advance.name, currency, money(15))])
            self.assertEqual(preview(earlier), before)
            self.assertEqual(supplier_payables_rehearsal(COMPANY_A, internal, str(later)), after)
            alias_config = {"smartstock_supplier_payables": {COMPANY_A: {"suppliers": {internal: supplier.name, other: supplier.name}}}}
            with patch.dict(frappe.conf, alias_config):
                self.assertEqual(code(self, lambda: preview(later)), "payables_cutoff_unverified")

        print("PASS guarded internal supplier payables: 90 and 60 before, 60 and 60 later, independent advance 15", flush=True)
        print("PASS fixture supplier payable GETs expose mapped names only and use the same guarded cutoff", flush=True)
        self.assertEqual(tuple(frappe.db.count(doctype, {"company": company})
                               for doctype in ("Stock Entry", "Stock Ledger Entry")), stock_before)
        print("PASS dated native payables: original invoices 90 and 60 remain reproducible after a later 30 payment and a separate 15 advance",
              flush=True)

        # A linked debit note can either reduce the original invoice or remain
        # open in its own right. Rehearse the latter without altering stock.
        from erpnext.accounts.doctype.purchase_invoice.purchase_invoice import make_debit_note

        with _as_erpnext():
            later_before_credit = read(later)
            debit = make_debit_note(first)
            debit.update({"posting_date": later, "bill_date": later, "bill_no": f"SYNTH-DEBIT-{seed}",
                          "due_date": later, "set_posting_time": 1, "update_stock": 0,
                          "update_outstanding_for_self": 1, "ignore_pricing_rule": 1})
            self.assertEqual((debit.return_against, debit.supplier, debit.is_return), (first, supplier.name, 1))
            self.assertEqual(len(debit.items), 1)
            debit.items[0].rate = debit.items[0].price_list_rate = 20
            debit.flags.ignore_permissions = True
            debit.insert()
            debit.submit()
            self.assertEqual((debit.docstatus, debit.update_stock, money(debit.grand_total)), (1, 0, money(-20)))
            independent = read(later)
            debit_row = independent.pop(("Purchase Invoice", debit.name), None)
            self.assertIsNotNone(debit_row, "An independent debit note must remain a separate Accounts Payable voucher.")
            self.assertEqual(debit_row, (money(0), money(0), money(20), money(-20)))
            # With self-outstanding enabled, the exact supplier payable ledger
            # points at the debit note itself, not the original bill.
            ledger_rows = frappe.get_all("Payment Ledger Entry", filters={
                "company": company, "party_type": "Supplier", "party": supplier.name,
                "account": accounts.default_payable_account, "voucher_type": "Purchase Invoice",
                "voucher_no": debit.name, "posting_date": later, "delinked": 0,
            }, fields=["against_voucher_type", "against_voucher_no", "amount_in_account_currency"])
            self.assertTrue(ledger_rows)
            self.assertEqual({(row.against_voucher_type, row.against_voucher_no) for row in ledger_rows},
                             {("Purchase Invoice", debit.name)})
            self.assertEqual(abs(sum(money(row.amount_in_account_currency) for row in ledger_rows)), money(20))
            self.assertEqual(independent, later_before_credit)
            self.assertEqual(read(earlier), original)
            print("Native independent supplier credit row [invoiced, paid, credit_note, outstanding]:",
                  [str(value) for value in debit_row], flush=True)
        self.assertEqual(tuple(frappe.db.count(doctype, {"company": company})
                               for doctype in ("Stock Entry", "Stock Ledger Entry")), stock_before)
        with patch.dict(frappe.conf, config):
            self.assertEqual(preview(earlier), before)
            self.assertEqual(code(self, lambda: preview(later)), "payables_cutoff_unverified",
                             "The HTTP rehearsal must not show partial figures before the credit screen is ready.")
            # Verify the public GET retains the original successful older shape.
            # The reader-level refusal above avoids rolling back this fixture.
            self.assertEqual(supplier_payables_rehearsal(COMPANY_A, internal, str(earlier)), before)

            def internal_preview(cutoff):
                return _supplier_payables_cutoff_preview(COMPANY_A, internal, str(cutoff), include_unused_credit_notes=True)

            self.assertEqual(internal_preview(earlier), {**before, "unallocated_credit_notes": []})
            shown = internal_preview(later)
            credits = shown.pop("unallocated_credit_notes")
            self.assertEqual(shown, after)
            self.assertEqual([(row["voucher"], row["invoice"], row["currency"], money(row["unused"])) for row in credits],
                             [(debit.name, first, currency, money(20))])
            self.assertEqual(supplier_payables_rehearsal(COMPANY_A, internal, str(earlier), credit_view="1"),
                             {**before, "unallocated_credit_notes": []})
            self.assertEqual(supplier_payables_rehearsal(COMPANY_A, internal, str(later), credit_view="1"),
                             {**after, "unallocated_credit_notes": credits})
            from smartstock.operations_report import supplier_payables_rehearsal_snapshot

            with acting_as(VIEWER):
                self.assertEqual(code(self, lambda: supplier_payables_rehearsal_snapshot(
                    COMPANY_A, internal, str(later), credit_view="1")), "permission_denied")
        print("PASS an unused supplier credit stays separate on native Accounts Payable and sends SmartStock to review",
              flush=True)
        print("PASS internal supplier credit verification links the exact original invoice and keeps both bills and advance unchanged",
              flush=True)
        print("PASS explicit supplier credit GET preserves the exact linked note and leaves the earlier cutoff unchanged",
              flush=True)


class TestSupplierOrders(IntegrationTestCase):
    def setUp(self):
        session = signed_in_as(ADMINISTRATOR)
        session.__enter__()
        self.addCleanup(session.__exit__, None, None, None)
        self.supplier = add_supplier({"company_id": COMPANY_A, "name": "Acme Parts"})["supplier_id"]

    def test_creating_and_listing_a_draft_with_an_audit_entry(self):
        order = create_supplier_order({"company_id": COMPANY_A, "supplier_id": self.supplier, "product_id": PRODUCT_A, "quantity": 40})
        self.assertEqual((order["status"], order["quantity"], order["supplier"]), ("draft", 40, "Acme Parts"))
        item = frappe.db.get_value("SmartStock Company Product", PRODUCT_A, "item")
        labels = ("RAM-001", frappe.db.get_value("Item", item, "item_name"))
        self.assertEqual((order["lines"][0]["sku"], order["lines"][0]["product_name"]), labels)
        frappe.db.set_value("SmartStock Company Product", PRODUCT_A, "active", 0)
        with acting_as(VIEWER):
            listed = list_supplier_orders(COMPANY_A)["orders"]
            self.assertEqual(len(listed), 1)
            self.assertEqual((listed[0]["lines"][0]["sku"], listed[0]["lines"][0]["product_name"]), labels)
        self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "action": "supplier_order_created"}), 1)

    def test_exact_supplier_order_lookup_returns_only_the_requested_order(self):
        from uuid import uuid4

        request = {"company_id": COMPANY_A, "supplier_id": self.supplier, "product_id": PRODUCT_A}
        first = create_supplier_order({**request, "quantity": 1})
        second = create_supplier_order({**request, "quantity": 2})
        with acting_as(VIEWER):
            listed = list_supplier_orders(COMPANY_A, first["order_id"])["orders"]
            self.assertEqual([row["order_id"] for row in listed], [first["order_id"]])
            self.assertEqual(listed[0]["receipt_stock_entries"], [])
            self.assertEqual(list_supplier_orders(COMPANY_A, str(uuid4()))["orders"], [])
            self.assertEqual(code(self, lambda: list_supplier_orders(COMPANY_A, "")), "validation_error")
        self.assertEqual({row["order_id"] for row in list_supplier_orders(COMPANY_A)["orders"]},
                         {first["order_id"], second["order_id"]})

    def test_bad_supplier_product_and_quantity_are_rejected(self):
        import uuid

        self.assertEqual(code(self, lambda: create_supplier_order({"company_id": COMPANY_A, "supplier_id": str(uuid.uuid4()), "product_id": PRODUCT_A, "quantity": 1})), "validation_error")
        self.assertEqual(code(self, lambda: create_supplier_order({"company_id": COMPANY_A, "supplier_id": self.supplier, "product_id": str(uuid.uuid4()), "quantity": 1})), "validation_error")
        for bad in (0, -5, "40", 1000001):
            self.assertEqual(code(self, lambda b=bad: create_supplier_order({"company_id": COMPANY_A, "supplier_id": self.supplier, "product_id": PRODUCT_A, "quantity": b})), "validation_error")

    def test_other_roles_cannot_create(self):
        with acting_as(VIEWER):
            self.assertEqual(code(self, lambda: create_supplier_order({"company_id": COMPANY_A, "supplier_id": self.supplier, "product_id": PRODUCT_A, "quantity": 1})), "permission_denied")
        self.assertEqual(list_supplier_orders(COMPANY_A)["orders"], [])

    def test_agreed_price_is_binding_on_multiple_receipts_even_after_flag_is_disabled(self):
        from uuid import uuid4

        request = {"company_id": COMPANY_A, "supplier_id": self.supplier, "agreed_currency": "EUR",
                   "operation_reference": str(uuid4()),
                   "lines": [{"product_id": PRODUCT_A, "quantity": 10, "agreed_unit_rate": "100.0000"}]}
        with patch.dict(frappe.conf):
            frappe.conf.pop(SUPPLIER_PRICE_AGREEMENT_PROFILE, None)
            self.assertNotIn("pricing_currency", list_supplier_orders(COMPANY_A))
            self.assertEqual(code(self, lambda: create_supplier_order(request)), "permission_denied")
        with patch.dict(frappe.conf, {SUPPLIER_PRICE_AGREEMENT_PROFILE: {COMPANY_A: True}}):
            self.assertEqual(list_supplier_orders(COMPANY_A)["pricing_currency"], "EUR")
            with acting_as(SINGLE_RECEIVER):
                self.assertNotIn("pricing_currency", list_supplier_orders(COMPANY_A))
            self.assertEqual(code(self, lambda: create_supplier_order({**request, "agreed_currency": "USD"})), "validation_error")
            order = create_supplier_order(request)["order_id"]
        canonical_retry = {**request, "lines": [{**request["lines"][0], "agreed_unit_rate": "100"}]}
        changed = {**request, "lines": [{**request["lines"][0], "agreed_unit_rate": "110"}]}
        self.assertEqual(code(self, lambda: create_supplier_order(changed)), "idempotency_conflict")
        self.assertEqual(frappe.db.get_value("SmartStock Supplier Order", order, "agreed_currency"), "EUR")
        self.assertEqual(frappe.db.get_value("SmartStock Supplier Order Line", {"parent": order}, "agreed_unit_rate"), "100")
        first = {"company_id": COMPANY_A, "order_id": order, "location_id": LOCATION_A1_A01,
                 "reference": "AGREED-R1", "lines": [{"product_id": PRODUCT_A, "quantity": 6}]}
        frappe.db.set_value("SmartStock Company Product", PRODUCT_A, "approved_rate", 150)
        with patch.dict(frappe.conf):
            frappe.conf.pop(SUPPLIER_PRICE_AGREEMENT_PROFILE, None)
            self.assertEqual(create_supplier_order(canonical_retry)["order_id"], order)
            original = list_supplier_orders(COMPANY_A)["orders"][0]
            self.assertEqual((original["agreed_currency"], original["lines"][0]["agreed_unit_rate"]), ("EUR", "100"))
            with acting_as(SINGLE_RECEIVER):
                restricted = list_supplier_orders(COMPANY_A)["orders"][0]
                self.assertNotIn("agreed_currency", restricted)
                self.assertNotIn("agreed_unit_rate", restricted["lines"][0])
            receipt1 = receive_supplier_order(first)
            self.assertEqual(receipt1["status"], "partial")
            self.assertEqual(receive_supplier_order(first)["receipt_stock_entry"], receipt1["receipt_stock_entry"])
            frappe.db.set_value("SmartStock Company Product", PRODUCT_A, "approved_rate", 110)
            receipt2 = receive_supplier_order({**first, "reference": "AGREED-R2", "lines": [{"product_id": PRODUCT_A, "quantity": 4}]})
        self.assertEqual(receipt2["status"], "received")
        rows = [frappe.get_doc("Stock Entry", receipt["receipt_stock_entry"]).items[0] for receipt in (receipt1, receipt2)]
        self.assertEqual([(int(row.qty), Decimal(str(row.basic_rate))) for row in rows], [(6, Decimal(100)), (4, Decimal(100))])

    def test_proposed_supplier_price_is_pending_and_only_for_verified_open_units(self):
        from uuid import uuid4

        from smartstock.supplier_amendment_requests import PROPOSAL, PROPOSAL_PROFILE, propose_outstanding_price, supplier_price_snapshot

        flags = {SUPPLIER_PRICE_AGREEMENT_PROFILE: {COMPANY_A: True}, PROPOSAL_PROFILE: {COMPANY_A: True}}
        with patch.dict(frappe.conf, flags):
            draft = {"company_id": COMPANY_A, "supplier_id": self.supplier, "agreed_currency": "EUR",
                     "operation_reference": str(uuid4()), "lines": [{"product_id": PRODUCT_A, "quantity": 10, "agreed_unit_rate": "100"}]}
            order = create_supplier_order(draft)["order_id"]
            received = {"company_id": COMPANY_A, "order_id": order, "location_id": LOCATION_A1_A01,
                        "reference": "PROPOSE-FIRST", "lines": [{"product_id": PRODUCT_A, "quantity": 6}]}
            receive_supplier_order(received)
            snapshot = supplier_price_snapshot(COMPANY_A, order, PRODUCT_A)
            self.assertEqual((snapshot["open_units"], snapshot["unit_rate"], snapshot["price_revision"]), (4, "100", 1))
            proposal = {"company_id": COMPANY_A, "order_id": order, "product_id": PRODUCT_A,
                        "operation_reference": str(uuid4()), "expected_open_units": snapshot["open_units"],
                        "expected_price_revision": snapshot["price_revision"], "expected_currency": snapshot["currency"],
                        "expected_unit_rate": snapshot["unit_rate"], "proposed_unit_rate": "110", "reason": "Supplier advised new offer"}
            native = ("Stock Entry", "Stock Ledger Entry", "Purchase Invoice", "GL Entry")
            before = [frappe.db.count(doctype) for doctype in native]
            pending = propose_outstanding_price(proposal)
            self.assertEqual((pending["status"], pending["open_units"], pending["proposed_unit_rate"]), ("pending", 4, "110"))
            self.assertEqual(propose_outstanding_price(proposal), pending)
            self.assertEqual(supplier_price_snapshot(COMPANY_A, order, PRODUCT_A)["pending_proposal_id"], pending["proposal_id"])
            self.assertEqual(code(self, lambda: propose_outstanding_price({**proposal, "operation_reference": str(uuid4())})), "supplier_price_proposal_exists")
            self.assertEqual([frappe.db.count(doctype) for doctype in native], before)
            self.assertEqual(frappe.db.count(PROPOSAL, {"supplier_order": order}), 1)
            self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "action": "supplier_price_proposed"}), 1)
            with acting_as(SINGLE_RECEIVER):
                self.assertEqual(code(self, lambda: supplier_price_snapshot(COMPANY_A, order, PRODUCT_A)), "permission_denied")
            later = receive_supplier_order({**received, "reference": "PROPOSE-LATER", "lines": [{"product_id": PRODUCT_A, "quantity": 1}]})
            self.assertEqual(Decimal(str(frappe.get_doc("Stock Entry", later["receipt_stock_entry"]).items[0].basic_rate)), Decimal(100))
            self.assertEqual(propose_outstanding_price(proposal), pending)
            self.assertEqual(code(self, lambda: propose_outstanding_price({**proposal, "operation_reference": str(uuid4())})), "stale_price_proposal")
            self.assertEqual(frappe.db.count(PROPOSAL, {"supplier_order": order}), 1)

    def test_independent_price_approval_changes_only_future_receipts_and_replay_does_nothing(self):
        from uuid import uuid4

        from smartstock.fixture_data import OWNER
        from smartstock.restore_supplier_evidence import supplier_evidence_snapshot
        from smartstock.supplier_amendment_requests import PROPOSAL_PROFILE, propose_outstanding_price
        from smartstock.supplier_amendment_reviews import APPROVED_PRICE_PROFILE, approve_supplier_proposal, supplier_price_review

        flags = {SUPPLIER_PRICE_AGREEMENT_PROFILE: {COMPANY_A: True}, PROPOSAL_PROFILE: {COMPANY_A: True},
                 APPROVED_PRICE_PROFILE: {COMPANY_A: True}}
        with patch.dict(frappe.conf, flags):
            order = create_supplier_order({"company_id": COMPANY_A, "supplier_id": self.supplier, "agreed_currency": "EUR",
                                          "operation_reference": str(uuid4()), "lines": [{"product_id": PRODUCT_A, "quantity": 10,
                                                                                           "agreed_unit_rate": "100"}]})["order_id"]
            receive = {"company_id": COMPANY_A, "order_id": order, "location_id": LOCATION_A1_A01}
            original = receive_supplier_order({**receive, "reference": "PRICE-ORIGINAL", "lines": [{"product_id": PRODUCT_A, "quantity": 6}]})
            proposal = propose_outstanding_price({"company_id": COMPANY_A, "order_id": order, "product_id": PRODUCT_A,
                "operation_reference": str(uuid4()), "expected_open_units": 4, "expected_price_revision": 1, "expected_currency": "EUR",
                "expected_unit_rate": "100", "proposed_unit_rate": "110", "reason": "Later supplier offer"})
            review = {"company_id": COMPANY_A, "proposal_id": proposal["proposal_id"], "review_reason": "Confirmed later lot rate independently"}
            self.assertEqual(code(self, lambda: approve_supplier_proposal(review)), "permission_denied")
            doctypes = ("Stock Entry", "Stock Ledger Entry", "Purchase Invoice", "GL Entry")
            before = [frappe.db.count(doctype) for doctype in doctypes]
            with acting_as(OWNER):
                initial = supplier_price_review(COMPANY_A, proposal["proposal_id"])
                self.assertEqual((initial["state"], initial["open_units"], initial["proposed_unit_rate"]), ("pending", 4, "110"))
                approved = approve_supplier_proposal(review)
                self.assertEqual(supplier_price_review(COMPANY_A, proposal["proposal_id"])["state"], "approved")
                self.assertEqual(approve_supplier_proposal(review), approved)
                self.assertEqual(code(self, lambda: approve_supplier_proposal({**review, "review_reason": "Different review"})), "idempotency_conflict")
            self.assertEqual((approved["status"], approved["price_revision"]), ("approved", 2))
            self.assertEqual([frappe.db.count(doctype) for doctype in doctypes], before)
            self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "action": "supplier_price_approved"}), 1)
            self.assertEqual(supplier_evidence_snapshot(COMPANY_A)["price_proposals"]["count"], 1)
            # Disabling new approvals does not undo the price already authorized for the remaining units.
            with patch.dict(frappe.conf, {APPROVED_PRICE_PROFILE: {COMPANY_A: False}}):
                later = receive_supplier_order({**receive, "reference": "PRICE-LATER"})
            head = frappe.db.get_value("SmartStock Supplier Order Line", {"parent": order},
                                      ["agreed_unit_rate", "effective_unit_rate", "price_revision"], as_dict=True)
            self.assertEqual((head.agreed_unit_rate, head.effective_unit_rate, head.price_revision), ("100", "110", 2))
            rows = [frappe.get_doc("Stock Entry", r["receipt_stock_entry"]).items[0] for r in (original, later)]
            self.assertEqual([(int(row.qty), Decimal(str(row.basic_rate))) for row in rows], [(6, Decimal(100)), (4, Decimal(110))])


class TestSupplierReceipt(IntegrationTestCase):
    def test_serialized_supplier_receipt_checks_tracking_on_replay(self):
        from smartstock.catalog import create_product

        frappe.db.set_single_value("Stock Settings", "enable_serial_and_batch_no_for_item", 1)
        product = create_product({"company_id": COMPANY_A, "sku": "SUP-GPU", "name": "GPU",
                                  "unit_code": "pcs", "approved_rate": "50", "tracking": "serial_batch"})
        line = {"product_id": product["product_id"], "quantity": 2}
        order = create_supplier_order({"company_id": COMPANY_A, "supplier_id": self.supplier, "lines": [line]})
        self.assertTrue(order["lines"][0]["has_serial_no"])
        request = {"company_id": COMPANY_A, "order_id": order["order_id"], "location_id": LOCATION_A1_A01,
                   "reference": "supplier-serial", "lines": [line]}
        self.assertEqual(code(self, lambda: receive_supplier_order(request)), "validation_error")
        line.update(serial_numbers=["SUP-1", "SUP-2"], batch_number="SUP-LOT")
        result = receive_supplier_order(request)
        self.assertEqual(result["receipt_stock_entry"], receive_supplier_order(request)["receipt_stock_entry"])
        line["serial_numbers"] = ["SUP-1", "SUP-3"]
        self.assertEqual(code(self, lambda: receive_supplier_order(request)), "idempotency_conflict")

    def setUp(self):
        session = signed_in_as(ADMINISTRATOR)
        session.__enter__()
        self.addCleanup(session.__exit__, None, None, None)
        self.supplier = add_supplier({"company_id": COMPANY_A, "name": "Acme Parts"})["supplier_id"]
        self.order = create_supplier_order({"company_id": COMPANY_A, "supplier_id": self.supplier, "product_id": PRODUCT_A, "quantity": 4})["order_id"]

    def shelf_stock(self):
        shelf = frappe.db.get_value("SmartStock Location", LOCATION_A1_A01, "erpnext_warehouse")
        item = frappe.db.get_value("SmartStock Company Product", PRODUCT_A, "item")
        return int(frappe.db.get_value("Bin", {"warehouse": shelf, "item_code": item}, "actual_qty") or 0)

    def test_receiving_adds_the_stock_once_and_the_order_is_received(self):
        before = self.shelf_stock()
        done = receive_supplier_order({"company_id": COMPANY_A, "order_id": self.order, "location_id": LOCATION_A1_A01})
        self.assertEqual((done["status"], self.shelf_stock()), ("received", before + 4))
        again = receive_supplier_order({"company_id": COMPANY_A, "order_id": self.order, "location_id": LOCATION_A1_A01})
        self.assertEqual((again["stock_entry"], self.shelf_stock()), (done["stock_entry"], before + 4))
        self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "action": "supplier_order_received"}), 1)

    def test_a_wrong_order_or_shelf_is_rejected_and_other_roles_cannot_receive(self):
        import uuid

        before = self.shelf_stock()
        self.assertEqual(code(self, lambda: receive_supplier_order({"company_id": COMPANY_A, "order_id": str(uuid.uuid4()), "location_id": LOCATION_A1_A01})), "order_not_found")
        self.assertEqual(code(self, lambda: receive_supplier_order({"company_id": COMPANY_A, "order_id": self.order, "location_id": str(uuid.uuid4())})), "location_not_found")
        with acting_as(VIEWER):
            self.assertEqual(code(self, lambda: receive_supplier_order({"company_id": COMPANY_A, "order_id": self.order, "location_id": LOCATION_A1_A01})), "permission_denied")
        self.assertEqual(self.shelf_stock(), before)

    def test_a_product_without_an_approved_rate_cannot_be_received(self):
        from smartstock.catalog import create_product

        product = create_product({"company_id": COMPANY_A, "sku": "NORATE-1", "name": "No rate", "unit_code": "pcs"})["product_id"]
        order = create_supplier_order({"company_id": COMPANY_A, "supplier_id": self.supplier, "product_id": product, "quantity": 1})["order_id"]
        self.assertEqual(code(self, lambda: receive_supplier_order({"company_id": COMPANY_A, "order_id": order, "location_id": LOCATION_A1_A01})), "receipt_rate_missing")


class TestSupplierInvoice(IntegrationTestCase):
    def setUp(self):
        session = signed_in_as(ADMINISTRATOR)
        session.__enter__()
        self.addCleanup(session.__exit__, None, None, None)
        self.supplier = add_supplier({"company_id": COMPANY_A, "name": "Acme Parts"})["supplier_id"]
        self.order = create_supplier_order({"company_id": COMPANY_A, "supplier_id": self.supplier, "product_id": PRODUCT_A, "quantity": 4})["order_id"]

    def test_the_invoice_must_match_the_order_and_is_recorded_once(self):
        receive_supplier_order({"company_id": COMPANY_A, "order_id": self.order, "location_id": LOCATION_A1_A01})
        rate = frappe.db.get_value("SmartStock Company Product", PRODUCT_A, "approved_rate")
        expected = float(rate) * 4
        self.assertEqual(code(self, lambda: record_supplier_invoice({"company_id": COMPANY_A, "order_id": self.order, "amount": str(expected + 1), "reference": "INV-1"})), "validation_error")
        done = record_supplier_invoice({"company_id": COMPANY_A, "order_id": self.order, "amount": str(expected), "reference": "INV-1"})
        self.assertEqual((done["invoice_amount"], done["invoice_reference"]), (str(expected), "INV-1"))
        again = record_supplier_invoice({"company_id": COMPANY_A, "order_id": self.order, "amount": str(expected), "reference": "INV-1"})
        self.assertEqual(again["invoice_reference"], "INV-1")
        self.assertEqual(code(self, lambda: record_supplier_invoice({"company_id": COMPANY_A, "order_id": self.order, "amount": str(expected), "reference": "INV-2"})), "idempotency_conflict")
        self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "action": "supplier_invoice_recorded"}), 1)

    def test_bill_uses_posted_lot_values_after_catalog_rate_changes_without_receiving_again(self):
        from smartstock.catalog import update_product

        order = {"company_id": COMPANY_A, "order_id": self.order}
        scope = {**order, "location_id": LOCATION_A1_A01, "lines": [{"product_id": PRODUCT_A, "quantity": 2}]}
        update_product({"company_id": COMPANY_A, "product_id": PRODUCT_A, "approved_rate": "10.00"})
        part = receive_supplier_order({**scope, "reference": "LOT-FIRST"})
        self.assertEqual(part["status"], "partial")
        update_product({"company_id": COMPANY_A, "product_id": PRODUCT_A, "approved_rate": "12.00"})
        last = receive_supplier_order({**scope, "reference": "LOT-SECOND"})
        self.assertEqual(last["status"], "received")
        self.assertNotEqual(last["receipt_stock_entry"], part["receipt_stock_entry"])
        update_product({"company_id": COMPANY_A, "product_id": PRODUCT_A, "approved_rate": "20.00"})
        receipts = list_supplier_receipts(COMPANY_A, self.order)["receipts"]
        self.assertEqual([row["posted_cost"] for row in receipts],
                         [{"amount": "20.00", "currency": "EUR"}, {"amount": "24.00", "currency": "EUR"}])
        with acting_as(SINGLE_RECEIVER):
            staff = list_supplier_receipts(COMPANY_A, self.order)["receipts"]
            self.assertEqual([row["stock_entry"] for row in staff], [row["stock_entry"] for row in receipts])
            self.assertTrue(all("posted_cost" not in row and "posted_cost_unavailable" not in row for row in staff))
        before = (frappe.db.count("Stock Ledger Entry"), frappe.db.count("Stock Entry"))
        bill = {**order, "amount": "44.00", "reference": "LOT-BILL"}
        self.assertEqual(code(self, lambda: record_supplier_invoice({**bill, "amount": "80.00"})), "validation_error")
        saved = record_supplier_invoice(bill)
        self.assertEqual(record_supplier_invoice(bill), saved)
        self.assertEqual(Decimal(saved["invoice_amount"]), Decimal("44.00"))
        self.assertEqual((frappe.db.count("Stock Ledger Entry"), frappe.db.count("Stock Entry")), before)
        for receipt, rate in ((part, Decimal("10.00")), (last, Decimal("12.00"))):
            posted = frappe.get_doc("Stock Entry", receipt["receipt_stock_entry"])
            self.assertEqual((Decimal(str(posted.items[0].basic_rate)), int(posted.items[0].qty)), (rate, 2))

    def test_preview_matches_one_partial_receipt_lot_without_creating_a_bill(self):
        from smartstock.catalog import update_product

        order = {"company_id": COMPANY_A, "order_id": self.order}
        update_product({"company_id": COMPANY_A, "product_id": PRODUCT_A, "approved_rate": "10.00"})
        received = receive_supplier_order({
            **order, "location_id": LOCATION_A1_A01, "reference": "PREVIEW-R1",
            "lines": [{"product_id": PRODUCT_A, "quantity": 2}],
        })
        entry = frappe.get_doc("Stock Entry", received["receipt_stock_entry"])
        line = entry.items[0].name
        selected = {**order, "lines": [{"receipt_line_id": line, "quantity": 2}]}
        update_product({"company_id": COMPANY_A, "product_id": PRODUCT_A, "approved_rate": "25.00"})
        doctypes = ("Stock Ledger Entry", "Stock Entry", "Purchase Invoice", "GL Entry")
        before = [frappe.db.count(doctype) for doctype in doctypes]
        # The browser fixture opts in during setup. Prove the real default with
        # the key absent, then restore the fixture profile for the other checks.
        with patch.dict(frappe.conf):
            frappe.conf.pop(SUPPLIER_BILL_PREVIEW_PROFILE, None)
            self.assertEqual(code(self, lambda: preview_supplier_bill(selected)), "permission_denied")
            self.assertNotIn("bill_preview_lines", list_supplier_receipts(COMPANY_A, self.order)["receipts"][0])
        with patch.dict(frappe.conf, {SUPPLIER_BILL_PREVIEW_PROFILE: {COMPANY_A: True}}):
            expected_line = {"receipt_line_id": line, "quantity": 2, "unit_rate": str(Decimal(str(entry.items[0].basic_rate))),
                             "sku": "RAM-001"}
            self.assertEqual(list_supplier_receipts(COMPANY_A, self.order)["receipts"][0]["bill_preview_lines"], [expected_line])
            self.assertEqual(preview_supplier_bill(selected), {
                "order_id": self.order, "currency": "EUR", "receipt_subtotal": "20.00", "posted": False,
                "lines": [{"receipt_line_id": line, "stock_entry": entry.name, "quantity": 2,
                           "unit_rate": str(Decimal(str(entry.items[0].basic_rate))), "subtotal": "20.00"}],
            })
            excessive = {**selected, "lines": [{"receipt_line_id": line, "quantity": 3}]}
            self.assertEqual(code(self, lambda: preview_supplier_bill(excessive)), "bill_exceeds_unbilled")
            with acting_as(SINGLE_RECEIVER):
                self.assertEqual(code(self, lambda: preview_supplier_bill(selected)), "permission_denied")
                self.assertNotIn("bill_preview_lines", list_supplier_receipts(COMPANY_A, self.order)["receipts"][0])
            self.assertEqual(code(self, lambda: record_supplier_invoice({
                **order, "amount": "20.00", "reference": "PREVIEW-IS-NOT-A-BILL",
            })), "order_state")
        self.assertEqual([frappe.db.count(doctype) for doctype in doctypes], before)

    def test_prospective_native_receipt_has_exact_landed_cost_candidate_without_posting_a_voucher(self):
        from smartstock.catalog import create_product
        from smartstock.access import require_company_access
        from smartstock.supplier_purchase_receipt_evidence import ExpectedReceiptLine, NativeReceiptLine, verified_native_receipt_lines

        company = frappe.db.get_value("SmartStock Company", COMPANY_A, "company")
        product_id = create_product({"company_id": COMPANY_A, "sku": "LCV-NATIVE-REHEARSAL", "name": "Synthetic freight fixture",
                                     "unit_code": "pcs"})["product_id"]
        item = frappe.db.get_value("SmartStock Company Product", product_id, "item")
        unit = frappe.db.get_value("Item", item, "stock_uom")
        shelf = frappe.db.get_value("SmartStock Location", LOCATION_A1_A01, "erpnext_warehouse")
        access = require_company_access(COMPANY_A)
        with _as_erpnext():
            supplier = frappe.get_doc({"doctype": "Supplier", "supplier_name": "Synthetic LCV rehearsal supplier",
                                       "supplier_type": "Company", "supplier_group": frappe.db.get_value("Supplier Group", {"is_group": 0}, "name")
                                       }).insert(ignore_permissions=True)
            native = frappe.get_doc({"doctype": "Purchase Receipt", "company": company, "supplier": supplier.name,
                                     "currency": "EUR", "conversion_rate": 1, "items": [{"item_code": item, "qty": 2,
                                      "received_qty": 2, "rate": 10, "warehouse": shelf, "uom": unit,
                                      "stock_uom": unit, "conversion_factor": 1}]})
            native.flags.ignore_permissions = True
            native.insert()
            native.submit()
            before = (frappe.db.count("Landed Cost Voucher"), frappe.db.count("Stock Ledger Entry", {"item_code": item}))
            voucher = frappe.get_doc({"doctype": "Landed Cost Voucher", "company": company,
                                      "purchase_receipts": [{"receipt_document_type": "Purchase Receipt", "receipt_document": native.name}]})
            voucher.validate_receipt_documents()
            voucher.get_items_from_purchase_receipts()
            self.assertEqual(len(voucher.items), 1)
            row = voucher.items[0]
            self.assertEqual((row.receipt_document, row.purchase_receipt_item, row.item_code, int(row.qty)),
                             (native.name, native.items[0].name, item, 2))
            self.assertEqual(verified_native_receipt_lines(access, native.name, supplier.name, shelf,
                [ExpectedReceiptLine(product_id, 2, Decimal(10))]),
                (NativeReceiptLine(native.name, native.items[0].name, product_id, 2, Decimal(10)),))
            self.assertEqual(code(self, lambda: verified_native_receipt_lines(access, native.name, supplier.name, shelf,
                [ExpectedReceiptLine(product_id, 3, Decimal(10))])), "native_receipt_evidence_unverified")
            self.assertGreater(before[1], 0)
            self.assertEqual((frappe.db.count("Landed Cost Voucher"), frappe.db.count("Stock Ledger Entry", {"item_code": item})), before)

    def test_mixed_native_receipt_quarantines_rejected_units_outside_saleable_balance(self):
        from smartstock.access import require_company_access
        from smartstock.catalog import create_product
        from smartstock.fixture_data import WAREHOUSE_A1
        from smartstock.orders import _allocate, _shelves
        from smartstock.stock_reads import list_balances
        from smartstock.supplier_purchase_receipt_evidence import ExpectedReceiptLine, verified_native_receipt_lines

        company = frappe.db.get_value("SmartStock Company", COMPANY_A, "company")
        product = create_product({"company_id": COMPANY_A, "sku": "NATIVE-MIXED-RECEIPT", "name": "Synthetic damaged delivery",
                                  "unit_code": "pcs"})["product_id"]
        item = frappe.db.get_value("SmartStock Company Product", product, "item")
        unit = frappe.db.get_value("Item", item, "stock_uom")
        shelf = frappe.db.get_value("SmartStock Location", LOCATION_A1_A01, "erpnext_warehouse")
        parent = frappe.db.get_value("Warehouse", shelf, "parent_warehouse")
        access = require_company_access(COMPANY_A)
        with _as_erpnext():
            quarantine = frappe.get_doc({"doctype": "Warehouse", "warehouse_name": "Mixed Receipt Fixture Quarantine",
                                         "parent_warehouse": parent, "is_group": 0, "company": company}).insert(ignore_permissions=True)
            supplier = frappe.get_doc({"doctype": "Supplier", "supplier_name": "Synthetic mixed delivery supplier",
                                       "supplier_type": "Company", "supplier_group": frappe.db.get_value("Supplier Group", {"is_group": 0}, "name")
                                       }).insert(ignore_permissions=True)
            receipt = frappe.get_doc({"doctype": "Purchase Receipt", "company": company, "supplier": supplier.name,
                                      "currency": "EUR", "conversion_rate": 1, "rejected_warehouse": quarantine.name,
                                      "items": [{"item_code": item, "qty": 5, "received_qty": 6, "rejected_qty": 1,
                                                 "rate": 10, "warehouse": shelf, "rejected_warehouse": quarantine.name,
                                                 "uom": unit, "stock_uom": unit, "conversion_factor": 1}]})
            receipt.flags.ignore_permissions = True
            receipt.insert()
            receipt.submit()
        self.assertEqual(tuple(int(receipt.items[0].get(field)) for field in ("received_qty", "qty", "rejected_qty")), (6, 5, 1))
        ledger_filter = {"item_code": item, "voucher_type": "Purchase Receipt", "voucher_no": receipt.name, "is_cancelled": 0}
        movements = frappe.get_all("Stock Ledger Entry", ledger_filter, ["warehouse", "actual_qty"])
        self.assertCountEqual([(row.warehouse, int(row.actual_qty)) for row in movements], [(shelf, 5), (quarantine.name, 1)])
        for native_warehouse, quantity in ((shelf, 5), (quarantine.name, 1)):
            actual = frappe.db.get_value("Bin", {"item_code": item, "warehouse": native_warehouse}, "actual_qty")
            self.assertEqual(Decimal(str(actual)), Decimal(quantity))
        # Stock reads follow warehouse assignments. The fixture administrator has none.
        unassigned = list_balances(COMPANY_A, product_id=product)["balances"][0]
        self.assertEqual((Decimal(unassigned["available_quantity"]), unassigned["locations"]), (Decimal(0), []))
        with acting_as(SINGLE_RECEIVER):
            balance = list_balances(COMPANY_A, product_id=product, warehouse_id=WAREHOUSE_A1)["balances"][0]
        self.assertEqual(Decimal(balance["available_quantity"]), Decimal(5))
        self.assertEqual([row["location_id"] for row in balance["locations"]], [LOCATION_A1_A01])
        shelves = _shelves(COMPANY_A)
        self.assertNotIn(quarantine.name, shelves)
        self.assertEqual(_allocate(item, 6, shelves, {}), ([(shelf, 5)], 1))
        for expected_quantity in (5, 6, 5):
            self.assertEqual(code(self, lambda: verified_native_receipt_lines(access, receipt.name, supplier.name, shelf,
                [ExpectedReceiptLine(product, expected_quantity, Decimal(10))])), "native_receipt_evidence_unverified")
        self.assertEqual(frappe.db.count("Stock Ledger Entry", ledger_filter), 2)

    def test_incoming_putaway_hold_is_not_allocatable_until_native_transfer(self):
        import re
        from uuid import uuid4

        from smartstock.access import require_company_access
        from smartstock.catalog import create_product
        from smartstock.fixture_data import LOCATION_A2_A01, WAREHOUSE_A1, WAREHOUSE_A2
        from smartstock.orders import _allocate, _shelves
        from smartstock.putaway_movement import PutAwayMovement, verified_putaway_movement
        from smartstock.putaway_preview import SOURCE_PROFILE, putaway_fixture_preview
        from smartstock.putaway_recovery import PutAwayHistory, PutAwayIntent, PutAwayReview, review_putaway
        from smartstock.putaway_route import ROUTE_PROFILE, resolve_putaway_route
        from smartstock.putaway_rehearsal import post_putaway_rehearsal
        from smartstock.putaway_register import DOCTYPE, operation_key, recover_registered_putaway
        from smartstock.restore_fixture import FIXTURE_SITE
        from smartstock.stock_reads import list_balances
        from smartstock.supplier_purchase_receipt_evidence import ExpectedReceiptLine, NativeReceiptLine, verified_native_receipt_lines

        if not frappe.in_test or not re.fullmatch(FIXTURE_SITE, frappe.local.site):
            self.skipTest("Incoming put-away rehearsal is limited to a disposable site.")
        access = require_company_access(COMPANY_A)
        company = access.erpnext_company
        self.assertEqual(company, "Fixture Company A")
        currency = frappe.db.get_value("Company", company, "default_currency")
        product = create_product({"company_id": COMPANY_A, "sku": "NATIVE-INCOMING-HOLD",
                                  "name": "Synthetic goods awaiting put-away", "unit_code": "pcs"})["product_id"]
        item = frappe.db.get_value("SmartStock Company Product", product, "item")
        uom = frappe.db.get_value("Item", item, "stock_uom")
        shelf = frappe.db.get_value("SmartStock Location", LOCATION_A1_A01, "erpnext_warehouse")
        parent = frappe.db.get_value("Warehouse", shelf, "parent_warehouse")
        parent_name = frappe.db.get_value("Warehouse", parent, "warehouse_name")

        def balance():
            with acting_as(SINGLE_RECEIVER):
                return list_balances(COMPANY_A, product_id=product, warehouse_id=WAREHOUSE_A1)["balances"][0]

        def on_hand(native_warehouse):
            return Decimal(str(frappe.db.get_value("Bin", {"item_code": item, "warehouse": native_warehouse}, "actual_qty") or 0))

        def counts():
            return tuple(frappe.db.count(dt, {"company": company}) for dt in ("Purchase Receipt", "Stock Entry", "Purchase Invoice"))

        before = counts()
        with _as_erpnext():
            hold = frappe.get_doc({"doctype": "Warehouse", "warehouse_name": f"{parent_name} Incoming Hold",
                                  "parent_warehouse": parent, "is_group": 0, "company": company}).insert(ignore_permissions=True)
            supplier = frappe.get_doc({"doctype": "Supplier", "supplier_name": "Synthetic put-away supplier",
                                       "supplier_type": "Company", "supplier_group": frappe.db.get_value("Supplier Group", {"is_group": 0}, "name")
                                       }).insert(ignore_permissions=True)
            receipt = frappe.get_doc({"doctype": "Purchase Receipt", "company": company, "supplier": supplier.name,
                                      "currency": currency, "conversion_rate": 1,
                                      "items": [{"item_code": item, "qty": 4, "received_qty": 4, "rate": 10, "warehouse": hold.name,
                                                 "uom": uom, "stock_uom": uom, "conversion_factor": 1}]})
            receipt.flags.ignore_permissions = True
            receipt.insert()
            receipt.submit()

        # Resolve the configured pair as a real fixture employee before moving any stock.
        # The other warehouse and its shelf are inaccessible to this employee.
        with acting_as(SINGLE_RECEIVER), patch.dict(frappe.conf):
            frappe.conf.pop(ROUTE_PROFILE, None)
            self.assertEqual(code(self, lambda: resolve_putaway_route(COMPANY_A, WAREHOUSE_A1, product, LOCATION_A1_A01)),
                             "putaway_route_unavailable")
            frappe.conf[ROUTE_PROFILE] = {COMPANY_A: {WAREHOUSE_A1: hold.name}}
            route = resolve_putaway_route(COMPANY_A, WAREHOUSE_A1, product, LOCATION_A1_A01)
            self.assertEqual((route.access.actor, route.incoming_hold, route.location_id, route.shelf),
                             (SINGLE_RECEIVER, hold.name, LOCATION_A1_A01, shelf))
            self.assertEqual(code(self, lambda: resolve_putaway_route(COMPANY_A, WAREHOUSE_A2, product, LOCATION_A2_A01)),
                             "permission_denied")
            self.assertEqual(code(self, lambda: resolve_putaway_route(COMPANY_A, WAREHOUSE_A1, product, LOCATION_A2_A01)),
                             "putaway_route_unavailable")
            frappe.conf[ROUTE_PROFILE] = {COMPANY_A: {WAREHOUSE_A1: shelf}}
            self.assertEqual(code(self, lambda: resolve_putaway_route(COMPANY_A, WAREHOUSE_A1, product, LOCATION_A1_A01)),
                             "putaway_route_unavailable")

        shelves = _shelves(COMPANY_A)
        self.assertNotIn(hold.name, shelves)
        self.assertEqual((on_hand(hold.name), on_hand(shelf)), (Decimal(4), Decimal(0)))
        self.assertEqual(Decimal(balance()["available_quantity"]), Decimal(0))
        self.assertEqual(_allocate(item, 4, shelves, {}), ([], 4))
        expected = [ExpectedReceiptLine(product, 4, Decimal(10))]
        evidence = (NativeReceiptLine(receipt.name, receipt.items[0].name, product, 4, Decimal(10)),)
        self.assertEqual(verified_native_receipt_lines(access, receipt.name, supplier.name, hold.name, expected), evidence)
        request = PutAwayIntent(COMPANY_A, "fixture-putaway-1", receipt.name, receipt.items[0].name, item, hold.name, shelf, 2)
        self.assertEqual(review_putaway(request, (), accepted_quantity=4, verified_history=True, verified_route=True),
                         PutAwayReview("new_review_only"))

        with _as_erpnext():
            move = frappe.get_doc({"doctype": "Stock Entry", "stock_entry_type": "Material Transfer", "company": company,
                                   "items": [{"item_code": item, "qty": 2, "s_warehouse": hold.name, "t_warehouse": shelf}]})
            move.flags.ignore_permissions = True
            move.insert()
            move.submit()

        self.assertEqual((on_hand(hold.name), on_hand(shelf)), (Decimal(2), Decimal(2)))
        saleable = balance()
        self.assertEqual(Decimal(saleable["available_quantity"]), Decimal(2))
        self.assertEqual([r["location_id"] for r in saleable["locations"]], [LOCATION_A1_A01])
        self.assertEqual(_allocate(item, 4, shelves, {}), ([(shelf, 2)], 2))
        self.assertEqual(verified_native_receipt_lines(access, receipt.name, supplier.name, hold.name, expected), evidence)
        self.assertEqual(counts(), (before[0] + 1, before[1] + 1, before[2]))

        # Rebuild the synthetic history only after independently checking the native entry.
        ledger_scope = {"voucher_no": move.name, "voucher_type": "Stock Entry", "company": company, "item_code": item,
                        "is_cancelled": 0}
        ledger = frappe.get_all("Stock Ledger Entry", ledger_scope, ["warehouse", "actual_qty"])
        self.assertCountEqual([(row.warehouse, Decimal(str(row.actual_qty))) for row in ledger],
                              [(hold.name, Decimal(-2)), (shelf, Decimal(2))])
        checked = verified_putaway_movement(route, move.name, 2)
        self.assertEqual(checked, PutAwayMovement(move.name, move.items[0].name, 2))
        for voucher, requested in ((move.name, 1), (receipt.name, 2)):
            self.assertEqual(code(self, lambda: verified_putaway_movement(route, voucher, requested)),
                             "putaway_movement_unverified")
        retry = review_putaway(request, (PutAwayHistory(request, checked.voucher),), accepted_quantity=4,
                               verified_history=True, verified_route=True)
        self.assertEqual(retry, PutAwayReview("already_posted", move.name))
        self.assertEqual(counts(), (before[0] + 1, before[1] + 1, before[2]))
        self.assertEqual((on_hand(hold.name), on_hand(shelf)), (Decimal(2), Decimal(2)))

        # Verify the restored schema enforces one company operation key and one record per native voucher.
        indexes = frappe.db.sql("""
            select INDEX_NAME, COLUMN_NAME from INFORMATION_SCHEMA.STATISTICS
            where TABLE_SCHEMA = database() and TABLE_NAME = %s and NON_UNIQUE = 0
            order by INDEX_NAME, SEQ_IN_INDEX
        """, (f"tab{DOCTYPE}",))
        indexed = {}
        for key_name, column_name in indexes:
            indexed.setdefault(key_name, []).append(column_name)
        self.assertIn(["operation_key"], indexed.values())
        self.assertIn(["stock_entry"], indexed.values())

        # Test persistence without adding a public operation or an automatic write path.
        reference = str(uuid4())
        key = operation_key(COMPANY_A, reference)
        self.assertIsNone(recover_registered_putaway(route, reference, receipt.name, receipt.items[0].name, 2))
        record = frappe.get_doc({"doctype": DOCTYPE, "company": COMPANY_A, "operation_ref": reference,
                                 "operation_key": key, "product": product, "warehouse": WAREHOUSE_A1,
                                 "location": LOCATION_A1_A01, "incoming_hold": hold.name, "shelf": shelf,
                                 "source_receipt": receipt.name, "source_detail": receipt.items[0].name, "quantity": 2,
                                 "stock_entry": checked.voucher, "stock_entry_detail": checked.child,
                                 "actor": route.access.actor}).insert(ignore_permissions=True)
        self.assertEqual(frappe.db.get_value(DOCTYPE, record.name, "actor"), SINGLE_RECEIVER)
        self.assertEqual(recover_registered_putaway(route, reference, receipt.name, receipt.items[0].name, 2), checked)
        self.assertEqual(code(self, lambda: recover_registered_putaway(route, reference, receipt.name, receipt.items[0].name, 1)),
                         "idempotency_conflict")
        with self.assertRaisesRegex(frappe.ValidationError, "append-only"):
            record.quantity = 1
            record.save(ignore_permissions=True)
        self.assertEqual(frappe.db.count(DOCTYPE, {"operation_key": key}), 1)
        self.assertEqual(recover_registered_putaway(route, reference, receipt.name, receipt.items[0].name, 2), checked)
        self.assertEqual(counts(), (before[0] + 1, before[1] + 1, before[2]))

        # The next partial request is executed through the isolated posting helper.
        second_ref = str(uuid4())
        second_key = operation_key(COMPANY_A, second_ref)

        def submit_again(ref=second_ref, qty=2, target=LOCATION_A1_A01, source_detail=None):
            return post_putaway_rehearsal(COMPANY_A, WAREHOUSE_A1, product, target, ref,
                                          receipt=receipt.name, receipt_detail=source_detail or receipt.items[0].name,
                                          supplier=supplier.name, accepted_quantity=4, unit_rate=Decimal(10), quantity=qty)

        real_get_doc = frappe.get_doc

        def fail_register(*args, **kwargs):
            if args and isinstance(args[0], dict) and args[0].get("doctype") == DOCTYPE:
                raise RuntimeError("Synthetic register write failure")
            return real_get_doc(*args, **kwargs)

        source_key, review_key = str(uuid4()), str(uuid4())
        config = {
            ROUTE_PROFILE: {COMPANY_A: {WAREHOUSE_A1: hold.name}},
            SOURCE_PROFILE: {COMPANY_A: {WAREHOUSE_A1: {source_key: {
                "product": product, "receipt": receipt.name, "detail": receipt.items[0].name,
                "supplier": supplier.name, "accepted_quantity": 4, "unit_rate": "10.00",
            }}}},
        }

        def read_preview(source=source_key):
            return putaway_fixture_preview(COMPANY_A, WAREHOUSE_A1, product, LOCATION_A1_A01,
                                           source_key=source, review_key=review_key)

        with acting_as(SINGLE_RECEIVER), patch.dict(frappe.conf, config):
            self.assertEqual(read_preview(), {
                "companyId": COMPANY_A, "warehouseId": WAREHOUSE_A1, "locationId": LOCATION_A1_A01,
                "productId": product, "viewerKey": SINGLE_RECEIVER, "receiptLineKey": source_key, "reviewKey": review_key,
                "heldQuantity": 2, "receiptRemaining": 2, "shelfAvailable": 2,
                "sku": "NATIVE-INCOMING-HOLD", "shelfCode": "A-01", "warehouseName": parent_name,
            })
            self.assertEqual(code(self, lambda: read_preview(str(uuid4()))), "putaway_preview_unavailable")
            with patch.object(frappe, "get_doc", side_effect=fail_register):
                with self.assertRaisesRegex(RuntimeError, "Synthetic register write failure"):
                    submit_again()
            self.assertFalse(frappe.db.exists(DOCTYPE, {"operation_key": second_key}))
            self.assertEqual(counts(), (before[0] + 1, before[1] + 1, before[2]))
            self.assertEqual((on_hand(hold.name), on_hand(shelf)), (Decimal(2), Decimal(2)))
            second = submit_again()
            self.assertEqual(submit_again(), second)
            self.assertNotEqual(second.voucher, checked.voucher)
            self.assertEqual(code(self, lambda: submit_again(qty=1)), "idempotency_conflict")
            self.assertEqual(code(self, lambda: submit_again(target=LOCATION_A1_B03)), "idempotency_conflict")
            self.assertEqual(code(self, lambda: submit_again(source_detail="another-receipt-line")),
                             "native_receipt_evidence_unverified")
            self.assertEqual(code(self, lambda: submit_again(str(uuid4()), 1)), "putaway_quantity_unavailable")
            updated = read_preview()
            self.assertEqual((updated["heldQuantity"], updated["receiptRemaining"], updated["shelfAvailable"]), (0, 0, 4))
        with acting_as(VIEWER), patch.dict(frappe.conf, {ROUTE_PROFILE: {COMPANY_A: {WAREHOUSE_A1: hold.name}}}):
            self.assertEqual(code(self, submit_again), "permission_denied")
        self.assertEqual(counts(), (before[0] + 1, before[1] + 2, before[2]))
        self.assertEqual((on_hand(hold.name), on_hand(shelf)), (Decimal(0), Decimal(4)))
        self.assertEqual(frappe.db.count(DOCTYPE, {"operation_key": second_key}), 1)

        # A different receipt of the same SKU adds physical stock to the same bench,
        # but cannot reopen the consumed source line or steal its operation reference.
        with _as_erpnext():
            another = frappe.get_doc({"doctype": "Purchase Receipt", "company": company, "supplier": supplier.name,
                                      "currency": currency, "conversion_rate": 1,
                                      "items": [{"item_code": item, "qty": 3, "received_qty": 3, "rate": 10,
                                                 "warehouse": hold.name, "uom": uom, "stock_uom": uom,
                                                 "conversion_factor": 1}]})
            another.flags.ignore_permissions = True
            another.insert()
            another.submit()
        another_key = str(uuid4())
        config[SOURCE_PROFILE][COMPANY_A][WAREHOUSE_A1][another_key] = {
            "product": product, "receipt": another.name, "detail": another.items[0].name,
            "supplier": supplier.name, "accepted_quantity": 3, "unit_rate": "10.00",
        }

        def submit_another(ref, qty):
            return post_putaway_rehearsal(COMPANY_A, WAREHOUSE_A1, product, LOCATION_A1_A01, ref,
                                          receipt=another.name, receipt_detail=another.items[0].name,
                                          supplier=supplier.name, accepted_quantity=3, unit_rate=Decimal(10), quantity=qty)

        with acting_as(SINGLE_RECEIVER), patch.dict(frappe.conf, config):
            old, new = read_preview(), read_preview(another_key)
            self.assertEqual((old["heldQuantity"], old["receiptRemaining"]), (3, 0))
            self.assertEqual((new["heldQuantity"], new["receiptRemaining"]), (3, 3))
            self.assertEqual(code(self, lambda: submit_again(str(uuid4()), 1)), "putaway_quantity_unavailable")
            self.assertEqual(code(self, lambda: submit_another(second_ref, 2)), "idempotency_conflict")
            self.assertEqual(counts(), (before[0] + 2, before[1] + 2, before[2]))
            distinct_ref = str(uuid4())
            another_move = submit_another(distinct_ref, 1)
            self.assertEqual(submit_another(distinct_ref, 1), another_move)
            self.assertEqual(submit_again(), second)
            self.assertNotEqual(another_move.voucher, second.voucher)
            old, new = read_preview(), read_preview(another_key)
            self.assertEqual((old["heldQuantity"], old["receiptRemaining"], old["shelfAvailable"]), (2, 0, 5))
            self.assertEqual((new["heldQuantity"], new["receiptRemaining"], new["shelfAvailable"]), (2, 2, 5))
        self.assertEqual(counts(), (before[0] + 2, before[1] + 3, before[2]))

        # Simulate an unexpected reservation against the incoming bench on the
        # disposable site. Never use it for put-away, even with an open receipt.
        hold_bin = frappe.db.get_value("Bin", {"item_code": item, "warehouse": hold.name}, "name")
        self.assertTrue(hold_bin)
        self.assertFalse(frappe.db.get_value("Bin", hold_bin, "reserved_stock"))
        blocked_ref = str(uuid4())
        blocked_key = operation_key(COMPANY_A, blocked_ref)
        try:
            frappe.db.set_value("Bin", hold_bin, "reserved_stock", 1)
            with acting_as(SINGLE_RECEIVER), patch.dict(frappe.conf, config):
                self.assertEqual(code(self, lambda: read_preview(another_key)), "putaway_preview_unavailable")
                self.assertEqual(code(self, lambda: submit_another(blocked_ref, 1)), "putaway_quantity_unavailable")
                self.assertFalse(frappe.db.exists(DOCTYPE, {"operation_key": blocked_key}))
                self.assertEqual(counts(), (before[0] + 2, before[1] + 3, before[2]))
                self.assertEqual((on_hand(hold.name), on_hand(shelf)), (Decimal(2), Decimal(5)))
        finally:
            frappe.db.set_value("Bin", hold_bin, "reserved_stock", 0)
        with acting_as(SINGLE_RECEIVER), patch.dict(frappe.conf, config):
            recovered = submit_another(blocked_ref, 1)
            self.assertEqual(submit_another(blocked_ref, 1), recovered)
            self.assertEqual(frappe.db.count(DOCTYPE, {"operation_key": blocked_key}), 1)
            updated = read_preview(another_key)
            self.assertEqual((updated["heldQuantity"], updated["receiptRemaining"], updated["shelfAvailable"]), (1, 1, 6))
        self.assertEqual(counts(), (before[0] + 2, before[1] + 4, before[2]))

        # The optional blind-count gate must refuse a fresh movement to the
        # active count shelf without making delivery recovery unsafe.
        from datetime import datetime, timedelta

        from smartstock.blind_count_baseline import open_quantity_baseline
        from smartstock.blind_count_capture import REHEARSAL_PROFILE
        from smartstock.blind_count_lease import refresh_quantity_count_lease
        from smartstock.putaway_rehearsal import PUTAWAY_COUNT_GUARD_PROFILE
        from smartstock.test_blind_count_baseline import baseline_request

        counted_scope = {**config, REHEARSAL_PROFILE: {COMPANY_A: True}, PUTAWAY_COUNT_GUARD_PROFILE: {COMPANY_A: True}}
        clock = "smartstock.blind_count_lease._utc_now"
        start = datetime(2026, 12, 14, 8, 0)
        counted_ref = str(uuid4())
        with acting_as(SINGLE_RECEIVER), patch.dict(frappe.conf, counted_scope):
            baseline = open_quantity_baseline(baseline_request(product_id=product))["baseline_id"]
            with patch(clock, return_value=start):
                refresh_quantity_count_lease(COMPANY_A, baseline)
                self.assertEqual(code(self, lambda: submit_another(counted_ref, 1)), "count_lease_busy")
                self.assertEqual(submit_another(blocked_ref, 1), recovered)
                self.assertFalse(frappe.db.exists(DOCTYPE, {"operation_key": operation_key(COMPANY_A, counted_ref)}))
                self.assertEqual((on_hand(hold.name), on_hand(shelf)), (Decimal(1), Decimal(6)))
                self.assertEqual(counts(), (before[0] + 2, before[1] + 4, before[2]))
            with patch(clock, return_value=start + timedelta(minutes=15)):
                released = submit_another(counted_ref, 1)
                self.assertEqual(submit_another(counted_ref, 1), released)
        self.assertEqual((on_hand(hold.name), on_hand(shelf)), (Decimal(0), Decimal(7)))
        self.assertEqual(counts(), (before[0] + 2, before[1] + 5, before[2]))

        # A submitted mismatch is different from an idle lease: it still
        # blocks the affected shelf after the lease expires, not the other shelf.
        from smartstock.blind_count_attempts import submit_first_count
        from smartstock.test_blind_count_attempts import attempt_request

        with _as_erpnext():
            third = frappe.get_doc({"doctype": "Purchase Receipt", "company": company, "supplier": supplier.name,
                                    "currency": currency, "conversion_rate": 1,
                                    "items": [{"item_code": item, "qty": 2, "received_qty": 2, "rate": 10,
                                               "warehouse": hold.name, "uom": uom, "stock_uom": uom,
                                               "conversion_factor": 1}]})
            third.flags.ignore_permissions = True
            third.insert()
            third.submit()
        alternate = frappe.db.get_value("SmartStock Location", LOCATION_A1_B03, "erpnext_warehouse")
        pending_ref, alternate_ref = str(uuid4()), str(uuid4())

        def submit_third(ref, location):
            return post_putaway_rehearsal(COMPANY_A, WAREHOUSE_A1, product, location, ref,
                                          receipt=third.name, receipt_detail=third.items[0].name,
                                          supplier=supplier.name, accepted_quantity=2, unit_rate=Decimal(10), quantity=1)

        next_day = start + timedelta(days=1)
        with acting_as(SINGLE_RECEIVER), patch.dict(frappe.conf, counted_scope):
            baseline = open_quantity_baseline(baseline_request(product_id=product))["baseline_id"]
            with patch(clock, return_value=next_day):
                refresh_quantity_count_lease(COMPANY_A, baseline)
                submit_first_count(attempt_request(baseline, 6))
            with patch(clock, return_value=next_day + timedelta(minutes=20)):
                self.assertEqual(code(self, lambda: submit_third(pending_ref, LOCATION_A1_A01)),
                                 "count_discrepancy_pending")
                self.assertEqual(submit_another(counted_ref, 1), released)
                self.assertFalse(frappe.db.exists(DOCTYPE, {"operation_key": operation_key(COMPANY_A, pending_ref)}))
                self.assertEqual(counts(), (before[0] + 3, before[1] + 5, before[2]))
                moved_elsewhere = submit_third(alternate_ref, LOCATION_A1_B03)
                self.assertEqual(submit_third(alternate_ref, LOCATION_A1_B03), moved_elsewhere)
        self.assertEqual((on_hand(hold.name), on_hand(shelf), on_hand(alternate)),
                         (Decimal(1), Decimal(7), Decimal(1)))
        self.assertEqual(counts(), (before[0] + 3, before[1] + 6, before[2]))

    def test_native_quantity_preview_refuses_serial_and_batch_products_without_posting(self):
        import re
        from uuid import uuid4

        from smartstock.catalog import create_product
        from smartstock.fixture_data import WAREHOUSE_A1
        from smartstock.putaway_preview import (
            READ_API_FLAG, list_putaway_operator_fixture_sources, putaway_operator_fixture_preview,
        )
        from smartstock.putaway_register import DOCTYPE
        from smartstock.putaway_route import ROUTE_PROFILE
        from smartstock.restore_fixture import FIXTURE_SITE

        if not frappe.in_test or not re.fullmatch(FIXTURE_SITE, frappe.local.site):
            self.skipTest("Put-away rehearsal requires a disposable site.")
        company = "Fixture Company A"
        frappe.db.set_single_value("Stock Settings", "enable_serial_and_batch_no_for_item", 1)
        products = [
            create_product({"company_id": COMPANY_A, "sku": "PUTAWAY-REVIEW-" + mode,
                            "name": "Synthetic tracked put-away item", "unit_code": "pcs", "tracking": mode})["product_id"]
            for mode in ("serial", "batch")
        ]
        shelf = frappe.db.get_value("SmartStock Location", LOCATION_A1_A01, "erpnext_warehouse")
        parent = frappe.db.get_value("Warehouse", shelf, "parent_warehouse")
        parent_label = frappe.db.get_value("Warehouse", parent, "warehouse_name")
        with _as_erpnext():
            hold = frappe.get_doc({"doctype": "Warehouse", "warehouse_name": f"{parent_label} Incoming Hold",
                                  "parent_warehouse": parent, "is_group": 0, "company": company}).insert(ignore_permissions=True)
        def counts():
            return ([frappe.db.count(dt, {"company": company})
                     for dt in ("Stock Entry", "Stock Ledger Entry", "Purchase Receipt", "Purchase Invoice")],
                    frappe.db.count(DOCTYPE, {"company": COMPANY_A}))
        snapshot = counts()
        with acting_as(SINGLE_RECEIVER), patch.dict(frappe.conf, {
            "allow_tests": True, READ_API_FLAG: True, ROUTE_PROFILE: {COMPANY_A: {WAREHOUSE_A1: hold.name}},
        }):
            for product in products:
                scope = (COMPANY_A, WAREHOUSE_A1, product, LOCATION_A1_A01)
                self.assertEqual(code(self, lambda: list_putaway_operator_fixture_sources(*scope)),
                                 "putaway_identity_review_required")
                self.assertEqual(code(self, lambda: putaway_operator_fixture_preview(
                    *scope, source_key=str(uuid4()), review_key=str(uuid4()))), "putaway_identity_review_required")
        self.assertEqual(counts(), snapshot)

    def test_native_tracked_receipts_separate_waiting_quarantine_and_saleable_shelf(self):
        import re
        from uuid import uuid4

        from smartstock.catalog import create_product
        from smartstock.fixture_data import WAREHOUSE_A1
        from smartstock.orders import _allocate, _shelves
        from smartstock.putaway_preview import READ_API_FLAG, list_putaway_operator_fixture_sources
        from smartstock.putaway_register import DOCTYPE
        from smartstock.putaway_route import ROUTE_PROFILE
        from smartstock.receipt_rules import batch_name
        from smartstock.restore_fixture import FIXTURE_SITE
        from smartstock.supplier_purchase_receipt_evidence import (
            read_current_native_receipt_serials, read_original_native_receipt_serials,
            review_native_incoming_serial_scan,
        )
        from smartstock.tracked_putaway_match import (
            Identity, IdentityReviewRequired, ReceiptLine, reviewed_held_serial_quantity, reviewed_quantity,
        )

        if not frappe.in_test or not re.fullmatch(FIXTURE_SITE, frappe.local.site):
            self.skipTest("Tracked purchase receipt rehearsal requires a disposable site.")
        company = frappe.db.get_value("SmartStock Company", COMPANY_A, "company")
        self.assertEqual(company, "Fixture Company A")
        currency = frappe.db.get_value("Company", company, "default_currency")
        shelf = frappe.db.get_value("SmartStock Location", LOCATION_A1_A01, "erpnext_warehouse")
        parent = frappe.db.get_value("Warehouse", {"name": shelf, "company": company}, "parent_warehouse")
        self.assertTrue(currency and parent)
        nonce = uuid4().hex[:8]
        frappe.db.set_single_value("Stock Settings", "enable_serial_and_batch_no_for_item", 1)
        product = create_product({"company_id": COMPANY_A, "sku": f"HOLD-TRACKED-{nonce}",
                                  "name": "Synthetic tracked incoming hold product", "unit_code": "pcs",
                                  "tracking": "serial_batch"})["product_id"]
        item = frappe.db.get_value("SmartStock Company Product", {"name": product, "company": COMPANY_A}, "item")
        unit = frappe.db.get_value("Item", item, "stock_uom")
        self.assertTrue(item and unit)

        def counts():
            return (
                frappe.db.count("Purchase Receipt", {"company": company}),
                frappe.db.count("Purchase Invoice", {"company": company}),
                frappe.db.count("Stock Entry", {"company": company}),
                frappe.db.count(DOCTYPE, {"company": COMPANY_A}),
            )

        def balance(warehouse):
            return frappe.db.get_value("Bin", {"item_code": item, "warehouse": warehouse}, "actual_qty") or 0

        before = counts()
        shelf_before = balance(shelf)
        selected = Identity(f"TRACK-HOLD-{nonce}-1", "HOLD-LOT-1", 1)
        same_receipt = Identity(f"TRACK-HOLD-{nonce}-2", selected.lot, 1)
        other_receipt = Identity(f"TRACK-HOLD-{nonce}-3", "HOLD-LOT-2", 1)
        manifest = ((selected, same_receipt), (other_receipt,))
        receipts = []
        with _as_erpnext():
            hold_label = frappe.db.get_value("Warehouse", parent, "warehouse_name")
            hold = frappe.get_doc({"doctype": "Warehouse", "warehouse_name": f"{hold_label} Incoming Hold",
                                   "parent_warehouse": parent, "is_group": 0,
                                   "company": company}).insert(ignore_permissions=True).name
            supplier = frappe.get_doc({"doctype": "Supplier", "supplier_name": f"Synthetic tracked receipt {nonce}",
                                       "supplier_type": "Company",
                                       "supplier_group": frappe.db.get_value("Supplier Group", {"is_group": 0}, "name"),
                                       }).insert(ignore_permissions=True).name
            for identities in manifest:
                batch = batch_name(item, identities[0].lot)
                frappe.get_doc({"doctype": "Batch", "batch_id": batch, "item": item}).insert(ignore_permissions=True)
                receipt = frappe.get_doc({
                    "doctype": "Purchase Receipt", "company": company, "supplier": supplier,
                    "currency": currency, "conversion_rate": 1,
                    "items": [{"item_code": item, "qty": len(identities), "received_qty": len(identities), "rate": 10,
                               "warehouse": hold, "uom": unit, "stock_uom": unit, "conversion_factor": 1,
                               "use_serial_batch_fields": 1, "serial_no": "\n".join(part.serial for part in identities),
                               "batch_no": batch}],
                })
                receipt.flags.ignore_permissions = True
                receipt.insert()
                receipt.submit()
                receipts.append((receipt.name, receipt.items[0].name))

        self.assertEqual(counts(), (before[0] + 2, *before[1:]))
        self.assertNotEqual(receipts[0], receipts[1])
        ledger = frappe.get_all(
            "Stock Ledger Entry", {"company": company, "item_code": item, "is_cancelled": 0},
            ["voucher_type", "voucher_no", "voucher_detail_no", "warehouse", "actual_qty", "serial_and_batch_bundle"],
        )
        self.assertCountEqual([(row.voucher_type, row.voucher_no, row.voucher_detail_no, row.warehouse, row.actual_qty)
                               for row in ledger],
                              [("Purchase Receipt", receipt, line, hold, len(identities))
                               for (receipt, line), identities in zip(receipts, manifest, strict=True)])
        movements = {row.voucher_detail_no: row for row in ledger}
        original_evidence = []
        for index, (receipt, line) in enumerate(receipts):
            bundle = movements[line].serial_and_batch_bundle
            self.assertTrue(bundle)
            self.assertTrue(frappe.db.exists("Purchase Receipt Item", {"name": line, "parent": receipt,
                                                                      "serial_and_batch_bundle": bundle}))
            self.assertTrue(frappe.db.exists("Serial and Batch Bundle", {
                "name": bundle, "company": company, "warehouse": hold, "item_code": item,
                "voucher_type": "Purchase Receipt", "voucher_no": receipt, "voucher_detail_no": line,
                "type_of_transaction": "Inward", "docstatus": 1, "is_cancelled": 0, "is_rejected": 0,
                "total_qty": len(manifest[index]),
            }))
            linked = frappe.get_all(
                "Serial and Batch Entry", {"parent": bundle, "parenttype": "Serial and Batch Bundle",
                                           "parentfield": "entries", "docstatus": 1}, ["serial_no", "batch_no", "qty"],
            )
            expected = manifest[index]
            self.assertCountEqual([(native.serial_no, native.batch_no, native.qty) for native in linked],
                                  [(part.serial, batch_name(item, part.lot), 1) for part in expected])
            for native in linked:
                self.assertTrue(frappe.db.exists("Serial No", {"name": native.serial_no, "company": company,
                                                              "item_code": item, "warehouse": hold, "status": "Active",
                                                              "batch_no": native.batch_no}))
            scope = ReceiptLine(COMPANY_A, WAREHOUSE_A1, hold, receipt, line, product)
            identities = read_original_native_receipt_serials(scope, supplier)
            self.assertCountEqual(identities.rows, expected)
            original_evidence.append(identities)
            self.assertEqual(reviewed_quantity(scope, identities, expected), len(expected))
            self.assertEqual(reviewed_quantity(scope, identities, expected[:1]), 1)
            with self.assertRaises(IdentityReviewRequired):
                reviewed_quantity(scope, identities, manifest[1 - index][:1])

        with self.assertRaises(IdentityReviewRequired):
            read_original_native_receipt_serials(
                ReceiptLine(COMPANY_A, WAREHOUSE_A1, hold, receipts[0][0], receipts[1][1], product), supplier,
            )

        shelves = _shelves(COMPANY_A)
        self.assertIn(shelf, shelves)
        self.assertNotIn(hold, shelves)
        self.assertEqual((balance(hold), balance(shelf)), (3, shelf_before))
        self.assertEqual(_allocate(item, 3, shelves, {}), ([], 3))
        with acting_as(SINGLE_RECEIVER), patch.dict(frappe.conf, {
            "allow_tests": True, READ_API_FLAG: True, ROUTE_PROFILE: {COMPANY_A: {WAREHOUSE_A1: hold}},
        }):
            self.assertEqual(code(self, lambda: list_putaway_operator_fixture_sources(
                COMPANY_A, WAREHOUSE_A1, product, LOCATION_A1_A01)), "putaway_identity_review_required")
        self.assertEqual(counts(), (before[0] + 2, *before[1:]))
        self.assertEqual((balance(hold), balance(shelf)), (3, shelf_before))

        # This is a native inventory document on a disposable site, not a
        # SmartStock confirmation route. A unit of the same lot and receipt,
        # and the unit from the unrelated receipt, both stay on hold.
        first = selected
        first_lot = batch_name(item, first.lot)
        with _as_erpnext():
            move = frappe.get_doc({
                "doctype": "Stock Entry", "stock_entry_type": "Material Transfer", "company": company,
                "items": [{"item_code": item, "qty": 1, "s_warehouse": hold, "t_warehouse": shelf,
                           "use_serial_batch_fields": 1, "serial_no": first.serial, "batch_no": first_lot}],
            })
            move.flags.ignore_permissions = True
            move.insert()
            move.submit()

        transfer_ledger = frappe.get_all(
            "Stock Ledger Entry", {"company": company, "item_code": item, "is_cancelled": 0,
                                   "voucher_type": "Stock Entry", "voucher_no": move.name},
            ["voucher_detail_no", "warehouse", "actual_qty", "serial_and_batch_bundle"],
        )
        self.assertCountEqual([(row.voucher_detail_no, row.warehouse, row.actual_qty) for row in transfer_ledger],
                              [(move.items[0].name, hold, -1), (move.items[0].name, shelf, 1)])
        self.assertEqual(len({row.serial_and_batch_bundle for row in transfer_ledger}), 2)
        for row in transfer_ledger:
            self.assertTrue(row.serial_and_batch_bundle)
            native_rows = frappe.get_all(
                "Serial and Batch Entry", {"parent": row.serial_and_batch_bundle, "parentfield": "entries",
                                           "parenttype": "Serial and Batch Bundle", "docstatus": 1},
                ["serial_no", "batch_no", "qty"],
            )
            self.assertEqual([(entry.serial_no, entry.batch_no, entry.qty) for entry in native_rows],
                             [(first.serial, first_lot, row.actual_qty)])
        for identity, warehouse in ((first, shelf), (same_receipt, hold), (other_receipt, hold)):
            self.assertTrue(frappe.db.exists("Serial No", {"name": identity.serial, "item_code": item,
                                                          "company": company, "warehouse": warehouse,
                                                          "batch_no": batch_name(item, identity.lot),
                                                          "status": "Active"}))
        for receipt, child in receipts:
            self.assertTrue(frappe.db.exists("Purchase Receipt Item", {"name": child, "parent": receipt,
                                                                      "serial_and_batch_bundle": movements[child].serial_and_batch_bundle}))
        self.assertEqual((balance(hold), balance(shelf)), (2, shelf_before + 1))
        self.assertEqual(_allocate(item, 3, shelves, {}), ([(shelf, 1)], 2))
        for evidence, remaining in zip(original_evidence, (same_receipt, other_receipt), strict=True):
            held = read_current_native_receipt_serials(evidence)
            self.assertEqual(held.rows, (remaining,))
            self.assertEqual(reviewed_held_serial_quantity(evidence.scope, evidence, held, (remaining,)), 1)
            with self.assertRaises(IdentityReviewRequired):
                reviewed_held_serial_quantity(evidence.scope, evidence, held, (selected,))
        self.assertEqual(counts(), (before[0] + 2, before[1], before[2] + 1, before[3]))

        # Native quarantine is a separate non-saleable leaf. Do not simulate a
        # stock loss or change the original purchase receipt's quantities.
        suspect_lot = batch_name(item, same_receipt.lot)
        with _as_erpnext():
            quarantine = frappe.get_doc({
                "doctype": "Warehouse", "warehouse_name": f"{hold_label} Quarantine",
                "parent_warehouse": parent, "is_group": 0, "company": company,
            }).insert(ignore_permissions=True).name
            isolate = frappe.get_doc({
                "doctype": "Stock Entry", "stock_entry_type": "Material Transfer", "company": company,
                "items": [{"item_code": item, "qty": 1, "s_warehouse": hold, "t_warehouse": quarantine,
                           "use_serial_batch_fields": 1, "serial_no": same_receipt.serial, "batch_no": suspect_lot}],
            })
            isolate.flags.ignore_permissions = True
            isolate.insert()
            isolate.submit()
        self.assertEqual(len({hold, shelf, quarantine}), 3)
        self.assertNotIn(quarantine, _shelves(COMPANY_A))
        quarantine_ledger = frappe.get_all(
            "Stock Ledger Entry", {"company": company, "item_code": item, "is_cancelled": 0,
                                   "voucher_type": "Stock Entry", "voucher_no": isolate.name},
            ["voucher_detail_no", "warehouse", "actual_qty", "serial_and_batch_bundle"],
        )
        self.assertCountEqual([(row.voucher_detail_no, row.warehouse, row.actual_qty) for row in quarantine_ledger],
                              [(isolate.items[0].name, hold, -1), (isolate.items[0].name, quarantine, 1)])
        self.assertEqual(len({row.serial_and_batch_bundle for row in quarantine_ledger}), 2)
        for row in quarantine_ledger:
            self.assertTrue(row.serial_and_batch_bundle)
            entries = frappe.get_all(
                "Serial and Batch Entry", {"parent": row.serial_and_batch_bundle, "parentfield": "entries",
                                           "parenttype": "Serial and Batch Bundle", "docstatus": 1},
                ["serial_no", "batch_no", "qty"],
            )
            self.assertEqual([(entry.serial_no, entry.batch_no, entry.qty) for entry in entries],
                             [(same_receipt.serial, suspect_lot, row.actual_qty)])
        for identity, warehouse in ((selected, shelf), (same_receipt, quarantine), (other_receipt, hold)):
            self.assertTrue(frappe.db.exists("Serial No", {"name": identity.serial, "company": company,
                                                          "item_code": item, "warehouse": warehouse,
                                                          "batch_no": batch_name(item, identity.lot), "status": "Active"}))
        self.assertEqual((balance(hold), balance(quarantine), balance(shelf)), (1, 1, shelf_before + 1))
        self.assertEqual(_allocate(item, 3, _shelves(COMPANY_A), {}), ([(shelf, 1)], 2))
        self.assertEqual(counts(), (before[0] + 2, before[1], before[2] + 2, before[3]))
        first_receipt, second_receipt = original_evidence
        self.assertEqual(read_current_native_receipt_serials(second_receipt).rows, (other_receipt,))
        first_held = read_current_native_receipt_serials(first_receipt)
        self.assertEqual(first_held.rows, ())
        with self.assertRaises(IdentityReviewRequired):
            reviewed_held_serial_quantity(first_receipt.scope, first_receipt, first_held, (same_receipt,))
        # Exercise a fresh combined receipt and current-state read, not an
        # earlier page snapshot, through the internal review entry point.
        self.assertEqual(review_native_incoming_serial_scan(second_receipt.scope, supplier, (other_receipt,)), 1)
        for scope, scan in ((first_receipt.scope, same_receipt), (first_receipt.scope, selected),
                            (second_receipt.scope, same_receipt)):
            with self.assertRaises(IdentityReviewRequired):
                review_native_incoming_serial_scan(scope, supplier, (scan,))
        self.assertEqual(counts(), (before[0] + 2, before[1], before[2] + 2, before[3]))
        self.assertEqual((balance(hold), balance(quarantine), balance(shelf)), (1, 1, shelf_before + 1))

    def test_tracked_ssd_evidence_preserves_order_units_and_rechecks_current_assignment(self):
        import re
        from uuid import uuid4

        from frappe.utils import nowdate

        from smartstock.api.v1 import tracked_receiving_counts_fixture
        from smartstock.catalog import create_product
        from smartstock.fixture_data import WAREHOUSE_A1, WAREHOUSE_A2
        from smartstock.orders import _allocate, _shelves
        from smartstock.putaway_preview import (
            TRACKED_COUNT_PROFILE, TRACKED_COUNT_READ_FLAG, tracked_receiving_fixture_counts,
            tracked_receiving_operator_fixture_counts,
        )
        from smartstock.receipt_rules import SerialReceivingCounts, review_serial_receiving_counts
        from smartstock.receipts import RECEIPT, _tracking_fields, post_receipt
        from smartstock.restore_fixture import FIXTURE_SITE
        from smartstock.supplier_purchase_receipt_evidence import (
            TrackedDeliveryObservation, TrackedPurchaseOrderLine, read_posted_native_order_serials,
            review_assigned_tracked_purchase_line, review_native_tracked_purchase_line,
        )
        from smartstock.tracked_putaway_match import IdentityReviewRequired

        if not frappe.in_test or not re.fullmatch(FIXTURE_SITE, frappe.local.site):
            self.skipTest("Unreadable serial rehearsal requires a disposable site.")

        company = frappe.db.get_value("SmartStock Company", COMPANY_A, "company")
        self.assertEqual(company, "Fixture Company A")
        currency = frappe.db.get_value("Company", company, "default_currency")
        shelf = frappe.db.get_value("SmartStock Location", LOCATION_A1_A01, "erpnext_warehouse")
        group = frappe.db.get_value("Warehouse", {"name": shelf, "company": company}, "parent_warehouse")
        label = frappe.db.get_value("Warehouse", group, "warehouse_name")
        nonce = uuid4().hex[:8]
        frappe.db.set_single_value("Stock Settings", "enable_serial_and_batch_no_for_item", 1)
        product = create_product({"company_id": COMPANY_A, "sku": f"UNREADABLE-SSD-{nonce}",
                                  "name": "Synthetic SSD with an unreadable label", "unit_code": "pcs",
                                  "tracking": "serial", "approved_rate": "10.00"})["product_id"]
        item = frappe.db.get_value("SmartStock Company Product", {"name": product, "company": COMPANY_A}, "item")
        unit = frappe.db.get_value("Item", item, "stock_uom")
        ordered, physical = 10, 8
        scans = [f"SSD-{nonce}-{i:02d}" for i in range(1, 8)]
        verified_before = tuple(scans)
        reference = str(uuid4())

        def cards():
            return frappe.get_all("Serial No", {"item_code": item, "company": company},
                                  ["name", "warehouse", "status"])

        def documents():
            return tuple(frappe.db.count(dt, {"company": company})
                         for dt in ("Purchase Receipt", "Purchase Invoice", "Stock Entry"))

        before = documents()
        with acting_as(SINGLE_RECEIVER):
            request = {"company_id": COMPANY_A, "warehouse_id": WAREHOUSE_A1, "location_id": LOCATION_A1_A01,
                       "product_id": product, "operation_ref": reference, "quantity": str(physical),
                       "expected_unit_code": "pcs", "serial_numbers": scans}
            with self.assertRaises(AccessError) as invalid:
                post_receipt(request)
            self.assertEqual(invalid.exception.code, "validation_error")
            self.assertEqual(invalid.exception.fields, {"serial_numbers": "invalid"})
        self.assertEqual(tuple(scans), verified_before)
        self.assertEqual(cards(), [])
        self.assertFalse(frappe.db.exists(RECEIPT, {"operation_ref": reference}))
        self.assertFalse(frappe.db.exists("Stock Ledger Entry", {"company": company, "item_code": item}))
        self.assertEqual(documents(), before)

        with _as_erpnext():
            hold = frappe.get_doc({"doctype": "Warehouse", "warehouse_name": f"{label} SSD Receiving Bench",
                                   "parent_warehouse": group, "is_group": 0, "company": company
                                   }).insert(ignore_permissions=True).name
            supplier = frappe.get_doc({"doctype": "Supplier", "supplier_name": f"Synthetic SSD vendor {nonce}",
                                       "supplier_type": "Company",
                                       "supplier_group": frappe.db.get_value("Supplier Group", {"is_group": 0}, "name")
                                       }).insert(ignore_permissions=True).name
            day = nowdate()
            po = frappe.get_doc({
                "doctype": "Purchase Order", "company": company, "supplier": supplier, "currency": currency,
                "conversion_rate": 1, "schedule_date": day, "items": [
                    {"item_code": item, "qty": ordered, "rate": 10, "warehouse": hold,
                     "schedule_date": day, "uom": unit, "stock_uom": unit, "conversion_factor": 1},
                ],
            })
            po.flags.ignore_permissions = True
            po.insert()
            po.submit()

        def posted_quantity():
            return frappe.db.get_value("Purchase Order Item", {"name": po.items[0].name, "parent": po.name},
                                       "received_qty")

        def native_receipt(identified, purchase_order=po):
            # Test-only fixture action, not a new tracked purchase receipt API
            # or a workflow that grants permission to clear an exception.
            tracking = _tracking_fields(item, {"quantity": str(len(identified)), "serial_numbers": identified})
            with _as_erpnext():
                pr = frappe.get_doc({
                    "doctype": "Purchase Receipt", "company": company, "supplier": supplier,
                    "currency": currency, "conversion_rate": 1, "items": [
                        {"item_code": item, "qty": len(identified), "received_qty": len(identified), "rate": 10,
                         "warehouse": hold, "uom": unit, "stock_uom": unit, "conversion_factor": 1,
                         "purchase_order": purchase_order.name,
                         "purchase_order_item": purchase_order.items[0].name, **tracking},
                    ],
                })
                pr.flags.ignore_permissions = True
                pr.insert()
                pr.submit()
            return pr.name, pr.items[0].name

        scope = TrackedPurchaseOrderLine(COMPANY_A, WAREHOUSE_A1, hold, po.name, po.items[0].name, product)

        def review(known):
            expected_order, posted = read_posted_native_order_serials(scope, supplier)
            self.assertEqual(expected_order, ordered)
            self.assertEqual(posted_quantity(), len(posted))
            self.assertCountEqual(posted, [card.name for card in cards()])
            return review_serial_receiving_counts(expected_order, physical, known, posted)

        self.assertEqual(review(verified_before), SerialReceivingCounts(10, 2, 1, 7))
        first = native_receipt(scans)
        self.assertEqual(posted_quantity(), 7)
        self.assertEqual(review(verified_before), SerialReceivingCounts(3, 2, 1, 0))
        first_key = str(uuid4())
        first_review = {COMPANY_A: {WAREHOUSE_A1: {first_key: {
            "hold": hold, "order": po.name, "line": po.items[0].name, "product": product,
            "supplier": supplier, "physically_seen": physical, "verified": list(verified_before),
        }}}}
        with acting_as(SINGLE_RECEIVER), patch.dict(frappe.conf, {TRACKED_COUNT_PROFILE: first_review}):
            self.assertEqual(tracked_receiving_fixture_counts(COMPANY_A, WAREHOUSE_A1, review_key=first_key),
                             {"remaining_on_order": 3, "physically_missing": 2,
                              "unidentified_on_hold": 1, "identified_unposted": 0})
        self.assertCountEqual([(card.name, card.warehouse, card.status) for card in cards()],
                              [(serial, hold, "Active") for serial in scans])
        self.assertEqual(documents(), (before[0] + 1, before[1], before[2]))
        with self.assertRaises(AccessError) as duplicate:
            native_receipt([scans[0]])
        self.assertEqual(duplicate.exception.fields, {"serial_numbers": "already_registered"})
        self.assertEqual(posted_quantity(), 7)
        self.assertEqual(documents(), (before[0] + 1, before[1], before[2]))

        # The supervisor has now established the actual eighth identity
        # in the exercise. The original seven stay on their original receipt.
        verified_eighth = f"SSD-{nonce}-08"
        verified_after = (*verified_before, verified_eighth)
        self.assertEqual(review(verified_after), SerialReceivingCounts(3, 2, 0, 1))
        second = native_receipt([verified_eighth])
        self.assertNotEqual(first[0], second[0])
        self.assertEqual(posted_quantity(), 8)
        self.assertEqual(review(verified_after), SerialReceivingCounts(2, 2, 0, 0))
        self.assertEqual(documents(), (before[0] + 2, before[1], before[2]))
        ledger = frappe.get_all("Stock Ledger Entry", {"company": company, "item_code": item, "is_cancelled": 0},
                                ["voucher_type", "voucher_no", "voucher_detail_no", "warehouse", "actual_qty"])
        self.assertCountEqual([(row.voucher_type, row.voucher_no, row.voucher_detail_no, row.warehouse, row.actual_qty)
                               for row in ledger],
                              [("Purchase Receipt", *first, hold, 7), ("Purchase Receipt", *second, hold, 1)])
        self.assertCountEqual([(card.name, card.warehouse, card.status) for card in cards()],
                              [(serial, hold, "Active") for serial in (*scans, verified_eighth)])
        shelves = _shelves(COMPANY_A)
        self.assertIn(shelf, shelves)
        self.assertNotIn(hold, shelves)
        self.assertEqual(_allocate(item, 8, shelves, {}), ([], 8))

        # A real serial for the same item is not enough to identify the
        # order line that received it.
        with self.assertRaises(IdentityReviewRequired):
            read_posted_native_order_serials(
                TrackedPurchaseOrderLine(COMPANY_A, WAREHOUSE_A1, hold, po.name, first[1], product), supplier,
            )
        with self.assertRaises(IdentityReviewRequired):
            read_posted_native_order_serials(scope, "Unrelated synthetic supplier")

        # Same SKU, supplier and incoming location, different purchase order:
        # an item-wide serial count would silently take stock from this order.
        with _as_erpnext():
            other_po = frappe.get_doc({
                "doctype": "Purchase Order", "company": company, "supplier": supplier, "currency": currency,
                "conversion_rate": 1, "schedule_date": day, "items": [
                    {"item_code": item, "qty": 1, "rate": 10, "warehouse": hold,
                     "schedule_date": day, "uom": unit, "stock_uom": unit, "conversion_factor": 1},
                ],
            })
            other_po.flags.ignore_permissions = True
            other_po.insert()
            other_po.submit()
        other_serial = f"SSD-{nonce}-OTHER"
        third = native_receipt([other_serial], other_po)
        other_scope = TrackedPurchaseOrderLine(COMPANY_A, WAREHOUSE_A1, hold, other_po.name,
                                              other_po.items[0].name, product)
        self.assertEqual(read_posted_native_order_serials(other_scope, supplier), (1, (other_serial,)))
        observation = TrackedDeliveryObservation(scope, physical, verified_after)
        with self.assertRaises(IdentityReviewRequired):
            review_native_tracked_purchase_line(other_scope, supplier, observation)
        self.assertEqual(review_native_tracked_purchase_line(scope, supplier, observation),
                         SerialReceivingCounts(2, 2, 0, 0))
        with acting_as(SINGLE_RECEIVER):
            self.assertEqual(review_assigned_tracked_purchase_line(scope, supplier, observation),
                             SerialReceivingCounts(2, 2, 0, 0))
            unassigned = TrackedPurchaseOrderLine(COMPANY_A, WAREHOUSE_A2, hold, po.name, po.items[0].name, product)
            with self.assertRaises(AccessError) as warehouse_denied:
                review_assigned_tracked_purchase_line(unassigned, supplier,
                                                     TrackedDeliveryObservation(unassigned, physical, verified_after))
            self.assertEqual(warehouse_denied.exception.code, "permission_denied")

            # The receiver stays signed in and retains the exact observation;
            # a removed assignment must still block the *next* evidence read.
            membership = frappe.db.get_value("SmartStock Company Membership",
                                             {"company": COMPANY_A, "user": SINGLE_RECEIVER}, "name")
            assignment = {"membership": membership, "warehouse": WAREHOUSE_A1}
            self.assertTrue(membership and frappe.db.exists("SmartStock Warehouse Assignment", assignment))
            frappe.db.savepoint("tracked_receiving_assignment")
            try:
                frappe.db.delete("SmartStock Warehouse Assignment", assignment)
                with patch("smartstock.supplier_purchase_receipt_evidence.read_posted_native_order_serials") as read:
                    with self.assertRaises(AccessError) as revoked:
                        review_assigned_tracked_purchase_line(scope, supplier, observation)
                    self.assertEqual(revoked.exception.code, "permission_denied")
                    read.assert_not_called()
                self.assertEqual(posted_quantity(), 8)
                self.assertEqual(documents(), (before[0] + 3, before[1], before[2]))
            finally:
                frappe.db.rollback(save_point="tracked_receiving_assignment")
            self.assertEqual(review_assigned_tracked_purchase_line(scope, supplier, observation),
                             SerialReceivingCounts(2, 2, 0, 0))
        review_key = str(uuid4())
        reviews = {COMPANY_A: {WAREHOUSE_A1: {review_key: {
            "hold": hold, "order": po.name, "line": po.items[0].name, "product": product,
            "supplier": supplier, "physically_seen": physical, "verified": list(verified_after),
        }}}}
        with acting_as(SINGLE_RECEIVER), patch.dict(frappe.conf, {TRACKED_COUNT_PROFILE: reviews}):
            self.assertEqual(tracked_receiving_fixture_counts(COMPANY_A, WAREHOUSE_A1, review_key=review_key),
                             {"remaining_on_order": 2, "physically_missing": 2,
                              "unidentified_on_hold": 0, "identified_unposted": 0})
            with self.assertRaises(AccessError) as unknown:
                tracked_receiving_fixture_counts(COMPANY_A, WAREHOUSE_A1, review_key=str(uuid4()))
            self.assertEqual(unknown.exception.code, "putaway_preview_unavailable")
        with acting_as(SINGLE_RECEIVER), patch.dict(frappe.conf, {
            "allow_tests": 1, TRACKED_COUNT_PROFILE: reviews, TRACKED_COUNT_READ_FLAG: 0,
        }):
            with self.assertRaises(AccessError) as disabled:
                tracked_receiving_operator_fixture_counts(COMPANY_A, WAREHOUSE_A1, review_key=review_key)
            self.assertEqual(disabled.exception.code, "permission_denied")
            with patch.dict(frappe.conf, {TRACKED_COUNT_READ_FLAG: 1}):
                self.assertEqual(tracked_receiving_counts_fixture(COMPANY_A, WAREHOUSE_A1, review_key),
                                 {"remaining_on_order": 2, "physically_missing": 2,
                                  "unidentified_on_hold": 0, "identified_unposted": 0})
        with acting_as(VIEWER), patch.dict(frappe.conf, {
            "allow_tests": 1, TRACKED_COUNT_PROFILE: reviews, TRACKED_COUNT_READ_FLAG: 1,
        }):
            with self.assertRaises(AccessError) as refused_operator_counts:
                tracked_receiving_operator_fixture_counts(COMPANY_A, WAREHOUSE_A1, review_key=review_key)
            self.assertEqual(refused_operator_counts.exception.code, "permission_denied")
            with self.assertRaises(AccessError) as refused_counts:
                tracked_receiving_fixture_counts(COMPANY_A, WAREHOUSE_A1, review_key=review_key)
            self.assertEqual(refused_counts.exception.code, "permission_denied")
            with self.assertRaises(AccessError) as view_denied:
                review_assigned_tracked_purchase_line(scope, supplier, observation)
            self.assertEqual(view_denied.exception.code, "permission_denied")
        expected_order, posted_here = read_posted_native_order_serials(scope, supplier)
        self.assertEqual(expected_order, ordered)
        self.assertCountEqual(posted_here, verified_after)
        self.assertEqual(review_serial_receiving_counts(expected_order, physical, verified_after, posted_here),
                         SerialReceivingCounts(2, 2, 0, 0))
        self.assertCountEqual([card.name for card in cards()], (*verified_after, other_serial))
        self.assertTrue(frappe.db.exists("Stock Ledger Entry", {"company": company, "item_code": item,
                                                               "voucher_type": "Purchase Receipt", "voucher_no": third[0],
                                                               "voucher_detail_no": third[1], "warehouse": hold,
                                                               "actual_qty": 1, "is_cancelled": 0}))
        self.assertEqual(documents(), (before[0] + 3, before[1], before[2]))
        self.assertEqual(_allocate(item, 9, shelves, {}), ([], 9))

        # A real, unreceived packaging order is not evidence of stock units,
        # even when the approved ERPNext conversion happens to be one-to-one.
        carton = f"Synthetic SSD Carton {nonce}"
        with _as_erpnext():
            frappe.get_doc({"doctype": "UOM", "uom_name": carton, "must_be_whole_number": 1
                             }).insert(ignore_permissions=True)
            item_doc = frappe.get_doc("Item", item)
            item_doc.append("uoms", {"uom": carton, "conversion_factor": 1})
            item_doc.save(ignore_permissions=True)
            carton_po = frappe.get_doc({
                "doctype": "Purchase Order", "company": company, "supplier": supplier, "currency": currency,
                "conversion_rate": 1, "schedule_date": day, "items": [
                    {"item_code": item, "qty": 1, "rate": 10, "warehouse": hold, "schedule_date": day,
                     "uom": carton, "stock_uom": unit, "conversion_factor": 1},
                ],
            })
            carton_po.flags.ignore_permissions = True
            carton_po.insert()
            carton_po.submit()
        carton_line = frappe.db.get_value("Purchase Order Item", carton_po.items[0].name,
                                          ["uom", "stock_uom", "conversion_factor", "received_qty"], as_dict=True)
        self.assertEqual((carton_line.uom, carton_line.stock_uom, carton_line.conversion_factor,
                          carton_line.received_qty), (carton, unit, 1, 0))
        carton_scope = TrackedPurchaseOrderLine(COMPANY_A, WAREHOUSE_A1, hold, carton_po.name,
                                               carton_po.items[0].name, product)
        with self.assertRaises(IdentityReviewRequired):
            read_posted_native_order_serials(carton_scope, supplier)
        self.assertEqual(documents(), (before[0] + 3, before[1], before[2]))
        expected_order, posted_here = read_posted_native_order_serials(scope, supplier)
        self.assertEqual(review_serial_receiving_counts(expected_order, physical, verified_after, posted_here),
                         SerialReceivingCounts(2, 2, 0, 0))

    def test_native_putaway_spends_only_the_selected_child_of_a_two_product_receipt(self):
        import re
        from uuid import uuid4

        from smartstock.access import require_company_access
        from smartstock.api.v1 import putaway_fixture_quantity_preview, putaway_fixture_source_choices
        from smartstock.catalog import create_product
        from smartstock.fixture_data import WAREHOUSE_A1
        from smartstock.orders import _allocate, _shelves
        from smartstock.putaway_rehearsal import post_putaway_rehearsal
        from smartstock.putaway_preview import (
            READ_API_FLAG, SOURCE_PROFILE, list_putaway_fixture_sources, list_putaway_operator_fixture_sources,
            putaway_fixture_preview,
        )
        from smartstock.putaway_register import DOCTYPE
        from smartstock.putaway_route import ROUTE_PROFILE
        from smartstock.restore_fixture import FIXTURE_SITE
        from smartstock.supplier_purchase_receipt_evidence import ExpectedReceiptLine

        if not frappe.in_test or not re.fullmatch(FIXTURE_SITE, frappe.local.site):
            self.skipTest("Put-away rehearsal requires a disposable site.")
        company = require_company_access(COMPANY_A).erpnext_company
        currency = frappe.db.get_value("Company", company, "default_currency")
        products = tuple(
            create_product({"company_id": COMPANY_A, "sku": "PUTAWAY-MANIFEST-" + suffix,
                            "name": "Synthetic put-away manifest " + suffix, "unit_code": "pcs"})["product_id"]
            for suffix in ("A", "B")
        )
        manifest = tuple(ExpectedReceiptLine(product, qty, Decimal(rate))
                         for product, qty, rate in zip(products, (2, 3), (10, 18), strict=True))
        items = tuple(frappe.db.get_value("SmartStock Company Product", product, "item") for product in products)
        shelf = frappe.db.get_value("SmartStock Location", LOCATION_A1_A01, "erpnext_warehouse")
        parent = frappe.db.get_value("Warehouse", shelf, "parent_warehouse")
        parent_name = frappe.db.get_value("Warehouse", parent, "warehouse_name")
        with _as_erpnext():
            hold = frappe.get_doc({"doctype": "Warehouse", "warehouse_name": f"{parent_name} Incoming Hold",
                                   "parent_warehouse": parent, "is_group": 0, "company": company}).insert(ignore_permissions=True)
            supplier = frappe.get_doc({"doctype": "Supplier", "supplier_name": "Synthetic multi-product put-away supplier",
                                       "supplier_type": "Company",
                                       "supplier_group": frappe.db.get_value("Supplier Group", {"is_group": 0}, "name"),
                                       }).insert(ignore_permissions=True)
            rows = []
            for item, line in zip(items, manifest, strict=True):
                uom = frappe.db.get_value("Item", item, "stock_uom")
                rows.append({"item_code": item, "qty": line.quantity, "received_qty": line.quantity,
                             "rate": int(line.unit_rate), "warehouse": hold.name, "uom": uom,
                             "stock_uom": uom, "conversion_factor": 1})
            receipt = frappe.get_doc({"doctype": "Purchase Receipt", "company": company, "supplier": supplier.name,
                                      "currency": currency, "conversion_rate": 1, "items": rows})
            receipt.flags.ignore_permissions = True
            receipt.insert()
            receipt.submit()

        def counts():
            return tuple(frappe.db.count(table, {"company": company})
                         for table in ("Purchase Receipt", "Stock Entry", "Purchase Invoice"))

        def quantities(item):
            return tuple(Decimal(str(frappe.db.get_value("Bin", {"item_code": item, "warehouse": warehouse},
                                                          "actual_qty") or 0))
                         for warehouse in (hold.name, shelf))

        def put(index, ref, *, child=None, approved=manifest, quantity=1):
            line = manifest[index]
            return post_putaway_rehearsal(
                COMPANY_A, WAREHOUSE_A1, line.product_id, LOCATION_A1_A01, ref, receipt=receipt.name,
                receipt_detail=child or receipt.items[index].name, supplier=supplier.name,
                accepted_quantity=line.quantity, unit_rate=line.unit_rate, quantity=quantity, fixture_manifest=approved,
            )

        keys = (str(uuid4()), str(uuid4()))
        crossed = str(uuid4())
        review = str(uuid4())
        descriptors = [{"product": line.product_id, "accepted_quantity": line.quantity,
                        "unit_rate": str(line.unit_rate)} for line in manifest]
        sources = {key: {**desc, "receipt": receipt.name, "detail": receipt.items[index].name,
                         "supplier": supplier.name, "manifest": descriptors}
                   for index, (key, desc) in enumerate(zip(keys, descriptors, strict=True))}
        sources[crossed] = {**sources[keys[0]], "detail": receipt.items[1].name}

        def forecast(index, key=None):
            return putaway_fixture_preview(COMPANY_A, WAREHOUSE_A1, products[index], LOCATION_A1_A01,
                                           source_key=key or keys[index], review_key=review)

        def observed(view):
            return (view["heldQuantity"], view["receiptRemaining"], view["shelfAvailable"])

        shelves = _shelves(COMPANY_A)
        self.assertNotIn(hold.name, shelves)

        def allocate_both():
            return tuple(_allocate(item, line.quantity, shelves, {})
                         for item, line in zip(items, manifest, strict=True))

        before = counts()
        config = {ROUTE_PROFILE: {COMPANY_A: {WAREHOUSE_A1: hold.name}},
                  SOURCE_PROFILE: {COMPANY_A: {WAREHOUSE_A1: sources}}}
        with acting_as(SINGLE_RECEIVER), patch.dict(frappe.conf, config):
            def choices(index):
                return list_putaway_fixture_sources(COMPANY_A, WAREHOUSE_A1, products[index], LOCATION_A1_A01)

            self.assertEqual(code(self, lambda: choices(0)), "putaway_preview_unavailable")
            with patch.dict(sources, {key: sources[key] for key in keys}, clear=True):
                available = (choices(0), choices(1))
                self.assertEqual([row["choices"][0]["receiptLineKey"] for row in available], list(keys))
                self.assertEqual([row["choices"][0]["productId"] for row in available], list(products))
                self.assertEqual([len(row["choices"]) for row in available], [1, 1])
                self.assertTrue(all(row["viewerKey"] == SINGLE_RECEIVER for row in available))
                self.assertTrue(all(set(row["choices"][0]) == {"receiptLineKey", "productId", "sku"} for row in available))
                self.assertTrue(all(receipt.name not in repr(row) and supplier.name not in repr(row) for row in available))
                args = (COMPANY_A, WAREHOUSE_A1, products[0], LOCATION_A1_A01)
                with patch.dict(frappe.conf, {"allow_tests": 1, READ_API_FLAG: 1}):
                    self.assertEqual(putaway_fixture_source_choices(*args), available[0])
                    self.assertEqual(putaway_fixture_quantity_preview(*args, keys[0], review), forecast(0))
                    with acting_as(VIEWER):
                        self.assertEqual(code(self, lambda: list_putaway_operator_fixture_sources(*args)), "permission_denied")
                self.assertEqual(code(self, lambda: list_putaway_operator_fixture_sources(*args)), "permission_denied")
            self.assertEqual(counts(), before)
            previews = (forecast(0), forecast(1))
            self.assertEqual(tuple(map(observed, previews)), ((2, 2, 0), (3, 3, 0)))
            self.assertEqual([(preview["warehouseName"], preview["shelfCode"]) for preview in previews],
                             [(parent_name, "A-01"), (parent_name, "A-01")])
            if parent != parent_name:
                self.assertTrue(all(parent not in repr(preview) for preview in previews))
            self.assertEqual(allocate_both(), (([], 2), ([], 3)))
            self.assertEqual(code(self, lambda: forecast(0, crossed)), "putaway_preview_unavailable")
            self.assertEqual(counts(), before)
            a, b = str(uuid4()), str(uuid4())
            incorrect = (manifest[0], ExpectedReceiptLine(products[1], 3, Decimal(17)))
            for attempt in (lambda: put(0, a, child=receipt.items[1].name),
                            lambda: put(0, a, approved=None), lambda: put(0, a, approved=incorrect)):
                self.assertEqual(code(self, attempt), "native_receipt_evidence_unverified")
            self.assertEqual(counts(), before)
            self.assertFalse(frappe.db.exists(DOCTYPE, {"company": COMPANY_A, "source_receipt": receipt.name}))
            self.assertEqual(tuple(map(quantities, items)), ((2, 0), (3, 0)))
            first = put(0, a)
            self.assertEqual(put(0, a), first)
            self.assertEqual(tuple(map(quantities, items)), ((1, 1), (3, 0)))
            self.assertEqual(tuple(map(observed, (forecast(0), forecast(1)))), ((1, 1, 1), (3, 3, 0)))
            self.assertEqual(allocate_both(), (([(shelf, 1)], 1), ([], 3)))
            self.assertEqual(counts(), (before[0], before[1] + 1, before[2]))
            self.assertEqual(code(self, lambda: put(1, a)), "idempotency_conflict")
            self.assertEqual(code(self, lambda: put(0, str(uuid4()), quantity=2)), "putaway_quantity_unavailable")
            self.assertEqual(counts(), (before[0], before[1] + 1, before[2]))
            self.assertEqual(tuple(map(quantities, items)), ((1, 1), (3, 0)))
            second = put(1, b)
            self.assertNotEqual(first.voucher, second.voucher)
            self.assertEqual(put(1, b), second)
            self.assertEqual(tuple(map(quantities, items)), ((1, 1), (2, 1)))
            self.assertEqual(tuple(map(observed, (forecast(0), forecast(1)))), ((1, 1, 1), (2, 2, 1)))
            self.assertEqual(allocate_both(), (([(shelf, 1)], 1), ([(shelf, 1)], 2)))
        self.assertEqual(counts(), (before[0], before[1] + 2, before[2]))
        register = frappe.get_all(DOCTYPE, filters={"company": COMPANY_A, "source_receipt": receipt.name},
                                  fields=["product", "source_detail", "stock_entry"])
        self.assertCountEqual([(row.product, row.source_detail, row.stock_entry) for row in register],
                              [(products[0], receipt.items[0].name, first.voucher),
                               (products[1], receipt.items[1].name, second.voucher)])
        print("PASS two products on one receipt: exact child, separate quantities, exact replay, no receipt or bill", flush=True)
        print("PASS private two-product put-away preview: exact child, independent remaining amounts, no write", flush=True)
        print("PASS two-product incoming hold: only transferred units become allocatable for their own SKU", flush=True)
        print("PASS private put-away preview resolves the assigned warehouse label without exposing native identifiers", flush=True)

    def test_native_first_supplier_bill_can_post_while_later_units_are_still_open_on_fixture(self):
        import re
        from uuid import uuid4

        from smartstock.fixture_data import OWNER
        from smartstock.payables import SUPPLIER_BILL_LOT
        from smartstock.restore_fixture import FIXTURE_SITE
        from smartstock.supplier_amendment_requests import PROPOSAL_PROFILE, propose_outstanding_price
        from smartstock.supplier_amendment_reviews import APPROVED_PRICE_PROFILE, approve_supplier_proposal
        from smartstock.supplier_partial_bills import (
            BROWSER_NATIVE_PREVIEW_PROFILE, BROWSER_REVIEW_PROFILE, DOCTYPE, PROFILE, confirm_reviewed_partial_bill_fixture,
            preview_partial_bill_for_browser_fixture, preview_partial_bill_native_total_fixture, preview_partial_bill_selection_fixture,
            record_partial_bill_fixture, record_partial_bill_payment_fixture, review_partial_bill_fixture,
        )

        if not frappe.in_test or not re.fullmatch(FIXTURE_SITE, frappe.local.site):
            self.skipTest("Partial supplier billing is a disposable rehearsal only.")
        company = frappe.db.get_value("SmartStock Company", COMPANY_A, "company")
        self.assertEqual(company, "Fixture Company A")
        accounts = frappe.get_doc("Company", company)
        self.assertEqual(accounts.default_currency, "EUR")
        with _as_erpnext():
            supplier = frappe.get_doc({"doctype": "Supplier", "supplier_name": "Synthetic partial-bill supplier",
                                       "supplier_group": frappe.db.get_value("Supplier Group", {"is_group": 0}, "name"),
                                       "supplier_type": "Company"}).insert(ignore_permissions=True)
        flags = {
            PROFILE: {COMPANY_A: True}, SUPPLIER_PRICE_AGREEMENT_PROFILE: {COMPANY_A: True},
            PROPOSAL_PROFILE: {COMPANY_A: True}, APPROVED_PRICE_PROFILE: {COMPANY_A: True},
            "smartstock_supplier_payables": {COMPANY_A: {
                "suppliers": {self.supplier: supplier.name},
                "receipt_clearing_account": accounts.stock_adjustment_account,
                "payable_account": accounts.default_payable_account,
                "payment_account": accounts.default_cash_account,
            }},
        }
        scope = {"company_id": COMPANY_A}
        def counts():
            return tuple(frappe.db.count(dt, {"company": company}) for dt in ("Stock Entry", "Stock Ledger Entry", "Purchase Invoice"))
        def child(result):
            return frappe.get_doc("Stock Entry", result["receipt_stock_entry"]).items[0].name
        def request(order_id, receipt_line, quantity, amount, reference):
            return {**scope, "order_id": order_id, "amount": amount, "reference": reference,
                    "lines": [{"receipt_line_id": receipt_line, "quantity": quantity}]}
        with patch.dict(frappe.conf, flags):
            order = create_supplier_order({**scope, "supplier_id": self.supplier, "agreed_currency": "EUR",
                                           "operation_reference": str(uuid4()), "lines": [{"product_id": PRODUCT_A, "quantity": 10,
                                                                                           "agreed_unit_rate": "100"}]})["order_id"]
            receive = {**scope, "order_id": order, "location_id": LOCATION_A1_A01}
            initial = receive_supplier_order({**receive, "reference": "FIRST-PARTIAL-SUPPLIER-DELIVERY",
                                              "lines": [{"product_id": PRODUCT_A, "quantity": 6}]})
            base = counts()
            review_before_bill = review_partial_bill_fixture(COMPANY_A, order)
            self.assertEqual(review_before_bill["invoices"], [])
            self.assertEqual([(row["receipt_line_id"], row["unbilled_quantity"]) for row in review_before_bill["receipt_lines"]],
                             [(child(initial), 6)])
            self.assertEqual(counts(), base)
            a = request(order, child(initial), 6, "600.00", "PARTIAL-SUPPLIER-BILL-A")
            selection_a = {key: a[key] for key in ("company_id", "order_id", "lines")}
            def preview_side_effects():
                return (counts(), frappe.db.count("Payment Entry", {"company": company}),
                        frappe.db.count("Payment Ledger Entry", {"company": company}),
                        frappe.db.count(DOCTYPE, {"company": COMPANY_A}),
                        frappe.db.count(AUDIT, {"company": COMPANY_A}))
            before_preview = preview_side_effects()
            with patch.dict(frappe.conf, {PROFILE: {}}):
                self.assertEqual(code(self, lambda: preview_partial_bill_selection_fixture(selection_a)), "permission_denied")
            preview_a = preview_partial_bill_selection_fixture(selection_a)
            self.assertFalse(preview_a["posted"])
            self.assertEqual((preview_a["currency"], preview_a["receipt_subtotal"]), ("EUR", "600.00"))
            self.assertEqual([(row["receipt_line_id"], row["quantity"]) for row in preview_a["lines"]],
                             [(child(initial), 6)])
            for lines, error in (
                ([{"receipt_line_id": child(initial), "quantity": 7}], "bill_exceeds_unbilled"),
                ([{"receipt_line_id": child(initial), "quantity": True}], "invalid_bill_quantity"),
                ([{"receipt_line_id": "NOT-A-RECEIPT-OF-THIS-ORDER", "quantity": 1}], "receipt_line_not_found"),
                (selection_a["lines"] * 2, "duplicate_bill_line"),
            ):
                with self.subTest(preview=error):
                    self.assertEqual(code(self, lambda: preview_partial_bill_selection_fixture({**selection_a, "lines": lines})),
                                     error)
            native_a = preview_partial_bill_native_total_fixture({**selection_a, "reference": a["reference"]})
            self.assertEqual((native_a["receipt_subtotal"], native_a["native_grand_total"], native_a["posted"]),
                             ("600.00", "600.00", False))
            with acting_as(SINGLE_RECEIVER):
                self.assertEqual(code(self, lambda: preview_partial_bill_selection_fixture(selection_a)), "permission_denied")
                self.assertEqual(code(self, lambda: record_partial_bill_fixture(a)), "permission_denied")
                self.assertEqual(code(self, lambda: review_partial_bill_fixture(COMPANY_A, order)), "permission_denied")
            self.assertEqual(preview_side_effects(), before_preview)
            real_get_doc = frappe.get_doc

            def fail_partial_claim(*args, **kwargs):
                if args and isinstance(args[0], dict) and args[0].get("doctype") == DOCTYPE:
                    raise RuntimeError("Synthetic partial bill register failure")
                return real_get_doc(*args, **kwargs)

            with patch.object(frappe, "get_doc", side_effect=fail_partial_claim):
                with self.assertRaisesRegex(RuntimeError, "register failure"):
                    record_partial_bill_fixture(a)
            self.assertEqual(counts(), base)
            self.assertFalse(frappe.db.exists(SUPPLIER_BILL_LOT, {"company": COMPANY_A, "supplier_order": order}))
            first = record_partial_bill_fixture(a)
            self.assertFalse(first["replayed"])
            self.assertEqual(counts(), (base[0], base[1], base[2] + 1))
            self.assertEqual(frappe.db.get_value("SmartStock Supplier Order", order, "status"), "partial")
            early_review = review_partial_bill_fixture(COMPANY_A, order)
            self.assertEqual([(bill["purchase_invoice"], bill["outstanding_amount"]) for bill in early_review["invoices"]],
                             [(first["purchase_invoice"], "600.00")])
            self.assertEqual([(row["receipt_line_id"], row["billed_quantity"], row["unbilled_quantity"])
                              for row in early_review["receipt_lines"]], [(child(initial), 6, 0)])
            self.assertEqual(code(self, lambda: preview_partial_bill_selection_fixture(selection_a)), "bill_exceeds_unbilled")
            self.assertEqual(counts(), (base[0], base[1], base[2] + 1))
            self.assertEqual(record_partial_bill_fixture({**a, "reference": a["reference"].lower()}),
                             {**first, "replayed": True})
            self.assertEqual(code(self, lambda: record_partial_bill_fixture({**a, "amount": "601"})), "idempotency_conflict")
            self.assertEqual(code(self, lambda: record_partial_bill_fixture(request(order, child(initial), 1, "100", "A-EXCESS"))),
                             "bill_exceeds_unbilled")
            self.assertEqual(code(self, lambda: record_supplier_invoice({**scope, "order_id": order, "amount": "600",
                                                                         "reference": "LEGACY-A"})),
                             "invoice_reconciliation_pending")
            self.assertEqual(counts(), (base[0], base[1], base[2] + 1))

            proposal = propose_outstanding_price({**scope, "order_id": order, "product_id": PRODUCT_A,
                "operation_reference": str(uuid4()), "expected_open_units": 4, "expected_price_revision": 1, "expected_currency": "EUR",
                "expected_unit_rate": "100", "proposed_unit_rate": "110", "reason": "Synthetic later rate"})
            review = {**scope, "proposal_id": proposal["proposal_id"], "review_reason": "Independent review for later four units"}
            self.assertEqual(code(self, lambda: approve_supplier_proposal(review)), "permission_denied")
            with acting_as(OWNER):
                self.assertEqual(approve_supplier_proposal(review)["status"], "approved")
            later = receive_supplier_order({**receive, "reference": "SECOND-PARTIAL-SUPPLIER-DELIVERY"})
            base = counts()
            rhs = request(order, child(later), 4, "440.00", "PARTIAL-SUPPLIER-BILL-B")
            selection_b = {key: rhs[key] for key in ("company_id", "order_id", "lines")}
            before_preview = preview_side_effects()
            preview_b = preview_partial_bill_selection_fixture(selection_b)
            self.assertEqual((preview_b["currency"], preview_b["receipt_subtotal"]), ("EUR", "440.00"))
            self.assertEqual([(row["receipt_line_id"], row["quantity"]) for row in preview_b["lines"]],
                             [(child(later), 4)])
            self.assertEqual(counts(), base)
            link = frappe.db.get_value(SUPPLIER_BILL_LOT, {"supplier_order": order, "purchase_invoice": first["purchase_invoice"]}, "name")
            frappe.db.set_value(SUPPLIER_BILL_LOT, link, "receipt_line_id", child(later))
            try:
                self.assertEqual(code(self, lambda: preview_partial_bill_selection_fixture(selection_b)),
                                 "invoice_reconciliation_pending")
                self.assertEqual(code(self, lambda: record_partial_bill_fixture(rhs)), "invoice_reconciliation_pending")
                self.assertEqual(counts(), base)
            finally:
                frappe.db.set_value(SUPPLIER_BILL_LOT, link, "receipt_line_id", child(initial))
            self.assertEqual(preview_side_effects(), before_preview)
            print("PASS private partial bill preview uses posted rates and refuses billed or unreconciled lots without writing")
            second = record_partial_bill_fixture(rhs)
            self.assertNotEqual(second["purchase_invoice"], first["purchase_invoice"])
            self.assertEqual(record_partial_bill_fixture(rhs), {**second, "replayed": True})
            self.assertEqual(code(self, lambda: reverse_supplier_order(reversal(order, "return", "received"))),
                             "invoice_reconciliation_pending")
            self.assertEqual(counts(), (base[0], base[1], base[2] + 1))
            stock_and_bills = counts()
            entries = frappe.db.count("Payment Entry", {"company": company})
            payment = {**scope, "order_id": order, "purchase_invoice": first["purchase_invoice"],
                       "reference": "PARTIAL-BILL-SYNTHETIC-PAYMENT", "amount": "200.00"}
            with acting_as(SINGLE_RECEIVER):
                self.assertEqual(code(self, lambda: record_partial_bill_payment_fixture(payment)), "permission_denied")
            self.assertEqual(code(self, lambda: record_partial_bill_payment_fixture({**payment, "purchase_invoice": "OTHER-FIXTURE-BILL"})),
                             "invoice_reconciliation_pending")
            with patch("smartstock.suppliers._record_audit", side_effect=RuntimeError("Synthetic payment audit failure")):
                with self.assertRaisesRegex(RuntimeError, "payment audit failure"):
                    record_partial_bill_payment_fixture(payment)
            self.assertEqual(frappe.db.count("Payment Entry", {"company": company}), entries)
            for verified, outstanding in ((first, 600), (second, 440)):
                value = frappe.db.get_value("Purchase Invoice", verified["purchase_invoice"], "outstanding_amount")
                self.assertEqual(Decimal(str(value)), Decimal(outstanding))
            self.assertEqual(counts(), stock_and_bills)
            paid = record_partial_bill_payment_fixture(payment)
            self.assertFalse(paid["replayed"])
            self.assertEqual(record_partial_bill_payment_fixture(payment), {**paid, "replayed": True})
            self.assertEqual(code(self, lambda: record_partial_bill_payment_fixture({**payment, "purchase_invoice": second["purchase_invoice"]})),
                             "idempotency_conflict")
            self.assertEqual(code(self, lambda: record_partial_bill_payment_fixture({**payment, "amount": "199"})),
                             "idempotency_conflict")
            self.assertEqual(counts(), stock_and_bills)
            self.assertEqual(frappe.db.count("Payment Entry", {"company": company}), entries + 1)
            ledger = frappe.get_all("Payment Ledger Entry", filters={"company": company, "party": supplier.name,
                                    "account_type": "Payable", "voucher_type": "Payment Entry",
                                    "voucher_no": paid["payment_entry"], "delinked": 0},
                                    fields=["against_voucher_no", "amount_in_account_currency"])
            self.assertEqual([(row.against_voucher_no, Decimal(str(row.amount_in_account_currency))) for row in ledger],
                             [(first["purchase_invoice"], Decimal(-200))])
            final_review = review_partial_bill_fixture(COMPANY_A, order)
            self.assertEqual(final_review["currency"], "EUR")
            self.assertEqual([(row["purchase_invoice"], row["outstanding_amount"]) for row in final_review["invoices"]],
                             [(first["purchase_invoice"], "400.00"), (second["purchase_invoice"], "440.00")])
            self.assertCountEqual([(row["receipt_line_id"], row["billed_quantity"], row["unbilled_quantity"])
                                   for row in final_review["receipt_lines"]], [(child(initial), 6, 0), (child(later), 4, 0)])
            frappe.db.set_value("Purchase Invoice", first["purchase_invoice"], "outstanding_amount", 401)
            try:
                self.assertEqual(code(self, lambda: review_partial_bill_fixture(COMPANY_A, order)),
                                 "invoice_reconciliation_pending")
            finally:
                frappe.db.set_value("Purchase Invoice", first["purchase_invoice"], "outstanding_amount", 400)
            self.assertNotIn("partial_bill_review_available", list_supplier_orders(COMPANY_A, order)["orders"][0])
            self.assertEqual(code(self, lambda: review_partial_bill_fixture(COMPANY_A, order, browser_read=True)),
                             "permission_denied")
            with patch.dict(frappe.conf, {BROWSER_REVIEW_PROFILE: {COMPANY_A: True}}):
                self.assertTrue(list_supplier_orders(COMPANY_A, order)["orders"][0]["partial_bill_review_available"])
                self.assertEqual(review_partial_bill_fixture(COMPANY_A, order, browser_read=True), final_review)
                with acting_as(SINGLE_RECEIVER):
                    self.assertNotIn("partial_bill_review_available", list_supplier_orders(COMPANY_A, order)["orders"][0])
                    self.assertEqual(code(self, lambda: review_partial_bill_fixture(COMPANY_A, order, browser_read=True)),
                                     "permission_denied")
            self.assertEqual(counts(), stock_and_bills)
            self.assertEqual(frappe.db.count("Payment Entry", {"company": company}), entries + 1)
            print("PASS partial supplier invoice review is flagged on a disposable site only for authorized Finance", flush=True)
        self.assertEqual(frappe.db.count(DOCTYPE, {"company": COMPANY_A, "supplier_order": order}), 2)
        self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "action": "supplier_partial_payment"}), 1)
        self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "action": "supplier_partial_bill_recorded"}), 2)
        lines = frappe.get_all(SUPPLIER_BILL_LOT, filters={"company": COMPANY_A, "supplier_order": order},
                               fields=["purchase_invoice", "receipt_line_id", "billed_quantity", "unit_rate"])
        self.assertCountEqual([(row.purchase_invoice, row.receipt_line_id, row.billed_quantity, Decimal(row.unit_rate)) for row in lines],
                              [(first["purchase_invoice"], child(initial), 6, Decimal(100)),
                               (second["purchase_invoice"], child(later), 4, Decimal(110))])
        for result, amount, outstanding in ((first, 600, 400), (second, 440, 440)):
            header = frappe.db.get_value("Purchase Invoice", result["purchase_invoice"],
                                         ["grand_total", "outstanding_amount", "update_stock"], as_dict=True)
            self.assertEqual((Decimal(str(header.grand_total)), Decimal(str(header.outstanding_amount)), header.update_stock),
                             (Decimal(amount), Decimal(outstanding), 0))
        with patch.dict(frappe.conf, flags):
            taxed_order = create_supplier_order({**scope, "supplier_id": self.supplier, "agreed_currency": "EUR",
                                                 "operation_reference": str(uuid4()),
                                                 "lines": [{"product_id": PRODUCT_A, "quantity": 4, "agreed_unit_rate": "10"}]})["order_id"]
            taxed_receipt = receive_supplier_order({**scope, "order_id": taxed_order, "location_id": LOCATION_A1_A01,
                                                    "reference": "TAXABLE-FIXTURE-PARTIAL-DELIVERY",
                                                    "lines": [{"product_id": PRODUCT_A, "quantity": 2}]})
            with _as_erpnext():
                parent = frappe.db.get_value("Account", {"company": company, "root_type": "Liability",
                                                         "parent_account": ["is", "not set"], "is_group": 1}, "name")
                account = frappe.get_doc({"doctype": "Account", "account_name": "Fixture partial bill tax", "company": company,
                                          "parent_account": parent, "account_type": "Tax", "is_group": 0}).insert().name
                template = frappe.get_doc({"doctype": "Purchase Taxes and Charges Template", "title": "Fixture partial bill 10%",
                                           "company": company, "is_default": 0,
                                           "taxes": [{"charge_type": "On Net Total", "account_head": account, "rate": 10,
                                                      "category": "Total", "add_deduct_tax": "Add",
                                                      "description": "Synthetic fixture tax"}]}).insert().name
            tax_profile = {"smartstock_supplier_payables": {COMPANY_A: {
                **flags["smartstock_supplier_payables"][COMPANY_A], "purchase_tax_template": template,
            }}}
            with patch.dict(frappe.conf, tax_profile):
                tax_bill = request(taxed_order, child(taxed_receipt), 2, "22.00", "SYNTHETIC-TAX-PARTIAL-BILL")
                preview_request = {key: tax_bill[key] for key in ("company_id", "order_id", "reference", "lines")}
                before_preview = preview_side_effects()
                with acting_as(SINGLE_RECEIVER):
                    self.assertEqual(code(self, lambda: preview_partial_bill_native_total_fixture(preview_request)), "permission_denied")
                native_tax = preview_partial_bill_native_total_fixture(preview_request)
                self.assertEqual((native_tax["currency"], native_tax["receipt_subtotal"],
                                  native_tax["native_grand_total"], native_tax["posted"]), ("EUR", "20.00", "22.00", False))
                self.assertEqual(preview_side_effects(), before_preview)
                from smartstock.api import v1
                from smartstock import supplier_partial_bills as partial

                browser_flags = {BROWSER_REVIEW_PROFILE: {COMPANY_A: True},
                                 BROWSER_NATIVE_PREVIEW_PROFILE: {COMPANY_A: True}}
                self.assertEqual(code(self, lambda: preview_partial_bill_for_browser_fixture(preview_request)), "permission_denied")
                with patch.dict(frappe.conf, browser_flags):
                    with patch.object(partial, "BROWSER_NATIVE_PREVIEW_SITE", "fixture-not-this-run-a.smartstock.localhost"):
                        self.assertEqual(code(self, lambda: preview_partial_bill_for_browser_fixture(preview_request)),
                                         "permission_denied")
                    with patch.object(partial, "BROWSER_NATIVE_PREVIEW_SITE", frappe.local.site):
                        with patch.dict(frappe.conf, {BROWSER_NATIVE_PREVIEW_PROFILE: {}}):
                            self.assertEqual(code(self, lambda: preview_partial_bill_for_browser_fixture(preview_request)),
                                             "permission_denied")
                        with acting_as(VIEWER):
                            self.assertEqual(code(self, lambda: preview_partial_bill_for_browser_fixture(preview_request)),
                                             "permission_denied")
                        self.assertTrue(review_partial_bill_fixture(COMPANY_A, taxed_order, browser_read=True)["native_preview_available"])
                        self.assertNotIn("native_preview_available", review_partial_bill_fixture(COMPANY_A, order, browser_read=True))
                        self.assertNotIn("native_preview_available", review_partial_bill_fixture(COMPANY_A, taxed_order))
                        with patch.object(v1, "_body", return_value=preview_request):
                            browser_preview = v1.preview_partial_supplier_bill()
                        self.assertEqual(browser_preview, {k: v for k, v in native_tax.items() if k != "confirmation"})
                        real_preview = partial._preview_native_total

                        def preview_with_fixture_write(access, native_order, *args):
                            total = real_preview(access, native_order, *args)
                            frappe.db.set_value("SmartStock Supplier Order", native_order.name,
                                                "invoice_reference", "SYNTHETIC-ROLLBACK-CANARY")
                            return total

                        with patch.object(partial, "_preview_native_total", side_effect=preview_with_fixture_write):
                            self.assertEqual(preview_partial_bill_for_browser_fixture(preview_request), browser_preview)
                        self.assertFalse(frappe.db.get_value("SmartStock Supplier Order", taxed_order, "invoice_reference"))
                self.assertEqual(preview_side_effects(), before_preview)
                print("PASS fixture HTTP partial bill preview is gated and rolls back without exposing confirmation", flush=True)
                reviewed_tax = {**tax_bill, "confirmation": native_tax["confirmation"]}
                with acting_as(SINGLE_RECEIVER):
                    self.assertEqual(code(self, lambda: confirm_reviewed_partial_bill_fixture(reviewed_tax)), "permission_denied")
                stale_lines = [{**native_tax["confirmation"]["lines"][0], "stock_entry": "WRONG-STOCK-ENTRY"}]
                stale = {**reviewed_tax, "confirmation": {**native_tax["confirmation"], "lines": stale_lines}}
                self.assertEqual(code(self, lambda: confirm_reviewed_partial_bill_fixture(stale)), "bill_review_changed")
                with patch.dict(frappe.conf, {"smartstock_supplier_payables": flags["smartstock_supplier_payables"]}):
                    self.assertEqual(code(self, lambda: confirm_reviewed_partial_bill_fixture(reviewed_tax)), "bill_review_changed")
                self.assertEqual(preview_side_effects(), before_preview)
                with patch("smartstock.suppliers._record_audit", side_effect=RuntimeError("Synthetic reviewed bill audit failure")):
                    with self.assertRaisesRegex(RuntimeError, "reviewed bill audit failure"):
                        confirm_reviewed_partial_bill_fixture(reviewed_tax)
                self.assertEqual(preview_side_effects(), before_preview)
                from smartstock import payables

                real_post = payables._post_bill_from_verified_rows

                def mismatched_native_total(*args, **kwargs):
                    bill = real_post(*args, **kwargs)
                    frappe.db.set_value("Purchase Invoice", bill, "grand_total", 23)
                    return bill

                with patch.object(payables, "_post_bill_from_verified_rows", side_effect=mismatched_native_total):
                    self.assertEqual(code(self, lambda: confirm_reviewed_partial_bill_fixture(reviewed_tax)),
                                     "invoice_reconciliation_pending")
                self.assertEqual(preview_side_effects(), before_preview)
                recorded_tax = confirm_reviewed_partial_bill_fixture(reviewed_tax)
                after_post = preview_side_effects()
                other = {**reviewed_tax, "reference": "SYNTHETIC-ALTERNATE-TAX-PARTIAL-BILL",
                         "confirmation": {**native_tax["confirmation"], "reference": "SYNTHETIC-ALTERNATE-TAX-PARTIAL-BILL"}}
                self.assertEqual(code(self, lambda: confirm_reviewed_partial_bill_fixture(other)), "bill_exceeds_unbilled")
                with patch.dict(frappe.conf, {"smartstock_supplier_payables": flags["smartstock_supplier_payables"]}):
                    self.assertEqual(confirm_reviewed_partial_bill_fixture(reviewed_tax), {**recorded_tax, "replayed": True})
                    self.assertEqual(code(self, lambda: confirm_reviewed_partial_bill_fixture(stale)), "bill_review_changed")
                self.assertEqual(preview_side_effects(), after_post)
                amount = frappe.db.get_value("Purchase Invoice", recorded_tax["purchase_invoice"], "grand_total")
                self.assertEqual(Decimal(str(amount)), Decimal(native_tax["native_grand_total"]))
                self.assertEqual(frappe.db.get_value("SmartStock Supplier Order", taxed_order, "status"), "partial")
            print("PASS fixture native partial bill preview matches submitted no-tax and added-tax totals without saving", flush=True)
            print("PASS reviewed fixture partial bill rejects stale evidence, rolls back failure and exactly replays", flush=True)
        print("PASS first supplier bill posted while four units remained open, then approved second lot billed separately", flush=True)
        print("PASS isolated partial-bill payment applies only to the selected first bill, balances 400 and 440", flush=True)
        print("PASS partial bill review shows exact lots and reconciled invoice balances without writing stock or payment",
              flush=True)

    def test_native_freight_before_dispatch_changes_only_value_of_two_fixture_receipts(self):
        import re

        from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
        from erpnext.stock.doctype.purchase_receipt.purchase_receipt import make_purchase_invoice

        from smartstock.catalog import create_product
        from smartstock.restore_fixture import FIXTURE_SITE

        if not frappe.in_test or not re.fullmatch(FIXTURE_SITE, frappe.local.site):
            self.skipTest("Valuation and payables rehearsal require a disposable fixture site.")
        company = frappe.db.get_value("SmartStock Company", COMPANY_A, "company")
        self.assertEqual(company, "Fixture Company A")
        currency = frappe.db.get_value("Company", company, "default_currency")
        self.assertEqual(currency, "EUR")
        freight_account = frappe.db.get_value("Account", {"company": company, "is_group": 0,
                                                          "account_name": "Expenses Included In Valuation"}, "name")
        self.assertTrue(freight_account)
        product = create_product({"company_id": COMPANY_A, "sku": "LCV-PRE-DISPATCH", "name": "Synthetic freight allocation",
                                  "unit_code": "pcs"})["product_id"]
        item = frappe.db.get_value("SmartStock Company Product", product, "item")
        uom = frappe.db.get_value("Item", item, "stock_uom")
        warehouse = frappe.db.get_value("SmartStock Location", LOCATION_A1_A01, "erpnext_warehouse")
        self.assertTrue(item and uom and warehouse)

        def decimal(value):
            return Decimal(str(value)).quantize(Decimal("0.01"))

        def active_stock():
            return frappe.get_all("Stock Ledger Entry", filters={"item_code": item, "company": company, "is_cancelled": 0},
                                  fields=["voucher_type", "voucher_no", "voucher_detail_no", "actual_qty", "stock_value_difference"],
                                  order_by="voucher_no asc, voucher_detail_no asc")

        def outstanding(invoices):
            return [decimal(frappe.db.get_value("Purchase Invoice", bill.name, "outstanding_amount")) for bill in invoices]

        def payment_ledger(*, payment=None):
            filters = {"company": company, "account_type": "Payable", "party_type": "Supplier",
                       "party": supplier.name, "delinked": 0}
            if payment is None:
                filters.update({"against_voucher_type": "Purchase Invoice",
                                "against_voucher_no": ["in", [bill.name for bill in bills]]})
            else:
                filters.update({"voucher_type": "Payment Entry", "voucher_no": payment.name})
            rows = frappe.get_all("Payment Ledger Entry", filters=filters,
                                  fields=["voucher_type", "voucher_no", "against_voucher_type", "against_voucher_no",
                                          "account_currency", "amount_in_account_currency"])
            posted = {}
            for row in rows:
                self.assertEqual(row.account_currency, currency)
                key = (row.voucher_type, row.voucher_no, row.against_voucher_type, row.against_voucher_no)
                posted[key] = posted.get(key, Decimal(0)) + decimal(row.amount_in_account_currency)
            return posted

        with _as_erpnext():
            group = frappe.db.get_value("Supplier Group", {"is_group": 0}, "name")
            supplier = frappe.get_doc({"doctype": "Supplier", "supplier_name": "Synthetic pre-dispatch freight supplier",
                                       "supplier_type": "Company", "supplier_group": group}).insert(ignore_permissions=True)
            receipts = []
            for quantity, unit_rate in ((6, 100), (4, 110)):
                doc = frappe.new_doc("Purchase Receipt")
                doc.update({"company": company, "supplier": supplier.name, "currency": currency, "conversion_rate": 1})
                doc.append("items", {"item_code": item, "qty": quantity, "received_qty": quantity,
                                     "rate": unit_rate, "warehouse": warehouse,
                                     "uom": uom, "stock_uom": uom, "conversion_factor": 1})
                doc.flags.ignore_permissions = True
                doc.insert()
                doc.submit()
                receipts.append(doc)

            exact_lots = {(doc.name, doc.items[0].name): qty for doc, qty in zip(receipts, (6, 4), strict=True)}
            stock_before = active_stock()
            self.assertEqual({(row.voucher_no, row.voucher_detail_no): row.actual_qty for row in stock_before}, exact_lots)
            self.assertEqual(sum(decimal(row.stock_value_difference) for row in stock_before), Decimal("1040.00"))
            # Native invoice mapper; do not turn on SmartStock's separate partial-billing path.
            bills = []
            for index, (receipt, (quantity, rate)) in enumerate(zip(receipts, ((6, 100), (4, 110)), strict=True), 1):
                invoice = make_purchase_invoice(receipt.name)
                invoice.update({"bill_no": f"SYNTH-FREIGHT-BILL-{index}", "bill_date": receipt.posting_date, "update_stock": 0})
                invoice.flags.ignore_permissions = True
                invoice.insert()
                invoice.submit()
                self.assertEqual(len(invoice.items), 1)
                row = invoice.items[0]
                self.assertEqual((row.purchase_receipt, row.pr_detail, row.item_code, row.qty, decimal(row.rate)),
                                 (receipt.name, receipt.items[0].name, item, quantity, Decimal(rate)))
                self.assertEqual(decimal(invoice.grand_total), Decimal(quantity * rate))
                self.assertEqual(invoice.update_stock, 0)
                bills.append(invoice)
            self.assertEqual(outstanding(bills), [Decimal(600), Decimal(440)])
            ledger_before = {("Purchase Invoice", bill.name, "Purchase Invoice", bill.name): Decimal(expected)
                             for bill, expected in zip(bills, (600, 440), strict=True)}
            self.assertEqual(payment_ledger(), ledger_before)
            self.assertEqual(active_stock(), stock_before)
            with self.assertRaises(frappe.ValidationError):
                make_purchase_invoice(receipts[0].name)

            untouched = ("Purchase Invoice", "Stock Entry", "Payment Entry", "Delivery Note", "Purchase Receipt")
            unchanged_counts = [frappe.db.count(dt, {"company": company}) for dt in untouched]
            voucher = frappe.new_doc("Landed Cost Voucher")
            voucher.update({"company": company, "distribute_charges_based_on": "Qty"})
            for doc in receipts:
                voucher.append("purchase_receipts", {"receipt_document_type": doc.doctype,
                                                     "receipt_document": doc.name, "supplier": supplier.name,
                                                     "posting_date": doc.posting_date, "grand_total": doc.base_grand_total})
            voucher.append("taxes", {"description": "Synthetic eligible freight",
                                     "expense_account": freight_account, "amount": 60})
            voucher.flags.ignore_permissions = True
            voucher.insert()
            voucher.submit()

        self.assertEqual(len(voucher.items), 2)
        self.assertEqual({(row.receipt_document, row.purchase_receipt_item): decimal(row.applicable_charges)
                          for row in voucher.items},
                         {(doc.name, doc.items[0].name): Decimal(amount)
                          for doc, amount in zip(receipts, ("36.00", "24.00"), strict=True)})
        stock_after = active_stock()
        self.assertEqual(len(stock_after), 2)
        self.assertEqual({(row.voucher_no, row.voucher_detail_no): row.actual_qty for row in stock_after}, exact_lots)
        self.assertEqual({row.voucher_type for row in stock_after}, {"Purchase Receipt"})
        self.assertEqual(sum(decimal(row.stock_value_difference) for row in stock_after), Decimal("1100.00"))
        self.assertEqual({row.voucher_no: decimal(row.stock_value_difference) for row in stock_after},
                         {receipts[0].name: Decimal("636.00"), receipts[1].name: Decimal("464.00")})
        freight_ledger = frappe.get_all("GL Entry", filters={"company": company, "account": freight_account,
                                                            "voucher_type": "Purchase Receipt", "is_cancelled": 0,
                                                            "voucher_no": ["in", [doc.name for doc in receipts]]},
                                        fields=["credit", "debit"])
        self.assertEqual(sum(decimal(row.credit) - decimal(row.debit) for row in freight_ledger), Decimal("60.00"))
        self.assertEqual([frappe.db.count(dt, {"company": company}) for dt in untouched], unchanged_counts)
        self.assertEqual([decimal(frappe.db.get_value("Purchase Receipt", doc.name, "base_grand_total"))
                          for doc in receipts], [Decimal("600.00"), Decimal("440.00")])
        self.assertEqual(outstanding(bills), [Decimal(600), Decimal(440)])
        self.assertEqual(payment_ledger(), ledger_before)

        with _as_erpnext():
            cash = frappe.db.get_value("Company", company, "default_cash_account")
            self.assertTrue(cash)
            payment = get_payment_entry("Purchase Invoice", bills[0].name, bank_account=cash, party_amount=200)
            self.assertEqual((payment.paid_from, payment.paid_from_account_currency, payment.paid_to_account_currency),
                             (cash, currency, currency))
            self.assertEqual(len(payment.references), 1)
            row = payment.references[0]
            self.assertEqual((row.reference_doctype, row.reference_name, decimal(row.allocated_amount)),
                             ("Purchase Invoice", bills[0].name, Decimal(200)))
            payment.update({"reference_no": "SYNTH-FREIGHT-PAYMENT-1", "reference_date": bills[0].posting_date})
            payment.flags.ignore_permissions = True
            payment.insert()
            payment.submit()
        self.assertEqual(outstanding(bills), [Decimal(400), Decimal(440)])
        paid_first = {("Payment Entry", payment.name, "Purchase Invoice", bills[0].name): Decimal(-200)}
        self.assertEqual(payment_ledger(payment=payment), paid_first)
        self.assertEqual(payment_ledger(), {**ledger_before, **paid_first})
        self.assertEqual(active_stock(), stock_after)
        self.assertEqual([frappe.db.count(dt, {"company": company}) for dt in untouched],
                         [count + (dt == "Payment Entry") for dt, count in zip(untouched, unchanged_counts, strict=True)])
        print("PASS native pre-dispatch freight and separate bills: 636 plus 464 stock value, outstanding 400 and 440", flush=True)
        print("PASS supplier Payment Ledger: one signed payment on the first bill, second bill unchanged by freight and payment",
              flush=True)

    def test_native_late_freight_reposts_fifo_shipment_and_remaining_value_in_disposable_site(self):
        import re
        from datetime import timedelta

        from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
        from erpnext.stock.doctype.purchase_receipt.purchase_receipt import make_purchase_invoice
        from erpnext.stock.doctype.repost_item_valuation.repost_item_valuation import repost
        from erpnext.stock.utils import get_valuation_method
        from smartstock.access import require_company_access
        from smartstock.catalog import create_product
        from smartstock.restore_fixture import FIXTURE_SITE
        from smartstock.supplier_purchase_receipt_evidence import ExpectedReceiptLine, NativeReceiptLine, verified_native_receipt_lines

        if not frappe.in_test or not re.fullmatch(FIXTURE_SITE, frappe.local.site):
            self.skipTest("Late freight and valuation reposts are limited to the disposable test site.")
        company = frappe.db.get_value("SmartStock Company", COMPANY_A, "company")
        self.assertEqual(company, "Fixture Company A")
        currency, cost_center = frappe.db.get_value("Company", company, ["default_currency", "cost_center"])
        self.assertEqual(currency, "EUR")
        scope = {"company": company, "is_group": 0}
        freight_account = frappe.db.get_value("Account", {**scope, "account_name": "Expenses Included In Valuation"}, "name")
        cogs_account = frappe.db.get_value("Account", {**scope, "account_type": "Cost of Goods Sold"}, "name")
        self.assertTrue(freight_account and cogs_account and cost_center)
        product = create_product({"company_id": COMPANY_A, "sku": "LCV-FIFO-SHIPPED",
                                  "name": "Synthetic FIFO late freight", "unit_code": "pcs"})["product_id"]
        item = frappe.db.get_value("SmartStock Company Product", product, "item")
        uom = frappe.db.get_value("Item", item, "stock_uom")
        warehouse = frappe.db.get_value("SmartStock Location", LOCATION_A1_A01, "erpnext_warehouse")
        self.assertTrue(item and uom and warehouse)
        access = require_company_access(COMPANY_A)
        clock = frappe.utils.now_datetime().replace(microsecond=0) - timedelta(minutes=4)

        def original_line(receipt, supplier, quantity, rate):
            return verified_native_receipt_lines(access, receipt.name, supplier, warehouse,
                                                 [ExpectedReceiptLine(product, quantity, Decimal(rate))])

        def stamp(offset):
            date = clock + timedelta(minutes=offset)
            return {"posting_date": date.date(), "posting_time": date.time().isoformat(), "set_posting_time": 1}

        def cents(value):
            return Decimal(str(value)).quantize(Decimal("0.01"))

        def inventory_and_expense(delivery):
            entries = frappe.get_all("Stock Ledger Entry", filters={"company": company, "item_code": item,
                                                                     "warehouse": warehouse, "is_cancelled": 0},
                                     fields=["voucher_type", "voucher_no", "stock_value_difference", "actual_qty"])
            departures = [e for e in entries if e.voucher_type == "Delivery Note" and e.voucher_no == delivery.name]
            self.assertEqual([e.actual_qty for e in departures], [-2])
            expense = frappe.get_all("GL Entry", filters={"company": company, "voucher_type": "Delivery Note",
                                                            "voucher_no": delivery.name, "account": cogs_account,
                                                            "is_cancelled": 0}, fields=["debit", "credit"])
            return (sum(e.actual_qty for e in entries), sum(cents(e.stock_value_difference) for e in entries),
                    -cents(departures[0].stock_value_difference), sum(cents(e.debit) - cents(e.credit) for e in expense))

        def bills_and_payable_ledger(bills, supplier_name):
            facts = {}
            for bill in bills:
                current = frappe.get_doc("Purchase Invoice", bill.name)
                self.assertEqual((current.company, current.supplier, current.currency, current.docstatus, current.update_stock),
                                 (company, supplier_name, currency, 1, 0))
                self.assertEqual(len(current.items), 1)
                line = current.items[0]
                facts[current.name] = (line.purchase_receipt, line.pr_detail, line.item_code, line.qty,
                                       cents(line.rate), cents(current.grand_total), cents(current.outstanding_amount))
            rows = frappe.get_all("Payment Ledger Entry", filters={
                "company": company, "party_type": "Supplier", "party": supplier_name, "account_type": "Payable",
                "against_voucher_type": "Purchase Invoice", "against_voucher_no": ["in", list(facts)], "delinked": 0,
            }, fields=["voucher_type", "voucher_no", "against_voucher_no", "amount_in_account_currency", "account_currency"])
            ledger = {}
            for row in rows:
                self.assertEqual(row.account_currency, currency)
                key = row.voucher_type, row.voucher_no, row.against_voucher_no
                ledger[key] = ledger.get(key, Decimal(0)) + cents(row.amount_in_account_currency)
            return facts, ledger

        with _as_erpnext():
            fixture_item = frappe.get_doc("Item", item)
            fixture_item.valuation_method = "FIFO"
            fixture_item.save(ignore_permissions=True)
            self.assertEqual(get_valuation_method(item, company), "FIFO")
            # Choose the native per-transaction queue mode in the uncommitted fixture.
            frappe.db.set_single_value("Stock Reposting Settings", "item_based_reposting", 0)
            supplier = frappe.get_doc({"doctype": "Supplier", "supplier_name": "Synthetic FIFO late freight supplier",
                                       "supplier_type": "Company",
                                       "supplier_group": frappe.db.get_value("Supplier Group", {"is_group": 0}, "name")
                                       }).insert(ignore_permissions=True)
            customer = frappe.get_doc({"doctype": "Customer", "customer_name": "Synthetic FIFO late freight buyer",
                                       "customer_type": "Company",
                                       "customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
                                       "territory": frappe.db.get_value("Territory", {"is_group": 0}, "name")
                                       }).insert(ignore_permissions=True)
            receipts = []
            for offset, (quantity, rate) in enumerate(((6, 100), (4, 110))):
                row = {"item_code": item, "qty": quantity, "received_qty": quantity, "rate": rate,
                       "warehouse": warehouse, "uom": uom, "stock_uom": uom, "conversion_factor": 1}
                receipt = frappe.get_doc({"doctype": "Purchase Receipt", "company": company, "supplier": supplier.name,
                                          "currency": currency, "conversion_rate": 1, "items": [row], **stamp(offset)})
                receipt.flags.ignore_permissions = True
                receipt.insert()
                receipt.submit()
                receipts.append(receipt)
            first, second = receipts
            first_evidence = (NativeReceiptLine(first.name, first.items[0].name, product, 6, Decimal(100)),)
            second_evidence = (NativeReceiptLine(second.name, second.items[0].name, product, 4, Decimal(110)),)
            self.assertEqual(original_line(first, supplier.name, 6, 100), first_evidence)
            self.assertEqual(original_line(second, supplier.name, 4, 110), second_evidence)
            delivery = frappe.get_doc({"doctype": "Delivery Note", "company": company, "customer": customer.name,
                                       "currency": currency, "conversion_rate": 1, **stamp(2),
                                       "items": [{"item_code": item, "qty": 2, "rate": 150, "warehouse": warehouse,
                                                  "uom": uom, "stock_uom": uom, "conversion_factor": 1,
                                                  "expense_account": cogs_account, "cost_center": cost_center}]})
            delivery.flags.ignore_permissions = True
            delivery.insert()
            delivery.submit()
            self.assertEqual(inventory_and_expense(delivery), (8, Decimal("840.00"), Decimal("200.00"), Decimal("200.00")))

            # The warehouse has already shipped two units from the first receipt.
            # Finance records the original lot bills before the late freight adjustment.
            bills = []
            for index, receipt in enumerate(receipts, 1):
                bill = make_purchase_invoice(receipt.name)
                bill.update({"bill_no": f"SYNTH-LATE-FREIGHT-{index}", "bill_date": frappe.utils.nowdate(), "update_stock": 0})
                bill.flags.ignore_permissions = True
                bill.insert()
                bill.submit()
                bills.append(bill)
            cash = frappe.db.get_value("Company", company, "default_cash_account")
            self.assertTrue(cash)
            payment = get_payment_entry("Purchase Invoice", bills[0].name, bank_account=cash, party_amount=200)
            self.assertEqual(len(payment.references), 1)
            self.assertEqual((payment.references[0].reference_name, cents(payment.references[0].allocated_amount)),
                             (bills[0].name, Decimal(200)))
            payment.update({"reference_no": "SYNTH-LATE-FREIGHT-PAYMENT", "reference_date": frappe.utils.nowdate()})
            payment.flags.ignore_permissions = True
            payment.insert()
            payment.submit()
            accounted = bills_and_payable_ledger(bills, supplier.name)
            self.assertEqual(accounted, (
                {bills[0].name: (first.name, first.items[0].name, item, 6, Decimal(100), Decimal(600), Decimal(400)),
                 bills[1].name: (second.name, second.items[0].name, item, 4, Decimal(110), Decimal(440), Decimal(440))},
                {("Purchase Invoice", bills[0].name, bills[0].name): Decimal(600),
                 ("Purchase Invoice", bills[1].name, bills[1].name): Decimal(440),
                 ("Payment Entry", payment.name, bills[0].name): Decimal(-200)},
            ))
            self.assertEqual(inventory_and_expense(delivery), (8, Decimal(840), Decimal(200), Decimal(200)))

            receipt_ids = [doc.name for doc in receipts]
            repost_scope = {"company": company, "voucher_type": "Purchase Receipt", "voucher_no": ["in", receipt_ids],
                            "via_landed_cost_voucher": 1, "docstatus": 1}
            self.assertFalse(frappe.db.exists("Repost Item Valuation", repost_scope))
            untouched = ("Purchase Receipt", "Delivery Note", "Stock Entry", "Purchase Invoice", "Payment Entry")
            counts = [frappe.db.count(doctype, {"company": company}) for doctype in untouched]
            voucher = frappe.get_doc({"doctype": "Landed Cost Voucher", "company": company, "distribute_charges_based_on": "Qty",
                                      "purchase_receipts": [{"receipt_document_type": doc.doctype, "receipt_document": doc.name,
                                                             "supplier": supplier.name, "posting_date": doc.posting_date,
                                                             "grand_total": doc.base_grand_total} for doc in receipts],
                                      "taxes": [{"description": "Synthetic late freight", "expense_account": freight_account,
                                                 "amount": 60}]})
            voucher.flags.ignore_permissions = True
            voucher.insert()
            voucher.submit()
            self.assertEqual({(row.receipt_document, row.purchase_receipt_item): cents(row.applicable_charges)
                              for row in voucher.items},
                             {(doc.name, doc.items[0].name): Decimal(charge)
                              for doc, charge in zip(receipts, ("36.00", "24.00"), strict=True)})
            related = frappe.get_all("Repost Item Valuation", filters=repost_scope, pluck="name", order_by="posting_date, posting_time, creation")
            self.assertTrue(related, "The late freight needs a native valuation repost for the later shipment.")
            for identity in related:
                job = frappe.get_doc("Repost Item Valuation", identity)
                self.assertEqual(job.based_on, "Transaction")
                self.assertIn(job.voucher_no, receipt_ids)
                if job.status == "Queued":
                    # Run only this exact fixture's native job, with commits disabled by frappe.in_test.
                    repost(job)
                self.assertIn(frappe.db.get_value("Repost Item Valuation", identity, "status"), ("Completed", "Skipped"))
            self.assertIn("Completed", [frappe.db.get_value("Repost Item Valuation", identity, "status") for identity in related])

        self.assertEqual(inventory_and_expense(delivery), (8, Decimal("888.00"), Decimal("212.00"), Decimal("212.00")))
        self.assertEqual(original_line(first, supplier.name, 6, 100), first_evidence)
        self.assertEqual(original_line(second, supplier.name, 4, 110), second_evidence)
        # Remaining FIFO stock and the new valuation are not the original quantity or purchase rate.
        for quantity, rate in ((4, 100), (6, 106)):
            self.assertEqual(code(self, lambda: original_line(first, supplier.name, quantity, rate)),
                             "native_receipt_evidence_unverified")
        self.assertEqual([frappe.db.count(doctype, {"company": company}) for doctype in untouched], counts)
        self.assertEqual([cents(frappe.db.get_value("Purchase Receipt", name, "base_grand_total"))
                          for name in receipt_ids], [Decimal("600.00"), Decimal("440.00")])
        self.assertEqual(bills_and_payable_ledger(bills, supplier.name), accounted)
        print("PASS late FIFO freight: cost 212, eight units valued at 888, lot-linked bills and balances unchanged",
              flush=True)

    def test_prior_supplier_credit_holds_whole_order_return_before_stock_or_credit_moves(self):
        import re

        from erpnext.accounts.doctype.purchase_invoice.purchase_invoice import make_debit_note
        from erpnext.controllers.sales_and_purchase_return import get_returned_qty_map_for_row
        from smartstock.catalog import create_product
        from smartstock.payables import LOT_EVIDENCE_PROFILE, reverse_bill
        from smartstock.restore_fixture import FIXTURE_SITE
        from smartstock.supplier_bill_readback import invoice_lot_evidence

        if not frappe.in_test or not re.fullmatch(FIXTURE_SITE, frappe.local.site):
            self.skipTest("Price-only credit rehearsal is permitted only on a disposable test site.")
        company = frappe.db.get_value("SmartStock Company", COMPANY_A, "company")
        self.assertEqual(company, "Fixture Company A")
        accounts = frappe.get_doc("Company", company)
        self.assertEqual(accounts.default_currency, "EUR")
        product = create_product({"company_id": COMPANY_A, "sku": "CREDIT-KEPT-SIX", "approved_rate": "100.00",
                                  "name": "Synthetic price credit goods", "unit_code": "pcs"})["product_id"]
        item = frappe.db.get_value("SmartStock Company Product", product, "item")
        warehouse = frappe.db.get_value("SmartStock Location", LOCATION_A1_A01, "erpnext_warehouse")
        with _as_erpnext():
            native_supplier = frappe.get_doc({"doctype": "Supplier", "supplier_name": "Synthetic price credit supplier",
                                              "supplier_type": "Company",
                                              "supplier_group": frappe.db.get_value("Supplier Group", {"is_group": 0}, "name")
                                              }).insert(ignore_permissions=True)

        def cents(value):
            return Decimal(str(value)).quantize(Decimal("0.01"))

        def stock_evidence():
            return (frappe.db.get_value("Bin", {"item_code": item, "warehouse": warehouse}, "actual_qty"),
                    frappe.db.count("Stock Ledger Entry", {"company": company, "item_code": item}))

        draft = create_supplier_order({"company_id": COMPANY_A, "supplier_id": self.supplier, "product_id": product, "quantity": 6})
        request = {"company_id": COMPANY_A, "order_id": draft["order_id"]}
        receipt = receive_supplier_order({**request, "location_id": LOCATION_A1_A01, "reference": "CREDIT-KEPT-RECEIPT"})
        self.assertEqual(stock_evidence()[0], 6)
        profile = {COMPANY_A: {"suppliers": {self.supplier: native_supplier.name},
                               "receipt_clearing_account": accounts.stock_adjustment_account,
                               "payable_account": accounts.default_payable_account}}
        with patch.dict(frappe.conf, {"smartstock_supplier_payables": profile,
                                      LOT_EVIDENCE_PROFILE: {COMPANY_A: True}}):
            original_result = record_supplier_invoice({**request, "amount": "600", "reference": "CREDIT-KEPT-BILL"})
            invoice_id = original_result["purchase_invoice"]
            invoice_doc = frappe.get_doc("Purchase Invoice", invoice_id)
            self.assertEqual((cents(invoice_doc.grand_total), cents(invoice_doc.outstanding_amount)), (Decimal(600), Decimal(600)))
            self.assertEqual([row.qty for row in invoice_doc.items], [6])
            exact_link = invoice_lot_evidence(COMPANY_A, draft["order_id"])
            self.assertEqual(exact_link["status"], "verified")
            stock_before = stock_evidence()
            with _as_erpnext():
                price_note = make_debit_note(invoice_id)
                price_note.update_stock = 0
                price_note.update_outstanding_for_self = 0
                self.assertEqual([(row.purchase_invoice_item, row.qty) for row in price_note.items],
                                 [(invoice_doc.items[0].name, -6)])
                price_note.items[0].rate = 10
                price_note.items[0].price_list_rate = 10
                price_note.flags.ignore_permissions = True
                price_note.insert()
                price_note.submit()
                self.assertEqual(cents(price_note.grand_total), Decimal("-60"))
                used = get_returned_qty_map_for_row(invoice_id, native_supplier.name, invoice_doc.items[0].name, "Purchase Invoice")
                self.assertEqual(used.qty_in_stock_uom, 6)
                mapped_again = make_debit_note(invoice_id)
                self.assertFalse(any(row.qty < 0 for row in mapped_again.items),
                                 "The price-only return consumes the native mapper's quantity, not physical stock.")
            self.assertEqual(stock_evidence(), stock_before)
            self.assertEqual(cents(frappe.db.get_value("Purchase Invoice", invoice_id, "outstanding_amount")), Decimal(540))
            self.assertEqual(invoice_lot_evidence(COMPANY_A, draft["order_id"]), exact_link)

            def document_counts():
                return tuple(frappe.db.count(doctype, {"company": company}) for doctype in ("Purchase Invoice", "Stock Entry"))

            counts_before = document_counts()
            with patch("smartstock.payables.reverse_bill", wraps=reverse_bill) as native_credit:
                with self.assertRaises(AccessError) as stopped:
                    reverse_supplier_order({**request, "action": "return", "expected_status": "received",
                                            "stock_entry": receipt["stock_entry"], "invoice_reference": "CREDIT-KEPT-BILL",
                                            "payment_entry": None})
                self.assertEqual((stopped.exception.code, stopped.exception.status), ("supplier_credit_review_required", 409))
                native_credit.assert_not_called()
            # Direct invocation does not perform an HTTP rollback: these unchanged
            # rows prove that the preflight stopped the return before either write.
            self.assertEqual(stock_evidence(), stock_before)
            self.assertEqual(document_counts(), counts_before)
            self.assertEqual(cents(frappe.db.get_value("Purchase Invoice", invoice_id, "outstanding_amount")), Decimal(540))
            self.assertEqual(invoice_lot_evidence(COMPANY_A, draft["order_id"]), exact_link)
            saved = frappe.db.get_value("SmartStock Supplier Order", draft["order_id"], ["status", "purchase_credit"], as_dict=True)
            self.assertEqual(saved.status, "received")
            self.assertFalse(saved.purchase_credit)

    def test_only_a_received_order_can_be_billed_and_only_by_the_right_role(self):
        self.assertEqual(code(self, lambda: record_supplier_invoice({"company_id": COMPANY_A, "order_id": self.order, "amount": "40", "reference": "INV-1"})), "order_state")
        receive_supplier_order({"company_id": COMPANY_A, "order_id": self.order, "location_id": LOCATION_A1_A01})
        with acting_as(VIEWER):
            self.assertEqual(code(self, lambda: record_supplier_invoice({"company_id": COMPANY_A, "order_id": self.order, "amount": "40", "reference": "INV-1"})), "permission_denied")

    def test_native_purchase_invoice_payment_and_return_link_to_a_fully_received_order(self):
        from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
        from smartstock.payables import LOT_EVIDENCE_PROFILE, SUPPLIER_BILL_LOT
        from smartstock.restore_supplier_evidence import supplier_evidence_snapshot
        from smartstock.supplier_bill_readback import invoice_lot_evidence

        company = frappe.db.get_value("SmartStock Company", COMPANY_A, "company")
        accounts = frappe.get_doc("Company", company)
        with _as_erpnext():
            supplier = frappe.get_doc({
                "doctype": "Supplier", "supplier_name": "Documented Fixture Supplier",
                "supplier_group": frappe.db.get_value("Supplier Group", {"is_group": 0}, "name"),
                "supplier_type": "Company",
            }).insert()
        settings = {
            "suppliers": {self.supplier: supplier.name},
            "receipt_clearing_account": accounts.stock_adjustment_account,
            "payable_account": accounts.default_payable_account,
            "payment_account": accounts.default_cash_account,
        }
        order = {"company_id": COMPANY_A, "order_id": self.order}
        with patch.dict(frappe.conf, {"smartstock_supplier_payables": {COMPANY_A: settings},
                                      LOT_EVIDENCE_PROFILE: {COMPANY_A: True}}):
            receipts = [receive_supplier_order({**order, "location_id": LOCATION_A1_A01, "reference": reference,
                                               "lines": [{"product_id": PRODUCT_A, "quantity": 2}]})
                        for reference in ("BILL-LOT-1", "BILL-LOT-2")]
            stock_before = [frappe.db.count(kind) for kind in ("Stock Entry", "Stock Ledger Entry")]
            payable = record_supplier_invoice({**order, "amount": "40", "reference": "FIXTURE-BILL-1"})
            self.assertEqual([frappe.db.count(kind) for kind in ("Stock Entry", "Stock Ledger Entry")], stock_before)
            def clearing_amount(voucher, side):
                return frappe.db.get_value("GL Entry", {"voucher_no": voucher, "company": company,
                    "account": accounts.stock_received_but_not_billed, "is_cancelled": 0}, side)

            self.assertEqual(sum(clearing_amount(r["receipt_stock_entry"], "credit") for r in receipts), 40)
            self.assertEqual(clearing_amount(payable["purchase_invoice"], "debit"), 40)
            self.assertEqual(frappe.db.get_value("Purchase Invoice", payable["purchase_invoice"], "update_stock"), 0)
            # This is the native validation only: no landed-cost voucher is saved or submitted.
            before_vouchers = frappe.db.count("Landed Cost Voucher")
            for doctype, source, expected_error in (
                ("Stock Entry", receipts[0]["receipt_stock_entry"], "Manufacture or Repack"),
                ("Purchase Invoice", payable["purchase_invoice"], "no stock impact"),
            ):
                voucher = frappe.get_doc({"doctype": "Landed Cost Voucher", "company": company,
                                         "purchase_receipts": [{"receipt_document_type": doctype, "receipt_document": source}]})
                with self.assertRaises(frappe.ValidationError) as invalid_lcv:
                    voucher.validate_receipt_documents()
                self.assertIn(expected_error, str(invalid_lcv.exception))
            self.assertEqual(frappe.db.count("Landed Cost Voucher"), before_vouchers)
            self.assertEqual([frappe.db.count(kind) for kind in ("Stock Entry", "Stock Ledger Entry")], stock_before)
            invoice = frappe.get_doc("Purchase Invoice", payable["purchase_invoice"])
            seen = frappe.get_all(SUPPLIER_BILL_LOT, filters={"supplier_order": self.order}, fields=["company", "purchase_invoice", "invoice_line_id", "stock_entry", "receipt_line_id", "billed_quantity", "unit_rate"])
            original = [(r["receipt_stock_entry"], frappe.get_doc("Stock Entry", r["receipt_stock_entry"]).items[0].name) for r in receipts]
            self.assertEqual({(r.stock_entry, r.receipt_line_id) for r in seen}, set(original))
            by_entry = {r.stock_entry: r.invoice_line_id for r in seen}
            self.assertEqual([by_entry[entry] for entry, _ in original], [line.name for line in invoice.items])
            self.assertEqual({(r.company, r.purchase_invoice, r.billed_quantity, Decimal(r.unit_rate)) for r in seen},
                             {(COMPANY_A, invoice.name, 2, Decimal(10))})
            self.assertEqual(record_supplier_invoice({**order, "amount": "40", "reference": "FIXTURE-BILL-1"})["purchase_invoice"], invoice.name)
            self.assertEqual(frappe.db.count(SUPPLIER_BILL_LOT, {"supplier_order": self.order}), 2)
            self.assertEqual(supplier_evidence_snapshot(COMPANY_A)["native_bill_lots"]["count"], 2)
            traced = invoice_lot_evidence(COMPANY_A, self.order)
            self.assertEqual((traced["status"], traced["scope"], traced["purchase_invoice"]), ("verified", "linked_invoice_only", invoice.name))
            self.assertEqual([(row["stock_entry"], row["receipt_line_id"]) for row in traced["lines"]], original)
            self.assertEqual({row["sku"] for row in traced["lines"]}, {"RAM-001"})
            self.assertEqual({row["item_code"] for row in traced["lines"]}, {line.item_code for line in invoice.items})
            self.assertEqual({row["shelf_code"] for row in traced["lines"]}, {"A-01"})
            for row in traced["lines"]:
                self.assertEqual(row["posted_on"], str(frappe.db.get_value("Stock Entry", row["stock_entry"], "posting_date")))
            was_active = frappe.db.get_value("SmartStock Company Product", PRODUCT_A, "active")
            try:
                frappe.db.set_value("SmartStock Company Product", PRODUCT_A, "active", 0)
                self.assertEqual(invoice_lot_evidence(COMPANY_A, self.order), traced)
            finally:
                frappe.db.set_value("SmartStock Company Product", PRODUCT_A, "active", was_active)
            self.assertEqual([frappe.db.count(kind) for kind in ("Stock Entry", "Stock Ledger Entry")], stock_before)
            with acting_as(SINGLE_RECEIVER):
                self.assertEqual(code(self, lambda: invoice_lot_evidence(COMPANY_A, self.order)), "permission_denied")
            payment = {**order, "amount": "15", "reference": "FIXTURE-BANK-1", "expected_invoice": invoice.name}
            original_payment_count = frappe.db.count("Payment Entry", {"company": company})
            with patch("smartstock.payables.post_payment") as should_not_post:
                self.assertEqual(code(self, lambda: record_supplier_payment({**payment, "expected_invoice": "OLD-PINV"})),
                                 "supplier_payment_invoice_changed")
                self.assertEqual(code(self, lambda: record_supplier_payment({**payment, "expected_invoice": " "})),
                                 "validation_error")
                should_not_post.assert_not_called()
            self.assertEqual(frappe.db.count("Payment Entry", {"company": company}), original_payment_count)

            def misdirected_draft(*args, **kwargs):
                draft = get_payment_entry(*args, **kwargs)
                self.assertEqual(draft.references[0].reference_name, invoice.name)
                draft.references[0].reference_name = "UNRELATED-FIXTURE-INVOICE"
                return draft

            with patch("erpnext.accounts.doctype.payment_entry.payment_entry.get_payment_entry", side_effect=misdirected_draft):
                self.assertEqual(code(self, lambda: record_supplier_payment(payment)), "supplier_payment_draft_mismatch")
            self.assertEqual(frappe.db.count("Payment Entry", {"company": company}), original_payment_count)
            self.assertEqual(Decimal(str(frappe.db.get_value("Purchase Invoice", invoice.name, "outstanding_amount"))),
                             Decimal(40))
            self.assertEqual(supplier_evidence_snapshot(COMPANY_A)["native_payment_allocations"]["count"], 0)
            paid = record_supplier_payment(payment)
            self.assertEqual(record_supplier_payment(payment)["payment_entry"], paid["payment_entry"])
            self.assertEqual(code(self, lambda: record_supplier_payment({**payment, "expected_invoice": "OLD-PINV"})),
                             "supplier_payment_invoice_changed")
            self.assertEqual(frappe.db.get_value("Payment Entry", paid["payment_entry"], "docstatus"), 1)
            print("PASS supplier payment binds the reviewed invoice before posting or replay", flush=True)
            self.assertEqual(float(paid["outstanding_amount"]), 25)
            print("PASS supplier payment draft: unrelated invoice blocked before any payment or ledger change", flush=True)
            self.assertEqual(code(self, lambda: record_supplier_payment({**payment, "amount": "14"})), "idempotency_conflict")
            self.assertEqual(code(self, lambda: record_supplier_payment({**payment, "amount": "26", "reference": "FIXTURE-BANK-2"})), "validation_error")
            fully_paid = record_supplier_payment({**payment, "amount": "25", "reference": "FIXTURE-BANK-2"})
            self.assertEqual(float(fully_paid["outstanding_amount"]), 0)
            self.assertEqual(sorted(float(row["amount"]) for row in fully_paid["payments"]), [15, 25])
            self.assertEqual(len(record_supplier_payment(payment)["payments"]), 2)
            self.assertEqual(supplier_evidence_snapshot(COMPANY_A)["native_payment_allocations"]["count"], 2)
            with acting_as(VIEWER):
                visible = next(row for row in list_supplier_orders(COMPANY_A)["orders"] if row["order_id"] == self.order)
                self.assertEqual((visible["outstanding_amount"], visible["payments"]), (None, []))
            reviewed = reversal(order["order_id"], "return", "received")
            returned = reverse_supplier_order(reviewed)
            self.assertEqual(clearing_amount(returned["return_stock_entry"], "debit"), 40)
            credit = frappe.db.get_value("Purchase Invoice", returned["purchase_credit"],
                                         ["return_against", "docstatus", "is_return", "update_stock"], as_dict=True)
            self.assertEqual((credit.return_against, credit.docstatus, credit.is_return, credit.update_stock),
                             (payable["purchase_invoice"], 1, 1, 0))
            self.assertEqual(frappe.db.get_value("Purchase Invoice", payable["purchase_invoice"], "docstatus"), 1)
            for recorded in fully_paid["payments"]:
                self.assertEqual(frappe.db.get_value("Payment Entry", recorded["payment_entry"], "docstatus"), 1)
            self.assertEqual(reverse_supplier_order(reviewed)["purchase_credit"], returned["purchase_credit"])
            self.assertEqual(frappe.db.count("Purchase Invoice", {"return_against": payable["purchase_invoice"]}), 1)
            self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "action": "supplier_order_returned"}), 1)


def reversal(order_id, action, expected_status):
    """Build the state snapshot shown by the test operator before the action."""
    fields = frappe.db.get_value("SmartStock Supplier Order", order_id,
                                 ["stock_entry", "invoice_reference", "payment_entry"], as_dict=True)
    return {"company_id": COMPANY_A, "order_id": order_id, "action": action,
            "expected_status": expected_status, **fields}


class TestSupplierRollback(IntegrationTestCase):
    def setUp(self):
        session = signed_in_as(ADMINISTRATOR)
        session.__enter__()
        self.addCleanup(session.__exit__, None, None, None)
        self.supplier = add_supplier({"company_id": COMPANY_A, "name": "Acme Parts"})["supplier_id"]
        self.order = create_supplier_order({"company_id": COMPANY_A, "supplier_id": self.supplier, "product_id": PRODUCT_A, "quantity": 4})["order_id"]

    def shelf_stock(self):
        shelf = frappe.db.get_value("SmartStock Location", LOCATION_A1_A01, "erpnext_warehouse")
        item = frappe.db.get_value("SmartStock Company Product", PRODUCT_A, "item")
        return int(frappe.db.get_value("Bin", {"warehouse": shelf, "item_code": item}, "actual_qty") or 0)

    def test_a_draft_is_cancelled_once_and_cannot_be_received_after(self):
        done = reverse_supplier_order(reversal(self.order, "cancel", "draft"))
        self.assertEqual(done["status"], "cancelled")
        self.assertEqual(reverse_supplier_order(reversal(self.order, "cancel", "draft"))["status"], "cancelled")
        self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "action": "supplier_order_cancelled"}), 1)
        self.assertEqual(code(self, lambda: receive_supplier_order({"company_id": COMPANY_A, "order_id": self.order, "location_id": LOCATION_A1_A01})), "order_state")

    def test_stale_cancel_does_not_return_a_concurrent_partial_receipt(self):
        stale = reversal(self.order, "cancel", "draft")
        before = self.shelf_stock()
        received = receive_supplier_order({
            "company_id": COMPANY_A, "order_id": self.order, "location_id": LOCATION_A1_A01,
            "lines": [{"product_id": PRODUCT_A, "quantity": 2}], "reference": "REGISTERED-DELIVERY",
        })
        self.assertEqual(code(self, lambda: reverse_supplier_order(stale)), "supplier_order_changed")
        current = next(row for row in list_supplier_orders(COMPANY_A)["orders"] if row["order_id"] == self.order)
        self.assertEqual((current["status"], current["stock_entry"], current["purchase_credit"], self.shelf_stock()),
                         ("partial", received["stock_entry"], None, before + 2))
        self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "action": "supplier_order_returned"}), 0)

    def test_one_return_removes_the_receipts_from_their_original_shelves(self):
        locations = (LOCATION_A1_A01, LOCATION_A1_B03)
        warehouses = {loc: frappe.db.get_value("SmartStock Location", loc, "erpnext_warehouse") for loc in locations}
        item = frappe.db.get_value("SmartStock Company Product", PRODUCT_A, "item")
        def stocks():
            return {loc: int(frappe.db.get_value("Bin", {"warehouse": wh, "item_code": item}, "actual_qty") or 0)
                    for loc, wh in warehouses.items()}
        before = stocks()
        for loc, quantity in zip(locations, (3, 1)):
            receive_supplier_order({
                "company_id": COMPANY_A, "order_id": self.order, "location_id": loc,
                "lines": [{"product_id": PRODUCT_A, "quantity": quantity}], "reference": loc,
            })
        self.assertEqual(stocks(), {loc: before[loc] + amount for loc, amount in zip(locations, (3, 1))})
        history = list_supplier_receipts(COMPANY_A, self.order)
        request = reversal(self.order, "return", "received")
        returned = reverse_supplier_order(request)
        self.assertEqual(returned["status"], "returned")
        movement = returned["return_stock_entry"]
        self.assertTrue(movement)
        self.assertNotEqual(movement, returned["stock_entry"])
        self.assertEqual(returned["stock_entry"], request["stock_entry"])
        self.assertEqual(frappe.db.get_value("Stock Entry", movement, ["stock_entry_type", "docstatus"]), ("Material Issue", 1))
        self.assertEqual(reverse_supplier_order(request)["return_stock_entry"], movement)
        row = next(row for row in list_supplier_orders(COMPANY_A)["orders"] if row["order_id"] == self.order)
        self.assertEqual(row["return_stock_entry"], movement)
        self.assertEqual(list_supplier_receipts(COMPANY_A, self.order), history)
        self.assertEqual(stocks(), before)
        self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "action": "supplier_order_returned"}), 1)

    def test_a_received_order_is_returned_once_and_the_shelf_goes_back(self):
        before = self.shelf_stock()
        receive_supplier_order({"company_id": COMPANY_A, "order_id": self.order, "location_id": LOCATION_A1_A01})
        self.assertEqual(self.shelf_stock(), before + 4)
        done = reverse_supplier_order(reversal(self.order, "return", "received"))
        self.assertEqual((done["status"], self.shelf_stock()), ("returned", before))
        again = reverse_supplier_order(reversal(self.order, "return", "received"))
        self.assertEqual((again["status"], self.shelf_stock()), ("returned", before))
        self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "action": "supplier_order_returned"}), 1)

    def test_an_invoiced_order_is_returned_and_its_invoice_voided_once(self):
        before = self.shelf_stock()
        receive_supplier_order({"company_id": COMPANY_A, "order_id": self.order, "location_id": LOCATION_A1_A01})
        rate = frappe.db.get_value("SmartStock Company Product", PRODUCT_A, "approved_rate")
        billed = record_supplier_invoice({"company_id": COMPANY_A, "order_id": self.order, "amount": str(float(rate) * 4), "reference": "INV-1"})
        self.assertFalse(billed["invoice_voided"])
        done = reverse_supplier_order(reversal(self.order, "return", "received"))
        self.assertEqual((done["status"], done["invoice_voided"], done["invoice_reference"], self.shelf_stock()), ("returned", True, "INV-1", before))
        again = reverse_supplier_order(reversal(self.order, "return", "received"))
        self.assertEqual((again["status"], self.shelf_stock()), ("returned", before))
        self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "action": "supplier_invoice_voided"}), 1)
        self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "action": "supplier_order_returned"}), 1)
        self.assertEqual(code(self, lambda: record_supplier_invoice({"company_id": COMPANY_A, "order_id": self.order, "amount": str(float(rate) * 4), "reference": "INV-2"})), "idempotency_conflict")

    def test_an_invoiced_order_needs_invoice_permission_and_stock_free_to_return(self):
        receive_supplier_order({"company_id": COMPANY_A, "order_id": self.order, "location_id": LOCATION_A1_A01})
        rate = frappe.db.get_value("SmartStock Company Product", PRODUCT_A, "approved_rate")
        record_supplier_invoice({"company_id": COMPANY_A, "order_id": self.order, "amount": str(float(rate) * 4), "reference": "INV-1"})
        with acting_as(VIEWER):
            self.assertEqual(code(self, lambda: reverse_supplier_order(reversal(self.order, "return", "received"))), "permission_denied")
        shelf = frappe.db.get_value("SmartStock Location", LOCATION_A1_A01, "erpnext_warehouse")
        item = frappe.db.get_value("SmartStock Company Product", PRODUCT_A, "item")
        frappe.db.set_value("Bin", {"warehouse": shelf, "item_code": item}, "reserved_stock", self.shelf_stock() - 1)
        self.assertEqual(code(self, lambda: reverse_supplier_order(reversal(self.order, "return", "received"))), "stock_in_use")
        self.assertEqual(frappe.db.get_value("SmartStock Supplier Order", self.order, "status"), "received")
        self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "action": "supplier_invoice_voided"}), 0)

    def test_goods_no_longer_free_cannot_be_returned(self):
        receive_supplier_order({"company_id": COMPANY_A, "order_id": self.order, "location_id": LOCATION_A1_A01})
        shelf = frappe.db.get_value("SmartStock Location", LOCATION_A1_A01, "erpnext_warehouse")
        item = frappe.db.get_value("SmartStock Company Product", PRODUCT_A, "item")
        frappe.db.set_value("Bin", {"warehouse": shelf, "item_code": item}, "reserved_stock", self.shelf_stock() - 1)
        before = self.shelf_stock()
        with self.assertRaises(AccessError) as failure:
            reverse_supplier_order(reversal(self.order, "return", "received"))
        self.assertEqual((failure.exception.code, failure.exception.status), ("stock_in_use", 409))
        self.assertEqual(failure.exception.fields["shelf"], "A-01")
        self.assertEqual(failure.exception.fields["sku"], "RAM-001")
        self.assertEqual(failure.exception.fields["required"], "4")
        self.assertEqual(failure.exception.fields["available"], "1")
        self.assertTrue(failure.exception.fields["warehouse"])
        self.assertEqual(self.shelf_stock(), before)
        self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "action": "supplier_order_returned"}), 0)


class TestMultiLineSupplierOrders(IntegrationTestCase):
    def setUp(self):
        session = signed_in_as(ADMINISTRATOR)
        session.__enter__()
        self.addCleanup(session.__exit__, None, None, None)
        from smartstock.catalog import create_product

        self.supplier = add_supplier({"company_id": COMPANY_A, "name": "Acme Parts"})["supplier_id"]
        self.second = create_product({"company_id": COMPANY_A, "sku": "ML-2", "name": "Second line", "unit_code": "pcs"})["product_id"]
        frappe.db.set_value("SmartStock Company Product", self.second, "approved_rate", 5)

    def stock(self, product):
        shelf = frappe.db.get_value("SmartStock Location", LOCATION_A1_A01, "erpnext_warehouse")
        item = frappe.db.get_value("SmartStock Company Product", product, "item")
        return int(frappe.db.get_value("Bin", {"warehouse": shelf, "item_code": item}, "actual_qty") or 0)

    def make(self, lines):
        return create_supplier_order({"company_id": COMPANY_A, "supplier_id": self.supplier, "lines": lines})

    def test_a_two_line_order_is_listed_received_billed_and_returned_as_one(self):
        order = self.make([{"product_id": PRODUCT_A, "quantity": 4}, {"product_id": self.second, "quantity": 6}])
        self.assertEqual((order["quantity"], len(order["lines"])), (10, 2))
        before = (self.stock(PRODUCT_A), self.stock(self.second))
        done = receive_supplier_order({"company_id": COMPANY_A, "order_id": order["order_id"], "location_id": LOCATION_A1_A01})
        self.assertEqual((self.stock(PRODUCT_A), self.stock(self.second), done["status"]), (before[0] + 4, before[1] + 6, "received"))
        again = receive_supplier_order({"company_id": COMPANY_A, "order_id": order["order_id"], "location_id": LOCATION_A1_A01})
        self.assertEqual((self.stock(PRODUCT_A), again["stock_entry"]), (before[0] + 4, done["stock_entry"]))
        rate = float(frappe.db.get_value("SmartStock Company Product", PRODUCT_A, "approved_rate"))
        total = rate * 4 + 5 * 6
        self.assertEqual(code(self, lambda: record_supplier_invoice({"company_id": COMPANY_A, "order_id": order["order_id"], "amount": str(rate * 4), "reference": "INV-ML"})), "validation_error")
        billed = record_supplier_invoice({"company_id": COMPANY_A, "order_id": order["order_id"], "amount": str(total), "reference": "INV-ML"})
        self.assertEqual(billed["invoice_reference"], "INV-ML")

    def test_a_two_line_order_without_an_invoice_is_returned_in_full(self):
        order = self.make([{"product_id": PRODUCT_A, "quantity": 2}, {"product_id": self.second, "quantity": 3}])
        before = (self.stock(PRODUCT_A), self.stock(self.second))
        receive_supplier_order({"company_id": COMPANY_A, "order_id": order["order_id"], "location_id": LOCATION_A1_A01})
        done = reverse_supplier_order(reversal(order["order_id"], "return", "received"))
        self.assertEqual((done["status"], self.stock(PRODUCT_A), self.stock(self.second)), ("returned", before[0], before[1]))

    def test_one_line_still_works_and_bad_lines_are_refused(self):
        single = create_supplier_order({"company_id": COMPANY_A, "supplier_id": self.supplier, "product_id": PRODUCT_A, "quantity": 4})
        self.assertEqual((single["quantity"], len(single["lines"])), (4, 1))
        self.assertEqual(code(self, lambda: self.make([{"product_id": PRODUCT_A, "quantity": 1}, {"product_id": PRODUCT_A, "quantity": 2}])), "validation_error")
        self.assertEqual(code(self, lambda: self.make([])), "validation_error")
        self.assertEqual(code(self, lambda: self.make([{"product_id": PRODUCT_A, "quantity": 0}])), "validation_error")
        self.assertEqual(code(self, lambda: create_supplier_order({"company_id": COMPANY_A, "supplier_id": self.supplier, "product_id": PRODUCT_A, "quantity": 1, "lines": [{"product_id": PRODUCT_A, "quantity": 1}]})), "validation_error")
        too_many = [{"product_id": PRODUCT_A, "quantity": 1}] * 21
        self.assertEqual(code(self, lambda: self.make(too_many)), "validation_error")

    def test_a_line_without_an_approved_rate_blocks_the_whole_receipt(self):
        from smartstock.catalog import create_product

        norate = create_product({"company_id": COMPANY_A, "sku": "ML-NR", "name": "No rate", "unit_code": "pcs"})["product_id"]
        order = self.make([{"product_id": PRODUCT_A, "quantity": 1}, {"product_id": norate, "quantity": 1}])
        before = self.stock(PRODUCT_A)
        self.assertEqual(code(self, lambda: receive_supplier_order({"company_id": COMPANY_A, "order_id": order["order_id"], "location_id": LOCATION_A1_A01})), "receipt_rate_missing")
        self.assertEqual(self.stock(PRODUCT_A), before)


class TestPartialReceipts(IntegrationTestCase):
    def setUp(self):
        session = signed_in_as(ADMINISTRATOR)
        session.__enter__()
        self.addCleanup(session.__exit__, None, None, None)
        from smartstock.catalog import create_product

        self.supplier = add_supplier({"company_id": COMPANY_A, "name": "Acme Parts"})["supplier_id"]
        self.second = create_product({"company_id": COMPANY_A, "sku": "PR-2", "name": "Second line", "unit_code": "pcs"})["product_id"]
        frappe.db.set_value("SmartStock Company Product", self.second, "approved_rate", 5)
        self.order = create_supplier_order({"company_id": COMPANY_A, "supplier_id": self.supplier, "lines": [{"product_id": PRODUCT_A, "quantity": 10}, {"product_id": self.second, "quantity": 6}]})["order_id"]

    def stock(self, product):
        shelf = frappe.db.get_value("SmartStock Location", LOCATION_A1_A01, "erpnext_warehouse")
        item = frappe.db.get_value("SmartStock Company Product", product, "item")
        return int(frappe.db.get_value("Bin", {"warehouse": shelf, "item_code": item}, "actual_qty") or 0)

    def receive(self, lines, reference):
        payload = {"company_id": COMPANY_A, "order_id": self.order, "location_id": LOCATION_A1_A01, "lines": lines, "reference": reference}
        return receive_supplier_order(payload)

    def test_a_part_receipt_leaves_the_order_partial_with_remaining_quantities(self):
        before = (self.stock(PRODUCT_A), self.stock(self.second))
        part = self.receive([{"product_id": PRODUCT_A, "quantity": 4}], "GRN-1")
        self.assertEqual(part["status"], "partial")
        self.assertEqual([(l["received_quantity"], l["remaining_quantity"]) for l in part["lines"]], [(4, 6), (0, 6)])
        self.assertEqual((self.stock(PRODUCT_A), self.stock(self.second)), (before[0] + 4, before[1]))
        rest = self.receive([{"product_id": PRODUCT_A, "quantity": 6}, {"product_id": self.second, "quantity": 6}], "GRN-2")
        self.assertEqual(rest["status"], "received")
        self.assertEqual((self.stock(PRODUCT_A), self.stock(self.second)), (before[0] + 10, before[1] + 6))
        self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "action": "supplier_order_part_received"}), 1)
        self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "action": "supplier_order_received"}), 1)

    def test_receipt_history_preserves_both_stock_entries_and_is_read_only(self):
        self.assertEqual(list_supplier_receipts(COMPANY_A, self.order)["receipts"], [])
        lines = [{"product_id": PRODUCT_A, "quantity": 2}]
        first = self.receive(lines, "HISTORY-1")
        self.receive(lines, "HISTORY-1")
        second = self.receive(lines, "HISTORY-2")
        self.assertNotEqual(first["stock_entry"], second["stock_entry"])
        before = self.stock(PRODUCT_A)
        replayed = self.receive(lines, "HISTORY-1")
        self.assertEqual(replayed["receipt_stock_entry"], first["stock_entry"])
        self.assertEqual((replayed["receipt_company_id"], replayed["receipt_reference"]),
                         (first["receipt_company_id"], first["receipt_reference"]))
        self.assertEqual(replayed["receipt_company_id"], COMPANY_A)
        self.assertEqual(replayed["stock_entry"], second["stock_entry"])
        self.assertEqual(replayed["lines"][0]["received_quantity"], 4)
        self.assertEqual(self.stock(PRODUCT_A), before)
        rows = list_supplier_receipts(COMPANY_A, self.order)["receipts"]
        self.assertEqual([r["stock_entry"] for r in rows], [first["stock_entry"], second["stock_entry"]])
        self.assertEqual([r["reference"] for r in rows], ["HISTORY-1", "HISTORY-2"])
        self.assertEqual(rows[0]["lines"], [{"product_id": PRODUCT_A, "sku": "RAM-001", "quantity": 2}])
        self.assertEqual((rows[0]["warehouse_name"], rows[0]["location_code"]), ("North Receiving", "A-01"))
        self.assertEqual(self.stock(PRODUCT_A), before)
        def searchable_receipts():
            return next(row["receipt_stock_entries"] for row in list_supplier_orders(COMPANY_A)["orders"]
                        if row["order_id"] == self.order)
        self.assertEqual(searchable_receipts(), [first["stock_entry"], second["stock_entry"]])
        reverse_supplier_order(reversal(self.order, "return", "partial"))
        self.assertEqual(list_supplier_receipts(COMPANY_A, self.order)["receipts"], rows)
        self.assertEqual(searchable_receipts(), [first["stock_entry"], second["stock_entry"]])
        self.assertEqual(code(self, lambda: list_supplier_receipts(COMPANY_A, "00000000-0000-4000-8000-000000000001")), "order_not_found")

    def test_an_old_order_without_receipt_rows_keeps_its_header_movement_searchable(self):
        received = self.receive([{"product_id": PRODUCT_A, "quantity": 10},
                                 {"product_id": self.second, "quantity": 6}], "LEGACY")
        frappe.db.delete("SmartStock Supplier Receipt", {"order": self.order})
        row = next(row for row in list_supplier_orders(COMPANY_A)["orders"] if row["order_id"] == self.order)
        self.assertEqual(row["receipt_stock_entries"], [received["stock_entry"]])

    def test_a_repeated_reference_posts_nothing_and_a_changed_one_conflicts(self):
        before = self.stock(PRODUCT_A)
        first = self.receive([{"product_id": PRODUCT_A, "quantity": 4}], "GRN-1")
        again = self.receive([{"product_id": PRODUCT_A, "quantity": 4}], "GRN-1")
        self.assertEqual((again["stock_entry"], self.stock(PRODUCT_A)), (first["stock_entry"], before + 4))
        self.assertEqual(code(self, lambda: self.receive([{"product_id": PRODUCT_A, "quantity": 5}], "GRN-1")), "idempotency_conflict")
        all_open = {"company_id": COMPANY_A, "order_id": self.order, "location_id": LOCATION_A1_A01, "reference": "GRN-1"}
        self.assertEqual(code(self, lambda: receive_supplier_order(all_open)), "idempotency_conflict")
        self.assertEqual(self.stock(PRODUCT_A), before + 4)
        remaining = {**all_open, "reference": "GRN-2"}
        last = receive_supplier_order(remaining)
        self.assertEqual(receive_supplier_order(remaining)["receipt_stock_entry"], last["receipt_stock_entry"])
        self.assertEqual(code(self, lambda: receive_supplier_order(all_open)), "idempotency_conflict")

    def test_malformed_replays_are_rejected_without_changing_stock_or_history(self):
        original = [{"product_id": PRODUCT_A, "quantity": 1}, {"product_id": self.second, "quantity": 2}]
        saved = self.receive(original, "GRN-STRICT")
        stock = self.stock(PRODUCT_A), self.stock(self.second)
        history = list_supplier_receipts(COMPANY_A, self.order)
        first, second = original
        for invalid in (None, {}, [], [first, second, dict(first)], [first, second, None],
                        [{**first, "quantity": True}, second], [{**first, "quantity": 1.0}, second],
                        [{**first, "note": "extra"}, second]):
            with self.subTest(invalid=invalid):
                self.assertEqual(code(self, lambda: self.receive(invalid, "GRN-STRICT")), "validation_error")
        self.assertEqual(self.receive([second, first], "GRN-STRICT")["receipt_stock_entry"], saved["stock_entry"])
        self.assertEqual((self.stock(PRODUCT_A), self.stock(self.second)), stock)
        self.assertEqual(list_supplier_receipts(COMPANY_A, self.order), history)
        self.assertEqual(frappe.db.count(AUDIT, {"company": COMPANY_A, "action": "supplier_order_part_received"}), 1)

    def test_more_than_open_unknown_products_and_a_missing_reference_are_refused(self):
        import uuid

        self.assertEqual(code(self, lambda: self.receive([{"product_id": PRODUCT_A, "quantity": 11}], "GRN-1")), "receipt_exceeds_order")
        self.assertEqual(code(self, lambda: self.receive([{"product_id": str(uuid.uuid4()), "quantity": 1}], "GRN-1")), "validation_error")
        self.assertEqual(code(self, lambda: self.receive([{"product_id": PRODUCT_A, "quantity": 0}], "GRN-1")), "validation_error")
        self.assertEqual(code(self, lambda: self.receive([{"product_id": PRODUCT_A, "quantity": 1}, {"product_id": PRODUCT_A, "quantity": 1}], "GRN-1")), "validation_error")
        self.assertEqual(code(self, lambda: receive_supplier_order({"company_id": COMPANY_A, "order_id": self.order, "location_id": LOCATION_A1_A01, "lines": [{"product_id": PRODUCT_A, "quantity": 1}]})), "validation_error")
        self.receive([{"product_id": PRODUCT_A, "quantity": 10}], "GRN-1")
        self.assertEqual(code(self, lambda: self.receive([{"product_id": PRODUCT_A, "quantity": 1}], "GRN-2")), "receipt_exceeds_order")

    def test_completed_order_replays_its_reference_but_refuses_a_new_delivery(self):
        lines = [{"product_id": PRODUCT_A, "quantity": 10}, {"product_id": self.second, "quantity": 6}]
        completed = self.receive(lines, "FINAL-DELIVERY")
        self.assertEqual(completed["status"], "received")
        before = self.stock(PRODUCT_A), self.stock(self.second)
        self.assertEqual(self.receive(lines, "FINAL-DELIVERY")["stock_entry"], completed["stock_entry"])
        self.assertEqual(code(self, lambda: self.receive(lines, "OTHER-DELIVERY")), "receipt_exceeds_order")
        self.assertEqual((self.stock(PRODUCT_A), self.stock(self.second)), before)
        self.assertEqual([r["reference"] for r in list_supplier_receipts(COMPANY_A, self.order)["receipts"]], ["FINAL-DELIVERY"])

    def test_receiving_without_lines_takes_everything_still_open(self):
        before = (self.stock(PRODUCT_A), self.stock(self.second))
        self.receive([{"product_id": self.second, "quantity": 2}], "GRN-1")
        done = receive_supplier_order({"company_id": COMPANY_A, "order_id": self.order, "location_id": LOCATION_A1_A01})
        self.assertEqual(done["status"], "received")
        self.assertEqual((self.stock(PRODUCT_A), self.stock(self.second)), (before[0] + 10, before[1] + 6))

    def test_a_partial_order_cannot_be_billed_but_can_be_returned_in_full(self):
        before = (self.stock(PRODUCT_A), self.stock(self.second))
        self.receive([{"product_id": PRODUCT_A, "quantity": 4}], "GRN-1")
        self.receive([{"product_id": PRODUCT_A, "quantity": 2}, {"product_id": self.second, "quantity": 3}], "GRN-2")
        self.assertEqual(code(self, lambda: record_supplier_invoice({"company_id": COMPANY_A, "order_id": self.order, "amount": "10", "reference": "INV-1"})), "order_state")
        done = reverse_supplier_order(reversal(self.order, "return", "partial"))
        self.assertEqual((done["status"], self.stock(PRODUCT_A), self.stock(self.second)), ("returned", before[0], before[1]))
        self.assertEqual(code(self, lambda: self.receive([{"product_id": PRODUCT_A, "quantity": 1}], "GRN-3")), "order_state")

    def test_other_roles_cannot_receive_a_part(self):
        with acting_as(VIEWER):
            self.assertEqual(code(self, lambda: self.receive([{"product_id": PRODUCT_A, "quantity": 1}], "GRN-1")), "permission_denied")
