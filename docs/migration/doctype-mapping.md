# Database and DocType mapping

The existing Django schema has global email users, companies, company memberships, company-scoped products and append-only audit events. The target MariaDB schema is created by Frappe and ERPNext. A logical export and import moves business data after validation.

| Existing record or requirement | Target | Mapping and validation |
|---|---|---|
| Django User | Frappe User at each authorized tenant site | Map legacy user ID and normalized email. Preserve reviewed status and provision a fresh account activation or reset. Establish new Frappe sessions. |
| Django Company | ERPNext Company and SmartStock company identity | Retain the company UUID and map it to the internal name, legal entity details and verified tenant site. Resolve required company and accounting configuration before activation. Each imported company needs a distinct ERPNext name and abbreviation; case-only differences do not make them distinct. |
| CompanyMembership | SmartStock Company Membership | Preserve legacy relationship, role, active state and prior access scope. Enforce one membership per company and user. An optional `warehouse_ids` list must contain unique IDs of warehouses in that company. Validate active ownership at the end of import. |
| Product | ERPNext Item, UOM and SmartStock catalog identity | Retain product UUID, visible canonical SKU, name, unit and active state. Map each company product to a separate ERPNext Item when the same visible SKU can refer to a different product. |
| Warehouse and location requirements | ERPNext Warehouse tree and SmartStock location identity | Map each group facility and each leaf stock position to a stable public UUID. Each location identifies its parent facility by `warehouse_id`. Visible codes such as `40-10-2` can repeat across facilities. |
| AuditEvent | Restricted legacy audit archive | Preserve source ID, company, actor or operator, timestamp, target reference and approved before/after data under the retention policy. Reconcile access and totals. |
| Future stock balances and movements | ERPNext Bin, Stock Ledger Entry and Stock Entry | The current repository has no Django implementation of these tables. Use approved opening-balance documents if stock is sourced from another system. |
| Order, assembly and billing | Sales Order, Pick List, BOM, Work Order, Delivery Note and Sales Invoice | Link site-owned document IDs to channel account and order, pick, transfer, assembly, dispatch, invoice and accounting transfer references. |

## Identity and compatibility rules

- Internal ERPNext Item identifiers are stable and site-wide. Use separate company catalog records so two companies retain a visible `RAM-001`. Preserve the legacy 64-code-point canonical SKU limit, trimming and uppercase rules and uniqueness across active and inactive records. Keep leading zeros and internal separators. Compare old and new canonical results during rehearsal, including accented strings and distinct composed/decomposed strings. Preserve public UUIDs so existing references can reconcile against ERPNext IDs. [ERPNext Item metadata](https://github.com/frappe/erpnext/blob/v16.62.0/erpnext/stock/doctype/item/item.json)
- Preserve location codes within each warehouse and prevent references to locations or items in the wrong company. Reject two imported warehouses or locations that derive the same ERPNext Warehouse name, including case-only differences. Choose stable internal Warehouse identifiers independent of the display code.
- Store the Finance-approved receipt rate on the company catalog record, in company currency per stock unit. Leave it unset when the source has no approved rate. Receipts for that product can start once the rate is configured.
- Import the original product unit representation under a reviewed UOM map. The existing `pcs` development unit maps to the validated ERPNext unit for pieces. Confirm all other units and quantity precision against inventory operations before accepting live opening stock.
- Use a unique source entity and source ID mapping to make retries deterministic. Maintain a separate unique operation reference for live receipt requests. Use a stable company and channel order key for imports, and a stable company, invoice and destination key for accounting transfers.
