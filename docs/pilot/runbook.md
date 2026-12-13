# Warehouse pilot runbook (draft)

This is a working draft for the pilot. Every box below stays empty until the people named fill it in. Nothing here is accepted, and no pilot has run. [Plan 14](../plans/14-release-and-warehouse-pilot.md) · [Migration strategy](../migration/strategy.md) · [Deployment guide](../deployment/guide.md)

Start with the [verified fixture results and offline file checks](acceptance-evidence.md#latest-verified-development-build). Use a copy of the [pilot acceptance record](acceptance-evidence.md#run-record) to record the actual candidate, inputs and sign-offs. The fixture build is not yet approved for the pilot.

## Inputs the pilot needs from people

| Input | Owner | Status |
|---|---|---|
| One warehouse, its location codes and units | Warehouse operator | open |
| Real seller order file layout (header row and a few synthetic rows) | Mahmoud / seller | open |
| Opening inventory source and approved rates | Warehouse operator and Finance | open |
| Accounting program, intake method, account and tax mappings | Accountant | open |
| Finance role: who may issue invoices (today only Administrators hold manage_invoices) | Mahmoud / Finance | open, assumption |
| Invoice rate source (today the product approved rate) and tax handling (today none) | Finance | open, assumption |
| Backup and recovery schedule, recovery point and time | Mahmoud / operator | open |
| Operator check of the printouts (pick list, delivery note, invoice, build parts list) | Warehouse operator | open |

## Baseline (record before the pilot, same measures after)

| Measure | Baseline | Pilot | Who records |
|---|---|---|---|
| Minutes from order import to printed pick list | | | operator |
| Picking errors per 100 order lines | | | operator |
| Inventory variance at count (lines and units) | | | operator |
| Orders that needed manual correction | | | operator |

## The two pilot orders

Run each order end to end with the operator and the accountant present. Use the order screen and keep the order reference.

1. Ready-made or bundle order: import, confirm (reserve stock), print pick list, confirm pick, print delivery note, dispatch, issue invoice, check the accounting transfer.
2. Assembled-device order: import, start build (reserve parts), print parts list, pick parts, complete build, confirm pick, dispatch, issue invoice, check the accounting transfer.

For each order record:

| Check | Order 1 | Order 2 |
|---|---|---|
| Stock balance before and after matches the physical count | | |
| Delivery note quantities match what left the shelf | | |
| One invoice, rate and total checked by Finance | | |
| Transfer status is confirmed and the external reference is in the accounting program | | |
| Company, invoice reference, totals, taxes and any credit note match in both systems | | |
| Printouts readable and accepted by the operator | | |

Exceptions (short pick, return, unclear transfer) are recorded with the decision owner, what was observed, and what was done.

## Release checks before customer writes open

- Same versioned image in hosted and customer-installed setups: install, upgrade and isolated restore pass. Evidence: link each run here.
- Backup covers database, public and private files, and site config with its encryption key. A restore to an isolated target was verified for roles, attachments, stock and queues.
- Alerts exist for old queues, failed accounting transfers and stale backups. Support contact and operator permissions are listed.
- The migration rehearsal on approved data is accepted separately from this pilot.

## Cutover and rollback decisions

| Decision | Owner | Recorded |
|---|---|---|
| Freeze time for legacy writes | operator | |
| Final snapshot and delta import accepted | operator | |
| Sign-off to open target writes | Mahmoud | |
| Before target writes open: route back to the legacy application | Mahmoud | |
| After target writes open: pause both sides, list target-only transactions, reconcile stock, shipments, invoices and accounting before changing routing | Mahmoud, operator, Finance | |
| Data disposal of the legacy system (its own decision, later) | Mahmoud | |

## Sign-off

Warehouse owner: ____  Finance owner: ____  Date: ____  Result: approve commercial release / restore the prior process.
