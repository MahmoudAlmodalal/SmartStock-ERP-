# Production release checklist (9 December 2026)

Status: a preparation document. Nothing here has been deployed. Every item is marked with what CI proves today and what is still open. Deploying needs Mahmoud's separate approval.

## 1. Gate before any release

| Item | State | Evidence |
|---|---|---|
| Backend suite on ERPNext 16.62.0 | verified on a disposable site | 171 run, 1 skipped, including quarantine, DATEV batch handling, and ERPNext supplier invoice, payment and return |
| Real-backend browser smoke (sign-in, balances, one receipt) | proven in CI | 7/7, run 48276676477 |
| Screens other than receiving and sign-in against a real backend | open | mock only (88/88 checks) |
| Pilot acceptance with real people and devices | open | runbook: docs/pilot/runbook.md |
| Finance accepts configured rates, taxes and DATEV import | open | The billing profile and DATEV export require company-specific setup and acceptance. [Setup](finance-and-operations-setup.md) |
| Operator check of printouts | open | pick list and delivery note are plain HTML |

## 2. Configuration and secrets

- All secrets are generated at setup (`runtime/init` writes `runtime/.env` and TLS files, mode 0600). Nothing generated is committed: `.env` and `.local/` are in `.gitignore`.
- Required values: `DB_ROOT_PASSWORD`, `ADMIN_PASSWORD`, `DEV_SITE`, `HTTPS_PORT`. For production use fresh values, never the development ones, and keep them in a secret store outside the repository.
- Separate identities per concern: database root, site administrator, background jobs, and notification email. Configure the company's DATEV mappings and the Frappe outgoing mail settings privately. [Setup](finance-and-operations-setup.md)
- Each site's `site_config.json` holds its encryption key. Back it up with the site (section 3). Losing it makes stored encrypted fields unreadable.
- Fixture passwords and fixture users (`*@smartstock.example.com`) exist only on disposable CI sites. Never create them on a production site. The seeding code (`smartstock.fixtures.seed`) already refuses any site not named `fixture-<run>-a` or `-b`, so it cannot run on a production site. Not checked: fixture-style users created by hand, so list the site's users before go-live.
- Logs must not carry customer PII, session cookies or tokens. The CI smoke prints no passwords; real-smoke reads the password from a file.
- The repository is public: never commit exports, seller files, credentials or screenshots with real data.

## 3. Backup and restore

What to back up per site: database, public files, private files, `site_config.json`.

    bench --site SITE backup --with-files
    # copies land in sites/SITE/private/backups/ ; encrypt and move them off the host

Restore to an isolated target, never over a live site:

    bench new-site RESTORE-TARGET ...
    bench --site RESTORE-TARGET restore DB.sql.gz --with-public-files PUBLIC.tar --with-private-files PRIVATE.tar
    bench --site RESTORE-TARGET migrate

After a restore check: roles and memberships, a stock balance against the ledger, attachments open, pending accounting transfers and notification rows are intact, and the queue is empty.

The synthetic rehearsal in `runtime/verify-restore` backs up public and private attachments and restores to a disposable site with its encryption key. It checks attachment contents, memberships, companies, stock ledger entries, audit entries, bin totals and pending accounting and notification records. It also checks that the restored site has an empty Redis job queue while its scheduler is paused. The local ERPNext rehearsal took 23 seconds from creating the target site through verification. Production-sized data, an off-host restore and the pilot recovery targets still need verification.

## 3b. Upgrades

Back up first, run `bench migrate` with the same image version CI tested, then run the smoke checks. The recovery route if migrate fails is the section 3 restore.

## 4. Rollback

- Code: redeploy the previous image tag; the schema is forward-only, so restore the pre-upgrade backup if a migration ran.
- Data flows with a rollback path today: cancel before pick, cancel after pick with confirmed return, sales return with credit note, count correction, supplier order cancel (draft) and return (received, no invoice), review resolve, accounting transfer retry.
- Customer shipment returns enter quarantine until inspection approves restocking or scrap. DATEV batches can include posted customer credit notes. With a payables profile, supplier returns post a linked ERPNext purchase return invoice. Supplier payments recorded before return remain posted for Finance to reconcile.

## 5. Go-live steps (to be approved separately)

1. Mahmoud approves the deploy and the Finance assumptions in writing.
2. Fresh secrets, fresh site, same image tag as CI.
3. Back up, migrate, run the real-backend smoke.
4. Pilot per docs/pilot/runbook.md with the baseline sheet.
5. Verify delivery of the queue age, accounting review and stale backup alerts in the configured operator mailbox. [Monitoring](monitoring.md)
