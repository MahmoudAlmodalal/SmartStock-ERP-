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

Disable `smartstock_accounting_destination` for sites using DATEV. Finance creates the batch under **Finance**, downloads the saved file, imports it in DATEV and records the resulting acceptance reference or rejection reason. Existing batches reserve their documents across overlapping date ranges, including batches marked rejected. A rejected import can be retried with the saved file after resolving the import settings. When the export itself needs correction, Finance can release its documents for another export after confirming that DATEV imported zero entries from the rejected batch. Keep the accepted batch and its reference for reconciliation. Validate an invoice and a credit against the ledger and the actual DATEV import before customer writes open.

## Opening stock and operational email

An isolated migration export can include `opening_stock` rows with `company_id`, `product_id`, `location_id`, integer `quantity` and a positive `valuation_rate`. Use one row per product and shelf. Configure `smartstock_migration_opening_accounts` as a mapping from each SmartStock company ID to its approved ERPNext balance sheet account. Run the existing migration rehearsal command. Verify the returned Stock Reconciliation IDs and totals against the source and confirm that rerunning preserves them. Financial export and notification settings must be disabled during rehearsal.

For email on a configured operational site, set `smartstock_notification_channel` to `smartstock.notifications.frappe_email` after configuring Frappe outgoing mail. `smartstock_operations_email` takes `company_id`, `recipient`, and optional `backup_max_hours` and `queue_max_minutes` with defaults of 24 hours and 10 minutes. The scheduler checks the site's local database backup, site queue age, accounting review and notifications requiring review. It enqueues at most one reminder per active condition per UTC day. Check a backup written off-host separately. SmartStock records mail queue handoff and the Frappe Email Queue reports delivery outcomes.

## Supplier payables

Configure `smartstock_supplier_payables` by SmartStock company ID. For each profile, set `suppliers` to a mapping from SmartStock supplier IDs to active ERPNext supplier names. Set `receipt_clearing_account`, `payable_account`, `payment_account`, and, when applicable, `purchase_tax_template` to approved ERPNext records for the company. The accountant should verify that the clearing account offsets the accounts used by supplier receipts before enabling this profile.

Record the bill after the order is fully received. Its lines use the recorded receipt valuation, and the submitted total must match the amount on the supplier's bill. A posted bill enables recording an already-made payment with a bank reference for the full outstanding amount. A goods return creates a linked ERPNext purchase return invoice. Reconcile any supplier refund or unapplied credit in ERPNext. Existing reference-only supplier invoices stay readable and need separate Finance review if they are to be migrated into the ledger.
