# Warehouse pilot runbook (draft)

The buying criteria are agreed. Live results and sign-off are pending. Use the [offline assessment](assessment.md) to rehearse and record measurements. [Plan 14](../plans/14-release-and-warehouse-pilot.md) · [Migration strategy](../migration/strategy.md) · [Deployment guide](../deployment/guide.md)

## Buying criteria

The [first warehouse decision](../product/requirements.md#first-paid-offer) sets the hypotheses to test in [#23](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/23). Measure two weeks of existing operations and four weeks using SmartStock. Match staff, workloads, order types and line counts. Evaluate at least 100 stocked orders and 10 builds with SmartStock. Extend observation if evidence is insufficient, especially for rare errors or comparable counts. The two examples below verify workflows only.

| Measure | Comparison | Required for purchase | Target |
|---|---|---|---|
| Physical picking | Median time from starting collection to staging the last item or part. Report stocked and build picks separately. Exclude list preparation and assembly. | At least 30% faster | 30% |
| Picking errors | Confirmed lines requiring correction per 100 confirmed lines, counting each affected line once | No increase | 50% reduction |
| Inventory variance | Sum absolute recorded versus counted differences per SKU and location multiplied by fixed approved rates. Match count scope and frequency. | No increase | 40% reduction |

Relative reduction = (baseline − pilot) / baseline. For zero baseline errors or variance require zero and report actual values. Resolve missing or invalid timing evidence before deciding.

- Require no unresolved stock corruption, duplicate deductions or unexplained movements. Finance must verify transfer without duplicates or manual re-entry.
- With clean data, configure products, locations, opening quantities and employee accounts within one business day. Verify balances before go-live. After at most two hours of training a new employee must complete three consecutive representative picks independently without errors.
- Use [Starter terms](../product/subscription-packaging.md#starter-price-test) including extra seats. Document labor savings and avoided error costs without double counting. Require monthly savings ≥3× monthly subscription. Recover onboarding and required hardware within six months from savings after subscription costs. Include actual waivers, credits, hardware and all subscription payments in first-year ROI.
- Record the owner's purchase or rejection and reasons. Only a speed improvement of at least 25% but below 30% with all other gates passed permits one two-week corrective extension. Record actions and reassess against the original criteria. Below 25%, reject and reassess the approach.
- Commercial success requires a completed pilot, a paid subscription and 30 days of continued use after conversion. The pilot fee alone is insufficient. Record refusal even after operational success as commercial failure and document why.

| Owner decision and date | Evidence or rejection reason | Corrective actions and retest | Subscription payment and credit | Day 30 usage |
|---|---|---|---|---|
| | | | | |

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
| Order import to printed pick or parts list, minutes | | | operator |
| Median physical picking minutes and sample size by workflow | | | operator |
| Absolute variance value at fixed rates | | | Finance |
| Monthly savings, fees, setup payback and first-year ROI | | | business owner |
| Corrected lines per 100 confirmed pick lines | | | operator |
| Inventory variance at count (lines and units) | | | operator |
| Orders that needed manual correction | | | operator |

## The two pilot orders

Run each order end to end with the operator and the accountant present. Use the order screen and keep the order reference.

1. **Stocked order, five lines and nine units.** Pick two Logitech mice, one mechanical keyboard, two 1 TB SSDs, three HDMI cables and one 27-inch monitor from multiple locations. Import, reserve, print the pick list, confirm picking, print the delivery note, dispatch, invoice and verify accounting transfer.
2. **Custom gaming PC, eight component lines and nine units.** Use one each of CPU, motherboard, graphics card, SSD, power supply, case and CPU cooler plus two RAM modules. Import, reserve all parts, start the build, print the parts list and scan each reserved serial during collection. Use one Work Order per serialized PC. Verify component consumption and one finished PC with its own serial linked to installed serialized parts. Confirm picking, issue the delivery note, dispatch one PC, invoice and verify accounting transfer.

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
