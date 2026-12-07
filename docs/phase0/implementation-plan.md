# Implementation plan for the first inventory workflow

ARC-002 · Dependency order for owner review. The [foundation design](foundation-design.md) defines the contracts, the [compatibility matrix](compatibility-matrix.md) records the evidence, and the [project state](project-state.md) records product decisions.

| Task and objective | Dependencies | Scope | Acceptance criteria |
|---|---|---|---|
| ARC-002. Resolve review and verify choices | ARC-001 review | Resolve findings, inspect host tools and verify upstream compatibility and support. | Dated matrix distinguishes target, host and assumptions. Receipt, replay and unit contracts agree across service, API, UI and planned tests. |
| FND-001. Establish application foundation | ARC-002 reviewed and implementation authorized | Pin the accepted stack and lock dependencies. Document reproducible backend, frontend and PostgreSQL startup under one origin. Provide placeholder-only example variables and keep secrets out of version control. | Clean setup from instructions starts all three services. Configure custom User before the first user-related migration. Verify fresh migrations, safe required settings, liveness and DB-backed readiness, including DB outage. Basic CI runs the same foundation tests, backend lint, frontend lint, type check and production build as local development. |
| AUTH-001. Authenticate browser sessions | FND-001 | Login, identity, CSRF bootstrap and logout. | Refresh preserves sessions. An unsafe request immediately after login succeeds with the rotated token. Missing session and CSRF failures have distinct 403 codes. Logout invalidates the session. |
| TEN-001. Isolate companies and authorize staff | AUTH-001 | Membership, capabilities, scoped reads and writes, admin access and attribution. | Active user, company, membership and capability required in APIs, services and jobs. Two-tenant tests cover denial and separate audited platform access. |
| PRD-001. Identify products | TEN-001 | Tenant catalog API and product management. | Scoped SKU uniqueness, validated units, searchable choices and archive behavior work. INV-001 adds the locked movement-history check before unit edits. |
| WHS-001. Identify destinations | TEN-001 | Tenant warehouse/location APIs and management screens. | Warehouse-local codes allow reuse across warehouses. Composite keys reject foreign tenant links on the migrated database. |
| INV-001. Post receipts | PRD-001, WHS-001 | Atomic receipt service, ledger, balance and localized tablet form with persistent pending input. | PostgreSQL race, first balance, rollback and replay tests pass. Stale expected_unit_code and conflicting references produce distinct 409s. Unit changes after posting fail. Disabled-company replay is denied. |
| INV-002. Show inventory and history | INV-001 | Read APIs, totals, location rows and history screens. | Fictional RAM-001 receipts of 10 at A-01 and 5 at B-03 show two movements and total 15 after reload and across pagination. German and English show units and confirmations. Second tenant sees neither entry. |

## Subsequent work to scope

- **Inventory operations.** Build issuance, transfers, reservations and documented adjustments on the same movement service. Refine the confirmed Dashboard, categories, basic suppliers, reports, low-stock rules, basic financial data, CSV and audit workflows with the pilot.
- **Assembly and repair.** Both depend on reliable stock movements. Agree their relative priority with the owner. For assembly, define BOM consumption and finished-device receipt before sales issuance. For repair, establish device custody, repair states and spare-part consumption before defining the release.
- **Orders and logistics.** Establish manual/imported orders, then confirm picking, PDF, barcode and shipping steps. Agree when reservation ends and issuance occurs. Order creation and printing must leave physical stock unchanged.
- **Amazon.** Retain the commercial objective. After marketplace scope, access and order mapping are known, connect through the internal order workflow and verify duplicate imports cannot create duplicate orders or stock effects.

FND-001, AUTH-001 and TEN-001 are approved locally. TEN-001 covers company profiles, membership administration and audited bootstrap. **PRD-001 — Product Catalog is the next planned task.** Pilot answers that affect receipt semantics must be resolved before adopting the workflow for live stock.
