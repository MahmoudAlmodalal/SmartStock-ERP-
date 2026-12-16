# Purchased unit-price agreement rehearsal

This is a default-off draft rehearsal for the [V1 purchasing decision](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/17#issuecomment-7673419713). In the opted-in disposable company, authorized staff can enter each price alongside its draft quantity in Catalog. This is not an amendment approval workflow.

- Opt in only for a disposable company using `smartstock_supplier_price_agreement`. A priced draft requires catalog and invoice permissions, a normal draft operation reference, an explicit price on every line, and the company's ERPNext currency. Legacy unpriced drafts are unchanged; this rehearsal does not backfill prices from the catalog.
- The first accepted draft records the exact price and currency in the order and audit. Equivalent decimal spelling returns the same draft. Changing currency, price, or quantity under the same reference is a conflict, not an amendment.
- Finance sees the original per-line prices again in the supplier order list. Historical prices remain visible to Finance if priced intake is disabled. Warehouse roles do not receive the price fields, and unverifiable historical evidence is shown as unavailable rather than estimated from the catalog.
- Receipts against a priced draft use the saved line rates even after the flag is turned off or the catalog changes. A receipt fails before any stock write if the currency or original line set cannot be verified. Receipt retries reuse the original submitted stock entry.
- The fixture asserts an order for ten at 100, with separate receipts for six and four at the original rate despite catalog changes. This is **not** the later approval scenario: the second lot may not use 110 until an independent price-amendment workflow exists and is verified separately.

Separate work remains for outstanding-quantity amendments, partial invoice posting, role separation, refunds and linked ERPNext landed-cost adjustments. Do not enable this profile in a customer pilot on the strength of a disposable fixture.

## Offline amendment rules

The amendment policy example is synthetic: six previously received units remain at 100 (600), and an independent reviewer may approve 110 for the four still open (440). In the opted-in disposable company, **Propose price change** in Catalog shows the current price and remaining units. The maker API records a pending proposal only. It checks the original price, currency, quantity and pricing revision under the same lock used by receipts, and saves the maker, version, reason and request reference. A matching retry returns the original proposal; a new reference cannot create a second proposal for the same pending snapshot.

When **both** disposable profiles are explicitly enabled, the company Owner can look up that proposal by reference in Members and approve it with a reason. The maker cannot approve their own request, including after a role change. Approval rechecks the exact original revision and outstanding units under lock; a receipt posted in the meantime makes the old proposal ineligible. Approval writes a separate effective unit rate, reviewer, timestamp and revision and does not rewrite the original agreement, prior receipts or invoices. Future receipts verify the exact recorded approval even if the intake flags are later disabled. The native fixture distinguishes the original six at 100 from the revised four at 110, checks that approval did not create stock or ledger entries, and exercises an identical retry. Do not enable these profiles for customers on the strength of a disposable fixture.

### Recover the review before approving again

- [The disposable ERPNext browser check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49753971509) substituted an invalid revision in one read of a pending proposal. The screen hid the proposal details and approval control. A second read restored the original proposal, and no approval request was sent.
- The component test separately simulated a lost approval reply: the UI did not report success or re-submit. The reviewer used the read-only lookup to learn that the proposal was already approved.

If approval is not confirmed, keep the original proposal reference and use **Load proposal** to check its status. If the latest confirmed result is approved, do not submit it again. If the proposal cannot be read or is no longer eligible, resolve that before proceeding. These cases do not approve a real supplier price or change the rate on previously received stock.
