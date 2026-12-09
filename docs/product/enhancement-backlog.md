# SmartStock enhancement backlog

**Status:** prioritization proposal for the pilot-to-scale period, December 2026. This document is not committed scope. The owner selects what ships, and each selected item still needs its own phase plan with acceptance criteria in the style of the [phase plans](../plans/README.md).

This backlog extends the [roadmap](../roadmap.md) and the [module delivery plan](../modules/delivery-plan.md) with the capabilities that make SmartStock more valuable to electronics businesses and give a tenant a reason to subscribe, expand or stay. It treats the [product requirements](../product/requirements.md) as the pilot baseline and the [glossary](../../GLOSSARY.md) as its vocabulary.

## How to read this backlog

| Field | Meaning |
|---|---|
| ID | Roadmap-style identifier: a three-letter module family and a number. An existing ID is reused where the roadmap already owns the capability; a new ID extends that family. |
| Pillar | The product area that owns the outcome. |
| Customer value | The job a tenant, company, membership role or customer gets done. It is qualitative, not a measured market claim. |
| Effort | S (days to two weeks), M (several weeks), L (about a quarter for a small team), XL (multi-quarter; needs its own plan). |
| Revenue impact | Low, medium or high: how strongly the item creates a reason to subscribe, expand or renew. It is a qualitative judgment. |
| Dependencies | Roadmap or backlog IDs that must be stable first. |
| Target | Q1 pilot-proof, Q2 differentiate or Q3 scale. Quarters are themes, not dated promises. |

Every item is company-scoped and tenant-isolated. A membership role decides who may perform each action, postings are audited, and German (default), English and Arabic (RTL) remain supported.

## Prioritization principles

1. **Pilot-proof before differentiate.** A warehouse must trust on-hand, reserved, unavailable and available quantity before advanced features matter.
2. **Electronics depth over generic ERP breadth.** Serial or IMEI identity, warranty, repair, assembly and multi-channel sales are the jobs this industry actually has.
3. **Every workflow ends in a document.** A shipment ends in a delivery note; a sale ends in a sales invoice; a return ends in a credit note; a repair ends in a service document.
4. **The warehouse floor is the primary user.** Scanning, labels and a pick list that works on a tablet matter more than another settings screen.
5. **Reuse ERPNext where it is sound.** SmartStock builds the workflow, permissions and experience around the document model instead of replacing it.
6. **Subscriptions follow adoption.** A feature used every day retains better than a feature demonstrated only during the sale.

## Roadmap anchors

Existing IDs remain the foundation. New IDs extend them rather than creating a parallel backlog.

- **ERP-002, APP-001, TEN-002 and CAT-002** are the platform base. Scanner work builds on the app shell, the membership model and catalog barcodes.
- **WHS-002 → WHS-003.** Warehouse and storage location management gains scanning, mobile picking and label printing.
- **FUL-001 → FUL-002, FUL-003 and SHP-001.** Order import, picking, staging and dispatch gain returns, smarter import matching and carrier labels.
- **INV-003 → INV-004 and INV-005.** The delivery plan already assigns serials, batches, valuation and aging to INV-003; this backlog makes serial traceability and cycle counting explicit.
- **FIN-001 → FIN-002 and FIN-003.** Invoice issuance gains DATEV export, GoBD archiving and structured e-invoicing.
- **BUY-001 → BUY-002.** Purchasing gains reorder suggestions on top of the supplier, receipt and invoice loop.
- **MFG-001 → MFG-002 and MFG-003.** One assembly path becomes a workbench, then advanced planning and costing.
- **RPT-001 → RPT-002; NTF-001 → NTF-002; ADM-001 → ADM-002.** Reporting, notifications and administration each get a second delivery.
- **AMAZON-001 → MKT-001 → MKT-002.** Amazon live sync is the first connector; the shared connector framework and channel stock sync follow.
- **PILOT-001 and REL-001** define the measurement baseline and the release gate. **MIG-001** remains the data migration path; FUL-003 improves order-file intake, not migration.

## Master backlog

