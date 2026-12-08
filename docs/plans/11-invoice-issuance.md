# 11 · Invoice issuance

**Backlog FIN-001A.** Requires [phase 09](09-picking-staging-and-dispatch.md). Issue and correct a shipment-linked invoice in ERPNext.

## Work

1. Set up the pilot's reviewed test company accounts, currency and taxes. Create one Sales Invoice from a completed Delivery Note, with `Update Stock` disabled. Validate the Finance capability and invoice operation reference.
2. Present invoice details and print output in SmartStock. Retain the relationship between the original order, shipment and invoice.
3. Insert one pending transfer keyed by company, invoice and destination in the invoice transaction. Rollback removes both. After commit, enqueue the transfer for dispatch. The connector can also discover it from the database. Add an authorized return and credit flow linked to the original documents. [Billing contract](../api/specification.md#fulfillment-and-billing-operations) · [ERPNext Sales Invoice](https://docs.frappe.io/erpnext/sales-invoice)

## Acceptance

- The invoice uses actual dispatched quantities and Finance-reviewed amounts. Repeating invoice issuance yields the original invoice and no second inventory movement.
- Verify a credit and return use authorized ERPNext documents and reference the original shipment and invoice. Confirm the appropriate inventory and financial effects.
- Match invoices to both a stocked shipment and the assembled-device shipment when [phase 10](10-assembly-to-order.md) is ready. The finalized invoice and transfer task feed [phase 12](12-accounting-connector.md).

## Evidence: invoice screen and print

- print_invoice (html and pdf) is covered inside the existing invoice tests. CI run 48115024561: 94 tests, OK, on ERPNext.
- The invoice screen, print button and return button were checked only against the mock server (74 e2e checks). Not verified against a live ERPNext UI.
- The printout has not been checked by Finance or an operator.
