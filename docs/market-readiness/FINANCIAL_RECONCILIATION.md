# German sales reconciliation

**Decision on 17 December 2026 · Hold customer use.** The sales exporter has local unit evidence. A real DATEV import, ERPNext posting checks on the release image, and a signed accountant reconciliation are outstanding. Keep customer files and import receipts in the private evidence store.

## What Finance can reconcile

The current DATEV path covers posted ERPNext sales invoices and customer credits linked to orders, shipments and repairs. It requires a EUR company, EUR documents, mapped EUR ledger accounts and explicit approval of tax postings. A transfer, a generic file and a DATEV batch compete for the same source documents under a company lock. A claimed document appears in the skipped list. Check that list against the export register before closing a period.

The [setup guide](../release/finance-and-operations-setup.md#datev-export) describes the private profile. The accountant must approve the client, advisor, fiscal year, account lengths, tax behavior, posting period and complete column layout. Confirm specifically that DATEV does not calculate another tax amount on the mapped revenue account. Require a newly reviewed profile when the fiscal year changes.

| Control | Calculation and source | Stop condition |
|---|---|---|
| Document scope | Submitted Sales Invoice, company and inclusive posting date, linked SmartStock source and billing approval | Unknown legacy approval, missing invoices, unexplained skipped claims or wrong company |
| Gross receivable | Sum of debit less credit on the invoice's debtor account from active GL Entry rows for this voucher | Zero, wrong sign, mismatch with either signed grand total or base grand total |
| Ledger balance | Sum of debit less credit across all active accounts for each invoice separately | Any nonzero balance, unsupported precision or currency |
| DATEV debtor movement | For each document, sum H amounts minus S amounts on the exported contra account | Any difference from the signed receivable, including a rounded invoice requiring review |
| Revenue and VAT | For each mapped account, compare the signed ERPNext movement and the actual DATEV posting. Compare the batch net and tax summary separately to the source invoices | Missing or repeated tax, wrong account or unexpectedly aggregated dimensions |
| Batch identity | Stable document IDs, posting count, SHA-256 over the original Windows-1252 file bytes, and destination import reference | Changed file, missing rows, unresolved retry or unexplained external posting |

Preparation checks eligible source documents, receivables and ledger balance. Finance independently checks the exported movements against the destination. The application checks the stored file hash before download and before recording a new acceptance. A hash detects a changed file relative to its saved digest. It cannot establish who changed a record or whether a destination imported it.

## Repeatable acceptance procedure

1. Use an isolated company and test DATEV client with the intended versions and approved account mappings. Record the candidate SHA, image digest, timezone, test period, client alias and reviewer roles. Disable automatic delivery.
2. Post a stocked sale, a custom PC, a repair, split deliveries and a credit. Confirm one stock issue per shipment, no inventory movement from the shipment invoice, and correct serial history. Include one return awaiting inspection and one price-only credit.
3. Compare source documents, GL rows and prepared file by reference. Reconcile both individual vouchers and total counts. Use the example below as a synthetic arithmetic check. Confirm a repeat or overlapping export cannot claim these documents again.
4. Download the saved batch, independently calculate its SHA-256, and import the exact bytes once. Match each account and posting in the destination. Require the actual destination reference for acceptance. Downloading a file leaves its acceptance open.
5. If an import fails, preserve the result and reason. Retry the identical file only after proving no postings exist. With a partial or uncertain import, freeze retries and releases until Finance reconciles the destination. Only release a rejected batch for a corrected export with documented proof of zero imported postings.
6. Rehearse a restore and repeat the duplicate checks. Obtain separate dated decisions from the accountant and Finance lead using the [acceptance record](../pilot/finance-acceptance.md).

### Synthetic example in EUR

| Document | Net | VAT | Gross | Revenue and VAT on Konto | Debtor on Gegenkonto |
|---|---:|---:|---:|---|---|
| INV-1 | 100.00 | 19.00 | 119.00 | H 100.00 and H 19.00 | S 119.00 |
| CR-1 | −100.00 | −19.00 | −119.00 | S 100.00 and S 19.00 | H 119.00 |
| Combined | 0.00 | 0.00 | 0.00 | Four posting rows | Two document references |

A balanced pair of incorrect invoices can still total zero. The regression test changes both document totals to ±120.00 while retaining the ±119.00 ledger and requires rejection. A credit alone leaves collected cash unchanged. Verify each payment, allocation and actual refund independently.

## Recording a standalone terminal receipt

Use this path for a card payment already approved on a separate terminal. SmartStock does not authorize cards, communicate with the terminal, settle funds or fiscalize a sale. Do not enable operational checkout until the [German launch controls](GERMANY_READINESS.md) pass.

1. Apply the additive schema update on the isolated candidate. Existing payments can leave the new unique terminal digest empty. Configure `smartstock_receivables` by company UUID and selling currency. Add a `card_terminal` mapping containing an enabled ERPNext Bank mode in `mode` and a dedicated, active, non-group Bank clearing account of the same company and currency in `account`. Verify the actual mapping before staff use.
2. In Orders, open payment for a billed order. Choose standalone terminal. Enter the approved amount and the unique terminal transaction identifier. Start with an ASCII letter or digit, use 3–64 characters and allow only letters, digits, period, slash, underscore or hyphen. Use a terminal-specific prefix if individual devices repeat identifiers. Never use cardholder or card details. Twelve consecutive digits, even separated by those punctuation characters, are blocked.
3. Confirm that the amount and currency match the terminal approval. Editing the amount or reference resets confirmation. Only billed outstanding amounts are eligible. Allocation follows the oldest open invoice first. To split tender, record the approved amount once and collect the remaining balance separately, for example as cash.
4. On an uncertain response, retry the same operation before handling another payment. The terminal transaction reference remains on the ERPNext Payment Entry. SmartStock stores a company-scoped case-insensitive digest for duplicate protection. A second operation with the same reference is blocked, including after cancellation. Have Finance investigate an uncertain transaction before entering a replacement.
5. Match the day's approved terminal report to submitted Payment Entries by transaction ID, currency and amount. Reconcile clearing balances with bank deposits, refunds and fees separately. The sales DATEV file excludes these payments.

## Daily gross receipt comparison

In Finance, choose the posting date and check receipts. Compare cash and terminal rows within each currency against the day's gross receipts. The displayed difference is the entered amount less the recorded gross. Entering a value does not store it. Changing the date or company clears all comparisons. A disagreement between a customer payment record and its submitted Payment Entry prevents comparison for that row. Investigate missing rows, cancelled or unmatched vouchers separately.

The Frappe fixture posted USD 249.99 by confirmed standalone terminal and USD 750.01 in cash. The two amounts settled one USD 1,000.00 invoice, with one counted receipt per method after retry. A separate test held the terminal amount to the invoiced portion of a split shipment. The native browser test also verified that an empty posting day does not display invented receipts.

## File compatibility and remaining work

New files preserve the DATEV positions of Konto, Gegenkonto, Belegdatum and Belegfeld 1. The seven-column fixture layout now expands to eleven fields by inserting empty conversion and tax-key positions. Full profiles retain their additional columns. Unsupported ordering, invalid reference characters, invalid account identifiers and out-of-range amounts stop preparation. Existing saved bytes remain unchanged. Review any earlier compact batch before attempting import. See the official [DATEV booking fields](https://developer.datev.de/de/file-formats/details/datev-format/format-description/booking-batch) and [header specification](https://developer.datev.de/de/file-format/details/datev-format/format-description/header).

The file does not settle payments or cover complete purchasing, supplier credits, payment allocations, bank reconciliation, POS tender reconciliation, payroll, fixed assets or period close. Finance must reconcile those records separately and approve their destination flow. The current export preview summarizes documents. Preparation performs the ledger and field checks. Independent destination verification remains manual.

Run the focused regression suite from the repository root with `python3 -m pytest -q tests_unit/test_datev_reconciliation.py tests_unit/test_finance_rules.py tests_unit/test_export_format.py`. The tests use synthetic records. Also run the app's native invoice tests and the actual import exercise on an isolated candidate before release.
