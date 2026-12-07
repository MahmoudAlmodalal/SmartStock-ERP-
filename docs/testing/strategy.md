# Test strategy

Keep the Django regression suite as a reference for observable requirements. Build the target tests around the versioned SmartStock API, its ERPNext documents and the browser flow. Use synthetic data and disposable databases for automated tests. Phase 13 defines when an isolated customer-data rehearsal may start. Record outcomes in [verification evidence](verification-evidence.md).

## Required target checks

| Area | Cases and expected result |
|---|---|
| Authentication and audit | Anonymous access, expired or revoked session and invalid CSRF fail. Valid sign-in establishes a site-bound session. Attribute receipts, role changes and elevated access to the actual user or operator. |
| Tenant and company isolation | Two sites, two companies in one site and the same public SKU in both companies. Check allowed switching, distinct tabs, forbidden access, scoped counts and private files, and role revocation before a pending job or replay. Seed stock in a second warehouse of the same company and verify a receiver assigned only to the first cannot see its locations, movements or quantities, or post to it. |
| Ownership | Use two independent connections to demote the final two owners concurrently. One removal succeeds, the other is rejected and an active owner remains. |
| Catalog, locations and units | Validate Unicode SKU compatibility, inactive products, same code in different warehouses, foreign references, positive quantity and scale, stale unit and item archival. Test the unit-change race and the post-movement unit lock. |
| Receiving | Submit `RAM-001` to `A-01` for 10 and `B-03` for 5 and confirm two posted rows and total 15 after reload. Start from a fresh item with its approved receipt rate. Verify the posted rate and the missing-rate failure. Exercise sequential and concurrent duplicate requests, different payload under the same reference, and an injected failure before commit. Retry once and reconcile exactly one receipt. |
| Picking and dispatch | Import the same Amazon order twice, resolve an unknown SKU, reserve from the right location, print both PDFs, move to staging and dispatch. Reconcile the 5-to-4 example and cancellation before shipment. |
| Manufacturing | Compare a stocked item, a bundle and a device assembled to order. Race two Work Orders for the last component, check that only one pick list is issued, then cancel and reallocate. The completed Work Order consumes components exactly once. Dispatch of a built device issues the finished item only. |
| Sales, purchasing and accounting | Exercise Sales Order to Delivery Note to invoice and purchase order to receipt and payables. Verify tax and totals, then stop the issuer after commit and before enqueue. Verify the scheduler recovers the pending transfer and concurrent workers produce one delivery. Test recovery after a lost acknowledgement. Confirm at most one financial posting in the target program and no second inventory movement from invoicing. |
| Browser and accessibility | Run German, English and Arabic in the sign-in, receive, pick, dispatch and print flow. Check desktop and tablet, keyboard focus, semantic errors, disabled member access, contrast and RTL. |
| Migration and operations | Rehearse a non-mutating source extract, duplicate import recovery, mapping reconciliation, an isolated restore with files, and contained rollback. Run upgrade and restore for the hosted and customer-installed environment. |

## Execution

- Reference checks use the archived checkout and exact commands in the [deployment guide](../deployment/guide.md#legacy-local-startup) and the [current evidence](verification-evidence.md). Use the test project names expected by the browser scripts.
- ERP-002 adds a test site and fixture task, Frappe integration tests, and the Vue browser harness. Run `bench version`, `bench --site <test-site> run-tests --app smartstock`, `npm ci`, `npm run typecheck`, `npm run build` and `npx playwright test` in their respective backend and frontend environments. Attach the commands with resolved site and project names when reporting evidence. [Frappe testing](https://docs.frappe.io/framework/user/en/testing)
- Confirm printed quantities, location visibility and the customer delivery-note layout with a warehouse operator. Confirm destination accounting results with the pilot accountant. Record pass, fail and pending separately.
