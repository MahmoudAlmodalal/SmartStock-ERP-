# 07 · Catalog and locations

**Backlog CAT-002 and WHS-002.** Requires [phase 06](06-organizations-and-memberships.md). Make the fixtures manageable by authorized administrators.

## Work

1. Add company catalog listing, product setup, search, barcode lookup and archive actions. Preserve stable public product IDs and company-level SKU uniqueness across active and archived items.
2. Add warehouse tree and location management. Keep warehouse and location IDs stable and display shelf codes such as `40-10-2` exactly as stored. Associate receiving and picking with the eligible location records.
3. Validate units and catalog import data. Configure approved units for the pilot and enforce the post-movement unit lock. Record the Finance-approved receipt rate per company product and audit rate changes. If the stock unit changes before the first movement, require approval of the rate for the new unit before receiving. [Database and DocType mapping](../migration/doctype-mapping.md)

## Acceptance

- Two companies can manage independent products named `RAM-001`. The same company rejects a duplicate, including one whose original entry is archived.
- Use `40-10-2` in two different physical warehouses. Confirm the UI shows the correct warehouse per row and a write rejects a location from the wrong warehouse or company.
- Confirm an approved catalog manager can edit and archive an item, a viewer gets scoped read access, and a posted receipt prevents changing its stock unit. This phase supplies master data to [order intake](08-order-import-and-reservations.md) and [migration rehearsal](13-migration-rehearsal.md).
