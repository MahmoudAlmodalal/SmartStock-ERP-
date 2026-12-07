# Target architecture

SmartStock is designed as a modular Frappe application. Vue provides the company-facing experience. Frappe manages sessions, documents, jobs and the tenant site. ERPNext owns posted stock and accounting effects. MariaDB stores each site's records and Redis supports caching and background work. The archived Django application and retained PostgreSQL data provide the migration source.

## Request and transaction flow

```mermaid
flowchart LR
    Browser["SmartStock Vue application"]
    Gateway["HTTPS gateway and host routing"]
    App["SmartStock APIs and capabilities"]
    ERP["ERPNext documents and ledgers"]
    Database[("Tenant MariaDB database")]
    Worker["Site-scoped Frappe workers"]
    Accounting["Pilot accounting program"]
    Browser --> Gateway --> App --> ERP --> Database
    App --> Database
    Database --> Worker --> Accounting
```

The edge routes a validated host to one Frappe site. Each request resolves the session user, company membership and required capability before looking up business records. The browser sends its company UUID and an operation reference. The application resolves the internal ERPNext document names and returns only fields allowed for that operation. [Tenant isolation strategy](../security/tenant-isolation.md) · [API specification](../api/specification.md)

The application submits standard ERPNext documents through their supported lifecycle. Site-specific membership, catalog and location mapping, import identities, operation references, and integration delivery state live in SmartStock DocTypes. The application posts transactions and reads their results through ERPNext. Public stock totals come from the same ERPNext stock and reservation records. [Frappe Document API](https://docs.frappe.io/framework/user/en/api/document) · [ERPNext Stock Ledger](https://docs.frappe.io/erpnext/stock-ledger)

## Module responsibilities

| Module | Owns | Uses |
|---|---|---|
| Identity and organizations | Session access, company memberships, invitations and capabilities | Frappe User, SmartStock membership and audit |
| Catalog and warehouses | Company SKU and public location identity | ERPNext Item, UOM, Warehouse and mapped public identifiers |
| Inventory | Receipt authorization, operation references, quantities and movement history | Stock Entry, Stock Ledger Entry, Bin and Stock Reservation Entry |
| Orders and fulfillment | Import reconciliation, picking, staging and dispatch | Sales Order, Pick List, reservation, Stock Entry and Delivery Note |
| Assembly | Selection of the approved BOM and completion of a work order | BOM, Work Order, work-in-progress transfers and manufacture entries |
| Billing and accounting export | Invoice issuance, destination mapping and transfer status | ERPNext Sales Invoice and General Ledger, site-scoped delivery records |
| Reporting and notifications | Company-scoped views, exports and alerts | ERPNext source documents, Frappe jobs and private files |

For a receipt, claim the request reference, lock and validate current master records, submit the Stock Entry, and store the response and actor audit in the same transaction. Acquire locks in a consistent order. Use Frappe's request transaction and keep external calls outside it. Commit a pending transfer with the invoice, unique per company, invoice and destination within the site. Enqueue it after commit for prompt delivery. A periodic site job also scans pending transfers so a crash before enqueue cannot strand an invoice. Workers claim each transfer atomically before contacting the approved destination. [Frappe transaction model](https://docs.frappe.io/framework/user/en/api/database#database-transaction-model) · [Data and DocType mapping](../migration/doctype-mapping.md)

## Build and lifecycle

Build the dedicated `smartstock` app into an official Frappe Docker-based image with stable upstream references and a frontend lockfile. Keep the production image and application schema independent of the disposable ERP-001 demo. Use the same versioned application image for hosted and customer-installed delivery, with distinct settings, hosts, secrets and backup destinations. [Upstream compatibility](upstream-compatibility.md) · [Deployment guide](../deployment/guide.md)

Start qualification with Vue `3.5.47`, Frappe UI `1.2.0`, Tailwind CSS `3.4.19` and Vue Router `4.6.5` on Node 24. Lock the compatible Vite and TypeScript releases after peer dependency, type-check and production asset validation in ERP-002. [Vue package](https://www.npmjs.com/package/vue?activeTab=versions) · [Frappe UI manifest](https://raw.githubusercontent.com/frappe/frappe-ui/v1.2.0/package.json) · [Tailwind CSS package](https://www.npmjs.com/package/tailwindcss?activeTab=versions) · [Vue Router package](https://www.npmjs.com/package/vue-router?activeTab=versions)
