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

Both core runtime stacks matched the authorized pins. The initial verification used ESLint 9.39.5.

### FND-001 review and lint follow-up

The project owner assigned implementation, code review, fixes and test verification to Codex. ChatGPT guides the task sequence and supplies prompts. The project state and concise completion summary replace the former evidence export and review packet.

The frontend now pins ESLint 10.16.0 and installs with strict peer checks. Its flat config applies the Next.js Core Web Vitals, React Hooks and TypeScript presets directly. Compatible React, JSX accessibility and import plugins preserve the previous rules, including alternative text for Next.js Image. The application runtime pins are unchanged. [ESLint release support](https://eslint.org/version-support/)

The readiness probe now uses a configured host and the trusted socket's HTTPS scheme. The accounts migration trims legacy email addresses before enforcing canonical form. A blank or colliding identity stops the upgrade atomically and identifies an account for manual resolution.

**APPROVED on 7 December 2026.** The isolated Compose project `smartstock-fnd-r1-0ae1` applied fresh migrations and had none pending on repeat. The shared CI verification script passed locally, including all eight backend tests, Ruff lint and formatting, Django system and migration checks, application database privileges, frontend lint, strict type checking, the production build and HTTPS requests to the page and health endpoints. With PostgreSQL stopped, liveness returned 200 and readiness returned 503. Restoring PostgreSQL returned readiness to 200. The private readiness probe also passed with production settings and a custom allowed hostname.

The pinned Node image passed a clean strict-peer install and `npm ls --all`. Effective lint configuration matched all 86 previously active TSX rules and all 82 MJS rules, including severities and options. Diagnostic samples exercised React, Hooks, Next.js, TypeScript, import and accessibility checks. Remote GitHub Actions execution is pending. AUTH-001 is the next planned task.

## AUTH-001 browser session authentication

**APPROVED on 7 December 2026.** German and English login, protected identity, refresh and logout use the existing Django user and PostgreSQL session tables. The initial session lifetime is eight hours. The gateway enforces a configurable per-IP login limit. [Local setup and verification](../../README.md#browser-sessions)

The isolated Compose project `smartstock-auth-check` passed all 13 backend tests, Ruff, Django system and migration checks, the database privilege check, ESLint, strict TypeScript, the production build and HTTPS page and health checks. Chromium exercised both languages on port 19443, including validation, login, refresh, logout, browser Back and denied protected access. The gateway returned JSON 429 with retry guidance. The next planned task is TEN-001 for company isolation and authorization.

## TEN-001 company isolation and authorization

The protected application discovers active memberships and uses an explicit company UUID in each tab. Owner and Admin can edit the company name and manage existing users' memberships. Only Owner can manage owners. Warehouse Employee and Viewer can view the profile. Global staff flags grant no company capabilities. Isolation currently covers company profiles and memberships.

Company mutations acquire the company row lock before rechecking authority. Owner removal counts other active owners under that lock. Changes and their audit events commit together. PostgreSQL protects membership identity, role values, uniqueness, active Owner accounts and append-only audit history. The bootstrap command records the operator separately from the first Owner. [Setup and command semantics](../../README.md#company-setup-and-use)

The local verification project is `smartstock-ten-check` on port 20443 with a separate PostgreSQL volume. The concurrency test uses two connections to demote two owners simultaneously. The expected outcomes are one success, one `last_owner_required`, and one remaining active Owner. Chromium verifies German membership management, English Viewer access, switching, independent tabs, and continued global login after revocation. Remote CI was not run.

**APPROVED on 7 December 2026.** All 19 PostgreSQL tests passed, including the concurrent demotions and rollback checks. Ruff lint and formatting, Django system and migration-drift checks, the runtime database privilege check, ESLint, strict TypeScript and the production build passed. Certificate-verified HTTPS page and health requests passed. Both Chromium scripts passed, including session refresh/logout, the gateway limiter, both UI languages and company revocation. The next task is PRD-001 — Product Catalog.
