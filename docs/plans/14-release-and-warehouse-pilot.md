# 14 · Release and warehouse pilot

**Backlog REL-001 and PILOT-001.** Requires [phase 10](10-assembly-to-order.md), live [accounting reconciliation](12-accounting-connector.md) and an accepted [migration rehearsal](13-migration-rehearsal.md) before the commercial pilot.

## Release qualification

1. Validate the same versioned image in hosted and customer-installed environments. Run security, locale, workflow, upgrade and site-restore checks. Verify backups include the database, files and recovery configuration.
2. Review logs, queue monitoring, support contacts, operator permissions, deployment instructions and customer distribution materials. Agree a backup and recovery schedule with the pilot. [Deployment guide](../deployment/guide.md)

## Pilot execution

1. Agree on one warehouse, its location codes, units, opening inventory, seller-file layout and operator access. Record the baseline time from order import to pick list, picking errors and inventory variance.
2. Run one imported ready-made or bundle order and one assembled-device order through printing, staging, dispatch, ERPNext invoicing and accounting transfer. Reconcile stock and money with the warehouse operator and accountant.
3. Record decision owners, observed results and exception handling. Approve the commercial release or restore the prior operating process using the rehearsed cutover procedure.

## Acceptance

- Both delivery models pass installation, upgrade and isolated restore. Establish the recovery procedure before opening customer writes.
- The warehouse and Finance owners sign off on both orders, their balances, one invoice and one reconciled financial transfer for each. Report the pilot measures against the baseline before expanding to additional warehouses.

## Evidence: pilot preparation

- [docs/pilot/runbook.md](../pilot/runbook.md) is a draft pilot pack: inputs needed from people, baseline sheet, the two pilot orders with checks, release checks, cutover and rollback decisions, sign-off.
- This is preparation only. No release qualification, install, upgrade, restore or pilot has run. Acceptance of this phase needs the warehouse operator, the accountant, a live accounting program and an accepted migration rehearsal, none of which exist yet.
