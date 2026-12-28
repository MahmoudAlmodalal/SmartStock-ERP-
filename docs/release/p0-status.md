# German retail P0 implementation review · 28 December 2026

**Release decision — hold.** The local changes start at `2f6b3e6`. These notes
describe implementation and local testing. The [acceptance inventory](acceptance-report.md)
requires candidate-specific results before any promotion. No production site,
paid service or live business data was used.

## Status by specification

Every row below remains open for release acceptance. The first column after
the issue describes available behavior, including pre-existing functionality.
The last column lists the next verification or implementation work.

| Spec | Available on the local branch | Remaining work |
|---|---|---|
| SS-00 #36 | 740 scenario pointers, API and DocType inventories, explicit skips and missing evidence | Capture current P0 results on an immutable image and reconcile #7–#11 |
| SS-01 #37 | [Scoped approval checks](../security/permission-matrix.md), delegation, revocation and independent routing | Branch management UI, transactional enforcement across all exception commands |
| SS-02 #38 | [Carton identity](../modules/carton-barcodes.md) and quantity conversion for untracked pieces | Individual scans for tracked cartons, branch pricing, price conflict decisions |
| SS-03 #39 | Supplier receipts, price proposals and partial billing | Cost allocation, purchasing exceptions, native race and accounting reconciliation |
| SS-04 #40 | [Operator put-away](../modules/operator-putaway.md) for verified purchase receipts including serials and single lots | Mixed-lot receipt lines, inspection exceptions, competing operator writes and scanners |
| SS-05 #41 | [Replenishment transfers](../modules/interwarehouse.md), partial destination receipt, incident holds and independent clearance | Order-linked reservations, tracked items, multi-route selection and final loss disposition |
| SS-06 #42 | Blind counts, recounts and discrepancy holds | Independent correction with reservations, thresholds and overlapping receiving |
| SS-07 #43 | Direct orders, quotes, seller-file review and imports | Versioned changes, consent for substitutions and reconciliation after partial cancellation |
| SS-08 #44 | Staged dispatch, split shipments and carrier label recovery | Physical handoff, label cancellation and approved carrier tests |
| SS-09 #45 | Seven-check assembly inspection and rejection of reused failed evidence | Broader compatibility rules and supervised disassembly day trial |
| SS-10 #46 | Custody, approval, replacement and invoice workflows | Customer and supplier warranty exceptions, diagnosis-only handover and device acceptance |
| SS-11 #47 | Linked shipment returns, inspection and credit history | Price-difference exchanges, refund after shift close and post-export correction |
| SS-12 #48 | Customer and supplier payments, outstanding balances, financial previews | Advance settlement, refund authorization and independent historical cutoffs |
| SS-13 #49 | [Register collection](pos-register.md) for invoiced orders, split tender, payment recheck and independent cash and terminal variance decisions | Walk-in item basket, discounts, suspension, voids, refunds, uncertain terminal investigation and fiscal receipts |
| SS-14 #50 | [Local synthetic fiscal provider and XML preflight](../market-readiness/FISCAL_REHEARSAL.md), existing DATEV export | Approved TSE and DSFinV-K, actual DATEV test import, schema validation, issuance, transport and specialist acceptance |
| SS-15 #51 | [CSV, XLSX and PDF stock reports](stock-documents.md) with transfer buffer totals | Historical stock, freight, profitability and ledger tie-out |
| SS-16 #52 | Portal grants and [post-commit dispatch notifications](monitoring.md) with consent recheck | Recipient-level preferences across events, delivery escalation, marketplace and carrier tests |
| SS-17 #53 | Localized operator controls and layout probes | Review all 721 states and 141 historical overflow records, keyboard, assistive technology, cameras and physical printers |
| SS-18 #54 | [Recovery policy and isolated checkpoint tools](../security/recovery-policy.md), permission registry and manual CI profiles | Rollout, independent off-host restore and alert delivery, access matrix, MFA, rollback and [target load](../market-readiness/PERFORMANCE_REPORT.md) |
| SS-19 #55 | [Operator-managed subscription](../market-readiness/MANAGED_SUBSCRIPTIONS.md) with active warehouse checks on Desk and API | Competing last-slot requests, expiry rehearsal and support acceptance in both modes |
| SS-20 #56 | Whole-export and opening voucher validation, including per-warehouse inventory accounts | Tracked opening balances and open documents, all 30 integrated journeys, review of original evidence and separate signed decisions |

## Deployment and verification

1. Build from a clean reviewed checkout. Record the full SHA and manifest
   digest. Use the same immutable image for hosted and customer-installed tests.
2. On a fresh disposable site run the normal site migration before enabling
   new features. The schema adds two optional carton fields and the five
   SmartStock DocTypes POS Event, POS Review, Putaway, Transfer and Transfer Event.
   Configure only synthetic users, dedicated holds and empty transfer buffers.
3. Run the standard workflow and isolated [manual CI profiles](acceptance-report.md#manual-ci-profiles).
   Exercise failure recovery with no outbound deliveries. Validate the
   two-branch day against ERPNext, including permissions and exact postings.
4. For rollback, pause writes and outbound work, retain the journal and
   restore the pre-upgrade recovery set to an isolated target with its original
   application image. Verify pending events, attachments, stock, payments,
   transfer buffers and register journals before switching traffic.
5. Require independent review of Finance, provider, hardware and
   [commercial evidence](../pilot/runbook.md). Review distribution obligations
   for installed delivery. Record the explicit owner decision separately.

The local ERPNext run used the development source mounted read-only in a
disposable stack. Local restore verified a small synthetic site in 150 seconds.
It did not measure the 15-minute off-host recovery point or demonstrate the
two-hour recovery time at representative scale. A passing test of the fiscal
simulator or a locally generated report cannot authorize customer writes.
