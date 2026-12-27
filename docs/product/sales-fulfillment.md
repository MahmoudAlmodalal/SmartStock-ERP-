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

## Partial fulfillment: verified baseline and next acceptance

[SS-08 (#44)](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/44) depends on [SS-07 (#43)](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/43) for confirmed-order quantities, backorders and cancelling only the outstanding balance. The [synthetic ERPNext characterization run](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50906658023) verified the current behavior, not the target. Use one ordinary stocked SKU on one shelf for the first accounting and stock reconciliation. Do not connect a carrier or send a customer notice for this fixture.

| Checkpoint | Verified current behavior | Acceptance target |
|---|---|---|
| Confirm an order for five with four available | No reservation is made. | Reserve four and record one backorder without a reservation. |
| Stage three and hand off two | A fully reserved four-unit control refuses handoff while one remains on the shelf. After staging all four, it posts one two-unit Delivery Note; replay returns that note. | With explicit approval, post one two-unit Delivery Note. Verify one unit remains staged, one remains reserved on the original shelf, and one remains backordered. |
| Cancel only the outstanding balance | After shipping two in the control, cancellation is refused. Replay and the refusal leave the posted note and the two staged units unchanged. | Close the backorder and release the shelf reservation, but leave the staged unit unavailable until a confirmed physical return. Preserve the shipment and any invoice. |

Verify each quantity from its own record: the original order line and outstanding balance, shelf and staging reservations at their actual locations, and the submitted Delivery Note. In a separate case, hand off **all** staged units while a shelf reservation or backorder remains. The order must stay open and must not queue a full-order completion notice. Operator acceptance in the SmartStock interface, carrier behavior and Finance sign-off remain separate from this synthetic test.

### Read-only quantity rehearsal

The Orders quantity preview is for the disposable ERPNext fixture only. It is off by default and is shown only to a permitted order manager in an explicitly enabled fixture company. It is not an option for a live company or a pilot sign-off.

On an eligible ordinary stocked order, open **Preview fulfillment quantities**. Read the row by line number and SKU, even when the same SKU appears twice. Ordered is the recorded order quantity. Shelf-reserved and staged are separate open reservations. Shipped is the posted outbound quantity. Unclassified is the remaining quantity the preview cannot verify in one of those buckets; it is **not** evidence of a backorder. The quantities are a snapshot, not instructions to ship, cancel, or release inventory.

A useful control is a two-unit order with two posted shipments of one unit: the preview should show two ordered, zero shelf-reserved, zero staged, two shipped and zero unclassified. Read the current quantities again if needed; opening, reading or closing the preview must not create another shipment or change stock. If there is no verified preview, use the ERPNext source records for review rather than inferring the stock state. Bundles, builds, tracked items and returns are out of scope for this rehearsal. The mixed five/four/three/two acceptance and separate operator sign-off above still apply.

The earlier review also identified two open release gaps outside this stock-only fixture: label purchase requires a posted delivery, and the final dispatch email targets the company contact rather than the authorized recipient.
