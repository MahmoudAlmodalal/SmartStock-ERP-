# Security, performance and recovery policy (SS-18 core)

`smartstock/security_recovery.py` is the pure, fail-closed policy core for
SS-18. Callers own persistence and I/O; the module only decides, following
`smartstock/approval_policy.py`. It does not by itself grant access, schedule
backups or prove a deployment.

## Permission matrix registry

Every operation exposed by `smartstock/api/v1.py` has a registry entry:
HTTP methods, audience (`company_member`, `authenticated_user`,
`portal_customer`, `invitation_token`), kind (`read`, `write`, `export`),
any-of capabilities, sensitivity, and whether the separate export grant is
required. Unit tests parse the whitelisted methods from source and fail if
an exposed operation is unregistered, a registry entry is stale, or the
declared methods drift. `permission_matrix()` derives each role's allowed
company operations from the registry and the SS-01 role capabilities.
Portal and invitation operations require their own grant; company
membership never substitutes for it.

`authorize_operation` is the full gate: registered operation and method,
session checks, revalidation of the claimed membership against the freshly
read row (revocation, role or scope change denies immediately), capability,
export grant, and step-up authentication for sensitive operations.

## Sessions

Sessions bind to one site and user, require secure, HTTP-only, host-only
cookies, expire after 12 hours idle or 7 days absolute, are revoked by a
later password change, require CSRF verification on POST, and need
authentication within 15 minutes (or MFA) for sensitive operations.
Sign-in locks after 5 failures in 15 minutes. These are policy constants in
the module; deployment must still prove cookie, proxy, MFA and throttling
behaviour on the exact image.

## Backups and restore

A backup manifest (schema version 1) records the site, creation time, app
version, that an encryption key exists (never its value), off-host and
encrypted flags, and one artifact per required component — database,
public files, private files, site config — each with SHA-256 and size.
`verify_backup_manifest` compares the manifest with the artifacts measured
in storage and names every gap: missing or unknown components, checksum or
size mismatch, duplicate or path-like names, secrets in the manifest,
wrong site, or a complete recovery point older than **15 minutes**.

Restore verification mirrors `runtime/verify-restore` plus tenant
isolation: isolated target, scheduler paused, emails muted, encryption
key restored, snapshot/membership/stock/audit/attachment/pending-work
match, empty background queue, tenant isolation verified and revoked
access denied. Only explicit passes count. Missing duration or missing
manifest verification is `incomplete`. Any failure, unknown evidence,
a rejected manifest or a restore over **two hours** is `failed`.
Time from the simulated interruption through the last successful check.
Measure data loss from the interruption back to the verified recovered
cutoff, including the database, site configuration and both file trees.

## Off-host checkpoint rehearsal

Use `python3 -m runtime.recovery_snapshot` from this checkout, **only with
synthetic fixtures**. The driver creates a private base dump and continuously
streams raw logs locally. At each checkpoint it packages replay SQL from
the base through an exact binlog position, files and site configuration
in a single encrypted restic snapshot. The snapshot has its own file
manifest and detached receipt. A remote manifest readback is a freshness
signal. A successful extraction and independent ERPNext checks are still
required for recovery evidence.

1. Isolate a fresh MariaDB server for one fixture, including its log
   history. Never run against a shared server. Raw logs cover all schemas,
   even when an account cannot list every database. Use InnoDB, row-based
   binary logging, a unique primary server ID different from 205401, and
   enough log retention for the oldest active base. Keep DDL paused.
   Install matching MariaDB client tools and restic. Keep the state,
   archive and recovery workspace on encrypted private volumes outside Git.
2. Prepare a mode-0600 MariaDB client option file for the dedicated
   server with the necessary dump, replication and log inspection grants,
   full database visibility and verified TLS. Configure restic's
   `RESTIC_REPOSITORY=sftp:backup-host:/isolated/fixture` and
   `RESTIC_PASSWORD_FILE` pointing at a private file. Independently verify
   the remote host key, off-host location and repository initialization.
   Escrow that password and the SSH recovery credentials separately.
