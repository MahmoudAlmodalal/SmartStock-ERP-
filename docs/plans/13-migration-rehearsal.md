# 13 · Migration rehearsal

**Backlog MIG-001.** Synthetic rehearsal requires [phase 07](07-catalog-and-locations.md). Real-data rehearsal requires an approved source export and a verified source backup.

## Work

1. Restore the legacy source bundle to a separate checkout. Start with synthetic users, companies, products and memberships. For a customer-data rehearsal, classify the source with the operator and restore the approved export in an isolated target after verifying the source backup. Disable live accounting delivery and customer notifications there.
2. Validate the extract and build the ordered import for sites, companies, memberships, catalog and locations. Preserve the defined public IDs, active-owner invariant and audit relationships. If opening stock comes from an external system, post approved ERPNext documents and reconcile quantities and value.
3. Generate per-company counts, identity and relationship checks, and a sample audit report. Rehearse interruption, rerun and rollback in an isolated target before scheduling cutover. [Migration strategy](../migration/strategy.md) · [DocType mapping](../migration/doctype-mapping.md)

## Acceptance

- Re-running the same import preserves the record counts and identifier mappings. Missing owners, malformed SKUs and tenant mismatches fail preflight with a reviewable report.
- For an authorized customer-data rehearsal, restore the source backup and compare the isolated import against it and verify memberships, catalog and file access. Reconcile opening stock against the approved source where real inventory is in scope.
- Record the freeze, final delta and recovery decisions for [phase 14](14-release-and-warehouse-pilot.md). Record rehearsal acceptance separately from pilot acceptance. Open production writes only after pilot acceptance and the owner's cutover approval. Data disposal requires its own decision.

## Evidence: synthetic rehearsal

- smartstock/migration_rules.py (pure Python, 11 unit tests) is the preflight: bad or duplicate IDs, emails, SKUs (trim, upper case, composed form, 64 limit), units, roles, tenant mismatches, owner count other than one active owner, bad location codes. It returns one reviewable error per problem, plus per-company counts and checksums that do not depend on order.
- smartstock/migration.py imports companies, warehouses, locations, users, memberships (with warehouse assignments) and products into a target site, then compares counts and active owners per company. Run: `bench --site SITE execute smartstock.migration.rehearse_file --kwargs '{"path": "export.json"}'`. It refuses a site without `smartstock_migration_target` in its config or with accounting delivery configured. Users get no password, no welcome mail and no session.
- Everything runs as one unit and rolls back on any failure. A rerun updates the same records by their preserved UUIDs.
- CI run 48155438374: 106 tests, OK, on ERPNext. Tests cover refusal, failed preflight, import plus reconciliation, a rerun with no change, and an interruption with rollback and a clean rerun.

Not done, and needing the owner or operator:
- The export layout is an assumption. It was never checked against a real dump of the legacy database, and no real data was used.
- No restore of the legacy bundle, no backup check, no opening stock, no audit archive import.
- Freeze, final delta and recovery decisions for the pilot are not recorded yet. They need the operator.
- Rollback was rehearsed as one failed import. A rollback after target writes open was not rehearsed.
