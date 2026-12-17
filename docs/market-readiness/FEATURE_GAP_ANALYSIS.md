# Feature gaps for the German retail release

The [market comparison](COMPETITIVE_ANALYSIS.md) and [ADR-0007](../adr/0007-german-retail.md) prioritize one continuous history for an electronics order, its parts, service work and financial records. Existing capabilities must remain usable while gaps are closed.

| Priority | Area | Classification | Current boundary and decision |
|---|---|---|---|
| P0 | Tenant and warehouse access | Partially implemented | Separate tenant databases, explicit company access and delegated picking and shipping exist. Exercise revoked sessions, files, caches, search, background work, exports and all document families at two branches. |
| P0 | Inventory and warehouses | Partially implemented | Add operational put-away and reservation-preserving inter-warehouse transfers, dispute resolution, full counts and warehouse-specific exceptions. Preserve serial and batch identity, staging and quarantine. |
| P0 | Sales | Partially implemented | Preserve quotes, file imports, direct sales, PC builds and returns. Complete delegated approvals, substitution evidence, credits, customer limits and branch-level allocation conflicts. |
| P0 | Procurement | Partially implemented | Confirm partial receipts and matching against native stock and invoices. Complete RFQ comparison, approval thresholds and partial billing before advertising three-way matching. |
| P0 | POS | Missing integrated register | Standalone card confirmation and split receipts against invoices are building blocks. An online cashier workspace still needs branch-bound shifts, float, cash movements, voids, refund handling, signed receipts, DSFinV-K export, outages and close. |
| P0 | Accounting | Partially implemented | Use native GL and immutable export evidence. Verify ledger balance, reversals, periods, historical VAT, supplier and customer allocations, external DATEV import and recovery together. Bank reconciliation, fixed assets and statutory statements need a separate native ERPNext qualification. |
| P0 | Germany | Partially implemented | German UI, EUR and DATEV configuration exist. Validate XRechnung and ZUGFeRD issuance, receipt and retention, local pricing, cloud TSE and the accountant's import. No regulatory sign-off. |
| P0 | Repairs and service | Partially implemented | Exercise diagnosis-only access, supervisor exceptions, customer consent, serialized replacements, warranty and custody with a real service desk. |
| P0 | Billing and deployment | Partially implemented | Private subscription events cover operator-managed contracts and warehouse expansion. No self-service billing, automatic collections or platform-wide dashboard. Qualify restore, licensing, update and support boundaries in both environments. |
| P0 | User experience | Broken in source captures | Original repair overflow, quick-order collapse and portal error copy have fixes with targeted tests. Complete device, screen-reader, keyboard and all-state eight-width review. |
| P1 | CRM | Partially implemented | Customer history, pricing and portal precede pipeline, segmentation, loyalty, follow-ups and retention analysis. Validate demand before expanding. |
| P1 | Reporting and automation | Partially implemented | Add role-specific saved analyses, scheduled delivery, actionable exceptions and job monitoring. Define all drill-down and custom metrics with source, date basis, currency and reversal rules. |
| P1 | Replenishment and traceability | Implemented but unverified at operating scale | Measure current reorder rules and aging. Test expiry, FEFO/FIFO removal, packaging conversions, stock value and landed cost across real product mixes before expanding automation. |
| P2 | Manufacturing | Partially implemented | Existing PC assembly is launch scope. Broader MRP, WIP, scrap, quality and costing remain industry-specific. |
| P2 | HR and payroll | Not applicable to launch | Evaluate separately with appropriate country-specific payroll expertise. No payroll commitment. |
| P2 | AI | Missing from the qualified offer | First benchmark deterministic demand and duplicate checks. Later compare OCR, natural-language reports and forecasting on authorized datasets. Never grant generated text posting authority. Require scoped retrieval, validation, human review, cost limits, timeouts and a fallback. |

**Evidence rules.** Fully implemented and verified requires a passing operational scenario on the candidate. Implemented but unverified includes functions exercised only under simulation or missing critical acceptance evidence. Partially implemented identifies an incomplete path. Broken records a reproduced failure. Missing means no qualified end-to-end capability was identified. Duplicated and obsolete require proof of equivalent behavior or retirement. Identical screenshot hashes alone do not establish either condition. Not applicable means the surface is deliberately outside that gate.

## Report definitions

- Stock on hand, reserved and value sum eligible ERPNext Bin records for the selected company and authorized locations. Quarantine quantities are unavailable. Value is hidden for staff without valuation access. A current stock snapshot and a historical invoice period have different time bases.
- Waiting orders use the server's waiting states. Open purchases count draft and partially received orders. Sales and purchase totals aggregate submitted linked invoices and credits by currency and inclusive posting dates, counting each reference once.
- Gross receipts count submitted cash and card Payment Entries linked to SmartStock receipts for the same company and posting day. Compare observed gross less recorded gross in the same currency and tender. Cash includes deposits. Exclude fees, cash refunds and terminal settlement. Do not use this metric as net collections.
- Gross profit and contribution follow the [repository glossary](../../GLOSSARY.md). Verify the underlying cost and freight allocations against the [Finance examples](../pilot/finance-acceptance.md) before customer reporting.
