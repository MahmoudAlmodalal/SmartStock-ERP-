# Migration strategy

Move company data from PostgreSQL to Frappe and ERPNext with a logical export, a reproducible import and reconciliation. The operator can restore the source from the legacy bundle and use approved backups of the corresponding deployment. The [DocType mapping](doctype-mapping.md) identifies the records and identity rules.

## Preserve and rehearse

1. Record a Git checkpoint covering tracked and relevant untracked source files. Restore it in a clean checkout and compare files. Inventory every known legacy deployment and classify database and file volumes as customer data or fixtures with the operator. The Phase 0 [recovery checkpoint](../testing/verification-evidence.md#source-recovery-checkpoint) covers repository files.
2. For installations with customer data, take an encrypted PostgreSQL backup and copy relevant files and configuration to approved storage. Restore into an isolated stack under the recorded revisions and confirm identities, companies, products and audit records. Control access to backup secrets separately.
3. Export from a consistent, read-only source snapshot. Create one import manifest per tenant with record counts, source entity IDs and checksums. Require an enabled owner account for every active company. Reject non-boolean values for user enabled state and company or membership activity; omitted states keep their existing defaults. Flag inactive owners, orphan references, invalid emails or units, SKU normalization drift and duplicate public identifiers before importing.
4. Load users and companies, then memberships, catalog and mapped locations. Preserve supported audit history in a restricted archive. Require new Frappe activation and session setup. Import retries use the original stable source mapping.
5. Reconcile counts by company and status, UUID and SKU coverage, role and active-owner checks (including the same enabled owner account on the target), exact warehouse assignments, audit attribution and sample product details. A rehearsal with extra or stale assignments in the target is refused and rolled back instead of silently keeping or deleting access. If stock comes from an external system, reconcile quantity and value from approved opening Stock Entry or Stock Reconciliation records before accepting transactions. [Opening stock](https://docs.frappe.io/erpnext/opening-stock) · [Stock Reconciliation](https://docs.frappe.io/erpnext/stock-reconciliation)

## Cutover and rollback

Freeze legacy writes for the tenant, take a final snapshot and import the final delta. Compare the reconciliation report before enabling writes in SmartStock. Verify sign-in, company roles, both fulfillment paths, and a Finance-approved invoice transfer in the destination accounting program. Capture operator sign-off and the cutover timestamp.

Keep accounting, notification delivery and Amazon order intake disabled on a site marked as a migration rehearsal target. Amazon polling, queued Amazon intake and SmartStock notification delivery skip targets with this marker. Automatic accounting delivery, manual accounting retries and operations reminders are also disabled there; pending test records remain visible for reconciliation.

Before target writes open, rollback can restore routing to the preserved legacy application. After target writes open, pause both sides, identify target-only transactions and reconcile stock, shipments, invoices and external accounting effects before changing routing. Validate this decision tree in a rehearsal. [Test strategy](../testing/strategy.md)

## Source retirement and data cutover

On 7 December 2026 the owner directed removal of the Django and Next.js source, root Compose definition and legacy CI from the active tree before ERP-002. The source was compared byte-for-byte with a fresh checkout of the recovery bundle before removal. Keep that archive available for migration, parity verification and rollback. Operational cutover still requires signed acceptance of the replacement and a verified restore of actual customer data. Database, volume and customer file disposal requires a separate recorded decision after retention and recovery requirements have been met. [Source recovery checkpoint](../testing/verification-evidence.md#source-recovery-checkpoint)

### Serial-only opening reconciliation (offline rehearsal)

The ordinary opening-stock importer still refuses tracked balances. The offline serial rehearsal compares an approved expected manifest with readback from an isolated fixture, one row per physical serialized unit. Company, product, shelf, exact serial spelling, currency and per-unit valuation must all agree. Equal counts or total value do not pass if a serial is missing, replaced or on the wrong shelf. The comparison reports counts by failure type, not serial numbers. It does not import a file, move stock, verify batches, authorize cutover, or replace warehouse and Finance sign-off.

The separate batch-only rehearsal allows one lot to span shelves, but requires the quantity on each exact shelf, expiry and per-unit value to match independently. Equal totals do not pass if quantities are exchanged between shelves. A missing expiry is never substituted for a recorded expiry. This comparison also reports counts only and leaves the tracked opening import disabled.

For an isolated rehearsal, `python3 -m smartstock.tracked_opening_report expected.json observed.json` accepts two JSON objects, both with explicit `serial` and `batch` arrays. Put only single-serial or batch-only rows in their respective arrays. Each row needs `company_id`, `product_id`, `location_id`, `currency`, and `unit_value` as a decimal **string**. A serial row adds `serial`; a batch row adds `batch`, whole-number `quantity`, and `expiry` (ISO date or null). Missing fields, duplicates, empty evidence and unknown sections stop the check. Output contains counts and broad failure categories, not file paths or identity values; a non-match exits with status 1. The checker is local and read-only and never connects to ERPNext or imports balances.

Use `docs/migration/examples/tracked-opening-sample.json` as a synthetic format example. Compare it against itself first, then compare a copy in which one batch allocation is moved to another shelf. The checker refuses a company/product listed in both serial-only and batch-only sections, even if both sides agree. An item tracked by both needs combined identity evidence, not two independent tallies.

For an explicitly linked serial-and-batch rehearsal, add `--linked` and include a `combined` array in both files (empty if unused). Each combined row includes the common fields, `serial`, `batch`, and `expiry`, but no quantity: one serial is one physical unit. Keep a company/product in only one of the three sections. Equal separate serial and batch totals do not reconcile if their exact links differ. The ordinary command keeps its original two-section format, and neither command imports balances.

Try the linked check from the repository root with the synthetic sample:

```sh
sample=docs/migration/examples/tracked-opening-linked-sample.json
python3 -m smartstock.tracked_opening_report --linked "$sample" "$sample"
```

In a copy, swap the two `batch` values without changing the serials, then compare the original against the copy. The command exits 1 and reports `assigned_batch_changed: 2` without printing either identifier. This is only a comparison of fixture files; it does not enable tracked stock imports.

#### Review and handoff

Keep the approved manifest and the independently captured readback separate. A result from comparing the sample against itself shows the command works, not that any inventory reconciled. For real rehearsal evidence, use the same approved company, product and shelf mappings on both sides and keep source identifiers in approved restricted storage.

- If identities, shelf assignments, lot links, expiry or quantities disagree, the warehouse lead checks the originating records and physical count. Do not change the approved file just to match the readback.
- If currency or per-unit valuation disagrees, Finance checks the opening valuation and records the disposition before any approval.
- In the shared checklist, record the candidate commit, fixture or approved snapshot reference, exit status and summary counts. Do not commit the input files or include raw identifiers in issues. A non-match blocks acceptance; a match is one piece of evidence, not permission to import or enable writes.

The disposable ERPNext backup/restore check independently checks two fixture serial–lot links against their expected identities at both sites, then compares a fingerprint of the native movements and bundles. Equal totals with replacement vouchers do not satisfy the check. This does not certify restoration of a customer's tracked opening balances.
