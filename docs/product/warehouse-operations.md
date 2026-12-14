# Receiving, stock transfers and counting

[Decision #16](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/16) defines the operating rules for one electronics warehouse. The decision covers Q1–Q56. Implementation and operator acceptance require separate evidence.

## Release scope

| Stage | Required capabilities |
|---|---|
| Before the live pilot | Phone and desktop workflows, USB and camera scanning, manual entry, serialized and ordinary receipts, put-away, quarantine, reservation-preserving transfers, blind cycle counts, mandatory recounts, independent approvals, audit history and safe retries. Use Arabic RTL and English. Document a fixed financial approval threshold at onboarding. |
| Before paid V1 | All pilot requirements plus full warehouse counts, A4 and thermal labels, multiple barcodes, packaging conversions, company-configurable thresholds, delegated approvals, quick account switching on shared devices and complete movement history and investigation tools. These additions are optional for the pilot. |
| Before German launch | German operational screens and documents. |

Defer fully offline posting, native Android and iOS apps, RFID infrastructure, robotics, AI discrepancy detection, transfers between warehouses and advanced route optimization beyond V1.

## Working on the floor

- Employees can look up stock, receive, put away, transfer, count, pick and report discrepancies on a phone. Supervisors can investigate and decide from a phone. Enforce company roles and assigned warehouse access on the server.
- Let staff switch between phone camera, USB scanner and manual input mid-task. Give immediate, distinct visual feedback with accessible text and configurable sound and vibration where supported.
- Within a company, each manufacturer, supplier or internal barcode identifies exactly one product and packaging unit. Employees can propose matches for unknown codes. An authorized catalog manager approves them before general use.
- Each ordinary scan adds the configured packaging quantity. Show the base quantity before confirmation. A carton of 20 cables adds 20 units. Serialized cartons still require each serial. Reject duplicate scans immediately without incrementing quantity.
- Print internal barcode and QR labels for products, storage locations and individual units. Include readable identifiers for manual entry.
- Require individual authentication and attribution, including on shared stations. Support quick account switching and automatic locking. Prohibit shared accounts.
- Keep unfinished drafts through connection loss. Confirm online only, revalidate on reconnect and reuse the operation reference after an uncertain submission. For an authorized retry with identical input, return the original result once posted. Reject conflicting input under the same reference.

## Receiving and put-away

- Receive the actual delivery. If eight of ten ordered SSDs arrive, record eight with their serials and leave two open on the original purchase order. Ordinary products need only a quantity. Require one unique serial per tracked unit before availability. Reject incomplete serialized submissions.
- Record unexpected products or excess units separately, physically isolate them and keep them unavailable until authorized resolution. Receive damaged items into quarantine with product, applicable serial, quantity, reason and optional photographs. Supervisors resolve these exceptions.
- Hold units with missing or unreadable serials for supervisor investigation. Never invent a manufacturer serial.
- Allow direct receipt to a final shelf or temporary receipt at a receiving location. Stock awaiting put-away remains unavailable for allocation.

## Transfers and shortages

- Confirm source, product, destination and each applicable serial by scan or manual entry. Authorized employees can move reserved stock between shelves without approval. Preserve the allocation and update picking instructions together. Block moves that would invalidate an active pick or assembly.
- If a unit is missing, flag affected orders and builds immediately, notify responsible staff and stop invalid consumption or dispatch. Suggest available replacements and require confirmation before changing reservations. Unaffected work continues.
- If six units are verified against ten recorded and eight reserved, require an authorized choice of which two allocations lose support. Backorder affected order quantities or block affected builds. Resolve reservations and post the approved correction atomically. Available quantity must never fall below zero.
- When a missing serial turns up on another shelf, link the discrepancies and verify the identity. Require supervisor confirmation of a corrective transfer that preserves history and avoids artificial gains and losses.

## Counts and holds

1. Count by product, shelf, selected locations or the whole warehouse. Hide expected quantities and serials until submission. Lock only the product and location being counted against conflicting activity. Warn after 10 minutes of inactivity, release the lock after 15, preserve the draft and revalidate before resuming.
2. Compare both quantities and identities. For expected A/B/C and observed A/B/D, flag C as missing and D as unexpected. Keep verified A and B usable subject to existing reservations. Isolate disputed units. For ordinary stock, hold the entire affected product at that location through resolution.
3. A submitted discrepancy hold survives lock expiry. Only authorized resolution releases it. Require a second blind count for every discrepancy, preferably by another employee. A supervisor may recount. In a two-person team the original employee may repeat the blind count so the owner remains independent.
4. If the counts disagree, block approval pending supervisor-led investigation and a final verified count. Preserve every count. Show expected and observed stock, serial differences, recounts, affected reservations, evidence and history to the reviewer.
5. A supervisor may reject with a reason, notify the reporter and return the case for investigation with all evidence intact. On approval, record the correction and audit together before releasing the hold.

## Authority and audit

- Anyone who reported the discrepancy or submitted count evidence is ineligible for final approval, including owners. Require an independent supervisor or authorized owner. If no eligible approver is available, keep the case pending and stock blocked. Delegation must be explicit, time-limited and justified. Never approve on timeout.
- At onboarding, set the threshold in company currency. Sum absolute discrepancy values at inventory valuation rates across the related investigation or count session. Splitting adjustments or offsetting gains against losses cannot reduce the approval requirement. Above the threshold require additional owner approval. If the owner is the only supervisor and independently eligible, one approval may satisfy both roles. Record both roles.
- Require an adjustment reason. Use receiving error, misplaced stock, damage, missing stock, unexpected stock, incorrect serial, picking error, data entry error or other. Notes are optional except for other, which requires an explanation.
- Supervisors may override operational locks with a recorded reason. No override bypasses discrepancy holds, independent approval, serial uniqueness, reservation integrity, company isolation or duplicate-posting protection.
- Under ADR-0003, ERPNext owns stock balances. Even owners cannot overwrite balances or edit or delete posted history. Use a linked reversal or corrective transaction with a reason. Block simple reversal when subsequent sale, shipment or installation depends on the receipt. Resolve downstream dependencies while preserving serial, inventory and financial history.
- Audit every confirmed movement with actor, time, product, quantity, applicable serials, source, destination, related document, approvals and reversals. Preserve reporter and approver identities. Authorized users can trace receipts, transfers, reservations, picks, adjustments, assembly consumption, dispatches and reversals chronologically by product, serial or location. Restrict financial details by permission.

See the [warehouse acceptance exercises](../pilot/runbook.md#warehouse-acceptance) for release evidence.
