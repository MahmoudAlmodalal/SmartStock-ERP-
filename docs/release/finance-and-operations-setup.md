# Finance and operations setup

Use an isolated ERPNext site for configuration and acceptance. Keep company settings, live inventory files and mail credentials private. Run `bench --site SITE migrate` to install the new DocType, product and order fields, and scheduler changes.

## Billing

Configure `smartstock_sales_billing` in the private site configuration. It maps each SmartStock company ID to approved rules keyed by `DE:b2c`, `FR:b2b`, or another supported EU country and buyer-type combination. A rule has `template` set to the corresponding enabled ERPNext Sales Taxes and Charges Template name. Use the optional boolean `oss` on the Finance-approved cross-border B2C rules. Set the company's EUR net selling price for each product in the catalog. The approved receipt rate continues to value stock receipts.

For cross-border B2B sales, record the VAT ID and the reference from Finance's verification. Confirm the delivery destination and buyer before posting. The application records these details and uses the selected template. The Finance acceptance check must cover the ERPNext invoice, rounding, tax accounts, and any OSS filing and evidence obligations. Configure a DATEV or sales billing profile to require this review. A site running legacy test workflows can use the previous price behavior until it is configured. Set `smartstock_require_sales_rate` to `true` to require a net selling price without enabling the billing form.

## DATEV export

Configure `smartstock_datev` as an object keyed by SmartStock company ID. Each profile contains the following values.

- `header` contains the full approved EXTF `Buchungsstapel` header as an array of strings. The header starts with `EXTF`, `700`, `21`, and `Buchungsstapel`. Put `{timestamp}` in field 6 and `{period_start}` and `{period_end}` in fields 15 and 16, using one-based numbering. Leave the imported timestamp and importer fields empty. The approved header supplies the format version, client and advisor details, fiscal year start, account length, and EUR currency.
- `columns` contains every column in the approved order. The exporter fills amount, debit or credit, currency, account, contra account, document date, and document reference. Confirm with Finance that this explicit ledger layout is accepted for the client's DATEV configuration.
- `accounts` maps each ERPNext GL account name used by the documents to a DATEV account number expressed as a string. The export pairs non-receivable ledger entries with the receivable account and exports the ERPNext tax entries explicitly. Set `explicit_tax_postings_approved` to `true` once Finance checks that the mapped DATEV accounts do not automatically calculate a second tax. The exporter currently supports posted EUR sales invoices and customer credit notes.
- `approved_legacy_documents` optionally lists individually reviewed ERPNext document names from before the billing profile was enabled. The exporter otherwise requests review of any older document it encounters.

Disable `smartstock_accounting_destination` for sites using DATEV. Finance creates the batch under **Finance**, downloads the saved file, imports it in DATEV and records the resulting acceptance reference or rejection reason. Existing batches reserve their documents across overlapping date ranges, including batches marked rejected. A rejected import can be retried with the saved file after resolving the import settings. When the export itself needs correction, Finance can release its documents for another export after confirming that DATEV imported zero entries from the rejected batch. Keep the accepted batch and its reference for reconciliation. If SmartStock cannot confirm creating a batch or recording its import result, use **Check DATEV batch status** before taking another action. Check the saved period, batch and import reference; refreshing the list does not re-create, re-export or re-import anything. If an older batch is missing from the recent list, paste its full **DATEV batch ID** into **Find batch**. Use the batch ID displayed in SmartStock, not the reference provided by the accounting import. **Show recent batches** returns to the list. Validate an invoice and a credit against the ledger and the actual DATEV import before customer writes open.

## Opening stock and operational email

An isolated migration export can include `opening_stock` rows with `company_id`, `product_id`, `location_id`, integer `quantity` and a positive `valuation_rate`. Use one row per product and shelf. Configure `smartstock_migration_opening_accounts` as a mapping from each SmartStock company ID to its approved ERPNext balance sheet account. Run the existing migration rehearsal command. Verify the returned Stock Reconciliation IDs and totals against the source and confirm that rerunning preserves them. Financial export and notification settings must be disabled during rehearsal.