| ID | Enhancement | Pillar | Customer value | Effort | Revenue impact | Dependencies | Target |
|---|---|---|---|---|---|---|---|
| **WHS-003** (extends WHS-002) | Scanner-first warehouse UI: barcode/QR scanning for receipt, pick, staging and count; mobile PWA; offline-tolerant pick lists; label printing for products and storage locations | Warehouse execution | Warehouse employees scan instead of typing, so the pick list is faster and picking errors drop on the floor | L | High | APP-001, CAT-002 (barcode), WHS-002, FUL-001 | Q1 · pilot-proof |
| **FUL-002** (extends FUL-001; Sales) | Returns and RMA: return authorization, receipt into a quarantine storage location, inspection, restock or scrap, credit note link | Fulfillment | Completes the sales cycle and satisfies the delivery plan's "authorized return before pilot release" acceptance | M | Med | FUL-001, FIN-001, INV-003, WHS-002 | Q1 · pilot-proof |
| **SHP-001** (new) | Shipping carrier integration: DHL, DPD and UPS label creation and tracking numbers on the delivery note; carrier credentials per company | Fulfillment | Dispatch stops copying addresses into carrier portals, and the customer receives tracking | M | High | FUL-001, TEN-002 | Q1 · pilot-proof |
| **RPT-002** (extends RPT-001) | Operations dashboard and reports: stock aging, slow movers, margin by product, warehouse KPIs, saved filters and scheduled CSV export | Intelligence and reporting | The owner sees whether the warehouse is improving, and the pilot can measure pick time, errors and inventory variance | M | High | RPT-001, FUL-001, FIN-001, INV-003 | Q1 · pilot-proof |
| **NTF-002** (extends NTF-001) | Notification engine: low stock, stuck orders, failed invoice sync and return aging; per-company channel preferences and digest | Intelligence and reporting | Operational exceptions surface before a customer notices, and invoice sync failures stop being silent | M | Med | NTF-001, FUL-001, FIN-001, INV-003 | Q1 · pilot-proof |
| **INV-005** (extends INV-003) | Cycle counting: count plans by warehouse and storage location, ABC frequency, variance approval, posting and history | Inventory and traceability | Keeps on-hand quantity trustworthy without shutting the warehouse for a full stocktake | M | Med | INV-003, WHS-002, WHS-003 | Q1 · pilot-proof |
| **INV-004** (extends INV-003) | Serial/IMEI and lot tracking end to end: capture at receipt, reserve to the order, consume in assembly, ship, carry onto the sales invoice; warranty expiry per serial | Inventory and traceability | The defining electronics requirement: know which device went to which customer and when its warranty ends | XL | High | INV-003, FUL-001, MFG-001, WHS-003 | Q2 · differentiate |
| **MFG-002** (extends MFG-001) | Assembly workbench: "can I build N?" shortage view, component reservation, kit staging and labor capture | Manufacturing | Makes built-to-order electronics efficient and records true assembly cost | L | High | MFG-001, FUL-001, INV-004 | Q2 · differentiate |
| **MKT-001** (AMAZON-001 is the first connector) | Marketplace connector framework: Kaufland, OTTO, eBay and Shopify reuse the external order identity contract; connector health and replay | Commerce channels | A seller can add a channel without changing the fulfillment core, and each connector is an expansion lever | L | High | AMAZON-001, FUL-001, ADM-001 | Q2 · differentiate |
| **FIN-002** (extends FIN-001) | DATEV export and GoBD-compliant archiving: export batches, document archive, retention and retrieval | Finance and compliance | Finance keeps its DATEV workflow and documents stay audit-safe for German customers | M | High | FIN-001, ADM-001, REL-001 | Q2 · differentiate |
| **FIN-003** (extends FIN-001) | E-invoicing: structured invoice formats (XRechnung/ZUGFeRD) and reliable invoice delivery | Finance and compliance | Keeps German B2B invoicing usable as structured e-invoicing expectations grow | M | High | FIN-001, ADM-001 | Q2 · differentiate |
| **BUY-002** (extends BUY-001) | Reorder suggestions: min/max or demand-based suggestions, supplier lead time and draft purchase orders | Purchasing | Prevents stockouts on fast movers and connects purchasing to actual demand | M | Med | BUY-001, INV-003, RPT-002 | Q2 · differentiate |
| **SAL-001** (Sales) | Customer price lists, quotes and order discounts | Commerce channels | Gives B2B customers negotiated pricing and makes the portal useful | M | Med | CAT-002, FUL-001 | Q2 · differentiate |
| **ADM-002** (extends ADM-001) | Approval rules and audit export: purchase, price, discount, return and credit approvals; immutable audit export | Platform and governance | Owners can delegate authority without losing control | M | Med | ADM-001, TEN-002, BUY-001, FUL-002 | Q2 · differentiate |
| **FUL-003** (extends FUL-001) | AI-assisted import reconciliation: fuzzy match marketplace lines to SKU, suggest mappings and learn per company | Fulfillment | Cuts onboarding time for messy marketplace files and reduces manual review | M | Med | FUL-001, CAT-002 | Q2 · differentiate |
| **REP-001** (new) | Repair and service: customer-owned device custody, intake with serial and condition, repair status board, parts consumption, labor and service invoice | Service operations | Opens a service revenue line and tracks custody separately from saleable stock | XL | High | INV-004, FIN-001, TEN-002 | Q3 · scale |
| **POR-001** (new) | B2B customer portal: order status, delivery note and invoice download, return requests, serial and warranty lookup; German, English and Arabic | Customer experience | Reduces support load and makes SmartStock part of the customer's daily workflow | L | High | FUL-001, FIN-001, FUL-002, SAL-001, TEN-002 | Q3 · scale |
| **API-001** (new) | Open API and webhooks: documented REST endpoints, per-company API keys, signed webhooks for order, stock and invoice events | Platform and governance | Lets customers connect webshops, accounting and BI without custom work | L | High | FUL-001, FIN-001, ADM-001, REL-001 | Q3 · scale |
| **MKT-002** (extends MKT-001) | Channel stock and price sync: push available quantity and prices to connected marketplaces | Commerce channels | Prevents overselling across channels, the main pain of multi-channel sellers | L | High | MKT-001, INV-003 | Q3 · scale |
| **MFG-003** (extends MFG-001) | Advanced manufacturing planning: capacity calendar, multi-level bill of materials, work-center load and production costing | Manufacturing | Serves larger electronics assemblers and raises the product ceiling | XL | Med | MFG-001, MFG-002, FIN-001 | Q3 · scale |

