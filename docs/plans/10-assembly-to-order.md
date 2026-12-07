# 10 · Assembly to order

**Backlog FUL-001C.** Requires [phase 09](09-picking-staging-and-dispatch.md). Fulfill an imported order that requires a newly assembled device.

## Work

1. Resolve the ordered device to its approved bill of materials. At release of the linked Work Order, atomically reserve the required components from eligible source locations. Issue its pick list from those reservations. A shortage keeps the build awaiting stock.
2. Transfer picked components to work-in-progress with their allocation intact. On cancellation release unpicked reservations and return unused picked parts through a confirmed transfer. Complete the Work Order using the supported ERPNext manufacture entry. Allocate the finished unit to the original order.
3. Pass the finished unit to the existing staging and dispatch flow. Preserve the sales, assembly and stock operation references. [Assembly workflow](../modules/fulfillment.md#import-through-dispatch)

## Acceptance

- Run an imported device with one approved BOM from component pick through assembly and dispatch. Reconcile the component ledger, finished item quantity and shipment against the Work Order and Sales Order.
- Release two builds concurrently against the last component. Exactly one gets the reservation and a pick list. Cancel it before picking, retry the waiting build and verify it can claim the part. Also cancel after picking and check the part becomes available again only after its physical return.
- Repeat completion with the same operation reference and verify no second component consumption or finished unit. Dispatch changes the finished item balance, with the component balances reflecting the original manufacture entry.
- If an order is canceled after build, release the finished unit for sale through the approved cancellation flow. Confirm both device paths pass FUL-001 before the [pilot](14-release-and-warehouse-pilot.md).
