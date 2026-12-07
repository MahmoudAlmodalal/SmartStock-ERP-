# 04 · Receiving screen

**Backlog ERP-002D.** Requires [phase 03](03-receipt-and-inventory-api.md). Close ERP-002 with a browser workflow that posts and verifies a receipt.

## Work

1. Build a minimal Vue and Frappe UI shell under `/smartstock` on the site origin. Wire the site session and company context. Lock the frontend dependencies and document the production asset build. [Target architecture](../architecture/target-architecture.md)
2. Show the warehouse name and shelf code from `list_locations`. Submit the selected row’s `warehouse_id` and `location_id` with the product, unit and quantity. Store a pending submission with its operation reference within the signed-in user's site and company. Show authorized balances and the returned receipt reference. Explain validation, retry and unit-change responses. For `receipt_rate_missing`, direct the receiver to request a rate from the catalog administrator.
3. Translate the receiving flow into German, English and Arabic. Support RTL and keyboard operation. Use the [frontend design system](../product/design-system.md) for document codes, form errors and confirmation states.

## Acceptance

- A warehouse user signs in, selects a company and receives 10 and 5 pieces into the two named locations. After reload the screen shows the two postings, location balances and total of 15.
- Reload during an uncertain submission and retry the same reference. The view updates after acknowledgement without a second ledger row. Switch companies and confirm the pending form stays scoped to the original company.
- With access to both warehouses, search for `A-01`, choose the second warehouse by name and verify only that shelf receives the posting. With access to one warehouse, only its `A-01` is offered.
- Verify viewer denial and browser locale behavior, then record ERP-002 acceptance on the pinned image. [Test strategy](../testing/strategy.md) · [Phase 05](05-application-foundation.md)
