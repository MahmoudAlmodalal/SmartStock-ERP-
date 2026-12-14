# Purchased unit-price agreement rehearsal

This is a default-off API rehearsal for the [V1 purchasing decision](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/17#issuecomment-7673419713). It is not a buyer screen or approval workflow.

- Opt in only for a disposable company using `smartstock_supplier_price_agreement`. A priced draft requires catalog and invoice permissions, a normal draft operation reference, an explicit price on every line, and the company's ERPNext currency. Legacy unpriced drafts are unchanged; this rehearsal does not backfill prices from the catalog.
- The first accepted draft records the exact price and currency in the order and audit. Equivalent decimal spelling returns the same draft. Changing currency, price, or quantity under the same reference is a conflict, not an amendment.
- Receipts against a priced draft use the saved line rates even after the flag is turned off or the catalog changes. A receipt fails before any stock write if the currency or original line set cannot be verified. Receipt retries reuse the original submitted stock entry.
- The fixture asserts an order for ten at 100, with separate receipts for six and four at the original rate despite catalog changes. This is **not** the later approval scenario: the second lot may not use 110 until an independent price-amendment workflow exists and is verified separately.

Separate work remains for outstanding-quantity amendments, partial invoice posting, role separation, refunds and linked ERPNext landed-cost adjustments. Do not enable this profile in a customer pilot on the strength of a disposable fixture.
