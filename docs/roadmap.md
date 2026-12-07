# SmartStock project roadmap

The first operational milestone is order file to dispatched order and invoice in one warehouse. ERP-002 is the first implementation candidate after Phase 0. The historical ERP-001 demo proved ERPNext stock operations in isolation. Candidate authorization, implementation and acceptance are separate project states. [Project state](phase0/project-state.md) · [Verification evidence](testing/verification-evidence.md)

## Implementation plans

The [phase plan index](plans/README.md) splits the backlog into runnable tasks with prerequisites and acceptance checks. ERP-002 starts with the [Frappe runtime and SmartStock app](plans/01-runtime-and-app.md), then proceeds through tenant fixtures, the receipt API and the receiving screen.

## Priority backlog

| Task | Priority and dependency | Deliverable and acceptance |
|---|---|---|
| ARC-003 | P0, accepted planning direction | Publish the English Markdown planning package, verify its links, and preserve a recoverable legacy source checkpoint. |
| ERP-002 | P0, ARC-003 and task selection | Build the pinned custom-app environment and deliver one receipt screen and API. Test two sites, two companies inside one, same public SKU, warehouse-level read and write denial, replay and the two-location 15-piece example. |
| APP-001 | P0, ERP-002 | Complete SmartStock shell, sign-in and three locales. Verify desktop, tablet, keyboard and Arabic RTL behavior. |
| TEN-002 | P0, ERP-002 and APP-001 | Add site/company onboarding, invitation and membership management, and company switching. Pass cross-site and concurrent last-owner checks. |
| CAT-002, WHS-002 | P0, TEN-002 | Finish active product and location setup, management and lookup. Validate scope and SKU and location code rules. |
| FUL-001 | P0, CAT-002 and WHS-002 | Import Amazon files, reserve, generate pick list, stage items, assemble when required and dispatch. Verify the 5-to-4 example and the ready-made, bundle and assembled-device cases. |
| FIN-001 | P0 for commercial release, FUL-001 and approved accounting destination | Issue one linked invoice and reconcile one transfer. Test duplicates, ambiguous responses and return or credit handling with Finance. |
| MIG-001 | P0 for pilot, CAT-002 and WHS-002 for synthetic rehearsal. Customer-data rehearsal also requires an approved source export and verified backup. | Rehearse import, reconcile counts, roles, SKU and data ownership, and verify rollback before any production cutover. |
| PILOT-001 | P0 for saleable release, FIN-001, MIG-001 and REL-001 | Run two complete orders in one warehouse. Record baseline and pilot pick-list times, errors and inventory variance. |
| INV-003, BUY-001 | P1, FUL-001 | Extend stock counts, reconciliation and inventory reporting. Add supplier, order, receipt and payable flows. |
| MFG-001, RPT-001, NTF-001, ADM-001 | P1, related released modules | Add advanced manufacturing, business reports, notifications and administration. Verify the [module acceptance criteria](modules/delivery-plan.md). |
| AMAZON-001 | P1, FUL-001 and seller authorization | Qualify current SP-API integration for the selected seller and marketplace. Replay safely and reconcile cancellation and status handling. |
| REL-001 | P0 for commercial release, ERP-002 foundation and accepted business paths | Validate hosted and customer-installed release image, security, restore, upgrade, operational monitoring and license materials. Complete operational acceptance before customer cutover. |
| LEGACY-001 | Source retirement completed at owner direction | The Django and Next.js source and its old runtime and CI were removed from the active tree after source recovery was verified. Customer migration and data retirement have separate gates. |

## Phase gates

| Phase | Automated evidence | Manual evidence and risk to review |
|---|---|---|
| 0. Discovery | Verify the archive, repository links and current status. | Review the product scope, migration and authority boundaries. Confirm any source data before retirement. |
| 1. ERPNext foundation | Rebuild the pinned image, install the app, seed the test sites and check the ledger. | Confirm observed receipts and runtime versions. Review upstream warnings and upgrade pins. |
| 2. SmartStock foundation | Build and type-check Vue. Run browser auth and locale regressions. | Review desktop, tablet, print, RTL and keyboard workflows. |
| 3. Organizations | Exercise membership, authority revocation and concurrent owner updates. | View two independent tabs with different company contexts. Review export and support access. |
| 4. Inventory | Test receipts, unit races, transfers, rollback and ledger quantities. | Reconcile shelf, staging and company counts. Confirm UOM and pilot precision. |
| 5. Sales and purchasing | Test import, reservation, pick and dispatch, then purchase receipt and payable mapping. | Run the warehouse paper workflow with the pilot. Confirm exception paths. |
| 6. Accounting | Assert one invoice and reconciliation after repeated delivery attempts. | Confirm the pilot's software and obtain Finance acceptance of amount, tax and accounting mapping. |
| 7. Advanced modules | Test basic assembly for pilot, then cover advanced manufacturing, integrations and reports as they ship. | Review BOM consumption and channel permissions. Decide the order of expanded manufacturing and repair work. |
| 8. Release | Run security, upgrade, backup and restore gates for both delivery models. | Approve customer cutover, support runbooks and licensing. |

Each completion report records the date, pinned revisions or image digest, exact commands, pass/fail counts, manual checks, unresolved risk and the decision owner. [Test strategy](testing/strategy.md) · [Risk register](decisions/risk-register.md)
