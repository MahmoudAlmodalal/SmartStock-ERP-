# Existing-system discovery

On 7 December 2026 the working repository tracked `origin/main` locally at `ee067c3b0441bf6e70bc02c76a8ee610ee53ccbb`. The worktree included modified membership, API, Compose and frontend files, plus untracked product code, tests, and verification evidence. The source checkpoint captured all 138 tracked and relevant untracked files present before the documentation replacement. A separate checkout reproduced the archived file set and SHA-256 file hashes. [Recovery checkpoint](../testing/verification-evidence.md#source-recovery-checkpoint)

## Implemented baseline

| Area | Observed in the source |
|---|---|
| Infrastructure | Docker Compose with PostgreSQL 18.7, Django, Next.js, an Nginx loopback HTTPS gateway, bootstrap and migration jobs, and session cleanup. The gateway uses a private backend socket. PostgreSQL separates bootstrap, migration, application and test privileges. The Foundation GitHub workflow builds and verifies the stack. |
| Runtime | CPython 3.15.2, Django 6.1.4, DRF 3.18.3 and Psycopg 3.3.9 in the backend manifest and lockfile. Node 26.14.0, Next.js 16.5.0, React 19.3.1, TypeScript 6.0.3 and ESLint 10.16.0 in the frontend manifest and lockfile. |
| FND-001 and AUTH-001 | Email-based Django User, canonicalized identity, HTTPS liveness/readiness endpoints, German and English login, CSRF, session rotation, logout, configurable lifetime, database cleanup and proxy rate limiting. Accounts has three migrations from initial user through versioned sessions. |
| TEN-001 | Company discovery, explicit per-tab context, company profile, membership and owner-role actions, last-owner protection, and append-only audit. The legacy company command bootstraps a company and its first owner. Company migrations establish identity, guards and audit immutability. |
| PRD-001 | Company-scoped catalog API and product detail/edit screens. PostgreSQL enforces canonical SKU uniqueness within the company for all statuses. Owners and administrators can manage products. Warehouse and viewer roles have read access. The product migration and tests were present in the working tree. |
| Coverage | Tests under `backend/tests` exercise models, services, authorization, concurrency, HTTP and health. Playwright scripts verify German and English login, company behavior and the catalog. |

The archived application implements product and company administration. Warehouse locations, stock receipts, picking, assembly, order import, dispatch and accounting integration exist as requirements and acceptance cases. The separate local ERP-001 fixture used ERPNext directly through administrator setup. The repository has no installable SmartStock Frappe app or Vue application yet. [Current verification evidence](../testing/verification-evidence.md)

## Reuse and migration inventory

| Disposition | Assets and behavior |
|---|---|
| Reuse directly | Approved company and SKU contracts, German and English labels, role and audit semantics, acceptance examples and recovery requirements. |
| Adapt | Translate existing browser and regression scenarios to Frappe and Vue. Retain the tenant-context and pending-form interaction patterns. |
| Reimplement | Site-local authentication and memberships, company-scoped capabilities, public catalog identity and worker UI. PostgreSQL locking SQL is evidence of the required behavior and the target must establish equivalent outcomes on MariaDB. |
| Migrate data | Company, user, membership and product records with stable IDs, plus approved audit history. Inventory balances require a confirmed external source because the Django schema has no stock ledger. |
| Archived | The owner directed removal of the Django backend, Next.js frontend, old Compose definition and legacy CI from the active tree after source recovery was verified. Historical planning files are preserved in the same archive. |

The accepted target changes the business engine from bespoke Django services on shared PostgreSQL tables to standard ERPNext posting within a Frappe site per tenant. SmartStock continues to own worker workflows and company authorization. Local Docker metadata identified named SmartStock verification volumes and the stock demo. Establish any production database inventory with the operator before data migration or disposal. [Target architecture](../architecture/target-architecture.md) · [Migration strategy](../migration/strategy.md)