## Top 10 ranked

1. **WHS-003 · Scanner-first warehouse UI.** The warehouse employee is the daily user, and scanning is the difference between a system that is trusted on the floor and one that is bypassed. It also produces the clean scan data that serial tracking, cycle counting and returns depend on.
2. **INV-004 · Serial/IMEI and lot tracking.** Serial identity plus warranty expiry is the defining electronics requirement; it turns stock into traceable devices. It also unlocks repair, RMA and portal warranty lookup without a second data model.
3. **FUL-002 · Returns and RMA.** A sale is not complete until a return can be handled, and the delivery plan already requires an authorized return before pilot release. It protects the pilot customer from a dead end and makes the credit-note path real.
4. **SHP-001 · Shipping carrier integration.** Dispatch is where the product meets the customer, and carrier labels plus tracking numbers remove the most visible manual step. It also creates the shipment event stream that notifications and the portal can use.
5. **REP-001 · Repair and service.** Service expands the relationship beyond product sales and uses customer-owned device custody, which generic ERP stock cannot model cleanly. It is a strong differentiator for electronics dealers and repair shops.
6. **RPT-002 · Dashboard and core reports.** Owners renew software they can measure, and the pilot itself needs baseline pick time, error rate and inventory variance. Aging, slow movers and margin by product turn warehouse data into buying decisions.
7. **MKT-001 · Marketplace connector framework.** Multi-channel sellers grow by adding channels, and each connector is a natural expansion lever. Reusing the Amazon identity contract keeps the fulfillment core stable while the channel count grows.
8. **FIN-002 · DATEV export and GoBD archiving.** Finance and audit documentation are part of the German buying conversation, and without them larger customers cannot standardize on SmartStock. It also removes recurring custom work from each onboarding.
9. **POR-001 · B2B customer portal.** A portal makes SmartStock part of the customer's routine and deflects order-status and document requests. It is also the natural home for return requests and warranty lookup.
10. **MFG-002 · Assembly workbench.** Built-to-order electronics needs a shortage view and component reservation, not just a bill of materials. Labor capture turns assembly into a cost number the owner can trust.

**Next five:** NTF-002 (small effort, high operational leverage), INV-005 (trust in on-hand quantity), FIN-003 (structured e-invoicing), API-001 (partner ecosystem) and BUY-002 (stock health).

## Metric vocabulary

The quarter tables use these metric names consistently. Each metric should be company-scoped and compared with the baseline agreed during onboarding, as described for PILOT-001.

