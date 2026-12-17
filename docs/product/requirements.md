# Product requirements

SmartStock ERP serves electronics retailers selling components, finished devices, bundles, custom PCs and repairs. The 17 December 2026 release decision prioritizes Germany, with German, EUR and Europe/Berlin as the target operating defaults. Preserve English and Arabic workflows. See the [release assessment](../market-readiness/RELEASE_READINESS.md) for evidence and open gates.

## German retail offer

Require multiple warehouses and branches, procurement, PC assembly, service and repair, returns, traceable inventory, online POS, cloud TSE, cash and standalone card payments. Retain ERPNext as the ledger authority. Finance must reconcile the DATEV export against an approved test destination. Use managed subscriptions and support both hosted and customer-installed delivery. Provider activation, hardware testing and specialist review remain separate decisions.

## Original Starter pilot and regression scenarios

The following customer profile, pricing hypotheses and single-warehouse measurements describe the earlier pilot. They do not cap the German offer.

[Decision #13](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/13) selects a PC retailer selling stocked components and building custom PCs. Seek 5–30 employees, one company, one warehouse, one or two storefronts, at least 20 daily orders and 500 active SKUs. Look for work split across paper, Excel, WhatsApp or basic accounting software. These are recruitment hypotheses.

The business owner approves the subscription. The warehouse manager evaluates the workflow with employees and technicians. Finance verifies the transfer into the existing accounting program. The primary benefit to test is faster picking while protecting picking and inventory accuracy. Use the [pilot gates](../pilot/runbook.md#buying-criteria) and [Starter terms](subscription-packaging.md#starter-price-test).

The following requirements need separate implementation and operator evidence.

- Use direct orders by default under ADR-0004. Retain seller files and support phone, messaging and storefront sales without requiring live integrations.
- Follow the [sales and fulfillment decision](sales-fulfillment.md) for customer records, quotes, counter collection, split shipments, carrier failures, cancellations, returns and customer updates.
- Reserve only available units and backorder shortages. Require explicit operator approval for partial dispatch. Record customer approval, original SKU, replacement and price difference before substituting.
- Follow the [warehouse operating rules and release scope](warehouse-operations.md) agreed in [#16](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/16). Preserve reservations across shelf moves. Require blind recounts, independent approval and audited corrections. Never allocate below zero available units.
- Show shortages on waiting builds. Start only after reserving every component. Quarantine failed parts, retain serial and failure history and reserve replacements. Link each finished PC serial to its build, installed serialized parts and sale for warranty lookup.
- Require supervisor approval to reverse a cancelled build. Inspect components before returning usable units to availability and isolate damaged units.
- Support phone and desktop workflows with standard USB scanners, phone cameras and manual entry. Require Arabic (RTL) and English for the Palestinian pilot and German before German launch, including operational screens, pick and parts lists, delivery notes and invoices.

The original Starter exclusions no longer defer procurement, multiple warehouses or repair management. Payroll, HR, advanced manufacturing, standalone CRM and accounting replacement remain outside the German launch criteria.

## Users

| User | Outcome |
|---|---|
| Warehouse employee | Find products by SKU or name, see their exact locations, receive stock, and collect items using a printed or on-screen pick list. |
| Dispatch employee | Confirm which goods leave the company, print the customer delivery note, and see the result immediately. |
| Assembly employee | See required parts and their locations, confirm component consumption, and record the finished device. |
| Finance user | Issue a shipment-linked invoice and reconcile its transfer to the company's accounting program. |
| Company administrator | Manage the catalog, locations and company-specific permissions, and review operational exceptions. |
| Owner | Switch between permitted companies in the tenant and verify stock, orders and audit history. |

## First release

1. Show product details, stock totals and quantities per location, including a company-defined code such as `40-10-2`. Show on-hand, reserved, unavailable and available quantities separately. Confirm the pilot units and precision before loading live stock.
2. Import Amazon seller-order files. Match seller SKUs to company products and keep unresolved lines visible for review. Confirming an order allocates available stock. An import retry preserves the single order and allocation.
3. Support both fulfillment paths. Pick stocked devices or the components of a bundle for dispatch. Pick components against an assembly work order when a device must be built, then dispatch the finished unit. Render an internal `Kommissionierliste` and a customer-facing `Lieferschein`.
4. Transfer picked goods to staging, update shelf counts, and post shipment once the goods leave. Issuing the invoice uses the shipment lines and leaves the shipment's stock effect intact. Track accounting synchronization and reconciliation separately from shipment status.
5. Issue customer invoices in ERPNext and send the approved invoice data to the accounting program chosen by the pilot company. Finance approval of the destination, account and tax mapping, and reconciliation is required for commercial use.
6. Require sign-in and enforce company roles in every operation. Test a single account switching between companies within its tenant and a second tenant's inability to access the first tenant's data.

## Release acceptance

- Run one imported order for a ready-made item or bundle and one order for a built-to-order device from import to dispatch and invoice. Include both ordinary stocked devices and bundles in integration tests.
- Demonstrate 5 pieces at `40-10-2`. A one-piece reservation leaves on-hand at 5 and available at 4. Confirmed picking leaves 4 on the shelf and 1 in staging. Dispatch brings company on-hand to 4. Printing, refreshing and repeating the same action each preserve the expected totals.
- Measure physical picking separately from list preparation and assembly in a reference warehouse. Repeat with a second warehouse, matching shelf codes and independently scoped staff. Agree the comparison method with the owner before baseline collection and record the purchase decision separately from release approval.

## Later delivery

Live Amazon ingestion follows the file import once seller authorization and permitted recipient data are available. Other marketplaces use the same order contract behind their own connectors. The [German roadmap](../market-readiness/MARKET_READINESS_ROADMAP.md) takes precedence over earlier module sequencing.
