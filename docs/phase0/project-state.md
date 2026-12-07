# SmartStock ERP project state

**ARC-003 Phase 0 planning is complete as of 7 December 2026.** The accepted target is a dedicated SmartStock Vue interface with Frappe and ERPNext v16. The owner directed removal of the Django and Next.js source from the active tree. The verified recovery bundle preserves the application for migration and behavioral parity. [Existing-system discovery](discovery.md) · [Project roadmap](../roadmap.md)

## Verified work

| Task | Evidence |
|---|---|
| FND-001, AUTH-001 and TEN-001 | Local foundation, browser sessions, company access and ownership protection were approved. |
| PRD-001 | The local product catalog was approved. It retains SKU identity and archived products and records catalog changes in the audit log. |
| ERP-001 | An isolated ERPNext fixture proved receipts of 10 and 5 pieces at two locations, transfer and cancellation, and authenticated access to the posted ledger and resulting quantities. |
| ARC-003 | All 15 required documents are indexed. The Git checkpoint restored all 138 baseline files, including uncommitted work. The restored source passed 29 PostgreSQL tests and three browser scenarios. The ERP-001 HTTP balance and ledger check passed again. |
| LEGACY-001 | The owner directed removal of 131 verified legacy source and configuration files from the active tree. The recovery bundle and verification database volumes were retained. |
| ERP-002A | The pinned Frappe runtime passed installation, repeat migration, site-routed HTTPS and a scheduler-to-worker check. The development site and ERP-001 data survived qualification. [Runtime evidence](../testing/erp-002a.md) |

[Verification evidence](../testing/verification-evidence.md)

## Decisions for the first release

- Each independent customer organization has a Frappe site. Users sign in to their tenant and can switch among its legal companies using one account and company-specific memberships.
- Start with a warehouse pilot and file imports of Amazon seller orders. Support ready-made or bundled device fulfillment and assembly to order. The workflow covers pick lists, staging, dispatch, customer delivery notes and the invoice.
- ERPNext owns the stock effects and invoice. SmartStock sends approved invoice data to the company's accounting program. Release supports both hosted and customer-installed deployments with a single application image.
- The documentation is English Markdown. The product defaults to German and supports English and Arabic with RTL. The superseded planning documents are preserved in the [source checkpoint](../testing/verification-evidence.md#source-recovery-checkpoint).

[Architecture decisions](../decisions/architecture-decisions.md) · [Product requirements](../product/requirements.md)

## Open release gates

| Gate | Required evidence |
|---|---|
| Legacy source recovery | The local bundle is verified. Operations still needs to record an approved private off-host copy and restore it on a separate machine. [Recovery procedure and evidence](../testing/verification-evidence.md#source-recovery-checkpoint) |
| ERP-002 candidate | Verify site and company scope, same visible SKU, role enforcement, receipt replay and quantity consistency. |
| Pilot accounting | Identify the accounting software and supported transfer method. Approve mapping and reconcile an invoice before live use. |
| Pilot warehouse | Confirm location codes, unit and precision requirements, existing stock source, order format and measurement baseline. |
| Amazon automation | Confirm seller account and marketplace authorization, approved data fields, and current connector support. |
| Customer cutover | Confirm replacement parity and completion of the pilot, approval of cutover and restoration, and verified backups of any customer data. |

Continue ERP-002 with [phase 02 tenant fixtures and access](../plans/02-tenant-fixtures-and-access.md) on the qualified development runtime. The [phase plan index](../plans/README.md) covers the remaining work through receiving acceptance.