| Metric | Definition |
|---|---|
| Activation | Days from tenant creation to the first dispatched order. |
| Pick productivity | Order-import-to-pick-list time and picks per hour. |
| Pick error rate | Pick lines corrected after confirmation divided by confirmed pick lines. |
| Inventory variance | Absolute difference between recorded and counted on-hand quantity, valued at the approved rate. |
| Scan adoption | Share of receipt, pick and count lines confirmed by a scan instead of manual entry. |
| Serialized unit coverage | Share of serial-tracked units with a serial on receipt, shipment and sales invoice. |
| Trace completeness | Share of serials with an unbroken receipt-to-invoice chain, including assembly lineage. |
| Stockout rate | Requested order lines that cannot be reserved from available quantity. |
| Days of inventory | On-hand quantity divided by recent daily demand, by SKU. |
| Slow-mover share | Share of on-hand value with no shipment in the aging window. |
| Count coverage | Share of storage locations counted in the cycle-count period. |
| Dispatch time | Time from pick completion to posted shipment. |
| Label success rate | Carrier labels generated successfully on the first attempt. |
| Tracking coverage | Shipped delivery notes with a tracking number. |
| Return cycle time | Days from return receipt to restock, scrap or credit note. |
| Repair turnaround | Days from device intake to customer pickup or shipment. |
| Custody variance | Customer-owned devices on hand versus devices recorded as in custody. |
| Marketplace order share | Share of imported marketplace orders processed through SmartStock. |
| Oversell incidents | Orders accepted on a channel after available quantity was already committed elsewhere. |
| Invoice sync failure rate | Sales invoices whose transfer to the accounting destination needs intervention. |
| DATEV acceptance rate | Export batches accepted by the finance destination without manual correction. |
| E-invoice pass rate | Structured invoices that validate against the chosen format on the first submission. |
| Portal adoption | Active customer contacts that used the portal in the period. |
| Support tickets per tenant | Customer-reported issues normalized by tenant. |
| API integration count | Active per-company API consumers and webhook subscriptions. |
| Module attach rate | Share of tenants using a given module or backlog capability. |

## Quarterly themes

### Q1 · Pilot-proof

**Theme:** make one warehouse trustworthy and measurable.

**Exit criteria:** the pilot can receive, pick, stage, dispatch with a carrier label, handle an authorized return, count a storage location, and review the numbers without a spreadsheet.

| ID | Moves these metrics | Why this quarter |
|---|---|---|
| WHS-003 | Scan adoption, pick error rate, pick productivity | The PILOT-001 baseline is only meaningful if the floor uses the system instead of paper. |
| FUL-002 | Return cycle time, restock accuracy, credit note match | The delivery plan requires an authorized return before pilot release. |
| SHP-001 | Label success rate, dispatch time, tracking coverage | Dispatch is the last manual step in the pilot day. |
| RPT-002 | Inventory variance, pick error rate, weekly active dashboard users | The pilot must record baseline pick time, errors and variance and reconcile each figure to ERPNext. |
| NTF-002 | Exception detection time, stuck order count, notification delivery success | A small team with many exceptions cannot afford silent failures. |
| INV-005 | Count coverage, inventory variance, adjustment value | Trust in on-hand quantity is the precondition for every later feature. |

### Q2 · Differentiate

**Theme:** make SmartStock the electronics system, not only a warehouse.

**Exit criteria:** a serialized device is traceable from receipt to sales invoice; an assembled device can be built with a shortage check; a second sales channel is live; a German finance team can export and archive; a B2B customer has a price list.

| ID | Moves these metrics | Why this quarter |
|---|---|---|
| INV-004 | Serialized unit coverage, trace completeness, warranty lookup time | It is the backbone for repair, returns and portal warranty lookup. |
| MFG-002 | Build cycle time, stockout rate on components, labor capture rate | Built-to-order is a first-class electronics path, and labor needs a number. |
| MKT-001 | Marketplace order share, channels per tenant, import review rate | Growth comes from adding channels, and each connector is an expansion lever. |
| FIN-002 | DATEV acceptance rate, archived document coverage, month-end close time | German finance and audit work needs the export and the archive. |
| FIN-003 | E-invoice pass rate, rejected invoices, invoice delivery time | Structured e-invoicing is part of the German B2B conversation. |
| BUY-002 | Stockout rate, days of inventory, suggestion acceptance rate | Purchasing should react to demand, not memory. |
| SAL-001 | Price list coverage, quote-to-order conversion, pricing errors | The portal and B2B sales need negotiated prices. |
| ADM-002 | Approval cycle time, unauthorized action incidents, audit export turnaround | Delegation without control blocks larger companies. |
| FUL-003 | Auto-match rate, manual review lines per order, onboarding time | Messy marketplace files are the first onboarding friction. |

### Q3 · Scale

**Theme:** expand from one warehouse to a multi-channel, service-inclusive business.

