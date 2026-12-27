# Warehouse pilot runbook (draft)

The buying criteria are agreed. Live results and sign-off are pending. Use the [offline assessment](assessment.md) to rehearse and record measurements. [Plan 14](../plans/14-release-and-warehouse-pilot.md) · [Migration strategy](../migration/strategy.md) · [Deployment guide](../deployment/guide.md)

## Buying criteria

The [first warehouse decision](../product/requirements.md#first-paid-offer) sets the hypotheses to test in [#23](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/23). Measure two weeks of existing operations and four weeks using SmartStock. Follow the [accepted matching and coverage protocol](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/30#issuecomment-7692186399). Record at least 50 stocked orders and five builds at baseline, then at least 100 matched stocked orders and ten builds with SmartStock. Extend observation if evidence is insufficient, especially for rare errors or comparable counts. The two examples below verify workflows only.

| Measure | Comparison | Required for purchase | Target |
|---|---|---|---|
| Physical picking | Median time from starting collection to staging the last item or part. Report stocked and build picks separately. Exclude list preparation and assembly. | At least 30% faster in both workflows | 30% each |
| Picking errors | Confirmed lines requiring correction per 100 confirmed lines, counting each affected line once | No increase in either workflow | 50% reduction each |
| Inventory variance | Sum absolute recorded versus counted differences per SKU and location multiplied by fixed approved rates. Match count scope and frequency. | No increase | 40% reduction |

Relative reduction = (baseline − pilot) / baseline. For zero baseline errors or variance require zero and report actual values. Resolve missing or invalid timing evidence before deciding.

- Require no unresolved stock corruption, duplicate deductions or unexplained movements. Finance must verify transfer without duplicates or manual re-entry.
- With clean data, configure products, locations, opening quantities and employee accounts within one business day. Verify balances before go-live. After at most two hours of training a new employee must complete three consecutive representative picks independently without errors.
- Use [Starter terms](../product/subscription-packaging.md#starter-price-test) including extra seats. Document labor savings and avoided error costs without double counting. Require monthly savings ≥3× monthly subscription. Recover onboarding and required hardware within six months from savings after subscription costs. Include actual waivers, credits, hardware and all subscription payments in first-year ROI.
- Record the owner's purchase or rejection and reasons. Use the lower unrounded speed improvement. Only a result of at least 25% but below 30% with all other gates passed permits one two-week corrective extension. Record actions and reassess against the original criteria. Below 25%, reject and reassess the approach.
- Commercial success requires a completed pilot, a paid subscription and 30 days of continued use after conversion. The pilot fee alone is insufficient. Record refusal even after operational success as commercial failure and document why.

| Owner decision and date | Evidence or rejection reason | Corrective actions and retest | Subscription payment and credit | Day 30 usage |
|---|---|---|---|---|
| | | | | |

Start with the [verified fixture results and offline file checks](acceptance-evidence.md#recent-verified-development-builds). Use a copy of the [pilot acceptance record](acceptance-evidence.md#run-record) to record the actual candidate, inputs and sign-offs. The fixture build is not yet approved for the pilot.

## Warehouse acceptance

Apply [issue #15](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/15) before live pilot and paid release. P0 findings, missing critical evidence or unresolved stock integrity failures block both. Only the pilot permits approved, documented P1 workarounds. Separate ERPNext capabilities, SmartStock screens, integrated tests and real operator demonstrations. Record fresh evidence for each scenario, including stock before and after, operation reference and audit result.

| Exercise | Required outcome | Integration evidence | Operator evidence |
|---|---|---|---|
| Receive ten serialized SSDs | Exactly ten unique serials and ten units | | |
| Scan the same serial twice | Immediate error and no extra unit | | |
| Move a reserved GPU between shelves | Allocation survives and pick instructions change | | |
| Count A/B/D against A/B/C | C missing, D unexpected, verified A/B unaffected | | |
| Pick the same stock during a count | Conflicting pick blocked, unrelated work continues | | |
| Disconnect after confirmation and retry | One posting and the original result | | |
| Attempt approval as reporter or recount participant | Denied, hold retained | | |
| Approve a verified correction independently | Reason, actors, counts and ledger change traceable | | |
| Receive damaged stock | Quarantined and unavailable for allocation | | |
| Reverse an incorrect transfer | Linked correction preserves the original movement | | |

After at most two hours of training, a new employee must independently complete three consecutive error-free attempts per routine workflow, including receiving, transfers, counting and picking. Include at least one manual-entry exercise without a scanner. Record training time, attempts, errors and input methods in the [operator practice record](operator-practice-record.md). A passing picking check in the buyer calculator does not substitute for review of all four workflows.

Before running these exercises, record the fixed pilot threshold in company currency, independent approvers and assigned warehouse access. Check the [warehouse operating rules](../product/warehouse-operations.md) for release-specific requirements.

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

## Record the operational switch once

For observed results with derived savings, Warehouse and Finance confirm the same actual warehouse switch before using the [offline assessment](assessment.md#collect-observations). Put its date, time and warehouse UTC offset in the private run record. Keep the signed evidence with the approved inputs, not in this repository or a public issue.

| Check | Who verifies | Record privately |
|---|---|---|
| The last baseline job preceded the operational switch; the first SmartStock job was at or after it | Warehouse lead | Switch record and two anonymized observations |
| Finance froze the three complete warehouse-local calendar months before that same switch | Finance reviewer | Source register, exact three months and approved rates |
| If the ordinary history window was replaced, Finance and the buyer agreed before reviewing results | Finance reviewer and buyer | Approved alternative and independently verified aggregate savings |
| Corrective retest start and subscription conversion, if applicable, remain separate | Warehouse lead and Finance reviewer | Each event's own evidence and verification |

A gap before the first logged job does not move the switch. If Warehouse and Finance disagree, leave derived savings pending and reconcile the underlying records; do not change a date just to make the assessment pass. Resolving the date does not authorize live writes or commercial release.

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

## Enter a manufacturing work-order quantity on an Arabic keyboard

Select the bill of materials and planned start in the site's time zone. Enter a whole quantity such as **١**, or **1**; zero, fractions and thousands separators are not accepted. Check the quantity and date before choosing **Release work order**. If the release reply is missing, choose **Retry this work order**. If a work-order number is already shown but the plan did not load, use **Reload the plan** instead of releasing again.

## Manufacturing plan after a confirmed release

If a work-order number appears but the plan does not load, keep the same company, sign-in and browser tab. Note that number. Choose **Reload the plan** to read the saved period and reopen that order. Do not choose **Release work order** again.

If you already refreshed the page in that tab, look for the same work-order number and then choose **Reload the plan**. Refreshing the page does not release anything. If you see **Retry this work order** instead of a confirmed number, the previous result is still uncertain in that tab. Use that button to reuse the original reference; do not start a new release or change the saved request.

During a disposable-site exercise, interrupt the first planning read after ERPNext confirms the release. Reload the same tab and verify that the reference and dates are unchanged, the new release button is unavailable, and no planning read is sent until you choose **Reload the plan**. Then verify that the same work order is visible and remains unstarted with zero units produced.

The [isolated ERPNext browser exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50440907327) verified same-tab reload, one explicit planning read and no second release. It also checked that a failed read for a different period leaves the last verified period visible.

## Review manufacturing station capacity

Open **Reports** and apply the manufacturing dates you want to review. For each workstation and site day, SmartStock shows the scheduled minutes and the capacity recorded in ERPNext. A warning distinguishes a day that exceeds the recorded capacity from a day with scheduled work but no recorded capacity. A day at capacity is not over capacity.

To find a work order, filter the displayed period by work-order number or SKU. The filter changes only the list below the workstation figures. Apply a new period if you need to search a different date range.

Check the workstation hours, capacity and scheduled operations in ERPNext before deciding what to move. A warning does not change the schedule, reserve materials or release another work order. Do not treat the warning as proof that a specific operator is available.

The [isolated ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50445451390) recorded 90 of 60 minutes, 30 of zero minutes, and 60 of 60 minutes on three stations. Only the first two produced warnings. The browser did not issue another work order.

## Recover an unconfirmed customer return receipt

Use the same signed-in company and browser tab. If the receipt response is lost or you see a temporary server error, keep the tab open and choose **Retry this return receipt**, even after refreshing the page. Do not start another return or change the serials, lots or quantities. The retry keeps the original reference and selection. Record the exact quarantine voucher shown under **Return received into quarantine** and compare it with the shipment's return history.

In rehearsal, interrupt the receipt response on a disposable site, reload the tab, and check that inspection remains unavailable until the receipt is recovered. After retry, verify one quarantine receipt, the original tracked identifiers where applicable, and no restock, scrap or credit at this step. Receiving into quarantine does not approve an inspection. The [disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49810034789) recovered the original quarantine voucher after reload without posting another receipt. If the receipt remains unconfirmed or the tab is gone, have the lead reconcile the original shipment's return history before another receipt is attempted.

## Keep the acknowledged supplier draft in view

After creating a supplier draft, wait for the saved confirmation and use the existing row. A delayed earlier list cannot undo that acknowledgement. If refreshing the list fails, use the list retry rather than creating the same draft again.

## Enter parcel measurements on an Arabic keyboard

On the shipment's quote form, enter the measured weight in kilograms and the three dimensions in centimetres. `١٫٥` means 1.5 kg. Use up to three decimal places and no thousands grouping; an invalid value stops the entire quote request. Review the exact weight, dimensions and quoted service. Requesting a quote does not buy a label.

## Preview received supplier units on an Arabic keyboard

On the correct supplier order, open the preview for selected received lines. Choose the original receipt row and enter the number of units to review. For example, `١` previews one unit at the original receipt rate. An empty, zero, fractional, or over-remaining quantity cannot produce a selected-line preview. Check the SKU, quantity, original rate and subtotal shown. The preview does not post a supplier invoice, make a payment, or change inventory.

## Check a recent stock movement from Home

In **Home**, check **Recent stock movements** for the SKU, warehouse, shelf, unit and signed quantity. A plus means stock was added at that shelf; a minus means it was removed. The cards are a short list, not your full movement history. For older entries, use **Stock** and open the movement history.

If the warehouse and shelf are shown as a link, use it to open that exact shelf in the current company. This reads the shelf as it is now, not its historical balance when the movement posted. Two warehouses can both have an A-01, so check the warehouse name as well as the code. While the list is loading, wait for the read to finish. An empty result means that no movements were returned for the current company and assigned warehouses. A failed read is not an empty result. Use **Refresh latest movements** to check for new entries, or **Retry** if the last read failed. Both reload only the movements you can see; the other Dashboard figures stay as they are.

The [isolated ERPNext shelf exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50453669795) followed the assigned receiver's posted movement to the exact shelf without changing the receiver's permissions.

## Recover a warehouse shelf read on a phone or keyboard

Open **Warehouse**, choose the expected warehouse or linked shelf, and enter the scan or search text. If the read fails, the shelf quantities disappear. An unreadable or incomplete quantity is not zero stock. Select **Retry** to read the same search and page again. After the read succeeds, confirm the warehouse, shelf code and displayed quantity before picking or counting. If access is denied or the session expired, resolve access rather than trying to guess a quantity.

If the result spans multiple pages, use **Previous** or **Next** above or below the list. After a page read, keyboard focus returns to **Shelf results** unless you moved to a different control meanwhile. If a page is no longer available, confirm the displayed shelves; the screen reads the last remaining page of the same search. This is a stock lookup only and does not post a movement. See the [ERPNext warehouse exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50584264791) for the exact synthetic checks; operator sign-off remains separate.

## Enter a direct stock count on an Arabic keyboard

Only use the direct entry where company policy permits it. Select the exact SKU and shelf, then type the physically observed whole number from 0 to 1,000,000. `٤٩٩` means 499; an explicit `٠` means zero stock observed. A blank field, fraction, thousands separator, or above-limit number cannot be submitted. If a reply is interrupted, retry the existing count rather than creating another. The supervised blind-count and recount requirements do not change.

## Check a pending split shipment without sending another dispatch

If a split shipment was submitted but you did not receive a confirmation, or saw a temporary server error, reopen **Orders** in the same tab and choose **Check shipment status** on the pending notice. Compare the returned delivery note to the physical shipment. The check only reads the saved reference for that order; it does not send a dispatch or move stock. If the order list is temporarily unavailable, you can still check the saved shipment. Refresh the list separately before taking another order action.

If the shipment is still unconfirmed or the check fails, keep the reference. That result does not establish that the first dispatch failed. Check again, or use **Retry shipment** to send the original reference and quantities. Do not discard the reference and start a new dispatch just because a response is missing.

## Reopen return items for the correct shipment

In **Orders**, open **Select items to return** on the shipment that delivered the goods. For an order sent in installments, compare the delivery note on the form with the original delivery note. The other shipment may contain the same SKU. If you switch shipments, enter the quantities or select the labels again on the new form; a selection does not carry across shipments.

If items cannot be read and you have not pressed **Receive return into quarantine**, reopen **Select items to return** on that same shipment. A failed read does not mean zero returnable units. Leave the physical items on hold until you can match the delivery note, quantities and, where required, serials or lot labels. Reopening the selection is a read only; it does not create a receipt, credit or stock movement.

If the shipment has not been invoiced and only part of it has come back, the current selected-item flow is not ready for this case. Keep the returned items segregated and use the [warehouse and Finance review gate](v1-entry-checklist.md#one-of-two-serialized-units-returned-before-billing). Do not record the whole shipment as returned or issue an invoice just to open the selector.

If you already pressed **Receive return into quarantine** and did not get a response, follow [receipt recovery](#recover-an-unconfirmed-customer-return-receipt) instead. If quarantine receipt was acknowledged and the inspection reply was lost, use the [inspection status check](#unconfirmed-inspection-after-quarantine-receipt). Neither is a reason to create a second receipt. The [synthetic return evidence](acceptance-evidence.md#return-item-lookup-and-shipment-switch) covers the software checks, not live sign-off.

## Enter selected return quantities on an Arabic keyboard

In the return selection, enter a whole number such as **١**, or **1**, for the units you have received back. For batch-tracked products, enter the amount from each actual batch. For serialized products, select the exact serial labels instead. Quantities cannot exceed the returnable amount or the amount in the selected batch. An invalid line blocks the whole request. The receipt places units in quarantine for inspection; it does not release them into saleable stock.

## Unconfirmed inspection after quarantine receipt

This is not a retry of the receipt into quarantine. Check inspection status for the exact return. If a disposition is recorded, compare the quarantine voucher and any stock or credit voucher before moving the goods. If the return still appears quarantined or the outcome cannot be confirmed, keep the goods on hold. Do not restock, scrap, or approve it again from that result alone.

Record the company, order or shipment, quarantine voucher, last confirmed state and time. The warehouse or Operations lead reconciles the physical hold with return history and the inspection audit. If an invoice was issued, Finance checks for a linked credit. Keep the hold until the lead has verified the outcome and given the next authorized action.

On a disposable site, rehearse both failure points separately: interrupt the approval before it reaches ERPNext, and lose the reply after a recorded approval. For the first, the exact return must still be quarantined after an explicit status check; compare before and after and verify no stock entry, credit or inspection audit was added. For the second, show the already recorded disposition and original references. Neither status check may submit an approval. The [disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49829048076) covers both failure points using synthetic data.

## Preview a seller import after a missing save response

In the same browser tab, reselect the original seller, marketplace and file if you refreshed the Orders view. **Preview** checks that exact input without saving. If all orders are already present with identical details, the file is cleared from the form; the result does not say which attempt created them. Record the matching references if the lead needs to reconcile the import.

If any order is still missing, changed or in review, the original draft stays visible and saving remains paused. Keep the original source in its approved location and have the Operations lead reconcile the order references before any retry. When eligible order references are missing, the preview shows up to 25 of them and states the total. Rows already in review are listed separately. The [synthetic ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49844578262) showed that the list includes the missing reference but not the identical order already recorded. A preview is not evidence that the earlier request failed. The tab stores only a matching fingerprint; it does not store the original file. If you close the tab or cannot recover the original file, ask the Operations lead to reconcile before attempting another save. The [same-tab ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49851232866) rejected a different file without sending it and previewed the original without repeating the save.

## If a different device label appears during assembly inspection

Stop before saving the open checklist. Verify the physical device label and its work order. If the recorded label is for the device at the bench, choose **Start a blank check for the recorded label** and perform the checks again. Do not copy check results across devices. If the labels do not agree, have the warehouse lead reconcile the work order before proceeding.

This is not a shipment release. A passing checklist does not replace the separate verification of the device serial for dispatch. If a previous save was not acknowledged, reconcile that exact inspection instead of starting a substitute check.

## Retry an interrupted search in the customer portal

If the portal cannot load orders and repairs for a search, neither partial list is presented as a result. To retry, leave the same customer account and search text selected and choose **Retry**. To use a different account or term, submit a new search. Retry only reads records; it does not submit a return, resend a document or change an order or repair.

This is separate from **Check return status**, which you should use if the result of submitting a return is uncertain. If the portal refuses access or asks you to sign in, verify the account or session instead of repeating the search.

If a later page of repair results is empty, use **Previous** in the repair panel. It returns to the preceding repairs page for the same account and search without reloading the orders panel. An empty orders page is not an instruction to import a seller file.

## Check the reporting period after a read failure

After a temporary report error, the summary still shows the last loaded period. Read its displayed dates before using the figures. When the connection recovers, apply the intended period again. A report read does not post inventory or accounting entries.

When the report says access is refused or the session expired, the summary, comparison and ageing download are hidden. Sign in again if the session expired, or ask the authorized administrator to verify your reporting access. Reopen Reports and load the intended period before relying on any figures.

## Enter a shared receiving quantity on an Arabic keyboard

Enter the quantity in whole units, using either Arabic keypad digits, such as **٢**, or **2**. Zero, fractions and grouping separators are not accepted in this form. For a serialized item, scan the same number of distinct labels as the quantity. Saving a line creates or updates a draft only; stock changes only when an authorized operator confirms it.

## Enter a direct receiving quantity on an Arabic keyboard

For a direct shelf receipt, enter a positive whole quantity with Arabic keypad digits such as **٣**, or **3**. Do not use a leading zero, a fraction or grouping separators. For a serialized item, enter one distinct label per unit. Check the shelf, SKU and quantity in **Review**. Unlike saving a Shared Receiving draft, **Confirm** posts the stock movement. If the reply is lost and a pending receipt appears, retry the saved reference rather than starting another receipt.

## Recover a balance read while preparing a direct receipt

**Receiving** waits for its own stock balances. It does not reuse a previous filtered Stock search. If the current read is unavailable, do not infer that a missing balance is zero. If a temporary balance warning appears while the verified product and shelf fields are still available, your entered product, shelf and quantity remain in the form. Use **Retry** beside the balances to read them again without posting a movement or starting a new receipt. The [isolated ERPNext notice check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50589393825) confirmed that the warning appears beside the unavailable balances.

If the app asks you to sign in or denies access, resolve your session or warehouse assignment instead of retrying. If you already chose **Confirm** and did not receive a result, use the pending receipt's original reference; retrying the balance read does not resolve an uncertain posting. See the [temporary-outage fixture](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50588086939) for the read-only retry and retained inputs.

## Enter a replenishment rule on an Arabic keyboard

In **Stock replenishment**, select the supplier and exact SKU. Use whole numbers for minimum stock, target stock and supplier lead days, such as **١١**, **٢٣** and **٤**. Zero is allowed for the minimum or lead time, but the stock target must be higher than the minimum. **Save** records the rule; it does not place a supplier order. Review the suggested quantity before choosing **Draft order**.

## Enter supplier order and partial receipt quantities on an Arabic keyboard

Use whole quantities such as **٤**, or **4**, when saving a supplier order draft. Agree and enter prices separately; the quantity keypad does not change the rate or currency. When receiving part of the order, enter only the units physically received on each line, up to the remaining quantity. Leave untouched lines blank or enter **٠**. If a receipt reply is lost and the screen shows its saved reference, retry that receipt rather than recording another delivery.

## Retry the first read of a shared delivery

When Shared Receiving cannot load the selected delivery, the line editor, scanner and confirmation controls stay closed. Use **Retry** to read the same delivery in the selected warehouse. Retry does not save any lines, confirm stock or create a delivery voucher. Wait for the delivery lines to appear before editing.

If access is refused, check the active company and warehouse assignment with the authorized supervisor. Do not open a new delivery as a substitute for checking the intended one. This covers opening the panel, not reconciling an earlier confirmation with an uncertain result.

## Reload a shared delivery after the line was saved

If SmartStock says a line change was saved but the list cannot be refreshed, do not add or hand over the line again. Select **Retry** to load the same delivery. Editing and confirmation stay disabled until the verified list contains the saved line and its acknowledged revision or a newer one. A successful read with an older or empty list is not a reason to resend. [ERPNext fixture evidence](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50594312235) verifies that an empty reply cannot unlock the editor before the saved line appears. Check the saved line and its current assignee before continuing.

This message confirms a draft-line change, not a stock posting. If the save itself was not acknowledged, or a stock confirmation is uncertain, stop and reconcile the delivery with the authorized supervisor before sending anything again.

## Check a shared receipt after stock confirmation

If Shared Receiving says **Stock confirmation was acknowledged**, keep that delivery open and select **Retry**. Retry only checks the posted lines in that delivery. It does not confirm stock again, even if the previous list still showed a line as unposted. Wait for the notice to clear, then check the posted status, SKU, shelf and quantity. The **Receipt reference** appears next to the posted line. Use that reference to identify the stock movement when checking the receipt with your supervisor.

If SmartStock could not verify the confirmation, keep the original delivery open and use **Retry**. Retry only reads the recorded result; it does not confirm the uncertain line or the next line. A list that still shows the line unposted does not prove that the earlier request failed. Do not recreate the line or confirm it in another tab.

If the result remains unclear, give the authorized supervisor this delivery ID and the **Pending operation reference** from the notice. The pending operation reference identifies the attempt; it is not the **Receipt reference** and does not prove a stock movement exists. Keep the original delivery and let the supervisor reconcile it with the stock movements before anyone confirms again. When the receipt appears and the notice clears, review the next unposted line separately before choosing whether to confirm it.

## Match a reported receipt as the receiving supervisor

Use your own assigned supervisor account. Open the same company, warehouse and **Delivery ID** the employee reported. In Shared Receiving, open **Check a reported receipt**, paste the employee's **Pending operation reference**, and choose **Check reference**. This checks the selected delivery without posting stock.

The **Receipt reference** identifies the recorded movement, not the employee's original operation. Check the listed SKU, shelf and quantity. If the check cannot match a receipt, hold the original line for reconciliation. If a later read no longer agrees with a checked result, SmartStock clears the receipt reference. Use **Check reference** with the same operation reference again. An unresolved result is not approval to confirm again, and an identical-looking line is not a substitute for the one reported.

On the disposable practice site, use two draft lines with the same SKU, shelf and quantity. After the fixture withholds the first confirmation reply, have the worker give the original operation reference to a different assigned supervisor. Confirm that the supervisor finds the single recorded movement and leaves the other line unposted. Record redacted evidence and the candidate version separately from live pilot sign-off.

## Reopen a shared receiving line that changed during editing

If the line changes while you are editing, SmartStock keeps your unsent values visible but blocks the save. Cancel the older edit and reopen the current line if it is still assigned to you. Compare with the physical receipt before re-entering any differences. If another employee now owns the line or it is already posted, do not recreate it as a replacement. See the [isolated newer-revision check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50592952750) for the verified fixture behavior.

## Check queued receiving drafts after reconnecting

Keep the same company, warehouse, and delivery open when the connection returns. SmartStock sends queued receiving scans as drafts; it does not confirm stock. If the list still needs checking after the draft saves are acknowledged, choose **Retry** in the saved-line notice. This retry only reads the delivery. It keeps confirmation closed until the list shows each acknowledged line with the original reference. A list that shows one of two expected drafts is not a reason to add another line.

If a scan is still listed in **Queued scans**, it has not finished syncing in this browser. Check that entry separately rather than creating a replacement. After every saved line appears, compare the quantities and shelves with the physical delivery before intentionally confirming stock.

## Enter a collected quantity on an Arabic keyboard

In the order's pick list, enter the quantity actually collected from each shelf. When a line asks for a quantity instead of serial labels, Arabic keypad digits such as **٣**, or **3**, both mean three units. Use **٠** or **0** for a line you did not collect. At least one line must have a positive quantity and no line can exceed its reservation. Do not round a fraction. Scan serial labels as usual for tracked lines. **Confirm collected** records the pick; it is not shipment dispatch.

## Enter split-shipment quantities on an Arabic keyboard

Choose **Select shipment quantities** and enter whole units such as **١**, or **1**, for the items in this parcel. Enter **٠** for a line you intend to leave out. A blank, fractional, or above-maximum line blocks dispatch of the entire selection. Review the quantities before choosing **Dispatch**. If a saved shipment reference is pending after a lost reply, retry that shipment before starting the remainder.

## Recheck assigned pick shelves on the fixture phone

The assigned-pick preview is a read-only exercise on the disposable fixture. After leaving and returning to the screen, wait for SmartStock to finish checking the current pick shelves. Do not use a shelf you saw before leaving the screen. Continue the exercise only when the refreshed list appears.

If the read fails, use **Show assigned pick** to check the same code again. If the code is no longer available, ask the fixture supervisor for a current code instead of relying on the earlier list. This preview does not record a pick, move stock, or authorize dispatch.

## Recover a workspace draft after a failed read

Use **Reload saved draft** in the same company and form. If the form is unchanged, SmartStock restores the saved draft. If there is no saved draft, autosave can resume for the current form.

If you already entered values and another draft exists, SmartStock keeps the current form visible without replacing the saved draft. The current edits are not safely stored: keep the tab open and record the values you still need in an approved workspace before reloading the page and comparing the two versions. Restoring or autosaving a workspace draft does not submit a quote, create a product or order, enter a repair, or post a finance transaction.

## Reload company settings before editing

If the first company-profile read fails, the settings form stays closed. Select **Retry** to read the same company's current settings. This does not change the company profile, dispatch preference or order-line limit. If access is refused, verify the company and your access instead of using values from another profile.

## Save company profile settings together

In **Members**, review the company details, dispatch notification setting and order-line limit before choosing **Save profile**. This saves the settings together after validation. A rejected value leaves the previous settings in place. Saving the dispatch preference does not send a dispatch notification.

## Check company settings after a lost save reply

If the save reply is interrupted, keep the tab open and select **Check saved settings**. This reads the same company without sending the settings again. If the recorded values match, no further save is needed. If they differ, review the retained edits before deliberately saving again. The screen does not assume that a missing reply meant the save failed.

## Review company settings changed in another tab

If company settings changed after your form was loaded, SmartStock refuses the older save without replacing the recorded settings. Your draft remains visible. Copy any edits you still need, then choose **Discard edits and load saved settings** to read the current values. Re-enter only the intended changes before saving. Loading the saved settings does not write them again.

## Set the order-line limit on an Arabic keyboard

In the company profile, enter the number of units allowed per imported order line, such as **٥٠٠**, or **500**. **٠** or **0** explicitly means no limit. Enter a whole number up to 100,000, without a decimal or grouping separator. An invalid or blank limit blocks saving the company profile instead of quietly removing the limit. Imported lines over the saved limit go to review.

## Refresh the member list after an interrupted read

If the member list fails to refresh, membership and invitation controls stay disabled. Use **Retry** to reload both lists. Retry does not send the last change again. Check the member's current role, receiving permission or active status before deciding whether another change is needed.

If the list cannot be reloaded or access is refused, stop making membership changes. Ask the company Owner or the authorized administrator to verify the active company and the recorded state. Do not remove or re-invite a user based on rows that may be out of date.

## Open the right order when references repeat

On the Dashboard or in Notifications, compare the seller account and marketplace before opening an order. A link opens the specific order within the active company, not a search for all orders with that reference. Reloading keeps the order selected. Choose **View all orders** to return to the list.

If the linked order is unavailable, verify the active company and ask Operations to reconcile the seller, marketplace and reference before acting. Do not use a similarly named order as a substitute. Opening the link does not confirm an order or reserve stock.

## Check an order confirmation after a missing reply

If the confirmation reply is missing or a temporary server error appears, open Orders in the same tab and choose **Check confirmation status** for the affected order. Refreshing the tab keeps the order reference to check, not a confirmation request. This check reads the recorded order without reserving inventory again. Use the pick list only after the check returns the matching sales order. A shortage is not a reservation, and an imported order without a sales order is not permission to confirm again.

If there is no matching sales order, keep the order on hold. Give Operations the company, seller order reference, last recorded status and time. If the tab was closed, follow the same reconciliation step before opening a new confirmation.

On a disposable site, rehearse both interruption points with synthetic orders. After losing the reply to a recorded confirmation, refresh the tab, read the original sales order and verify exactly one reserved unit. After an interruption before submission, refresh and check the exact order: it must stay on hold without a sales order or a pick action. Neither status check may send another confirmation. The [same-tab ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49889260873) recovered the original sales order after refresh and still showed one reserved unit without sending confirmation again. The [interruption-before-send exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49893261158) left the order on hold after refresh with no sales order and no confirmation request sent.

## Check a supplier return after a missing reply

If the reply is missing or a temporary server error appears, open the supplier orders in the same tab and choose **Check return status** for the affected order. Refreshing the tab keeps the order to check, not the original return command. The check does not issue stock or credit again. If there is no matching return voucher, keep the order on hold and give Operations the company, supplier order reference, most recent receipt reference and last confirmed state. An empty result is not permission to resend. If the tab was closed, have Operations reconcile before any new attempt.

A matching stock return voucher confirms the inventory movement, not the supplier's credit or payment. If SmartStock shows a distinct linked credit from a posted supplier bill, record both references. If the bill was recorded only as a reference, record the stock voucher and hand the bill reference to Finance for reconciliation. Do not mark the supplier credit or a refund as confirmed based on the stock voucher alone.

On a disposable site, drop the reply from a synthetic return after it has been recorded. After a tab refresh, check the same order and compare its voucher and original shelf quantities; it must not send a second return. Rehearse separately with a reference-only bill and with a posted unpaid supplier invoice. The latter should show the original linked credit in addition to the stock voucher, with no supplier payment recorded. The [reference-only ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49907428394) recovered one original stock voucher after refresh, reduced each receipt shelf by the previewed quantity once, and left the supplier credit unverified. The [posted-invoice ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49911521049) recovered both the original stock voucher and its linked credit after refresh without a second return. The [interruption-before-send exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49915396178) kept the exact order on hold after refresh, with neither a new stock movement nor a credit.

## Check an order cancellation after a missing reply

If the cancellation reply is missing or a temporary server error appears, use **Check order status** for the exact order and seller reference before acting on the goods. This is a read, not another cancellation. The same tab remembers the order to check after a refresh, without storing or replaying a cancellation request. The [reload exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49870843918) recovered the exact order without a second cancellation. Do not interpret a missing or different result as permission to try again; preserve the order reference and have Operations reconcile it. In the [interruption-before-send exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49872867782), checking again after refresh left the order unresolved and the piece in staging.

If the result says **Awaiting return from staging**, the pieces are still held. Match the items and quantities to their original shelves, physically put them back, then use **Confirm pieces returned**. Do not confirm until the physical return has happened. Only a result recorded as cancelled is a closed cancellation.

On the disposable site, rehearse a cancellation with one staged unit. Drop only the reply, then check that the unit remains staged and that the status read sends no second cancellation. Confirm the physical return separately and check that the staging quantity returns to its starting value. The [disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49864196423) verified the hold and then the separate stock return.

## Shared receiving draft rehearsal

Use a disposable site, two shelves in one warehouse and a synthetic tracked SKU. Have an assigned receiver enter the identifiers required for the SKU: its batch, one unique serial per unit, or both. Change the product or shelf, then enter the identifiers for the final selection. Restoring an earlier selection must not restore its tracking details.

Save the line as a draft without confirming the lines. Record the final SKU, shelf, quantity and draft reference. Compare the ledger for both shelves before and after saving. Neither should change. Test stock confirmation separately: a draft is neither a posted receipt nor evidence of operator sign-off.

The [disposable ERPNext rehearsal](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49773934042) saved exactly the freshly scanned serial and did not change the movement ledger on either shelf. Batch re-entry was checked separately with the mock API.

## Shipping label status after an interrupted purchase

Use only a simulated carrier for this rehearsal. If the purchase result is unclear, choose **Check label status** in the same shipment. If the status read fails, retry that read rather than buying again or starting a new quote. If the label is ready, compare the tracking number to the shipment. If the result still needs review, reconcile against the existing transaction reference; a network error does not mean the purchase was rejected.

## Retry a serial or batch lookup after an interrupted read

In **Catalog**, open inventory tracing, select the exact SKU and enter the full serial or batch identifier. If the first read fails because the service is temporarily unavailable, use **Retry** to read the same identifier without scanning it again. No stock movement is sent. If you edit the SKU, tracing mode or identifier, the previous result or read error no longer applies.

If access is refused, check the selected company and ask the warehouse lead to verify the assignment; changing or retrying the identifier does not grant access. A failed read is not evidence that the device or batch is absent from inventory. The [disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49941783223) recovered the original serial result after an interrupted first read with the same company, SKU and identifier.

## Enter a price list rate on an Arabic keyboard

In Quotes, select the correct price list and SKU, then enter a positive unit price in the list currency. For example, **١٥٫٥٠** or **15.50** sets the unit price to 15.50; a two-unit quote at that rate has a 31.00 line amount before any separate tax or charges. Use no grouping or commas, and enter at most two decimal places. Save the price list before creating a quote. Updating the list does not reprice an existing quote.

## Enter a quote line quantity on an Arabic keyboard

In **Quotes**, select the exact SKU and enter a whole quantity, such as **٢**, or **2**, before choosing **Add line**. An invalid quantity does not add a line; if a workspace draft restores that field blank, re-enter the intended count, not a guess. Check the staged SKU and quantity before creating the quote. The quantity keypad does not change prices or convert the quote into an order.

## Enter a repair part quantity on an Arabic keyboard

On the disposable repair fixture, type whole units such as **١**, or **1**, when adding a part to the customer's recorded approval. Adding that line and saving the approval do not move stock. To issue an approved part, select its shelf and enter only the quantity being issued, within the remaining approval. Serialized issues still require the exact part label and one unit. **Use part** posts the issue; it does not record installation or change the approved amount. If a posted issue is pending after a lost reply, retry its saved reference rather than issuing the part again.

## Record the customer-approved repair limit on an Arabic keyboard

Record the amount the customer actually authorized, including tax. Arabic and Persian entries using a dot or the Arabic decimal sign preserve the exact amount; for example, `٩٦٫٥٠` becomes 96.50. Do not use grouping or a comma. Use zero only when documenting an approval for specific parts with no approved charge. Recording the consent does not issue a part or create an invoice.

## Enter receipt and selling rates in the Catalog

The approved receipt rate and the selling rate are separate. On an Arabic or Persian keypad, use a dot or the Arabic decimal sign and at most two decimal places, without grouping or commas. For example, **٥٫٠٠** is an approved receipt rate of 5.00 and **۱۵٫۵۰** is a selling rate of 15.50. Leave the optional receipt rate blank for a product that has no approved receipt rate; do not clear an existing approved rate by erasing it. Use the saved product detail to confirm both values.

## Enter agreed supplier rates on an Arabic keyboard

Enter the agreed unit rate for the selected supplier and SKU in the company's displayed currency. Use up to four decimal places, without grouping or commas. For example, **١٠٫٢٣٤٥** means 10.2345. If a supplier proposes a different rate after a partial receipt, enter it as a proposal for the remaining units. It does not change the current price until approval or reprice stock already received.

## Check a supplier payment entry after an interrupted reply

The payment form records a payment that has already taken place; it does not send money. If recording was interrupted or a temporary server error appeared, use **Check payment entry** while Catalog is open. It reads the exact supplier invoice and matches the original payment reference and amount before showing the recorded entry. If no match is visible, check again or retry only the original request. A conflicting result needs a review of the original invoice and allocation, not a second payment. A return on that order stays blocked while its payment result is uncertain.

For a restore rehearsal, verify the allocation against the original supplier order and purchase invoice, not just the total paid or the outstanding balance. If the restore reports a mismatch, keep the restored site isolated and reconcile the original allocation against the source before anyone records a new entry.

## Check a supplier invoice after an interrupted reply

If the reply was interrupted or a temporary server error appeared, keep Catalog open and use **Check supplier invoice** before trying to record the bill again. The check reads the exact order and compares the original amount and reference. It distinguishes a recorded reference from an actual ERPNext purchase invoice. If no invoice is visible, check again or explicitly retry the original request. If a different bill is shown or the check fails, review the order; do not record a substitute invoice. This does not record a payment or move stock.

## Check the repair invoice after an interrupted reply

Use **Check invoice status** in the same tab if the reply was interrupted, even after reloading that tab. The check reads the exact repair and shows any existing invoice without creating another. The tab only stores the repair reference, not the fee or billing details. If none is visible, check again. Before a reload you can explicitly retry the original request; after a reload you must review the invoice form rather than resend missing billing data. Do not assume a missing reply means the invoice was not issued.

## Enter a repair service fee on an Arabic keyboard

For a repair ready for pickup or already handed back, an authorized user can enter a positive service fee with up to two decimal places and no grouping. `٨٠٫٢٥` means 80.25. Check the customer's approved total including tax before issuing the invoice. The service fee is separate from the internal hourly labor cost. The invoice does not issue parts or record payment.

## Record repair time on an Arabic keyboard

In an in-progress repair, enter the actual time as whole minutes from 1 to 10,080. Arabic and Persian keypad entries such as `٣٠` and `۳۰` both record 30 minutes. Blank, zero, fractional, and above-limit values cannot be saved. Enter the agreed positive hourly cost separately, using up to two decimal places and no thousands separators. For example, `٦٢٫٥٠` with 30 minutes records an internal labor cost of 31.25; it does not issue an invoice. If the save reply is interrupted, retry the saved activity rather than recording the time again; confirm its entry and labor total before continuing.

## Serialized repair replacement rehearsal

Run this on an isolated site with a synthetic visit and an exact, traceable manufactured device. These steps are for training and evidence. They do not open repair posting or billing for the real pilot. Keep the real site diagnosis-only until the [repair consent gate](acceptance-evidence.md#repair-consent-release-gate) is signed off.

1. Open **Repairs** using the device's full serial. Confirm the company, visit and physical device. Before replacing anything, record approval for the part and quantity, even for a free warranty replacement. Use a reference to evidence kept in the approved system, not the customer's message or device contents.
2. In **Record checked component slots**, verify the device and record the slot and full serial actually observed before installation. Issue the approved replacement by scanning its exact serial from the selected shelf. Match that one issue to its ERPNext stock voucher.
3. After fitting the part, choose **Record installation** on that issue. Rescan the installed serial and confirm the installation in that visit. In **Record checked component slots**, record what you physically see in the same slot after installation. The screen does not infer the state of any other slot.
4. On the installation, select **Preview replacement evidence** and compare the slot, before and after check IDs and both serials. No matching pair means there is nothing to document from the recorded evidence; do not fabricate an earlier check or assume a part was removed. If it matches the physical work, choose **Document replacement**, rescan the removed part's full serial, enter the evidence reference and explicitly attest the replacement. If you edit the scanned serial or evidence reference, attest again before saving.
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
