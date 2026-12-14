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

## Serialized repair replacement rehearsal

Run this on an isolated site with a synthetic visit and an exact, traceable manufactured device. These steps are for training and evidence. They do not open repair posting or billing for the real pilot. Keep the real site diagnosis-only until the [repair consent gate](acceptance-evidence.md#repair-consent-release-gate) is signed off.

1. Open **Repairs** using the device's full serial. Confirm the company, visit and physical device. Before replacing anything, record approval for the part and quantity, even for a free warranty replacement. Use a reference to evidence kept in the approved system, not the customer's message or device contents.
2. In **Record checked component slots**, verify the device and record the slot and full serial actually observed before installation. Issue the approved replacement by scanning its exact serial from the selected shelf. Match that one issue to its ERPNext stock voucher.
3. After fitting the part, choose **Record installation** on that issue. Rescan the installed serial and confirm the installation in that visit. In **Record checked component slots**, record what you physically see in the same slot after installation. The screen does not infer the state of any other slot.
4. On the installation, select **Preview replacement evidence** and compare the slot, before and after check IDs and both serials. No matching pair means there is nothing to document from the recorded evidence; do not fabricate an earlier check or assume a part was removed. If it matches the physical work, choose **Document replacement**, rescan the removed part's full serial, enter the evidence reference and explicitly attest the replacement.
5. Check **Documented replacements** against the original evidence: one record, one linked issue, both check IDs, and no new stock or invoice posting from the attestation. An issue cancelled later remains marked as cancelled. The replacement record is historical, not proof of what is installed now.

If the tab cannot save the retry reference, nothing new was sent; leave the draft in place and fix storage access before trying. If confirmation is pending, keep the same tab and use **Retry the same replacement**, without starting another record. If saving was confirmed but history did not load, use **Reload repair history** instead. If the original attempt cannot be recovered, stop and have a supervisor reconcile the visit, issue and replacement history before proceeding.

Record the candidate revision, visit and voucher references, replacement ID, before and after check IDs, and the number of stock and invoice postings before and after. Leave the technician and Finance outcomes pending until each reviewer signs off.

## Blind count rehearsal

Use the [blind count rehearsal checklist](blind-count-rehearsal.md) on a disposable site to verify operator independence, stale-baseline recovery and which stock routes respect a scoped count. Complete the remaining workflow and operator checks before opening customer writes.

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
