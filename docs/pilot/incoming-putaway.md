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

## Before enabling the operator workflow

| Scenario to validate in SmartStock | Evidence required |
|---|---|
| One assigned warehouse, one dedicated incoming hold, and two saleable shelves | Test in Arabic RTL and English on phone and desktop. Show held and allocatable quantities separately. Confirm that an unassigned user and a shelf in another warehouse cannot select or move the stock. Keep the hold out of every saleable shelf mapping, including inactive mappings. |
| Partial transfer, then a lost response | From four received units, transfer two using one reference. After a lost reply or page reload, the authorized retry must recover the same committed transfer with no second ledger posting. A distinct reference can move at most the remaining two; concurrent requests cannot both consume the same remainder. |
| Separate tracked and exception flows | Match each required serial or batch and put away only what was physically verified. Unreadable serials and damaged, unexpected or excess units remain unavailable and are reviewed separately. Do not infer an identity or introduce opening stock. |
| Accounting, audit and restore | Match the exact receipt child and native transfer, actor, shelf and quantity. Moving stock creates neither a receipt nor a bill. Restore the test site with a populated operation register and prove the same retry still recovers the original movement. |

Before any pilot write, bind the reference to the company and canonical payload, verify the exact native movement, and recheck role, approved hold and available remainder in the same transaction that records the transfer. Keep unresolved histories blocked rather than treating an unknown result as a new move. The fixture verifies concurrent writes and a durable operation register for ordinary units. A user-facing posting retry, serial and batch cases, and operator acceptance are still unverified.

## Operator handoff for a supervised rehearsal

Use only fixture receipts before opening customer writes. The [two-receipt run](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49449417312) demonstrated that a shared bench balance does not reopen an exhausted receipt. The [unexpected reservation run](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49451057374) refused a fresh transfer and left the ledger unchanged while the bench was reserved. Neither is permission to remove a live reservation.

| What the operator sees | What to do before attempting a new movement |
|---|---|
| Stock is on the bench, but this receipt has no units left | Check the receipt and physical labels; select the correct receipt rather than moving against the exhausted one. Keep the earlier receipt and transfer unchanged. |
| The bench has an unexpected reservation | Stop using that bench for put-away. Have the assigned supervisor reconcile the reservation from the warehouse records. Do not clear it to make the screen proceed. |
| The intended shelf is under count or has an open discrepancy | Keep the items on the bench. Use another approved shelf only if the warehouse lead authorizes it and confirms the physical destination. An expired counting session is not approval to ignore an unresolved discrepancy. |
| A response was lost and the move may have committed | Recheck or retry the original request with the same reference and quantities. Do not start another move until the outcome is known. |

In the sign-off record, separate manual observation of an operator from automated fixture evidence. Record the candidate commit, test roles, expected and observed balances, approved exception handling, and original move reference or proof that no move was created. Keep underlying operational documents outside the repository. Live posting, external writers, tracked put-away and operator acceptance remain out of scope for these automated checks.

### Local visual check (synthetic only)

From the repository root run `npm --prefix frontend ci`, then `npm --prefix frontend run dev -- --host 127.0.0.1` and open `/smartstock/putaway-demo.html` on the local Vite address. This developer-only page is not a production navigation route or part of the normal build. It uses three hard-coded sample receipts, makes no ERPNext requests and has no submit action. In Arabic, refresh the first product line of receipt A and enter **٢**. Switch to the second product line within A and verify the former quantity and preview disappear; refresh and confirm it has its own SKU and remaining amount. Then select B and confirm the first product line is selected automatically. Refresh B before comparing its quantities. Switch to C and refresh: the bench still has four, but C has none left and cannot produce a projection. The English and German selectors use the same sample data.
