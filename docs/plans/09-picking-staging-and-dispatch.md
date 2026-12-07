# 09 · Picking, staging and dispatch

**Backlog FUL-001B.** Requires [phase 08](08-order-import-and-reservations.md). Dispatch stocked devices and bundles from the correct locations.

## Work

1. Generate an ERPNext Pick List from the order and its allocations. Print the internal `Kommissionierliste` with item, quantity and location. Record actual picked quantities and keep short picks visible.
2. Qualify the approved transfer and reservation behavior on the pinned ERPNext image. Confirm a pick only when the stock transfer to staging and its allocation agree. Retain goods pending return outside available stock until their physical return is confirmed.
3. Dispatch the complete staged order through a Delivery Note. Print the customer `Lieferschein` without internal shelf codes. Preserve order and operation identities so a repeated request returns the existing result. [Fulfillment workflow](../modules/fulfillment.md)

## Acceptance

- Pick one of five from `40-10-2`. Show 4 on the shelf and 1 allocated in staging, with 5 across the company. Dispatch and confirm on-hand becomes 4. Repeat the print and dispatch requests and reconcile zero additional stock effects.
- Complete the workflow for a ready-made item and a bundle. Cancel a second order after picking, confirm its physical return and verify the shelf and reservations reconcile.
- Check both PDFs with the warehouse operator. The dispatch contract supports [assembly](10-assembly-to-order.md) and [invoice issuance](11-invoice-issuance.md).
