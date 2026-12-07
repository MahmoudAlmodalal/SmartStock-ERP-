# Verification evidence

The custom Frappe runtime passed local qualification at `f31f870`. The persistent development site is available for phase 02. [ERP-002A qualification record](erp-002a.md)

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

## ERP-002C receipt and inventory API (phase 03), work in progress

Status: **implemented on branch `phase-03-receipt-api`, not yet verified against ERPNext.** The authoring environment had no Docker, so the Frappe integration tests in `smartstock/test_receipts.py` have not been run.

| Check | Result |
|---|---|
| Receipt rules and `post_receipt` flow with a mocked ERPNext (`python -m unittest discover -s tests_unit`) | 14 tests pass. They cover caller-rate rejection, exact decimal quantities, canonical request hash, replay, conflict, missing rate and stale unit. |
| Ruff lint and format | Run on the new files. |
| Frappe integration tests (`bench run-tests --app smartstock`) | **Not run.** Run the phase 03 acceptance steps from the [plan](../plans/03-receipt-and-inventory-api.md) on a fixture site before accepting. |
| Concurrent retries and the unit-change race | **Not run.** Needs a real database. |
