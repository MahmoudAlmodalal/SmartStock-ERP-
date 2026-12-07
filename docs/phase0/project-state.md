# SmartStock ERP project state

FND-001 · Phase 1 — Project Foundation. ARC-001 was reviewed as Approved with Changes. The FND-001 brief authorized the ARC-002 core versions and foundation implementation.

## Workspace evidence

On 7 December 2026 the selected directory `/home/mahmoud/Desktop/SmartStock ERP ` (trailing space) resolved to the Git root. Before documentation work, `main` tracked `origin/main` and Git reported a clean working tree. The file listing and Git index contained one project file, `README.md`, whose entire content was the heading `# SmartStock-ERP-`. The root listing also showed `.git/`, `.agents/`, `.aws/` and `.codex/`. No credential contents were read.

The supplied agent instructions and ARC-001 attachment guided discovery. There was no repository AGENTS.md, application scaffold, migration history, documentation convention, dependency manifest or documentation check in the inspected project. There is no existing implementation conflict to resolve.

## Confirmed requirements

- SmartStock serves electronics businesses in Germany and Europe. German is the primary interface language, English the secondary language, and EUR the default currency. Django and Django REST Framework (DRF) are approved.
- Inventory visibility comes first. Staff must be able to identify a product, receive stock into a named location and see both the location quantities and the product total.
- The original MVP includes the Dashboard, memberships and permissions, product categories, basic suppliers, warehouse locations, receipts, issuance, transfers, reservations, adjustments and movement history. It also includes BOM and assembly, manual orders, picking lists, PDF printing, basic barcodes and shipping, inventory reports, low-stock alerts, CSV import/export, basic financial data and audit logs.
- Repair tracking covers customer devices and parts used. Its release scope and its priority relative to assembly are open. Amazon integration remains a commercial MVP objective. Staff must be able to work from manual or imported orders while API access is pending.

## Proposals and working assumptions

The [foundation design](foundation-design.md) proposes a modular monolith, PostgreSQL with shared tenant-owned tables, and a Next.js/TypeScript client. The first delivery would cover product and location setup, receiving, inventory visibility and receipt history. The Dashboard, categories, basic suppliers, reports, CSV and other confirmed MVP capabilities remain in scope. Pilot discovery refines their details and delivery sequence.

Working assumptions for review are that the browser and API can share an HTTPS origin, a receipt line names one product and destination, and stock entering this first workflow is company-owned and available for use. These assumptions describe the example workflow. Pilot discovery must establish whether it also needs quarantine, serialized items or multi-line intake before launch.

## Open questions and blockers

| Decision needed | Consequence |
|---|---|
| Who is the pilot, who receives goods, what documents and permissions do they use, and how many warehouses and locations are involved? | Validate screen flow, roles and layout with warehouse staff. |
| What units, precision, serial numbers, batches and return or inspection steps are required? | May change what must be captured before a receipt can post. |
| What are the real SKU counts, receipt volumes, peak concurrency and reporting needs? | Set pagination, performance targets and load-test sizes from evidence. |
| Which comes next, assembly or repair? What are the repair states, custody transitions and release scope? | Order the next delivery and agree when spare parts are consumed. |
| Who owns Amazon access and which orders, marketplaces and shipping processes must be supported? | Define integration scope and pilot the internal order path independently. |

ARC-002 found the three ARC-001 documents untracked on main. The [compatibility matrix](compatibility-matrix.md) preserves the dated version evidence and host observations from that review. Hosting provider and pilot remain open. The [implementation plan](implementation-plan.md) records task dependencies.

## FND-001 foundation

The foundation adds a global, email-based Django User. User creation strips surrounding whitespace and lowercases the address. PostgreSQL enforces case-insensitive uniqueness. Company memberships belong to TEN-001. The development stack consists of PostgreSQL, Django/DRF and Next.js with a supporting loopback HTTPS gateway. See the [setup and verification instructions](../../README.md).

Local verification passed on 7 December 2026. The isolated project `smartstock-fnd-check-8ecf` started with zero public tables. Django applied the initial accounts migration, reported no model drift and found no migrations on the repeat run. All seven backend tests passed. Ruff lint and format checks, Django system checks, frontend ESLint, strict TypeScript checks and the production build passed. Certificate-verified requests to port 18443 returned the German page and healthy JSON. With the isolated database stopped, live returned 200 and ready returned 503. Restoring the database returned readiness to 200.

Both core runtime stacks matched the authorized pins. The development lint configuration uses ESLint 9.39.5 because the resolved accessibility plugin's peer range ends at 9. npm marks ESLint 9 unsupported. Revisit the pin when the Next.js lint configuration supports a maintained ESLint major throughout its plugin tree. GitHub Actions is configured, with remote execution pending. AUTH-001 is the next planned task.
