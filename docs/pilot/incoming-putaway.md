# Incoming hold and put-away pilot check

[Warehouse decision #16](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/16#issuecomment-7673361324) allows direct receipt to a final shelf or temporary receipt on the receiving bench. Intact stock on the bench is neither saleable stock nor damaged goods in quarantine. Outgoing pick staging is a different location and must not be reused.

## Verified in disposable tests only

The [ERPNext fixture](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49388629420) started with four units physically held and none allocatable. Moving two to A-01 made two available, leaving two on hold; the original receipt remained four units at its original rate. No invoice or second receipt was posted. The native move was made by the fixture, not by a SmartStock operator screen. The [offline retry checks](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49390679593) return the original voucher for the same reference and payload and refuse a changed shelf or quantity.

The [populated restore rehearsal](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49407357863) recovered one saved operation and verified the same native transfer on the restored site. In the [atomic fixture test](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49409546612), a forced record-save failure left neither a transfer nor a record; retrying the committed request recovered one transfer. This was a forced failure inside a synthetic server test, not a lost browser response in a connected operator workflow.

The [verified preview counts](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49413194608) distinguish two units on the bench, two still belonging to the selected receipt, and two available on the shelf. After the remaining move they read zero, zero, and four. The [preview-state tests](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49414784596) reject stale results when the operator or source receipt changes. The read-only panel has no public route or submit action. These are engineering checks, not sign-off on an operator pilot.

## Before enabling the operator workflow

| Scenario to validate in SmartStock | Evidence required |
|---|---|
| One assigned warehouse, one dedicated incoming hold, and two saleable shelves | Test in Arabic RTL and English on phone and desktop. Show held and allocatable quantities separately. Confirm that an unassigned user and a shelf in another warehouse cannot select or move the stock. Keep the hold out of every saleable shelf mapping, including inactive mappings. |
| Partial transfer, then a lost response | From four received units, transfer two using one reference. After a lost reply or page reload, the authorized retry must recover the same committed transfer with no second ledger posting. A distinct reference can move at most the remaining two; concurrent requests cannot both consume the same remainder. |
| Separate tracked and exception flows | Match each required serial or batch and put away only what was physically verified. Unreadable serials and damaged, unexpected or excess units remain unavailable and are reviewed separately. Do not infer an identity or introduce opening stock. |
| Accounting, audit and restore | Match the exact receipt child and native transfer, actor, shelf and quantity. Moving stock creates neither a receipt nor a bill. Restore the test site with a populated operation register and prove the same retry still recovers the original movement. |

Before any pilot write, bind the reference to the company and canonical payload, verify the exact native movement, and recheck role, approved hold and available remainder in the same transaction that records the transfer. Keep unresolved histories blocked rather than treating an unknown result as a new move. The fixture verifies a durable operation register after restore, but does not establish two simultaneous writers, a user-facing posting retry, or operator acceptance.

### Local visual check (synthetic only)

From the repository root run `npm --prefix frontend ci`, then `npm --prefix frontend run dev -- --host 127.0.0.1` and open `/smartstock/putaway-demo.html` on the local Vite address. This developer-only page is not a production navigation route or part of the normal build. It uses two hard-coded sample receipts, makes no ERPNext requests and has no submit action. In Arabic, refresh receipt A, enter **٢**, then select B and verify the previous quantity and preview disappear. Refresh B before comparing its quantities. The English and German selectors use the same sample data.
