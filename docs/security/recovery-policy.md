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
wrong site, or a backup older than the 24-hour RPO target.

Restore verification mirrors `runtime/verify-restore` plus tenant
isolation: isolated target, scheduler paused, emails muted, encryption
key restored, snapshot/membership/stock/audit/attachment/pending-work
match, empty background queue, tenant isolation verified and revoked
access denied. Only explicit passes count; missing evidence is
`incomplete`, any failure, unknown evidence, an unverified manifest or a
restore over the 4-hour RTO target is `failed`. RPO and RTO are targets,
not evidence.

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
the registry), schedule encrypted off-host backups with manifest
verification and alerting, rehearse restore from off-host storage against
the checklist, prove session/cookie/MFA/throttling and tenant isolation
on a deployed site, and measure latency under representative load.
