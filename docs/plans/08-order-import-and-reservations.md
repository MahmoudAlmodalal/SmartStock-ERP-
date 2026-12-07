# 08 · Order import and reservations

**Backlog FUL-001A.** Requires [phase 07](07-catalog-and-locations.md). Turn Amazon seller-order files into scoped orders and stock allocations.

## Work

1. Build one importer for an approved seller-file layout using a synthetic sample. Match seller SKUs to the company's catalog. Show malformed rows and unmapped SKUs for review before creating complete Sales Orders.
2. Deduplicate by company, channel, seller account, marketplace and external order ID. Show the source order reference and import outcome on the order. Keep duplicate detection effective during repeated or simultaneous imports.
3. Confirm orders through ERPNext and reserve available stock for ready items or bundle components. Mark shortages for review. For an assembled device, retain the order and assembly requirement for [phase 10](10-assembly-to-order.md). [Fulfillment workflow](../modules/fulfillment.md#import-through-dispatch)

## Acceptance

- Import the same seller file twice and verify one order with the expected quantities. An unresolved SKU creates a review item with zero stock effects. Another company can use the same external order ID independently.
- Reserve one piece out of five at `40-10-2`. On-hand stays at 5 and available becomes 4. Cancel before collection and check available returns to 5.
- Confirm the pilot seller's actual file layout before live import. Live SP-API ingestion is tracked in [phase 15](15-follow-on-modules.md). Forward the confirmed orders and allocation data to [phase 09](09-picking-staging-and-dispatch.md).
