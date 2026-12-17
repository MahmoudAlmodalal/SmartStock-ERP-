# SmartStock deployment and recovery

## Current disposition · 17 December 2026

**Hold customer writes and production deployment.** The [baseline CI run](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49555768369) at `0237cfc` stopped at the selected-company capability check. The Python regression reproduced the mismatch. The independent HTTPS verifier now expects both administrator PC capabilities and rejects missing, duplicate or unexpected grants. No application privileges were added by this fix.

See the [execution log](EXECUTION_LOG.md) for later fixture results. A bind-mounted source rehearsal and a released image require separate evidence. This checkout contains untracked output, the existing local stack uses a different image and disk space is limited. Use a clean isolated runner for full qualification. Preserve the original archive and existing projects.

## Rehearse the release candidate

1. Select a clean checkout of the reviewed commit. Check disk and memory for the image, database, browser captures and independent restore. Confirm the Docker context points at an authorized isolated host. Use Node 22 and Python 3.13 for the host checks in the [CI workflow](../../.github/workflows/erp-002-smoke.yml).
2. Use an unused checkout with no prior runtime settings, fresh credentials and only synthetic inputs. Keep external email, payment, accounting, fiscal and marketplace destinations disabled. Run from the repository root in Bash. Retain the project identifier, SHA, upstream revisions, manifest digest and local image ID with the test record.

```bash
set -euo pipefail
test -z "$(git status --porcelain)"
test ! -e runtime/.env
test ! -e runtime/.local
git rev-parse HEAD
export SMARTSTOCK_RUNTIME_PROJECT="smartstock-qa-$(openssl rand -hex 8)"
printf '%s\n' "$SMARTSTOCK_RUNTIME_PROJECT"
runtime/build
runtime/init
runtime/compose config --quiet
runtime/compose up -d --wait --wait-timeout 180
runtime/setup-tenant-fixtures qa
runtime/verify-tenant-fixtures qa
for tenant in a b; do
  runtime/compose exec -T backend bench --site "fixture-qa-$tenant.smartstock.localhost" \
    execute smartstock.runtime.verify_dependencies
done
```

The runtime records the selected project locally and refuses a conflicting project on later commands. In a fresh shell, re-export the exact reserved project before using the wrapper. Never reuse another checkout's environment, volumes or keys. Avoid dumping expanded Compose settings or uploading raw customer logs.

3. Run the complete workflow on the same SHA in isolation. Require Python and frontend checks, both tenant sites, real ERPNext tests, HTTP permissions and receiving, browser workflows, printed-document checks and a second-site restore. Review skips and failures individually. The short sequence above only prepares and checks the fixtures. Use the workflow's exact test order because some tests change fixture memberships.
4. Run the [performance checks](PERFORMANCE_REPORT.md) on a separate, explicitly enabled performance fixture. Record resource limits and the candidate digest. For shutdown, verify the project matches the test record and run `runtime/compose stop` in that checkout. Retain the volumes for investigation.

## Private health and monitoring

- The public readiness method still checks site routing. The Bench-only command above runs a database read on the selected site and submits a matching database read to each of the short, default and long queues. It waits up to 30 seconds for queue completions, with a 15-second job timeout. Use an external command timeout for network hangs. A failed check blocks promotion. Check worker and Redis connectivity on that tenant before repeating. Keep job exceptions private.
- Successful job execution establishes that a worker served each queue. Verify scheduler progress independently, inspect backlog age, and check scheduled work actually completes. See [monitoring signals](../release/monitoring.md) for thresholds. Exercise the alert recipient, failed transfers, delayed jobs, stale backups and sensitive-log controls before relying on alerts.
- Track TLS, disk pressure, queue health, stock ledger discrepancies and reconciliation failures per tenant. Stop new affected writes on duplicate financial effects, unexplained quantity changes or a broken access boundary. Retain redacted evidence with timestamps, operation references and the affected revision.

## Hosted and customer-installed qualification

Use the **same immutable image** for both deployment modes. Test fresh provisioning, an upgrade from the prior supported release, a failed migration and isolated restoration in each. Keep one Frappe site, database, file boundary and recovery set per tenant. Verify company switching, revocation, exports, attachment access, background work and independent restore with two sites. The local loopback gateway and locally generated certificates serve development only.

Before production approval, record the real operator, approved service window, recovery point and time objectives, retention policy and restore owner. Require reviewed distribution materials for customer installations. For the German launch obtain independent Finance and specialist acceptance of invoices, DATEV reconciliation, POS fiscal processing, terminal reconciliation and the applicable reporting and retention obligations. Record the approved providers separately. This runbook neither enables paid providers nor authorizes deployment.

## Restore and rollback

1. Before a migration, pause writes and dispatch of outbound work. Capture each site's database, private and public files, site configuration, encryption key and image digest. Encrypt the recovery set, store it off-host and verify access by the recovery owner.
2. For synthetic CI, `runtime/verify-restore` creates and removes only its temporary restore target and seeds data on its fixture source. Keep it away from customer sites. For real recovery, follow the [deployment guide](../deployment/guide.md) on a separate, network-isolated target with outgoing jobs and external integrations disabled. Never restore over the active site.
3. Verify memberships, attachment contents, audit history, stock and serial balances, invoice and payment totals, pending deliveries, queue state and provider references. Time the restore and measure the recovered cutoff against the agreed objectives.
4. If migration ran, use the matching previous image and pre-upgrade recovery set. Reconcile any writes and external acknowledgements since the snapshot before switching traffic. Obtain approval before a destructive change, cutover or replay. Re-enable workers and writes only after the responsible operators verify the restored state.
