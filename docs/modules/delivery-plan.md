# Module delivery plan

ERP-002 delivers the first warehouse slice. FUL-001 extends it through picking, assembly and dispatch. FIN-001 issues the invoice and reconciles its transfer to the pilot's accounting program. [First-release requirements](../product/requirements.md) · [Roadmap](../roadmap.md)

| Module | First delivery | Acceptance |
|---|---|---|
| Dashboard | ERP-002 and FUL-001 show stock and orders awaiting work. Add sales, purchasing, aging and finance metrics as the source modules ship. | Filter each figure by company and reconcile against the source ERPNext documents. |
| Company and organization management | TEN-002 brings site and company onboarding, settings, invitations, switching and audited memberships. | Owner transfer, role changes, suspension and concurrent last-owner protection pass. |
| Products and catalog | ERP-002 seeds scoped products, and CAT-002 adds search, maintenance, barcodes, approved UOM and import. Add variants, pricing, suppliers and reorder rules as the related modules ship. | Reused visible SKU across companies remains independent. Archived products reserve their SKU and preserve history. |
| Warehouses | ERP-002 seeds facilities and locations, and WHS-002 adds tree management, warehouse access, location codes and inventory views. | A code can repeat across separate physical warehouses. Wrong company or location references fail. |
| Inventory | ERP-002 and FUL-001 cover receiving, reservations, transfers, history and dispatch. INV-003 adds reconciliation, counts, batches, serials, valuation, aging and projections. | Concurrent receiving and replay retain correct totals. Use authorized adjustments and reconcile against the ledger. |
| Sales | FUL-001 imports orders and posts picking and delivery. Extend with customers, quotes, price rules, discounts, invoices and returns. | Seller-account order dedupe and correct packet printouts. Confirm a complete order through dispatch and handle an authorized return before pilot release. |
| Manufacturing | FUL-001 covers one BOM and work order path. Add production planning, capacity and costing after the pilot. | Pick quantities match the BOM, and completion consumes components once and records the finished item. |
| Accounting | FIN-001 configures approved taxes and accounts, issues customer invoices and integrates one accounting destination. Expand to payments, statements, taxes, periods and multi-currency as required. | Finance matches invoice, tax amounts and posting once in the target program. |
| Purchasing | BUY-001 adds suppliers and orders, receipts, invoices, returns and approval rules. | A purchase flow ties receipt to stock and invoice to payables. |
| Reporting | RPT-001 adds scoped operational, financial and audit reports, exports, saved filters and scheduled output. | Report totals match ERPNext and private export permissions are checked at download. |
| Notifications | NTF-001 adds invitation, order, approval and low-stock events and preferences. | Deliver queued messages to the approved recipient once, with no cross-site data. |
| Settings and administration | ADM-001 expands company administration with numbering, approval, warehouse defaults, documents, integrations, operational logs and recovery controls. | Administrative changes are authorized, validated and audited. |

Amazon live sync follows the pilot file intake after seller approval and connector qualification. Later connectors reuse the same external order identity contract. Repair tracks customer-owned device custody separately from saleable stock. Its release order relative to wider manufacturing is an owner decision. [Fulfillment workflow](fulfillment.md) · [Compatibility evidence](../architecture/upstream-compatibility.md)
