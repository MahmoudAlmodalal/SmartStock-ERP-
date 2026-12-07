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
