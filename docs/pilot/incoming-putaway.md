# Incoming hold and put-away pilot check

[Warehouse decision #16](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/16#issuecomment-7673361324) allows direct receipt to a final shelf or temporary receipt on the receiving bench. Intact stock on the bench is neither saleable stock nor damaged goods in quarantine. Outgoing pick staging is a different location and must not be reused.

## Verified in disposable tests only

The [ERPNext fixture](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49388629420) started with four units physically held and none allocatable. Moving two to A-01 made two available, leaving two on hold; the original receipt remained four units at its original rate. No invoice or second receipt was posted. The native move was made by the fixture, not by a SmartStock operator screen. The [offline retry checks](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49390679593) return the original voucher for the same reference and payload and refuse a changed shelf or quantity.

The [populated restore rehearsal](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49407357863) recovered one saved operation and verified the same native transfer on the restored site. In the [atomic fixture test](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49409546612), a forced record-save failure left neither a transfer nor a record; retrying the committed request recovered one transfer. This was a forced failure inside a synthetic server test, not a lost browser response in a connected operator workflow.

The [verified preview counts](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49413194608) distinguish two units on the bench, two still belonging to the selected receipt, and two available on the shelf. After the remaining move they read zero, zero, and four. The [preview-state tests](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49414784596) reject stale results when the operator or source receipt changes. The read-only panel has no public route or submit action. These are engineering checks, not sign-off on an operator pilot.

The [concurrent stock fixture](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50340502758) sent simultaneous requests from two independently authorized accounts for the last two ordinary units on receipt A. One transfer committed, the other was refused, and receipt B's units on the same bench stayed on hold. Exact replay returned the existing transfer without adding a receipt or bill. The [dedicated restore](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50348414296) matched the winning register record, its ERPNext transfer and transfer line, and the two signed ledger entries on an isolated restored site.

The [two-shelf fixture](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50352166450) refused a destination in another warehouse, even for an account assigned to both warehouses. Two authorized workers moved one unit each from receipt B to different approved shelves in the original warehouse. Both transfers matched their recorded destinations, repeating each request recovered its original movement, and receipt A gained no transfer record. No new receipt or bill was posted. This was a server fixture, not an enabled operator screen.

The [two-product receipt fixture](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50362890917) verified one native receipt with two ordinary products and separate receipt lines. Moving one of the two units on the first line left all three units on the second line untouched. A crossed line, incorrect sibling rate, duplicate reference for the other line, and a request above the remaining quantity were refused without another movement. Moving one unit from the second line then produced its own transfer. Replaying each request returned its original transfer. The two moves added neither a receipt nor a bill.

The [private two-product preview and allocation check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50364876551) showed each receipt line's remaining units separately without posting. Before either transfer, none of the held units could be allocated to a sale. After transferring one unit of the first product, only that product had one allocatable unit. The second product became allocatable only after its own transfer. The preview remains a private fixture, not an operator endpoint.

The [dedicated HTTPS rehearsal](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50612472746) checked the preview while disabled, then explicitly enabled it on a disposable ERPNext site. The assigned receiver could read the exact receipt line: two units on the bench, two left on that receipt, and two already available on shelf A-01. A viewer, an unassigned warehouse, and a mismatched receipt line were refused. The stock ledger, receipt, supplier bill count, and original registered movement were unchanged. This is proof of scoped reading on synthetic data, not an operator route or authorization to transfer stock.

The [dedicated browser rehearsal](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50614502024) uses the same scope through the read-only panel. On a narrow Arabic screen the assigned receiver explicitly selected the receipt line and entered **٢**. The panel projected zero on the bench and four on A-01; clearing the selection removed the projection. These were projected values only: the two actual quantities were unchanged. The English disabled state and the viewer's refusal exposed no preview. The test panel and its requests are absent from the standard operator build.

The [read-only two-shelf rehearsal](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50616336177) preserved the same two held units and two units remaining on the receipt while A-01 had two available units and B-03 had none. No stock changed. A real shelf from another warehouse was refused. In the [Arabic mobile shelf-switch rehearsal](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50618561252), changing shelves cleared the chosen receipt line, entered quantity and old projection. The receiver had to read the new shelf explicitly before projecting a quantity.

For tracked goods, the [native refusal check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50620288614) rejects the quantity-only preview for serial- and batch-tracked items before presenting receipt evidence or quantities. Keep those goods on the receiving bench. Record only a physically verified identity against the original receipt line; an unreadable label or a serial paired with a different lot needs supervisor review. Treat a quantity match alone as insufficient evidence. This check does not approve tracked put-away or make it available.

The [interface rehearsal](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50622097203) showed the assigned receiver the Arabic guidance for tracked stock without listing a source line or presenting quantities. The viewer still saw only the generic refusal. These screens were read-only; native stock, receipts, bills and the registered movement did not change.

### Tracked receiving: distinguish an unreadable label from missing stock

The [synthetic SSD receiving check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50640253304) ordered 10 and physically received 8. Only 7 had verified serials. ERPNext refused to post 8 units with 7 identities; the fixture posted 7 to the non-saleable receiving bench. The [count reconciliation](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50642115882) and [exact order-line check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50643697288) showed why the remaining 3 on the purchase order are not all missing:

| Stage | Registered to the purchase order line | Still open on the order | Physically present with an unreadable identity | Missing from the delivery |
|---|---:|---:|---:|---:|
| Seven verified SSDs recorded | 7 | 3 | 1 | 2 |
| Eighth SSD verified and recorded separately in the fixture | 8 | 2 | 0 | 2 |

The [separate-order check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50645316153) posted one SSD from a second order for the same SKU, supplier and receiving bench. The first order still showed two missing, and none of the nine posted units were allocatable from saleable shelves.

Keep the unreadable unit physically aside and unavailable. Do not copy a sibling serial, book an unidentified unit, or tell the supplier that three units are missing. The fixture simulated supervisor verification and posted the eighth unit to the bench, not to a saleable shelf. It did not prove an operator screen, a durable exception record, approval by a distinct supervisor, safe retry after a lost response, or recovery of that exception after restore.

The [isolated purchase-order restore](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50648399023) matched the original purchase order lines, receipt children, serials, bundles and native ledger entries across two orders. The synthetic count of eight physically present was supplied again to the check; no durable unreadable-serial exception or approval decision was restored.

### Read the tracked receiving counts on a phone (fixture only)

The [authenticated Arabic phone rehearsal](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50664692504) checked a dedicated disposable HTTPS panel. At a narrow viewport, the assigned receiver had to choose a purchase order and explicitly read its counts. The first order showed 3 still open, 2 missing, 1 physically present with an unreadable serial and 0 verified but not recorded. The second order showed 0 for each count even though the SKU and supplier were the same. Switching orders cleared the first result. The viewer received no count data. The read endpoint was disabled before the fixture opted in; receipt, bill, serial card and stock ledger records did not change.

The [interrupted-read and order-switch check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50666802714) deliberately failed one browser refresh. The old counts disappeared, and retry sent a new read for the same order. A delayed response for the previous order could not replace the second order’s counts. The same run passed 361 browser checks and verified the two exact purchase receipt lines after an isolated restore. A successful read retry does not establish that a receipt, correction or put-away write is safe to retry.

For a manual read-only rehearsal, record which order was selected and compare all four values separately. Confirm that a viewer cannot see values and that no submit action is offered. Do not treat the preview as a queue of saved exceptions, a supplier shortage report or a supervisor approval. For those checks, use the separate [supervisor rehearsal](#rehearse-an-unreadable-serial-with-a-supervisor) once the workflow exists. Do not enable this fixture panel on an operator site.

## Before enabling the operator workflow

| Scenario to validate in SmartStock | Evidence required |
|---|---|
| One assigned warehouse, one dedicated incoming hold, and two saleable shelves | Test in Arabic RTL and English on phone and desktop. Show held and allocatable quantities separately. Confirm that an unassigned user and a shelf in another warehouse cannot select or move the stock. Keep the hold out of every saleable shelf mapping, including inactive mappings. |
| Partial transfer, then a lost response | From four received units, transfer two using one reference. After a lost reply or page reload, the authorized retry must recover the same committed transfer with no second ledger posting. A distinct reference can move at most the remaining two; concurrent requests cannot both consume the same remainder. |
| Separate tracked and exception flows | Match each required serial or batch and put away only what was physically verified. Unreadable serials and damaged, unexpected or excess units remain unavailable and are reviewed separately. Do not infer an identity or introduce opening stock. |
| Accounting, audit and restore | Match the exact receipt child and native transfer, actor, shelf and quantity. Moving stock creates neither a receipt nor a bill. Restore the test site with a populated operation register and prove the same retry still recovers the original movement. |

Before any pilot write, bind the reference to the company and canonical payload, verify the exact native movement, and recheck role, approved hold and available remainder in the same transaction that records the transfer. Keep unresolved histories blocked rather than treating an unknown result as a new move. The fixture verifies concurrent writes and a durable operation register for ordinary units. The tracked evidence above is limited to server fixtures. User-facing posting and retry, the tracked exception and approval workflow, and operator acceptance remain unverified.

## Operator handoff for a supervised rehearsal

Use only fixture receipts before opening customer writes. The [two-receipt run](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49449417312) demonstrated that a shared bench balance does not reopen an exhausted receipt. The [unexpected reservation run](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49451057374) refused a fresh transfer and left the ledger unchanged while the bench was reserved. Neither is permission to remove a live reservation.

| What the operator sees | What to do before attempting a new movement |
|---|---|
| The item needs review of a serial or batch number | Leave the item in receiving. Verify the markings against the receipt line; escalate a missing or conflicting identity rather than guessing or switching to a quantity-only workflow. |
| Stock is on the bench, but this receipt has no units left | Check the receipt and physical labels; select the correct receipt rather than moving against the exhausted one. Keep the earlier receipt and transfer unchanged. |
| The bench has an unexpected reservation | Stop using that bench for put-away. Have the assigned supervisor reconcile the reservation from the warehouse records. Do not clear it to make the screen proceed. |
| The intended shelf is under count or has an open discrepancy | Keep the items on the bench. Use another approved shelf only if the warehouse lead authorizes it and confirms the physical destination. An expired counting session is not approval to ignore an unresolved discrepancy. |
| A response was lost and the move may have committed | Recheck or retry the original request with the same reference and quantities. Do not start another move until the outcome is known. |

In the sign-off record, separate manual observation of an operator from automated fixture evidence. Record the candidate commit, test roles, expected and observed balances, approved exception handling, and original move reference or proof that no move was created. Keep underlying operational documents outside the repository. Live posting, external writers, tracked put-away and operator acceptance remain out of scope for these automated checks.

### Rehearse an unreadable serial with a supervisor

This is a test to run once the [tracked receiving workflow](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/40) can store and reopen an exception. It is not a procedure for live inventory. Use two orders for the same SSD and supplier, plus separate receiver, supervisor and unassigned test accounts. Do not give the receiver administrator access to finish the exercise.

| Check | Evidence to record |
|---|---|
| Receiver counts 8 of 10 and scans 7; a separate order receives 1 of 1 | Record the original order line, 7 registered, 3 still open, 1 unidentified held and 2 missing. The other order's serial is not available to resolve this one. No fake serial, saleable stock or supplier bill should be created. |
| Close the page and sign in again | Find the same durable exception, tied to the original warehouse and order line, not to the last open screen or SKU. Confirm that the physical hold and the absence of a stock record for the eighth unit are still separate facts. |
| Try to resolve the exception outside its scope | A receiver without supervisor permission, a viewer or unassigned account, a different order line and a serial already in use must not resolve it. Record the refusal and confirm that the exception, ledger and each order's quantities did not change. |
| An assigned supervisor physically verifies the eighth unit | Record the authorized actor, original exception and order line, new receipt line and native ledger entry. Confirm 8 registered but 2 still missing; the newly received unit is on the receiving bench and cannot be sold there. |
| Interrupt the response and retry the same resolution | Reopen the saved resolution, with the same receipt and ledger references. Conflicting details must not reuse it as a new operation. On an isolated restore, compare the saved exception, decision, actor and movement, not just the quantity on the order. |

Keep this rehearsal pending until the evidence includes the actual SmartStock screen, the operator roles and the native records. A server-created fixture receipt or a restored purchase order alone does not satisfy it.

### Local visual check (synthetic only)

From the repository root run `npm --prefix frontend ci`, then `npm --prefix frontend run dev -- --host 127.0.0.1` and open `/smartstock/putaway-demo.html` on the local Vite address. This developer-only page is not a production navigation route or part of the normal build. It uses three hard-coded sample receipts, makes no ERPNext requests and has no submit action. In Arabic, refresh the first product line of receipt A and enter **٢**. Switch to the second product line within A and verify the former quantity and preview disappear; refresh and confirm it has its own SKU and remaining amount. Then select B and confirm the first product line is selected automatically. Refresh B before comparing its quantities. Switch to C and refresh: the bench still has four, but C has none left and cannot produce a projection. The English and German selectors use the same sample data.

To try the scoped line picker, open `/smartstock/putaway-demo.html?sources` on the same local Vite address. Choose **Read eligible receipt lines**, then select the exact sample line. The two entries for the same SKU have different line references; the chooser makes no selection for you. Change to another warehouse and check that the old list, selection and quantities disappear until you explicitly read again. This is a disconnected browser exercise. The separate private Frappe fixture can verify eligible source lines but does not expose a browsing route or authorize a stock movement.

To compare the tracked receiving stages without an ERPNext site, open `/smartstock/putaway-demo.html?tracked` on the same local Vite address. In Arabic on a phone-sized screen, compare the first order's unreadable-label stage, the stage after identification but before recording, and the final recorded stage. Two units remain missing throughout. Switch to the second order for the same SKU and confirm its values stay separate. The [developer demo browser check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50659654327) also covers English and German. Changing a stage simulates a result; it does not record an identity or change stock.