For email on a configured operational site, set `smartstock_notification_channel` to `smartstock.notifications.frappe_email` after configuring Frappe outgoing mail. `smartstock_operations_email` takes `company_id`, `recipient`, and optional `backup_max_hours` and `queue_max_minutes` with defaults of 24 hours and 10 minutes. The scheduler checks the site's local database backup, site queue age, accounting review and notifications requiring review. It enqueues at most one reminder per active condition per UTC day. Check a backup written off-host separately. SmartStock records mail queue handoff and the Frappe Email Queue reports delivery outcomes.

## Supplier payables

Configure `smartstock_supplier_payables` by SmartStock company ID. For each profile, set `suppliers` to a mapping from SmartStock supplier IDs to active ERPNext supplier names. Set `receipt_clearing_account`, `payable_account`, `payment_account`, and, when applicable, `purchase_tax_template` to approved ERPNext records for the company. The accountant should verify that the clearing account offsets the accounts used by supplier receipts before enabling this profile.

Record the bill after the order is fully received. Its lines use the recorded receipt valuation, and the submitted total must match the amount on the supplier's bill. A posted bill enables recording an already-made payment with a unique bank reference for part or all of the outstanding amount. The order shows posted allocations and the remaining balance. A goods return creates a linked ERPNext purchase return invoice. Reconcile any supplier refund or unapplied credit in ERPNext. Existing reference-only supplier invoices stay readable and need separate Finance review if they are to be migrated into the ledger.

### Check a historical supplier balance in ERPNext

Use a disposable site, one synthetic supplier, one company, and one currency. Match vouchers in ERPNext **Accounts Payable** and the Payment Ledger. This checklist does not describe a SmartStock payables screen or authorize a live payment.

- At the first cutoff, compare two posted supplier invoices for 90 and 60. Use their due dates for ageing and leave future payments off.
- On the later date, record one fixture payment of 30 against only the first invoice and a separate unallocated supplier advance of 15. Expect payable balances of 60 and 60. Keep the advance separate, without treating it as a payment against either bill.
- Reopen the first cutoff. Expect the same balances of 90 and 60, with neither later transaction included. Match the company, party, currency, vouchers, and posting dates before recording a pass.

[The dated native supplier fixture](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50499500535) passed this example with synthetic documents. Repeat it on the exact candidate submitted for pilot review and record Finance acceptance separately.

