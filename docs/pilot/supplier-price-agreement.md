# Purchased unit-price agreement rehearsal

This is a default-off draft rehearsal for the [V1 purchasing decision](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/17#issuecomment-7673419713). In the opted-in disposable company, authorized staff can enter each price alongside its draft quantity in Catalog. This is not an amendment approval workflow.

- Opt in only for a disposable company using `smartstock_supplier_price_agreement`. A priced draft requires catalog and invoice permissions, a normal draft operation reference, an explicit price on every line, and the company's ERPNext currency. Legacy unpriced drafts are unchanged; this rehearsal does not backfill prices from the catalog.
- The first accepted draft records the exact price and currency in the order and audit. Equivalent decimal spelling returns the same draft. Changing currency, price, or quantity under the same reference is a conflict, not an amendment.
- Finance sees the original per-line prices again in the supplier order list. Historical prices remain visible to Finance if priced intake is disabled. Warehouse roles do not receive the price fields, and unverifiable historical evidence is shown as unavailable rather than estimated from the catalog.
- Receipts against a priced draft use the saved line rates even after the flag is turned off or the catalog changes. A receipt fails before any stock write if the currency or original line set cannot be verified. Receipt retries reuse the original submitted stock entry.
- The fixture asserts an order for ten at 100, with separate receipts for six and four at the original rate despite catalog changes. This is **not** the later approval scenario: the second lot may not use 110 until an independent price-amendment workflow exists and is verified separately.

Separate work remains for outstanding-quantity amendments, partial invoice posting, role separation, refunds and linked ERPNext landed-cost adjustments. Do not enable this profile in a customer pilot on the strength of a disposable fixture.

## Offline amendment rules

The amendment policy example is synthetic: six previously received units remain at 100 (600), and an independent reviewer may approve 110 for the four still open (440). The decision record keeps the original and amended pricing versions, maker, reviewer, and reason. Any change to the order line, open quantity, currency, or pricing revision makes the proposal stale; a fully received line cannot be repriced. This policy is not wired into the API or stock ledger. Server-side role enforcement, audit timestamps and an atomic receipt/pricing revision check are still required.
