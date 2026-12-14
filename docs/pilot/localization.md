# Order language and print checks

Use [issue #24](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/24) to track operator and Finance review. Run the [two pilot orders](runbook.md#the-two-pilot-orders) in Arabic and English before the Palestinian pilot, then in German before German launch. Keep real customer data out of test artifacts.

## Reproduce the synthetic examples

Run from the repository root. This creates twelve HTML files using the application templates and synthetic records. Use an empty directory because the test replaces files with matching names.

```sh
SMARTSTOCK_PRINT_SAMPLES=.local/printouts python3 -m unittest discover -s tests_unit -p test_printouts.py
```

Inspect the four files per language. Look for an internal shelf code `40-10-2`, product `GPU-09`, quantity 2 and an invoice with serial `09-GPU-1`, EUR 20.00 net, EUR 3.80 VAT and EUR 23.80 total. Compare the Arabic reading order with the original identifiers. The delivery note and invoice must omit shelf codes.

The mock browser suite in `frontend/e2e/run.sh` checks that each print action follows language changes. The synthetic HTML checks and mock server do not establish live ERPNext behavior or PDF font support.

## Server PDF evidence

The isolated ERP-002 smoke workflow exports 18 synthetic server PDFs (stocked and assembled order paths in Arabic, English and German), then checks the original SKU and internal shelf identifiers in their extracted text. Customer delivery and invoice PDFs must not contain shelf codes. The six synthetic invoices also check that the printed EUR net amount, tax and total match the posted synthetic invoices. These fixed test amounts are not a tax or billing configuration for the live pilot. The [verified synthetic run](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49290112942) passed all 18 files and all six invoice summaries. Use its **synthetic-pilot-pdfs** artifact to compare the server output. For acceptance, use the artifact from the exact candidate you test and print it on the intended printer. This automated check does not establish Arabic shaping, physical-print quality, signature or Finance approval.

## Operator and Finance checks

1. Select each language. Import a seller file, print a manually entered quote in that language, and convert the quote to a direct order. Verify that its reference, expiry date and net price survive translation. Verify that order references, shelf locations, mixed-language names, quantities and serial input remain readable in the order and picking screens.
2. Print the stocked pick list and assembly parts list before and after collection. Check direction, shelf and item identity, quantities, missing parts and line breaks. Verify reservations and stock remain unchanged by printing.
3. Dispatch and invoice each order. Check names, addresses, shipping references, serials, taxes and totals against the posted documents. Check both HTML and server PDF output on the target printer. Review Arabic shaping, punctuation and page breaks.
4. Record each application revision, language, order path, anonymized evidence link and reviewer decision. Leave unverified rows pending.

| Language | Stocked order | Assembled PC | Operator | Finance | Evidence or blocker |
|---|---|---|---|---|---|
| Arabic RTL | Pending | Pending | Pending | Pending | |
| English | Pending | Pending | Pending | Pending | |
| German | Pending | Pending | Pending | Pending | |