3. Use the same arguments and image digest for the whole rehearsal.
   Replace paths with dedicated private paths. The stream creates its
   own new directory. Run it as a supervised foreground process in a
   separate terminal.

```bash
set -euo pipefail
common=(--site /isolated/sites/fixture-pitr-a.smartstock.localhost
        --state /isolated/private/state --image "${IMAGE_DIGEST:?}"
        --revision "${CANDIDATE_SHA:?}")
capture=("${common[@]}" --defaults-file /isolated/private/client.cnf)
python3 -m runtime.recovery_snapshot full "${capture[@]}"
python3 -m runtime.recovery_snapshot stream "${capture[@]}" --logs /isolated/private/logs-1
```

4. Refresh the full dump daily. If the stream stops, restart into a new
   directory from the retained base position and update the checkpoint
   job to use that directory. Take a new base if any required log expired.
   Keep old recovery sets until a new one is independently verified.
5. Every five minutes quiesce the synthetic application, scheduler,
   workers and file writers, drain in-flight transactions and wait for
   the log stream to catch up. Run the following checkpoint. Resume only
   after capture and review any failure. The tool checks file lengths,
   MariaDB log checksums and unchanged master coordinates. It cannot
   detect an independent file writer or prove database host isolation.
   Schedule `check` separately every minute with a timeout.

```bash
python3 -m runtime.recovery_snapshot checkpoint "${capture[@]}" --logs /isolated/private/logs-1
python3 -m runtime.recovery_snapshot check "${common[@]}"
```

6. Retain each successful receipt independently outside the source host,
   indexed by candidate SHA, image digest and cutoff. Rehearse total host
   loss. On a network-isolated recovery worker, place the chosen receipt at
   `$STATE/receipt.json`. Set `--state` accordingly. Only the fixture name,
   revision, image, receipt and repository access are needed to extract. Use a
   non-existing target in a private directory.

```bash
python3 -m runtime.recovery_snapshot extract "${common[@]}" --target /isolated/private/recovered
```

7. With external integrations and outgoing mail disabled, import
   `base.sql` then `replay.sql` into an **empty isolated MariaDB instance**
   using the original database name. Restore `public.tar` and `private.tar`
   under the new site. Transfer the required site encryption key privately,
   and configure fresh database credentials and isolated destinations.
   Keep jobs paused through migration and compare ledger, serial, pending
   operation, file, permission and audit evidence with the captured cutoff.
   Confirm a synthetic transaction before the checkpoint appears exactly
   once and a later transaction is absent. Record the measured times.

This rehearsal recovers to a chosen **checkpoint** with matching files.
Recovery to arbitrary times between checkpoints requires file versioning
aligned with database transactions. Continuous capture under live writes
and off-host timing remain unverified.

## Retention and deletion

Backup retention keeps daily copies for 14 days, one per week to 56 days
and one per month to 365 days. The latest verified backup and anything on
legal hold are always kept. Deletion is fail-closed: unknown category,
legal hold, missing approval, data still within retention (exports 30
days, operational logs 90, deleted-tenant grace 30, audit history 2555),
or a backup with no newer verified copy all deny purge. These defaults are
configurable policy, not legal advice.

## Performance budgets

The p95 budget table is shared with `smartstock/pilot_performance.py` so
the two cannot drift: barcode 300 ms, search and availability 500 ms,
screen 2000 ms, receipt/pick/shipment submit 3000 ms, report 5000 ms.
`evaluate_latency` grades samples against it; insufficient, unknown or
invalid samples are `unverified`, never a pass.

## Remaining for SS-18

Wire `authorize_operation` into handlers (or prove each handler enforces
the registry), qualify recurring encrypted off-host captures and alerting
under representative load, rehearse restore from off-host storage against
the checklist, prove session/cookie/MFA/throttling and tenant isolation
on a deployed site, and measure latency under representative load.
