# Pilot implementation verification

On 13 December 2026 the three branches started from `e19fd00` and were combined on `mahmoud/pilot-23-24-25`. The implementation through `56d6caf` covers pilot measurement (#23), localization (#24) and assembly exceptions (#25). The original checkout was excluded from the test environment.

## Results

| Check | Evidence |
|---|---|
| Python 3.13 | 65 unit tests passed with `python -m unittest discover -s tests_unit`. The host Python 3.10 failed three pre-existing Amazon timestamp tests on the baseline. |
| Frontend | 15 Vitest tests passed. The production build passed with TypeScript checking. Chromium passed 138 checks against the mock API, including failure, replacement, cancellation and translated print windows. |
| ERPNext | 193 passes and one skip in the full 194-test run. The skipped shelf archive test passed separately after adding one unit to the empty fixture shelf. |
| Pilot orders | Two fixture tests passed again after the Arabic PDF changes. Both exercised posting, dispatch, invoicing, HTML and PDF generation in Arabic, English and German, and a synthetic accounting acknowledgement with retry. |
| Assembly | All 16 assembly tests passed again after the parts list change. They cover serialized GPU quarantine, replacement, dispatch, paused build printing, supervisor return and repeated operations. |
| Assessment | The [synthetic example](assessment.md) met the example thresholds and returned `rehearsal_only`. The speed gate uses the combined median for comparable order mixes. Each workflow also has its own reported median. |

The disposable Docker project used the pinned Frappe and ERPNext revisions with this checkout's SmartStock source mounted read-only. The fixture had two companies and three warehouses. Run `bench --site SITE run-tests --app smartstock` on a disposable seeded test site. The focused modules are `smartstock.test_pilot_orders`, `smartstock.test_assembly` and `smartstock.test_locations`.

## What still needs people

- Follow the [warehouse runbook](runbook.md) with a real design partner. Keep #23 open until the purchase decision, verified payment and 30 days of continued use are recorded.
- Obtain operator and Finance review using the [language checklist](localization.md). Sample Arabic PDF review found and corrected visible boxes around mixed-direction identifiers. Physical printers, live data and the retailer's actual accounting program still need verification.
- A three-way comparison with the working copy found overlapping edits to `docs/pilot/runbook.md`. Preserve its separate #15 warehouse acceptance checks when combining the work. The integration branch includes the #13 criteria and assessment link.
