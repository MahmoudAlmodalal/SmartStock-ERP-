# Sales, customers and fulfillment

[Decision #18](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/18) defines V1 requirements. The [workflow guide](../modules/fulfillment.md) describes current behavior. Release requires separate implementation and operator evidence.

## Sales channels

The pilot must run on Amazon seller files and manual phone, WhatsApp and storefront orders. Replaying a file must preserve the original company and channel order identity without duplicating reservations. Use the same fulfillment workflow for counter collection, with customer handoff as dispatch.

For paid V1, include company-scoped business and individual customer records, addresses, order history, pricing and conversion of approved quotes into orders. Keep dedicated POS, cash drawers, shift reconciliation, CRM pipelines, leads and campaigns outside Starter. The customer portal is optional. Under ADR-0004, live Amazon ingestion follows seller authorization. Qualify other marketplaces separately.

## From confirmation to handoff

1. Reserve available units on confirmation and backorder shortages. Record customer approval, original SKU, replacement and price difference before substituting. Keep incomplete bundles and unfinished builds out of dispatch.
2. With explicit operator approval, ship ready staged quantities while other lines remain open. Preserve reservations on unshipped stock at its actual location. Backorders carry no reservation until stock is allocated.
3. When using a carrier, buy the label against the planned parcel before handoff. A rejection allows a fresh quote. An uncertain purchase blocks repurchase until reconciled with the provider. Preserve allocations in both cases. Buying or printing a label cannot post a delivery, issue an invoice or announce dispatch.
4. At physical handoff post one ERPNext Delivery Note for the actual shipment. Link tracking to that shipment. Invoice its quantities once with Update Stock disabled under ADR-0003. Keep prior shipments and their invoices intact.

## Cancellation and return

Cancel any outstanding balance, including after a split. Release unpicked reservations immediately. Hold staged stock and unconsumed work in progress unavailable until a confirmed physical transfer. Preserve completed devices unless a supervisor approves disassembly and the parts pass inspection. Reconcile any purchased label separately from stock.

For dispatched goods, link a return to the original Delivery Note. A request alone has no stock effect. Limit receipt to quantities still eligible on each shipment line and verify original serials and lots. Receive into quarantine, then inspect before restocking or scrapping. Credit only eligible quantities against the original invoice. Route uninvoiced returns to finance for reconciliation before billing.

## Customer updates

Send eligible direct customers confirmation, backorder, shipment-specific tracking when available, cancellation and return updates. Include affected quantities and the remaining balance. Offer printable documents when email is unavailable. Use only permitted marketplace channels. Queue events after commit, deduplicate by business event and recipient, and record failures for retry without repeating stock or billing actions. Support Arabic RTL and English for the pilot and German before German launch.

## Acceptance checks

Capture the SmartStock screen, ERPNext records, integration test and operator result separately for each applicable case.

- Import twice and compare with a manual counter order and an approved quote conversion. Verify one order per sale, correct pricing and company isolation.
- Order five units with four available. Stage three and dispatch two with approval. Verify two invoiced, one reserved in staging, one reserved on the shelf and one backordered. Reject dispatch without approval. In a second run, ship the remainder after replenishment and verify independent documents.
- Simulate rejection and timeout during label purchase. Verify no stock, billing or dispatch message changes. Recover a successful provider transaction without a second charge.
- Cancel the three open units in the first split. Verify the shelf reservation releases, the backorder closes and the staged unit stays unavailable until put-away. Preserve the two shipped units and their documents.
- Return one of two invoiced serialized devices. Reject a foreign or repeated serial and excess lot quantities. Verify quarantine, inspection, one credit and unchanged history for the other device.
- Retry failed customer email and replay dispatch. Verify one successful notice per shipment, correct recipient, printable fallback and no prohibited marketplace contact.

Review of main at `e19fd00` and the hardening branch at `89266de` identified four gaps to verify before release. Dispatch requires completed picking, labels require posted delivery, cancellation rejects a split balance and final dispatch email targets the company contact. These checks remain open.
