# Verification evidence

The custom Frappe runtime passed local qualification at `f31f870`. The persistent development site is available for phase 02. [ERP-002A qualification record](erp-002a.md)

## Warehouse pilot integration

The [14 December 2026 pilot verification](../pilot/verification.md#integrated-review-fixes) records the merged baseline, isolated site, commands, automated results and outstanding warehouse acceptance.

## Source recovery checkpoint

On 7 December 2026 a local Git bundle was created at `.local/archive/django-next-baseline-2026-12-07.bundle`. It contains branch `archive/django-next-baseline` at commit `6b7f7df4128cb89fc64b3121c6f5cff10e9285d2`, based on working repository HEAD `ee067c3b0441bf6e70bc02c76a8ee610ee53ccbb`. It captures the existing source, legacy documentation, and user changes present in tracked and untracked files. The bundle was verified and cloned into a clean checkout. The restored tracked file list and all 138 file SHA-256 hashes matched the capture. The bundle is local and Git-ignored. It preserves source and history. Customer database backup and restore require separate verification before cutover.

**Off-host recovery is pending.** Operations must place the bundle in approved, encrypted private storage independent of the workstation. Record the custodian and restricted object location in the operations inventory. On a second machine, retrieve that copy into an empty private directory and run the commands below from there. Record the verification date, object version, checksum and restored commit before closing this item.

```sh
set -eu
umask 077
bundle=django-next-baseline-2026-12-07.bundle
printf '%s  %s\n' 974080dfa6f45e743b3c8839df8f8488fa6d72a74384ab58fd18f8b6e6aec44f "$bundle" | sha256sum --check
git clone --branch archive/django-next-baseline --single-branch "$bundle" legacy-restored
git -C legacy-restored bundle verify "../$bundle"
test "$(git -C legacy-restored rev-parse HEAD)" = 6b7f7df4128cb89fc64b3121c6f5cff10e9285d2
git -C legacy-restored fsck --full
```

Local recovery recheck, 7 December 2026. A copy of the bundle passed the commands above in a fresh directory. The checkout contained all 138 tracked files at the recorded commit, and Git's object integrity check passed.

## ARC-003 legacy regression, 7 December 2026

The checks ran in a checkout restored from the bundle. The company and session project was `smartstock-ten-check-arc003-c2508e33` on port 22443. The product project was `smartstock-prd-check-arc003-90d9e178` on port 22444. Each used a separate PostgreSQL 18.7 verification volume and synthetic customers. Both disposable projects and their volumes were removed after the run.

| Command or check | Observed result |
|---|---|
| `python3 infrastructure/setup.py`, `docker compose config --quiet`, `docker compose up --build --wait --wait-timeout 180` | Both projects started with isolated HTTPS settings. Database provisioning and migrations completed. |
| `sh infrastructure/verify.sh` on the company project | **29 PostgreSQL tests passed in 8.34 seconds.** Ruff lint and formatting, Django checks and migration drift, role privileges, ESLint, strict TypeScript, Next.js production build, and certificate-verified landing page and both health endpoints passed. |
| `node infrastructure/verify-companies.cjs` | Passed company selection, profile and membership changes, independent tabs and revocation over HTTPS. |
| `node infrastructure/verify-auth.cjs` | Passed German and English session flows, browser Back behavior and gateway rate limiting over HTTPS. |
| `node infrastructure/verify-products.cjs` | Passed German and English catalog flows, validation, duplicate handling, status filtering, pagination, refresh, late responses during company switching, viewer access and revocation. |

The browser run used a temporary Playwright 1.63.0 installation with Chromium. `.local/arc003-verification/ten.log` and `prd.log` hold the command output. The earlier Phase 0 reports recorded 8 foundation, 13 authentication, 19 company and 29 catalog-era backend test passes as the legacy suite expanded. The latest run is local, with GitHub Actions and customer deployment verification still pending.

## ERP-001 stock demo, 7 December 2026

The local `smartstock-erp001` project is an isolated official Docker demo at `127.0.0.1:18081`. ERPNext posted `RAM-001` receipts of 10 at `A-01` and 5 at `B-03`, then transferred three to produce balances of 7 and 8. Cancelling the transfer restored 10 and 5. An independent duplicate receipt temporarily raised the total to 20 before test rollback restored 15. The run reported an upstream stock controller deprecation warning.

During ARC-003, `docker compose -p smartstock-erp001 -f .local/erp-001/compose.yml exec -T backend bench version` reported Frappe **16.63.1** and ERPNext **16.62.0**. Repeating `python3 .local/erp-001/verify-http.py` confirmed that a fresh authenticated session retrieved **two posted receipt rows and 15 pieces**, and an anonymous stock request was denied. [Upstream compatibility](../architecture/upstream-compatibility.md)

ERP-002 continues with company and site isolation, role enforcement and receipt replay tests. The order-to-invoice and accounting program checks are later gates. [Test strategy](strategy.md)

## Documentation acceptance

All 15 required deliverables are present and indexed. The documentation check covered 22 Markdown files and 86 local links. The 132 legacy source and configuration files matched the restored archive. The four superseded Phase 0 documents were verified against the bundle before removal from the active documentation. [Documentation index](../README.md)

After the phase plans and review corrections, all 173 local links and heading references across 38 Markdown files resolved. The new workflow cases are acceptance criteria for the planned application.

## LEGACY-001 source retirement, 7 December 2026

The owner directed removal of the Django and Next.js source before ERP-002. The recovery bundle's checksum was verified, and 131 targeted files matched a fresh checkout byte for byte before removal. The deleted scope was `backend/`, `frontend/`, the legacy `infrastructure/`, `docker-compose.yml`, `.env.example` and the Foundation GitHub workflow.

`docker compose stop` stopped the two legacy verification projects. Their database volumes remain present. The separate `smartstock-erp001` project remained running, and `python3 .local/erp-001/verify-http.py` confirmed two posted receipt rows and a stock total of 15 in a fresh authenticated session. An anonymous stock request was denied.

## ERP-002 phases 03 to 06, 8 December 2026

Status: implemented on stacked branches, **not merged to `main`**. Each branch has a green GitHub Actions run on a real ERPNext 16.62.0 site (workflow `erp-002-smoke.yml`). Earlier local notes that said "not verified against ERPNext" applied before these runs.

| Phase and branch | Green run | What the run proved |
|---|---|---|
| 03 receipt API, `phase-03-receipt-api` | covered by the phase 04 run below | Frappe tests in `smartstock/test_receipts.py` ran on ERPNext as part of the later runs. The branch itself has its own test fix commit. |
| 04 receiving screen, `phase-04-receiving-screen` | [47914830166](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/47914830166) | Frappe tests and the receiving API and `/smartstock` checks over HTTPS. |
| 05 application foundation, `phase-05-app-foundation` | [47938227100](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/47938227100) | Same job set with the app shell served over HTTPS. |
| 06 organizations and memberships, `phase-06-memberships` | [47948126621](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/47948126621) | 39 Frappe tests, HTTPS checks for member scoping, the invitation flow, a two-owner removal race, company profile edits, ownership transfer, direct `/api/resource` read denial for company doctypes, and a repeated bench onboarding of a company. |

Mock-only evidence, not proven against ERPNext: the browser checks in `frontend/e2e/receiving.mjs` (45 checks) run against `frontend/mock/server.mjs`. This includes the company profile and ownership transfer screens added after the last green run, which have API tests in CI but no browser run on ERPNext.

Not built yet in phase 06: host registration and verified host onboarding (only bench-level company onboarding exists), invitation emails (the link is shown once to the inviter), and file or export read denial (no such endpoints exist).

## ERP-002 phase 07 catalog and locations, 8 December 2026

Status: implemented on `phase-07-catalog-locations`, not merged to `main`.

| Slice | Green run | What the run proved |
|---|---|---|
| Catalog backend | [47954699802](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/47954699802) | Product create, update and archive with SKU trimmed and uppercased, unique per company including archived items. Barcode lookup for active products, audited changes, scoped reads for viewers. |
| Locations backend | [47956136565](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/47956136565) | Warehouse and shelf management, the same code in two warehouses, one code once per warehouse, refusal of other companies' warehouses, audit rows. |
| Catalog and shelves screen | [47957117029](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/47957117029) | The mock browser checks (49) and the ERPNext suite passed on this commit. The screen itself has not run against ERPNext. |

Mock-only evidence: the catalog, shelf and product edit screens in `frontend/e2e/receiving.mjs` run against `frontend/mock/server.mjs`.

Not proven yet: archiving a shelf that holds stock (the test skips when the fixture site has no stock), a real unit change (only `pcs` is approved), the import validation endpoint over HTTPS, and the post-receipt unit lock end to end. Catalog and location management belongs to Administrators only, as `docs/api/specification.md` says.

## ERP-002 phase 08 order import and reservations, 8 December 2026

Status: implemented on `phase-08-order-import`, not merged to `main`.

| Slice | Green run | What the run proved |
|---|---|---|
| Order import backend | [47959874539](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/47959874539) | The same file twice gives one order, another seller or marketplace is a separate order, unmapped, archived and malformed rows go to review with no order, a preview writes nothing, fixing the catalog closes the review. |
| Confirm, reserve, cancel | [47963697054](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/47963697054) | On ERPNext 16.62.0: reserving 1 of 5 leaves on-hand 5, reserved 1, available 4. Cancel returns available to 5. A short order reserves nothing and can be confirmed after stock arrives. Two orders cannot reserve the same piece. Only Administrators can confirm. |
| Two companies and HTTPS | [47968809238](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/47968809238) | A test with the same order ID in companies A and B: separate orders, company B refused until the administrator has a membership there, an order of A cannot be confirmed through B. Over HTTPS: preview writes nothing, import, repeat import adds nothing, owner and viewer refused, guest refused, no CSRF token refused, a shortage reserves nothing, cancel, `order_state` 409, `order_not_found` 404, another company 403. |

Not proven yet: the seller file layout is synthetic, so the real marketplace export is unconfirmed. Pick and dispatch do not use the reservations yet. Browser checks for the orders screen (import preview, duplicates, review, shortage, cancel and retry, 57 checks in all) run against the mock API only.

## ERP-002 phase 09 picking, staging and dispatch, 8 December 2026

Status: implemented on `phase-09-picking` (off `phase-08-order-import`), not merged to `main`.

| Slice | Green run | What the run proved |
|---|---|---|
| Pick to staging | [48018860126](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48018860126) | On ERPNext 16.62.0, picking 1 of 5 leaves the shelf at 4 on hand and 0 reserved, and staging at 1 on hand and 1 reserved. A repeated pick posts no second Stock Entry. |
| Dispatch | [48021343007](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48021343007) | One Delivery Note from staging, staging back to 0, shelf stays 4. A repeated dispatch returns the same note and creates no second one. |
| Cancel after pick, confirmed return | [48023800421](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48023800421) | A cancelled picked order stays in staging and unavailable (4 on hand, 2 reserved, 2 available) until the return is confirmed, then the shelf is back to 5 with the other order's reservation intact. A repeated return posts nothing. |
| Pick, dispatch and return over HTTPS | [48025013595](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48025013595) | Through the HTTPS gateway: owner refused, dispatch before pick refused with 409, pick list, pick and repeat pick, dispatch with exactly one Delivery Note and an identical repeat, cancel refused after dispatch, cancel after pick then confirmed return. |
| Printouts | [48026339807](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48026339807) | The Kommissionierliste and the Lieferschein are read-only: stock entries, delivery notes, reservations and balances are unchanged after printing. The Lieferschein carries no shelf codes. |

Not proven yet: the printouts are plain HTML, not PDFs, and the warehouse operator has not checked them. There is no ERPNext Pick List document (the pick is a Stock Entry plus a reservation move), picks are whole order only with no short pick record, no bundle case (it depends on phase 10), no screens, and staged stock is not shown in the balance read.

## ERP-002 phase 10 assembly to order, 8 December 2026

| Check | Run | Result |
| --- | --- | --- |
| Release, pick, complete, cancel, return | [48063860579](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48063860579) | On ERPNext 16.62.0: a shortage reserves nothing, the last part cannot be claimed twice, picking moves the parts to the assembly warehouse, completion consumes them once and a repeat with the same reference adds no stock entry, cancel before pick lets a waiting build claim the part, cancel after pick keeps it unavailable until the return is confirmed. |
| Order link and dispatch | [48067102664](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48067102664) | An imported device order goes through assemble, pick, complete and dispatch with a Delivery Note against its Sales Order. A short build leaves the order imported. A wrong BOM is refused. Cancel after the build and confirmed return frees the finished device unreserved. |
| Two simultaneous releases over HTTPS | [48088827264](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48088827264) | Two parallel release_build calls against a BOM that needs every free piece: one is released, one waits, exactly one Work Order exists, the parts list prints, cancel frees the part and the waiting build then claims it. The first attempt of this check (run 48086962919) failed and found a real race: both requests tried to create the assembly warehouse. Shelf stock and helper warehouses are now read with locking reads. |
| Parts list and UI | [48088827264](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48088827264) | The parts list prints before and after picking and changes no stock (86 ERPNext tests). The assembly buttons run against the mock server only (69/69 mock checks). |

Not proven yet: the assembly UI against a real ERPNext, and a warehouse operator check of the printouts.

## ERP-002 phase 11 invoice issuance, 8 December 2026

| Check | Run | Result |
| --- | --- | --- |
| Invoice from a Delivery Note | [48108901350](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48108901350) | On ERPNext 16.62.0: 2 pcs at EUR 10 give an invoice of 20 linked to its Delivery Note, with no new stock ledger entries and unchanged balances. A repeat returns the same invoice. An undispatched order, other roles and a product without rate are refused. An assembled-device shipment (rate 25.50) is invoiced and traces back to the build's Sales Order. |
| Pending accounting transfer | [48110804020](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48110804020) | One pending transfer per invoice and destination is created with the invoice and holds the approved data. A failed invoice leaves none. |
| Return and credit note | [48112646551](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48112646551) | A return gives a credit note of -20 against the original invoice and a Delivery Note return against the original note, one stock ledger entry, 2 pieces in staging. A repeat creates nothing. |

Not proven: Finance-reviewed accounts, taxes and amounts (rates are the product approved rate, no tax is set up), partial returns, return of an assembled device, the return of the goods to a shelf, sending of the transfer (phase 12), the invoice screen and print, and a Finance check of the invoice print.
## ERP-002 phase 12 accounting connector, 8 December 2026

Status: implemented on `phase-12-connector` (off `phase-11-invoicing`), not merged to `main`.

| Slice | Green run | What the run proved |
|---|---|---|
| Claim, scan, retry | [48126108572](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48126108572) | On ERPNext 16.62.0 (100 tests): a pending transfer is claimed by exactly one worker, the scan delivers through a synthetic destination only, an unclear outcome goes back to pending on an idempotent destination and waits as needs_check otherwise, and retry_transfer requeues a checked row. |
| Sync status and retry in the UI | [48128485531](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48128485531) | The invoice panel shows the transfer status and a retry button, checked on the mock server only. Branch head [48130416903](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48130416903) is green with the handoff docs. |

Not proven: a real accounting program, its mapping and its taxes (the destination is synthetic and nothing leaves the site), and credit notes have no transfer of their own.

## ERP-002 phase 13 migration rehearsal, 8 December 2026

Status: implemented on `phase-13-migration` (off `phase-12-connector`), not merged to `main`.

| Slice | Green run | What the run proved |
|---|---|---|
| Preflight and isolated import | [48155438374](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48155438374) | On ERPNext 16.62.0 (106 tests): preflight rules refuse malformed, duplicate and referential-broken rows before any write, and the import writes into an isolated target only. Branch head [48157106706](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48157106706) is green with the evidence docs. |

Not proven: the export layout is an assumption, no real data was used, and no restore on a separate machine was done.

## ERP-002 phase 14 pilot preparation, 8 December 2026

Status: docs only on `phase-14-pilot-prep` (off `phase-13-migration`), not merged to `main`.

| Slice | Green run | What the run proved |
|---|---|---|
| Pilot runbook | [48157185603](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48157185603) | docs/pilot/runbook.md: inputs, baseline sheet, order of operations and rollback for the warehouse pilot. Documentation only; no code changed. |

Not proven: pilot acceptance with real people, real devices and a real warehouse.

## ERP-002 phase 15 follow-on modules, 8 to 9 December 2026

Status: implemented on a stack of sixteen branches, each off the previous, tip `phase-15-supplier-invoice-ui` (off `phase-14-pilot-prep`), not merged to `main`. Every branch head below has a green run against that exact head, verified 9 December 2026.

| Slice | Branch (head) | Green run | What it proved |
|---|---|---|---|
| INV-003 stock count | `phase-15-stock-count` (e16daae) | [48165359216](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48165359216) | 111 tests: count one product on one shelf, the difference posts as one correction, no posting on a match, replay, empty shelf, reserved refusal, roles. Count panel on the Catalog screen, mock only. |
| RPT-001 stock report | `phase-15-stock-report` (70282bf) | [48169108273](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48169108273) | 115 tests: CSV totals match the ERPNext bin and the stock view, a count correction shows up, scope per role, formula-safe cells. Download button mock only. |
| NTF-001 notifications | `phase-15-notifications` (c552203) | [48174175439](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48174175439) | 126 tests: company opt-in, one pending row at dispatch and no second on a repeat, the scan sends once, no contact or no channel sends nothing, unclear outcome waits as needs_check without a resend, idempotent channel retried with the same key, only Owner or Admin can opt in. Synthetic channel only; nothing real is sent. |
| ADM-001 order line limit | `phase-15-settings` (2598c4c) | [48177558612](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48177558612) | 130 tests: Owner and Admin set the limit with an audit entry, bad values and other roles refused, a line over the limit goes to review and nothing imports, 0 means no limit. |
| Notification opt-in UI | `phase-15-notifications-ui` (925f80f) | [48179631386](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48179631386) | 130 tests; the profile form saves the opt-in, mock e2e 81/81 including persistence across reload. Mock only. |
| Order limit UI | `phase-15-settings-ui` (05e5335) | [48181516886](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48181516886) | 130 tests; the profile form saves the limit, mock e2e 82/82. Mock only. |
| Import review panel | `phase-15-review-ui` (c150349) | [48183750879](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48183750879) | 130 tests; the Orders screen lists open review rows with translated reasons, mock e2e 83/83. Mock only. |
| Resolve review row | `phase-15-review-resolve` (e1715be) | [48185643296](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48185643296) | 131 tests: resolving closes the row once with an audit entry, a repeat is harmless, a wrong id is not found, a Viewer is denied. Button mock only, e2e 84/84. |
| BUY-001 supplier list | `phase-15-suppliers` (6084f36) | [48185702374](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48185702374) | 134 tests: add and list suppliers with an audit entry, duplicates and bad values refused, other roles cannot add while a Viewer can list. |
| Supplier list UI | `phase-15-suppliers-ui` (72e575f) | [48188838417](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48188838417) | 134 tests; Suppliers section on the Catalog screen, mock e2e 85/85. Mock only. |
| Draft supplier orders | `phase-15-supplier-orders` (11dce01) | [48188894258](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48188894258) | 137 tests: create and list a draft with an audit entry, bad supplier, product and quantity refused, other roles cannot create. |
| Supplier order UI | `phase-15-supplier-orders-ui` (f5adbdd) | [48191930154](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48191930154) | 137 tests; create form and list on the Catalog screen, mock e2e 86/86. Mock only. |
| BUY-001 receipt | `phase-15-supplier-receive` (fdaaa19) | [48194843660](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48194843660) | 140 tests: one Material Receipt adds the stock once, a repeat returns the same entry, wrong order or shelf refused, other roles denied, no approved rate fails with receipt_rate_missing. |
| Receipt UI | `phase-15-supplier-receive-ui` (89358fa) | [48198293646](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48198293646) | 140 tests; shelf picker and Receive button per draft, mock e2e 87/87. Mock only. |
| BUY-001 invoice match | `phase-15-supplier-invoice` (ee07746) | [48199672588](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48199672588) | 142 tests: the amount must match quantity x approved rate to the cent, recorded once with idempotency_conflict on different values, only a received order can be billed by the right role. |
| Invoice match UI | `phase-15-supplier-invoice-ui` (bdf3b4b) | [48202561333](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48202561333) | 142 tests; amount and reference fields on received rows, mock e2e 88/88. Mock only. |

Not proven yet across phase 15: every screen is checked on the mock server only. The notification channel is synthetic (nothing real is sent). The supplier invoice is a record on the order, not an ERPNext Purchase Invoice, and its amount rule (quantity x approved rate, no tax) is an assumption. Missing against the full packages: multi-line supplier orders, partial receipts, payment, real notification channels, valuation and aging in reports.

## Shelf-first warehouse view and Amazon recipient, 9 December 2026

Status: local work on `main`, uncommitted, verified on an isolated Docker runtime (`smartstock-verify`, a fresh project beside the existing development volumes). The image was built from the working tree without committing it. The final suite ran on a freshly provisioned tenant pair (`verify2`): reusing a fixture site after an earlier suite run or browser smoke is not clean, because some flows commit records, and it produced 40 spurious failures before the fresh run passed.

| Check | Command | Result |
|---|---|---|
| Frappe suite | `bench --site fixture-verify2-a.smartstock.localhost run-tests --app smartstock` | 162 tests, OK, 1 skipped (pre-existing). |
| Shelf rules | `python -m pytest tests_unit/test_shelf_rules.py -v` | 9 passed. |
| Amazon address parser | `python -m pytest tests_unit/test_order_import_rules.py -v` | 13 passed. |
| Frontend | `npm run typecheck && npm test && npm run build` | Type-check clean, 15 tests passed, build OK. |
| Browser checks against the mock API | `SHOTS=... ./e2e/run.sh` | 96/96 checks, including the warehouse totals, search, staging and a correction lowering the statistics. |
| Browser smoke against the real backend | `node e2e/real-smoke.mjs` on `fixture-erp002b-a.smartstock.localhost` behind the HTTPS gateway | 15/15 checks: sign-in through the app form, a real receipt, balances and history after reload, warehouse totals and shelf codes from the backend, the received quantity, warehouse search, and the supplier receive/return flow. |

What the new tests prove:
- `smartstock/test_shelf_contents.py` (7): shelf totals equal the ERPNext Bin and the stock view; a Material Issue withdrawal lowers the shelf and warehouse totals; search by shelf code and SKU; role and company scope; an unassigned warehouse is denied; empty shelves are listed with zero totals; a picked order moves pieces into staging, lowers the shelf totals and hides staging when one warehouse is filtered.
- `smartstock/test_orders.py`: an old file without address columns still imports; the recipient is kept and the same file stays one order; two recipients stay separate; confirming carries the address to the Sales Order.
- `smartstock/test_picking.py`: the Delivery Note and the printed Lieferschein contain the recipient name and address.
- `tests_unit/test_order_import_rules.py` and `tests_unit/test_shelf_rules.py`: parser and grouping edge cases.

Not proven: the real Amazon export layout (the address columns are read by header name; the pilot seller file is still an assumption), live marketplace and accounting connectors, and operator and Finance review of the printouts.
