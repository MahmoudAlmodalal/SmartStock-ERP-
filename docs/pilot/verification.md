# Pilot implementation verification

On 13 December 2026 the three branches started from `e19fd00` and were combined on `mahmoud/pilot-23-24-25`. The implementation through `56d6caf` covers pilot measurement (#23), localization (#24) and assembly exceptions (#25). The original checkout was excluded from the test environment.

## Original results

| Check | Evidence |
|---|---|
| Python 3.13 | 65 unit tests passed with `python -m unittest discover -s tests_unit`. The host Python 3.10 failed three pre-existing Amazon timestamp tests on the baseline. |
| Frontend | 15 Vitest tests passed. The production build passed with TypeScript checking. Chromium passed 138 checks against the mock API, including failure, replacement, cancellation and translated print windows. |
| ERPNext | 193 passes and one skip in the full 194-test run. The skipped shelf archive test passed separately after adding one unit to the empty fixture shelf. |
| Pilot orders | Two fixture tests passed again after the Arabic PDF changes. Both exercised posting, dispatch, invoicing, HTML and PDF generation in Arabic, English and German, and a synthetic accounting acknowledgement with retry. |
| Assembly | All 16 assembly tests passed again after the parts list change. They cover serialized GPU quarantine, replacement, dispatch, paused build printing, supervisor return and repeated operations. |
| Assessment | The [synthetic example](assessment.md) returns `reject` and `rehearsal_only`: stocked picking improves by 30%, but PC parts picking improves by 21.43%. The lower workflow improvement controls the speed gate; each workflow must maintain its own accuracy. |

The disposable Docker project used the pinned Frappe and ERPNext revisions with this checkout's SmartStock source mounted read-only. The fixture had two companies and three warehouses. The focused modules are `smartstock.test_pilot_orders`, `smartstock.test_assembly` and `smartstock.test_locations`.

## Integrated review fixes

On 14 December 2026 the integration checkout combined `76d12f0` and remote main `e5bcb36` with the review fixes. The runbook retains the #15 acceptance record and the #13 buying criteria. All checks below used synthetic data.

| Check | Result |
|---|---|
| Python 3.13.15 | 118 passed, including the same query count for one and 100 picked builds with distinct serials |
| Frontend | 70 Vitest tests passed. The production build including TypeScript checks passed. Chromium passed 214 checks against the mock API. |
| ERPNext 16.62.0 on Frappe 16.63.1 | 235 passed, including 18 assembly tests and both reference orders. One shelf archive test skipped with an empty fixture and passed separately with one unit. |

Run these commands from the integration checkout with the frontend dependencies installed. The browser checks use a mock server and the local Chrome executable.

```sh
~/.local/share/uv/python/cpython-3.13-linux-x86_64-gnu/bin/python -m unittest discover -s tests_unit
(cd frontend && npm test && npm run build)
mkdir -p /tmp/pilotfix
SHOTS=/tmp/pilotfix SMARTSTOCK_MOCK_PORT=18787 SMARTSTOCK_E2E_PORT=15173 bash frontend/e2e/run.sh
```

The disposable Compose project was `smartstock-pilotfix` with isolated volumes, the local `smartstock-erp002a:worktree` image and the checkout's `smartstock/` mounted read-only at `/home/frappe/frappe-bench/apps/smartstock/smartstock` on the bench service. The override also passed the generated fixture password to bench. The test site was provisioned with SmartStock installed, tests enabled and `smartstock.fixtures.seed` applied. The project and temporary configuration are disposable. Use fresh credentials for a repeat run.

The following commands ran inside that project's bench containers. The last two apply only to the disposable, initially empty fixture after the full suite.

```sh
bench version
bench --site fixture-pilotfix-a.smartstock.localhost migrate
bench --site fixture-pilotfix-a.smartstock.localhost run-tests --app smartstock
bench --site fixture-pilotfix-a.smartstock.localhost execute smartstock.test_orders.put_stock --args '[1]'
bench --site fixture-pilotfix-a.smartstock.localhost run-tests --module smartstock.test_locations --test test_a_shelf_holding_stock_cannot_be_archived
```

Existing installations need a site migration to provision the restricted assembly posting account. Review older serialized builds before rollout. Cancel and release again if their shelf reservations lack serials. A serialized build for multiple finished units requires separate single-unit Work Orders.

## What still needs people

- Follow the [warehouse runbook](runbook.md) with a real design partner. Keep #23 open until the purchase decision, verified payment and 30 days of continued use are recorded.
- Obtain operator and Finance review using the [language checklist](localization.md). Sample Arabic PDF review found and corrected visible boxes around mixed-direction identifiers. Physical printers, live data and the retailer's actual accounting program still need verification.
