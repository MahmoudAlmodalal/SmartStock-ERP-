# SmartStock phase plans

Start with [01 · Frappe runtime and app](01-runtime-and-app.md), the first slice of ERP-002. The plans apply the decisions in the [roadmap](../roadmap.md) and [product requirements](../product/requirements.md) in small, independently verifiable steps.

| Phase | Backlog | Depends on | Handoff |
|---|---|---|---|
| [01 · Frappe runtime and app](01-runtime-and-app.md) | ERP-002A | ARC-003 | Pinned image with an installable SmartStock app and working site |
| [02 · Tenant fixtures and access](02-tenant-fixtures-and-access.md) | ERP-002B | 01 | Two test sites, scoped companies and an authorized context endpoint |
| [03 · Receipt and inventory API](03-receipt-and-inventory-api.md) | ERP-002C | 02 | One ERPNext posting per receipt reference and scoped stock reads |
| [04 · Receiving screen](04-receiving-screen.md) | ERP-002D | 03 | Browser receiving from sign-in to the two-location 15-piece result |
| [05 · Application foundation](05-application-foundation.md) | APP-001 | 04 | Branded app shell, login and localization |
| [06 · Organizations and memberships](06-organizations-and-memberships.md) | TEN-002 | 05 | Tenant setup, invitations, company switching and owner protection |
| [07 · Catalog and locations](07-catalog-and-locations.md) | CAT-002, WHS-002 | 06 | Authorized product and location management for fulfillment |
| [08 · Order import and reservations](08-order-import-and-reservations.md) | FUL-001A | 07 | Deduplicated seller orders with known products and stock allocations |
| [09 · Picking, staging and dispatch](09-picking-staging-and-dispatch.md) | FUL-001B | 08 | Stocked items and bundles dispatched with reconciled balances and PDFs |
| [10 · Assembly to order](10-assembly-to-order.md) | FUL-001C | 09 | Components consumed once and finished device shipped |
| [11 · Invoice issuance](11-invoice-issuance.md) | FIN-001A | 09 | ERPNext invoice linked to dispatch, with a financial correction path |
| [12 · Accounting connector](12-accounting-connector.md) | FIN-001B | 11 and approved accounting destination | One reconciled invoice transfer |
| [13 · Migration rehearsal](13-migration-rehearsal.md) | MIG-001 | 07 for synthetic rehearsal. Customer data also requires an approved export and verified backup. | Reconciled migration and recovery evidence |
| [14 · Release and warehouse pilot](14-release-and-warehouse-pilot.md) | REL-001, PILOT-001 | 10, 12 and 13 | Tested release in both delivery models and pilot sign-off |
| [15 · Follow-on modules](15-follow-on-modules.md) | P1 backlog | Related modules and external approvals | Separate slices for the remaining product modules |

Phases 01–04 together satisfy the ERP-002 acceptance gate. Phases 08–10 cover the complete FUL-001 workflow. Phase 11 can proceed after the ordinary dispatch path in phase 09, and the completed pilot must also cover an assembled device. Migration rehearsal can proceed from phase 07 while fulfillment is developed. The accounting destination is a prerequisite for live integration and the commercial pilot.

For each phase, record the revision or image digest, exact commands, pass/fail results, manual evidence, and open issues in [verification evidence](../testing/verification-evidence.md). Use synthetic data for development and initial rehearsal. In phase 13, an approved export and verified source backup permit an isolated customer-data rehearsal. Production writes require separate cutover approval after pilot acceptance. [Project state](../phase0/project-state.md) · [Test strategy](../testing/strategy.md)
