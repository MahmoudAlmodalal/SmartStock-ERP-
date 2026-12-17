# Architecture decision records

The [German retail release decision](../adr/0007-german-retail.md) updates the release boundaries of ADR-0004 and ADR-0005. The technical ownership of stock, accounting and tenant data remains unchanged.

These decisions were accepted during the planning discussion on 7 December 2026. Acceptance establishes the design direction. Implementation and release gates are tracked separately.

## ADR-0001 — Use Frappe and ERPNext for the target application

The release spans picking, stock reservations, assembly, shipping and billing. A dedicated `smartstock` Frappe app with a Vue interface can use the ERPNext document and ledger model across those workflows. The Django and Next.js alternative retains existing authentication and catalog behavior but would require developing and maintaining more of the order-to-invoice chain. The local Django baseline and its acceptance cases are the source for migration and compatibility. [Discovery](../phase0/discovery.md) · [Target architecture](../architecture/target-architecture.md)

## ADR-0002 — Use one Frappe site per independent tenant

One business can operate several legal companies. Independent customer organizations require separate databases, site files and recovery boundaries. Employees can use one site account to switch between companies where they hold membership. Shared-site deployment has lower site-management overhead, while separate sites make isolation and restore boundaries explicit. Automate tenant provisioning and upgrades to manage the additional operations. [Tenant isolation strategy](../security/tenant-isolation.md)

## ADR-0003 — Use ERPNext as the source of stock and billing truth

SmartStock maintains operation references and projects ERPNext balances to its screens. Order confirmation reserves units, confirmed picks move units to staging, and dispatch removes units from the company. Work Orders consume components and produce finished devices. The shipment-linked Sales Invoice issues the bill with `Update Stock` disabled. These event boundaries keep quantity changes and accounting traceable through the documents that caused them. [Fulfillment workflow](../modules/fulfillment.md) · [Sales Invoice](https://docs.frappe.io/erpnext/sales-invoice)

## ADR-0004 — Direct sales and company-selected accounting exports

Revised 15 December 2026. Direct orders are the default intake for store and messaging sales. Quotes, seller files and authorized SP-API ingestion remain available. Each intake uses the same stock reservation and fulfillment pipeline. ERPNext issues invoices in the agreed currency. A company can export posted documents through a mapped CSV/XLSX file or an approved DATEV profile. Sites with automatic delivery retain their connector. An invoice can belong to only one active export or confirmed transfer. A deployment with an unverified connector can exercise the warehouse workflow in staging. Pilot release requires financial reconciliation in the selected program. [Product requirements](../product/requirements.md) · [Delivery plan](../modules/delivery-plan.md)

## ADR-0005 — Support hosted and customer-installed delivery

The first commercial release must work as a hosted service and as a customer installation. Use one release image and test installation, upgrade, backup and recovery in both environments. The customer-installed release also requires review of third-party license obligations and the corresponding distribution materials. [Deployment guide](../deployment/guide.md)

## ADR-0006 — Archive the Django and Next.js source before ERP-002

The owner directed source retirement on 7 December 2026, after the recovery bundle and restored regression baseline had been verified. The active repository now carries the Frappe implementation plan and historical evidence. Restore the archive when legacy behavior or source data is needed. Production cutover retains its migration, parity and recovery gates. [Source retirement evidence](../testing/verification-evidence.md#legacy-001-source-retirement-7-december-2026)
