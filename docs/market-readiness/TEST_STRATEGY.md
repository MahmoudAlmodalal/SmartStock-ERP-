# Release verification strategy

Run against an immutable candidate in a dedicated runner with synthetic tenants. Keep development, fixture and retailer credentials separate. Preserve failed runs with redacted logs. Record candidate revision, image, browser and database versions. Any change to the candidate invalidates affected prior evidence.

## Automated sequence

1. Use Python 3.13 for `python -m unittest discover -s tests_unit`. With Node 22 in `frontend`, run `npm ci`, `npm test`, `npm run build`, `node --test e2e/pilot-latency-capture.node-check.mjs` and `node e2e/verify-production-preview.mjs`. Check translated error keys, role routing, payment rounding, recovery and the absence of developer data in production.
2. Run `frontend/e2e/run.sh` on unused local ports. This is the simulated browser lane. For Firefox and WebKit, repeat the repair test with the respective browser argument and matching Playwright builds. Retain failures, especially navigation timeouts, without counting automatic retries as fresh successes.
3. Follow the [isolated installation guide](DEPLOYMENT_RUNBOOK.md) and [CI workflow](../../.github/workflows/erp-002-smoke.yml). Exercise two databases, company selection, capability equality, anonymous and revoked sessions, scheduled work and each worker queue. Run Frappe's app suite with the PDF evidence flag. Never seed a customer site.
4. Verify native HTTPS receiving, seller files, allocation, duplicate submissions, assembly, membership and last-owner races. Reset only the known disposable role fixture, then run `real-smoke.mjs` against its gateway. Verify the generated 18 PDFs with `runtime/verify-pilot-pdfs` and review full pages in all three languages.
5. Restore an independent fixture from a database and file backup. Compare source and restored fingerprints, including serials, batch allocations and holding positions. Confirm meaningful recovery using the restored service, and repeat on an off-host target. Test upgrade and recovery with preexisting data and confirm grants default to off.
6. Use the [performance protocol](PERFORMANCE_REPORT.md) for cold and warm actions in independent contexts. Never run a representative capacity test on an operational deployment. Separate test data creation, first submissions, retries and failed attempts.

## Critical scenarios

| Boundary | Expected outcome |
|---|---|
| Membership | Viewer cannot grant, pick or dispatch. Picker can claim only assigned stock. Revoking assignment before dispatch denies the move. Dispatcher cannot access invoice history, partial shipment or sales administration. |
| Stock | Begin with five, reserve one, move one into staging, dispatch once and issue one invoice. End at four company units. Preserve balances after reload, replay and print. Race two requests for the last unit. |
| Physical operations | Two warehouses share a shelf code. Picking and transfer preserve identity and allocations. Recount disputed serials independently and prevent premature release or self-approval. |
| Repairs | Keep permission-specific controls reachable, verify lost-response recovery, prevent duplicate labor and require installation evidence for each component. |
| Finance | Test partial shipment, overpayment, duplicate references across methods, partial card plus cash, overbilling, corrections and credits. Reconcile DATEV totals and unmodified saved files. Hold every unexplained difference. |
| Tenant billing | Verify disabled-by-default sites, plan changes, grace expiry, suspension, reactivation, replay and a simultaneous final warehouse allocation across two companies. Keep daily work available. |
| UI and accessibility | Test 320, 360, 390, 768, 1024, 1280, 1440 and 1920 px. Exercise RTL and mixed identifiers, keyboard traversal, focus return, zoom, error recovery, offline drafts and real print dialogs. Include physical scanners and assistive technology. |

## Reporting results

Use verified, failed, blocked and untested independently from the feature classification. Record a failure before remediation. A passing targeted check identifies its scope and does not overwrite a failed full run. Keep private terminal, accountant, migration and operator evidence outside the repository. Repeat critical scenarios on the final image in both delivery models.