For the separate SmartStock read-only screen on the opted-in fixture, see [the supplier balance rehearsal](../pilot/supplier-invoice-reconciliation.md#rehearse-a-historical-supplier-balance-without-posting).

## Exercise the historical receivables cutoff

Use only a disposable site and one synthetic customer, company and currency. This exercise checks ERPNext's own Accounts Receivable report and Payment Ledger, not a SmartStock receivables screen or a live accounting integration.

| Checkpoint | Invoice A (231) | Invoice B (121) |
| --- | ---: | ---: |
| Day 1 after allocating 150 to A | 81 due | 121 due |
| Day 2 after allocating 81 to A and 121 to B | 0 due | 0 due |
| Reopen the day-1 report after the day-2 posting | 81 due | 121 due |

In the native report, select the fixture company and customer, use the invoice due date as the ageing basis, and leave future payments off. Compare each invoice and allocation by its native voucher. The second report may omit already settled invoices. Reopen the day-1 report after the second payment without changing its date. Do not calculate that earlier balance from today's Sales Invoice outstanding field.

Also record a separate day-2 advance of 25 without allocating it. It must appear as a separate unapplied receipt on day 2, not as a credit note, and must not appear on day 1 or change either invoice's outstanding balance. After both invoices settle, the advance remains unused.

A separate non-stock credit of 110 can be tracked by its own voucher. In the fixture, offset it with one native refund of 110 and verify zero unused credit, 242 net applied receipts (352 less 110), no second refund against the exhausted credit, and no stock entry. The independent unapplied receipt of 25 is not part of these applied-receipt totals. This does not verify a SmartStock refund action or bank transfer.

The disposable fixture test is `smartstock.test_invoice.TestInvoice.test_native_receivables_cutoff_survives_next_day_customer_payment`. Before operator acceptance, compare the operator-facing SmartStock report and any proposed export with the same dated test. Customer refund, tax, destination matching and Finance sign-off are separate checks.

### Check the read-only SmartStock rehearsal panel

Use the Finance panel only in an opted-in disposable company, with a user who has invoice permission. If it is not visible, check the fixture site, company and role. Do not enable it as a production workaround.

1. Search by synthetic customer name, narrow the search if more matches are available, and select the exact customer. Use the ERPNext site date for the cutoff and select **Read receivables**.
2. When refining the search, a customer who is still in the results remains selected. If the customer no longer matches, select a new one. Submitting a new search, changing the customer or changing the date clears the previous amounts. The filter does not silently run a new financial read; select **Read receivables** again.
3. Record the invoice reference, due date, currency, billed amount, applied payments, applied credits and outstanding. Compare those exact amounts with ERPNext for the same company, customer, currency and cutoff. Where age groups are enabled, check current, 1–30, 31–60, 61–90 and over 90 days against the selected cutoff, not today's date. Unapplied receipts and unused credit notes have separate voucher references and must not be netted into an unrelated invoice.
4. For the small browser fixture, expect 80 before the later payment, 45 today after applying 35, and 80 again at the original cutoff. When rehearsing the separate advance of 25 and unused credit of 20, today's invoice must still show 45; each separate amount must have its own voucher, and the earlier view must show neither. Record those cases as verified only if they ran on the exact candidate.
5. If the panel says entries need review, use ERPNext **Accounts Receivable** for that same company, customer and date; SmartStock does not show partial amounts. If the panel is unavailable, check the fixture and permissions rather than enabling it elsewhere.
6. Record the candidate, site cutoff, fixture voucher IDs and reviewer decision. The panel reads posted evidence; it does not post, allocate, refund or export. Synthetic verification does not substitute for Finance acceptance, sign-off, or a production rollout.

## Reconcile the disposable profitability fixture

Use a disposable ERPNext site, one synthetic customer, one synthetic carrier and a single company currency. Do not post these examples in a pilot or production company. A fixture passing does not authorize customer writes, a live accounting export, or a commercial rollout.

1. Compare the posted Delivery Notes and eligible physical return by exact company, order, shipment, voucher and unit quantities. Match the returned unit to its original delivery detail, then check the posted quarantine receipt and both sides of the approved restock transfer. Do not use a price-only credit or scrap as approved-restock evidence. Read Stock Ledger entries and the general ledger separately. The reference example ships three units at EUR 60 and returns one, leaving EUR 120 in net cost of goods sold.
2. Match the two customer invoices and linked non-stock credit to the appropriate dispatches and accounting entries. The reference example leaves EUR 220 net revenue after credits and billed freight, plus EUR 22 tax. Sales tax is excluded from margin. Verify gross profit EUR 100 (45.45%). A price-only credit is not evidence of a physical return.

   Keep the smaller [native goods-only verification](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50557290226) separate: it matches two split invoices and their credit against posted revenue, tax and receivable and expects EUR 20 net goods and EUR 2 excluded tax. No billed freight is included. The verification withheld the entire total when the test omitted the credit GL from the read.
   For the [retained billed-freight verification](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50560862475), compare goods and buyer freight in their own income accounts. The private fixture yields EUR 40 net, comprising EUR 20 goods and EUR 20 retained freight, excluding EUR 4 sales tax. A correct combined amount does not excuse freight posted to the goods account. This does not verify an operational customer freight refund or a carrier invoice mapping.
   In the [same-order gross-profit check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50562368119), EUR 40 of independently verified revenue and EUR 20 of net goods cost yielded EUR 20 gross (50%), without assuming any carrier cost. Missing either native amount withheld gross profit.
3. Confirm the actual carrier bills of EUR 8 and EUR 6 outbound and EUR 2 return freight. Compare posted carrier expense to three exact invoice vouchers and their shipment links; a label quote is not a posted expense. The baseline is EUR 16 freight and EUR 84 contribution (38.18%). A [separate native check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50565157624) reconciles the carrier bill lines independently to expense and payable, and withholds all carrier costs if the reviewed credit is missing.
4. Read the EUR 2 submitted carrier debit note and exact original return-freight bill and bill line. In the reference case the linked note reduces freight to EUR 14 and raises contribution to EUR 86 (39.09%). Leave the unrelated credit out; supplier settlement is not a credit or a shipment cost. Verify stock, net revenue and goods cost are unchanged by this non-stock credit.
   In the [registered same-order contribution fixture](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50566456752), the separately verified EUR 20 gross and EUR 14 carrier expense leave EUR 6 contribution (15% of EUR 40 net revenue). When the test omitted the approved carrier debit note's expense GL from the read, contribution was withheld but the verified EUR 20 gross remained. This is private fixture evidence, not a production margin screen or operational carrier mapping.
5. If the exact posted cost is missing, do not report it as zero. Compare the exact proposal against both native ledgers, document any unverified adjustments and obtain an independent Finance decision. The [synthetic evidence](../pilot/acceptance-evidence.md#order-profitability-disposable-delivery-and-carrier-evidence) does not verify any production carrier linkage or permission to expose these numbers.

### Review the approved order in Finance

This screen is a read-only rehearsal, not a production margin report. Use the authorized Finance account in the disposable test company with the reviewed synthetic order already mapped on the server. Do not copy settings, real customer IDs, invoice IDs, account information or carrier references from a live company into the rehearsal.

1. On an unconfigured disposable site, open **Finance**. Confirm there is no order profitability panel and the reviewer cannot read a profitability result. A normal Finance login does not by itself enable this rehearsal. The [native HTTPS default-off check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50573035869) confirmed this in a signed-in Finance session: no panel, no response data, and no caching.
2. When the test administrator has set up the reviewed synthetic order, read it from the Finance panel. The panel should not show a result until requested. The browser asks only for the approved public order and company, not ledger or account identifiers.
3. On the 375-pixel Arabic phone layout, ensure the numbers remain readable and the page fits horizontally. In the complete synthetic case, check EUR 40 net revenue, EUR 20 gross profit, EUR 14 carrier expense, EUR 6 profit after freight and 15% margin after freight.
4. Use the approved missing-evidence case for the carrier credit. The verified gross result should remain visible but the carrier cost and contribution must say they are not verified. Do not interpret unverified amounts as zero. Switching company or losing the rehearsal permission must clear the prior view.
5. In separate signed-in sessions on the disposable site, confirm a Viewer does not receive the approved order reference or amounts, and the authorized reviewer cannot use the preview for another order. Verify the role assigned to each test account; the account name alone does not establish its permissions. [Verified native permission check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50577700863).
6. Leave the tab and return. The figures should be gone until you request a fresh read. The [native browser check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50579047734) simulated a page exit and verified that no request went out until that deliberate read.
7. Before backing up the disposable source and after restoring the target, confirm that both `smartstock_order_cost_scope_rehearsal` and `smartstock_order_profitability_rehearsal` are absent. The [verified restore check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50580192821) stops if either setting is present and does not print the setting values. Do not re-enable the rehearsal to verify a restore.
8. Record the exact build and test result. Keep the test profile off on live and restored sites, and leave the pilot or paid-release decision with the named reviewers.

The [approved-order native Browser run](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50574224843) verified the narrow screen with one authenticated, deliberate read: EUR 40 revenue, EUR 20 gross profit, EUR 14 carrier cost and EUR 6 contribution (15%). The same run verified that disabling the fixture removed the panel before backup, and passed 340 native browser checks and both restores. The Arabic mobile presentation was verified separately in the [mock-browser run](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50571807335). This is engineering evidence only; no live carrier mapping, customer records or permission to activate the preview in production was verified.

## Partial customer returns

After the shipment invoice is posted, select the returned items and whole quantities in Orders. This option applies to individually shipped items in their stock units. Receive each installment into quarantine and finish its inspection before receiving the next installment. Approve restocking to an active shelf or scrap the goods. Each approved installment posts a linked sales credit note for its own quantities. DATEV and the operations report include every posted credit note. The order remains partially returned while quantities are still outstanding.

Open Return history on the order to see the receipt date, items, inspection status and credit note for each installment.

## Stock replenishment

In Catalog, open Stock replenishment and choose the product, preferred supplier, minimum, target and supplier lead time. When saleable shelf stock less reservations plus open supplier quantities reaches the minimum or below, SmartStock suggests the quantity needed to reach the target. Staging and quarantine are excluded. Partial supplier receipts reduce the open quantities. Creating a draft recalculates the suggestion and adds it to Supplier orders. The lead time is recorded for planning, and the draft stays in SmartStock for review.

## Amazon merchant order intake

Configure one approved seller and marketplace per SmartStock company under `smartstock_amazon`. Each profile uses `enabled`, `region` (`eu`, `na` or `fe`), `marketplace_id`, `marketplace`, `seller_account`, `actor`, `initial_after`, `client_id_env`, `client_secret_env`, and `refresh_token_env`. Match the seller and marketplace codes already used in file imports so API replays recognize the same orders. Use an active company administrator for `actor`, a timezone-aware UTC starting timestamp, and secret environment bindings on the worker. Keep the corresponding Amazon application and recipient data roles approved for that seller. The app uses the Orders API `2026-01-01` and requests merchant fulfillment and recipient data only.

The scheduled job reads one page per run, preserves its cursor on failure, and uses the existing import review and SKU matching rules. It leaves Amazon-managed orders out and waits for unshipped merchant orders with complete addresses. A marketplace cancellation cancels an unreserved order. If the order is already reserved, picked, or in assembly, the app holds further fulfillment so an operator can confirm the physical return or cancel it. Orders already shipped in SmartStock retain their financial workflow. Validate pagination, replay of a file-imported order, recipient authorization, and cancellation against the approved seller account before enabling live polling.

## Direct sales quotes

In **Quotes**, register a customer and their shipping address. Then:

1. **Set prices.** Search by SKU in the price list or quote form, including products outside the initial catalog page. A price list supplies per-product net unit prices; other products use the catalog net selling price. If a saved price list marks an item as archived, review and remove that entry explicitly before saving changes. This does not remove the item or change the price on an existing quote.
2. **Save the quote.** The expiry uses the ERPNext site's business date. Check it before saving. The saved quote and its PDF retain the line prices, shipping address, currency, and expiry. If the browser reports that the save is awaiting confirmation, stay in the same tab and use **Retry this quote**, even after reloading. Do not re-enter it in a new tab. If the screen says the quote was saved but could not clear the retry reference, use **Retry clearing the reference**; this does not send the quote again.
3. **Find an existing quote.** The recent list displays up to 100 quotes. Paste the reference printed on the quote into **Quote reference** to retrieve that exact document and its saved price. Use **Show recent quotes** to return to the list. Downloads are available for the selected company only.
4. **Convert once.** Convert a valid, accepted quote to a warehouse order. If the first response was missed, reopen the same quote rather than creating another one. Use the converted quote's link to find its order by reference, including after reload. Conversion creates the order; stock is not reserved or moved until the warehouse proceeds through its normal confirmation and fulfillment steps. The agreed net prices carry through to the invoice, where the company tax rules still apply.

See the [synthetic acceptance record](../pilot/acceptance-evidence.md#direct-sales-quotes-and-order-handoff) for what was tested. It is not approval to use live customer data or issue invoices on a pilot site.

## Device repairs

In **Repairs**, select the right company and customer, then enter the device model, full serial number, and condition on arrival. **Receive device** records custody. It does not receive the device into saleable stock. Keep the repair ID with the custody record. **Find repairs by complete device serial** matches the full serial and can show multiple visits; use the repair ID to distinguish them.

| What you see | What to do |
|---|---|
| Intake is not confirmed after an interruption | Keep the original browser tab, company and sign-in. After reconnecting or reloading, choose **Check intake result**. This is a read, not another intake. |
| No record is visible yet | Check again first. If a retry is needed, enter the original details and use **Retry the same intake**, which reuses the reference. Do not start a new intake from another tab to bypass the check. If the original details cannot be confirmed, pause and reconcile against the custody record. |
| The intake ID, stock voucher, labor confirmation or invoice is shown, but history did not load | Use **Reload repair history**. Do not receive the device, use the part, record the labor or issue the invoice again. If the intake was confirmed but the tab could not clear its reference, retry clearing the reference only. |
| A part issue or labor entry is awaiting confirmation | Keep the same tab and retry the pending entry. It reuses the original details and reference. After a confirmed part issue, check the stock voucher and the shelf quantity moved before starting a separate issue. |

For diagnosis-only scope, set the company's `smartstock_repairs` profile to `{"diagnosis_only": true}`. The server then blocks new repair part issues and service invoices, including for administrators; custody, diagnosis records, internal diagnostic time, and handover remain available. Existing records stay readable. Verify the flag on the candidate site before letting operators rehearse. A missing flag does not enforce customer approval. Do not open replacement or invoicing to pilot operators until the [consent release gate](../pilot/acceptance-evidence.md#repair-consent-release-gate) is met.

For a service invoice, configure `smartstock_repairs` by SmartStock company ID. Each profile's `service_item` must be an active ERPNext sales item that does not track stock. Finance must verify the item, price, currency, and approved billing treatment separately. A service invoice does not move parts; the part issue is recorded independently during the repair. Record handover only when the device physically leaves your custody.

See the [synthetic repair acceptance record](../pilot/acceptance-evidence.md#device-custody-and-repair-recovery) before rehearsing with operators. These instructions do not approve live repairs, stock postings, or invoicing.

### Rehearse recording a customer's approval

Use the approval form only on the isolated candidate configured with `require_approval`. Begin in the correct company's repair record. Use it to record a decision the customer has **already made**, not to request consent or contact the customer.

1. Enter the time the customer approved, with its UTC offset, the channel, and the internal reference for the evidence. Keep the message, phone number, recording, and device contents out of the form.
2. Enter the approved total including tax, in the displayed currency. For an explicitly approved free warranty replacement, enter zero and add the exact approved SKU and quantity. Add each approved SKU once. For a renewal, enter the full revised scope and the later approval time, not just the difference.
3. Verify the details against the evidence before checking the attestation and saving. Check the approved quantity and the remaining allowance in the repair record before opening a separate part issue. Saving the approval itself moves no stock and creates no invoice. Keep the confirmation reference. If the reply was interrupted, use **Retry the same approval**. If the confirmation appears but details do not refresh, use **Reload repair history** rather than saving again.
4. In the rehearsal, compare each separately posted replacement against its stock voucher and charge the customer only within the recorded total. If the scope changes, pause until the customer's renewed approval is actually received and recorded.

This technical rehearsal is not authorization to open paid repairs. Diagnosis-only remains the pilot fallback until the exact candidate, consent procedure, and operator and Finance checks are approved.
