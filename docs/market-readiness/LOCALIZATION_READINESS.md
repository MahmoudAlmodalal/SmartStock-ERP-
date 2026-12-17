# Language and regional acceptance

Germany is the first release market. Retain English and Arabic throughout the product. A user changing the interface language must keep the legal company, currency, tax profile, business day, reporting period and pending operation unchanged.

## Candidate evidence

| Area | Observed behavior | Outstanding acceptance |
| --- | --- | --- |
| Locale selection | The Vue app uses a saved supported language, then browser languages, then German. The document direction switches to RTL for Arabic. | Confirm browser preferences and company defaults on each deployment. |
| Translation coverage | Type checking requires a translation for every API error in German, English and Arabic. Unit tests check identical keys and interpolation names across languages and keep receipt terminology out of unrelated service failures. | Review terminology, punctuation, plural forms and translated server validation with native speakers. Key coverage alone cannot detect mistranslation. |
| Recovery | The client distinguishes lookup failures, receipt acknowledgements, referenced writes and changes that need a state check. A direct receipt remains unconfirmed if the reply lacks a movement ID or returns the wrong operation reference. Tests also cover lost responses, unrecognized gateway errors and missing response bodies. | Rehearse dropped acknowledgements against the real backend for each posting workflow. Confirm one posting and unchanged identifiers. |
| Arabic layout | Chromium with the existing mock API passed the 24 RTL checks covering receiving, warehouse, catalog, members, repairs, orders, quick order and invoice at 390, 1024 and 1440 pixels. | Verify all eight supported widths, physical device input, assistive technology and additional browser engines. |
| Quantities and dates | The client uses localized number formatting. Arabic controls round-trip DD/MM/YYYY. Ledger posting times are converted from the configured Frappe site zone to UTC and rendered in the site's zone. Invitation and audit wall-clock values are preserved. German tests cover winter, summer, midnight and the repeated autumn hour. | Confirm the site zone at onboarding, independent of browser locale. An ambiguous local ledger timestamp without an offset or fold indicator cannot distinguish both occurrences of the same autumn hour. Validate day cutoffs with Finance. |
| Documents | Synthetic print fixtures exist for quotes, picks, parts, delivery notes and invoices. | Generate candidate PDFs from posted documents. Check Arabic joining, long addresses, mixed-direction references, multi-page totals and real printers with the [print protocol](../pilot/localization.md). |

The archived English images at revision `0237cfc` show simulated data. Rerun the checks on the precise release candidate. Keep operator and Finance decisions separate from automated results.

## Reproduction

Inside `frontend`, run `npm run typecheck` and `npm test -- src/i18n.test.ts src/api.test.ts src/LocalDate.test.ts`. Type checking and all 21 focused tests passed on the December 17 working copy. Run `e2e/run.sh` with dedicated fixture ports and a writable screenshot directory. Use Python 3.13 as configured in CI for the synthetic print tests. Record the image digest, language, deployment model and anonymized result for each workflow.

The isolated Chromium run passed 337 receiving-suite checks and the [layout checks](RESPONSIVE_AUDIT.md) on simulated records. Earlier runs intermittently timed out loading pages. Chromium reported `ERR_NETWORK_CHANGED` for local Vue modules. The passing combined run used a temporary Playwright route to fetch Vite modules under `src`, `node_modules` and `@vite` during the receiving suite. Application API requests and assertions were unchanged. Repeat the unmodified combined suite in stable CI before using it as candidate evidence.

For Arabic, inspect the reading order of product `09-GPU-1`, shelf `40-10-2`, a negative amount, and a Latin order reference beside Arabic prose. Confirm that copy, scan, print and export preserve each value. Check that the fixed bottom navigation leaves the last action reachable after scrolling and opening the soft keyboard.

## Jurisdiction review

These are engineering acceptance criteria, subject to local specialist review. Source review date was 17 December 2026.

### Germany

Use German operational terminology and EUR test companies. Check decimal commas, VAT rounding, bank and postal fields, credit notes and fiscal receipts against approved records. Reconcile the DATEV import and structured invoice output before opening the market. See [Germany readiness](GERMANY_READINESS.md) and [financial reconciliation](FINANCIAL_RECONCILIATION.md).

### Palestine

Confirm seller status, invoice form, taxable and exempt transactions, issue dates, purchase evidence, corrections and cancellations with a local accountant. Review articles 49–54 in the [consolidated Palestinian VAT legislation](https://mjr.ogb.gov.ps/MergedLegislations/ViewText/289/), including the amendment annotations, before approving templates. Test Arabic and English document pairs with the same company currency, agreed conversion and tax rules, local addresses and phone formats. Validate the payment method and original evidence on returns. No Palestinian tax acceptance is recorded here.

### Saudi Arabia

Obtain the taxpayer's actual applicability and wave notice. For generation, validate the invoice and associated notes in Arabic using [ZATCA's e-invoice guidance](https://zatca.gov.sa/ar/E-Invoicing/Introduction/Pages/What-is-E-invoicing.aspx). For integration, test onboarding, structured payloads, QR and security data, standard invoice clearance, simplified invoice reporting, rejection handling and recovery against the applicable [ZATCA technical requirements](https://zatca.gov.sa/en/E-Invoicing/Introduction/Guidelines/Documents/E-invoicing-Detailed-Technical-Guideline.pdf). Recheck current versions before integration. Keep submitted files, responses and identifiers linked to the source document. No Saudi integration or acceptance is established by these tests.
