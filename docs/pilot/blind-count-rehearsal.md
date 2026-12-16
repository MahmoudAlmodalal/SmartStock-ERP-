# Blind count rehearsal

**Status: engineering rehearsal only.** Keep customer write access closed. This walkthrough records what the test site proves and what the pilot still needs. Use the [warehouse decision](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/16#issuecomment-7673361324) and [pilot acceptance record](acceptance-evidence.md) for operator and release decisions.

## Set up the exercise

Use a disposable ERPNext site with synthetic stock: two shelves, one shared SKU counted in pieces, one counter, and one independent supervisor. Check that both people have the intended warehouse assignment. Give each person an individual account. Start with an existing reservation on the shelf being counted and enough stock on the other shelf for a small new order. These checks apply to ordinary, whole-unit stock. Serial observation is a separate capability; the rehearsal does not yet enforce holds on individual serials.

For fixture engineering, the blind-count profile and each supported movement guard require explicit company-level opt-in. The legacy direct adjustment can be refused separately for a supervised-count company. Do not enable these switches for a live company: the rehearsal still lacks approval, correction and release. Its counter and read-only reviewer screens are for the isolated development flow.

## Run the cases

| Case | Expected result and evidence to retain |
|---|---|
| Start a count | Record the opaque baseline ID, shelf and SKU. The counter sees no expected quantity. The private baseline detects a shelf movement even when a later correction restores the same quantity. |
| Leave the count idle | At 10 minutes show an idle warning. At 15 minutes the unfinished count lease expires. Reading status does not renew it. Resume only after checking the baseline again. |
| Submit a discrepancy | Record the first count and its operation reference. Do not open a separate count for the same shelf and SKU. The dispute stays open after the working lease expires. A new supervisor-linked baseline can recover an investigation if stock moved, with the old evidence retained. Even if the first replacement count matches the new ledger, perform a fresh blind recount and keep the original case pending independent resolution. |
| Recount with two people | The worker may do the mandatory blind recount again. A supervisor who did not take part can review after both counts. If the supervisor did a count or recount, that supervisor cannot give independent approval. If nobody is eligible, leave the case pending. |
| Leave and return to the reviewer tab | Hide the previous count and reservation figures. Returning does not fetch figures automatically. Have the supervisor reopen the same shelf and SKU; check that the screen shows current evidence or explains why it is unavailable. This read must not post stock or release a hold. |
| Resolve conflicting observations | If the two counts differ, record a final physically verified count with an opaque investigation reference. Its verifier cannot independently review it. Record the IDs of all three attempts and do not replace any attempt. |
| Try a stock action on the disputed shelf | For enabled rehearsal routes only, verify that a new movement on the disputed shelf and SKU is refused without a partial voucher. Verify that an exact acknowledgement retry for an existing receipt does not post again. |
| Keep unaffected work moving | Confirm that a pick from another shelf stages only that selection, while the existing reservation on the disputed shelf remains intact. A new sale or build uses the alternate shelf when it can meet the full requirement; a count-related block does not create a partial reservation. |

## Verified engineering evidence

| Area | Isolated ERPNext result |
|---|---|
| Blind capture, review and audit trail | [Start baseline](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49222363575), [blind count and recount](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49223647848), [independent review](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49224851794), and [final count evidence](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49226340505). No correction was posted. |
| Unresolved dispute and expiry | [Parallel count block](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49228007890), [linked recapture after stock movement](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49229721528), and [10/15-minute lease](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49231202721). |
| Incoming stock | [Direct receiving](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49233089914) and [supplier receiving](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49234783850). A protected line blocks the entire supplier delivery before any stock posting; a different shelf still works. |
| Supplier returns | [Blocked supplier return](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49240433957) left the original invoice and stock untouched. Once only the temporary lease expired, the eligible return created one stock issue and one linked credit. An unresolved discrepancy still blocked it. |
| Existing and new reservations | [Sales picking](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49236395283), [sales allocation](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49237963515), and [assembly allocation and picking](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49239116356). The assembly run completed 272 Frappe tests, 166 browser checks and second-site restore. The blind-count assertions are native fixture checks, not operator acceptance in the SmartStock UI. |

The scope preview is read-only and shows labels only. Starting or resuming is explicit. [Mobile count recovery](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49257216774) and [handoff between separate authorized accounts](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49272181309) passed on the disposable fixtures without changing inventory. [Reviewer evidence access](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49273671584) passed the native scope, independence and stale-evidence tests. None of these runs is operator sign-off.

The internal zero-adjustment rehearsal is separately opted in and has no browser action or public endpoint for recording a decision. It records an independent decision only if both fresh observations match the current expected stock. The eligible reviewer’s read-only view shows a status only for that exact current evidence while the rehearsal flag is enabled. It exposes no decision identity, participant details or historical quantities and does not post a stock correction, release the case, or replace Finance approval.

A separate default-off reservation-context rehearsal lets an eligible reviewer see the native reserved quantity on the exact SKU and shelf. It shows the potential uncovered units only when paired counts agree or a final verified observation is recorded. Disagreeing counts without final evidence do not produce a shortfall estimate. No reservation identities are exposed, and no stock or allocation is changed.

The [isolated ERPNext run on `32467e9`](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49296101137) verified that an authorized reviewer can see only the current recorded rehearsal and that an actual native reservation of four units against a verified count of two shows two uncovered units without moving stock. All 319 server tests, 180 real-browser checks and second-site restore passed. The browser suite in that run verified the existing paired-evidence screen with the extra context disabled. This is not operator or Finance acceptance.

[The reviewer tab lifecycle check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49728321517) simulated leaving and returning to the browser page on a disposable site. It verified that figures were cleared, then reopened the same scope with one new ERPNext read and checked that inventory had not changed. The run passed 207 real-browser checks and restored the backup on a second site. This does not establish readiness to approve or release a real count.

## Before a live pilot

- Rehearse the SmartStock count, recount and reviewer screens with the actual operator roles and warehouse assignments. Confirm a new employee can complete the exercises without help, including manual entry.
- Verify an ordinary SKU hold across every enabled stock mutation. Test serialized identities separately, including missing and unexpected serials, without blocking verified units unnecessarily. Native ERPNext or unguarded warehouse operations must have an explicit, tested policy before enabling them.
- Record the real approval threshold and roles with Finance. Validate that resolution records the independent decision, stock correction and audit together and only then releases the hold. Refuse stale corrections, unauthorized approval and direct posting for companies using supervised counts.
- Capture the exact candidate, stock and reservation records before and after, actor roles, voucher IDs or proof of no voucher, count and release decision, and rollback evidence. Do not put customer documents, barcodes linked to customer assets or real warehouse exports in the repository. Operator and Finance acceptance are pending.