**Exit criteria:** repair runs on the same serial backbone; customers self-serve documents and returns; partners integrate through the API; channel stock does not oversell; manufacturing planning covers capacity.

| ID | Moves these metrics | Why this quarter |
|---|---|---|
| REP-001 | Repair turnaround, custody variance, repair margin, module attach rate | Service is a second revenue line and a retention hook. |
| POR-001 | Portal adoption, support tickets per tenant, return cycle time | The portal turns SmartStock into the customer's daily tool. |
| API-001 | API integration count, webhook delivery success, module attach rate | An ecosystem cannot grow through custom work. |
| MKT-002 | Oversell incidents, marketplace order share, stockout rate | Multi-channel sellers need one available quantity across channels. |
| MFG-003 | On-time build rate, days of inventory on components, module attach rate | Larger assemblers need planning, not only execution. |

## Packaging hypotheses

These are hypotheses for the owner, not a price list. They show how the backlog clusters into a subscription story; German compliance items may belong in every German plan rather than in an upsell. Tier design, add-ons and metering are detailed in [subscription packaging](subscription-packaging.md).

| Package theme | Backlog items | Story |
|---|---|---|
| Core warehouse | WHS-003, FUL-002, SHP-001, RPT-002, NTF-002, INV-005 | Every tenant needs a trustworthy warehouse and a measurable pilot. |
| Traceability and control | INV-004, FUL-003, ADM-002 | Electronics identity, cleaner onboarding and delegated authority. |
| Commerce | MKT-001, MKT-002, SAL-001, POR-001 | Sell on more channels and serve the customer after the sale. |
| Service and manufacturing | REP-001, MFG-002, MFG-003 | Deeper operational value for assemblers and repair shops. |
| Integration and compliance | API-001, FIN-002, FIN-003 | Larger tenants, partners and the German finance stack. |

A connector can also be sold as an add-on: the first marketplace connector is part of the commerce package, and each additional channel is a separate subscription line.

## Sequencing and dependencies

- **Do not start offline picking before the online pick flow is stable.** WHS-003 needs CAT-002 barcodes and WHS-002 location labels, and offline conflict handling should follow a working online pick list.
- **INV-004 must precede REP-001, serialized returns and portal warranty lookup.** Building repair on a separate device register would create two sources of truth.
- **FUL-002 must precede POR-001 return requests and ADM-002 return approvals.** The portal should expose a workflow that already works internally.
- **MKT-001 needs the AMAZON-001 identity contract and FUL-001 dedupe.** MKT-002 then needs reliable available quantity from INV-003.
- **FIN-002 and FIN-003 need FIN-001 posting and ADM-001 settings.** Export and archive should consume posted documents, not drafts.
- **POR-001 needs SAL-001 and the TEN-002 membership model.** Decide whether customer contacts become limited memberships or a separate contact model before building the portal.
- **API-001 should follow stable domain contracts, not lead them.** Publish endpoints for workflows that already have acceptance tests, and version them from day one.

## Open decisions

| Decision | Why it matters | Suggested owner |
|---|---|---|
| Returns policy: restock to the original storage location or inspect in quarantine first? When is the credit note issued? | It changes available quantity, valuation and the customer's expectation. | Warehouse and Finance |
| Repair custody: valuation, liability and insurance for customer-owned devices | Custody must stay out of saleable available quantity and be auditable. | Owner and Finance |
| GoBD archive provider, retention, encryption and restore | The archive is a long-lived commitment and must survive upgrades. | Owner and Finance |
| DATEV export shape and who accepts it | The finance destination decides the format and reconciliation steps. | Finance |
| Carrier accounts: customer-owned credentials or SmartStock-managed? | It changes onboarding, liability and support. | Owner |
| First additional marketplace: Kaufland, OTTO, eBay or Shopify? | The pilot tenant's channel mix should decide, not the framework. | Owner and Sales |
| Portal identity: limited memberships or a separate customer-contact model? | It affects security, invitations and permission review. | Security and Product |
| API contract: versioning, rate limits, webhook retry and idempotency | Partners build on it, so breaking changes are expensive. | Engineering |
| Serial model: one serial per device, lot for accessories, assembled-device lineage | It determines warranty, repair and return history. | Product and Warehouse |

## Explicit non-goals

SmartStock integrates with the company's accounting rather than replacing it. The backlog does not aim at a full MRP/APS suite, payroll, a point of sale, a CRM, marketplace listing content or advertising management, or a second general ledger. Those jobs belong to the accounting program, the marketplace or a dedicated tool; SmartStock should exchange clean documents with them.
