# 03 · Receipt and inventory API

**Backlog ERP-002C.** Requires [phase 02](02-tenant-fixtures-and-access.md). Deliver one authorized receipt and the stock reads needed to verify it.

## Work

1. Seed `A-01` and `B-03` in the receiver's warehouse and another `A-01` in the restricted warehouse. Give the company product an approved basic rate of EUR 10 per `pcs`. Implement company-scoped product, location, balance and movement reads. Apply authorization before filtering, totals and pagination. [API contract](../api/specification.md#erp-002-interface)
2. Implement `post_receipt`. Check the company, membership, warehouse, location, product, expected unit and quantity. In one transaction claim the reference, submit the ERPNext Material Receipt and record the result and actor audit. Check current authority when replaying. [Receipt workflow](../modules/fulfillment.md#receiving)
3. Use the agreed locking behavior for the item and operation reference. Expose the stable validation, replay and conflict responses. Read quantities from ERPNext stock records.

## Acceptance

- Receive 10 pieces of `RAM-001` at `A-01` and 5 at `B-03`. Start with no prior stock valuation. Confirm the approved rate on the first entry, two receipt rows and an authorized total of 15. On a fresh product without a rate, expect `receipt_rate_missing` and verify no stock, receipt or audit was written.
- In a separate case, post stock in the restricted warehouse with the second receiver. For the single-warehouse receiver, check unfiltered and filtered locations, movements, counts and balance totals exclude that stock. Posting to its valid warehouse/location pair is denied and leaves its ledger unchanged.
- Reject a caller-supplied rate. After a successful receipt, change the configured rate and replay the original request. Its response and posted value stay the same.
- Exact retries, including concurrent requests and a lost response, yield one receipt and the same response body. Different input under the reference returns a conflict. A failure before commit leaves no stock, audit or receipt write, and a retry produces one receipt.
- Deny foreign and inactive records, stale units, forbidden roles and a replay after revocation. Test the unit-change race and the post-movement unit lock. Handoff the approved API to [phase 04](04-receiving-screen.md).
