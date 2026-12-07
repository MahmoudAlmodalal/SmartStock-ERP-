# Product requirements

SmartStock ERP serves electronics businesses that need to know what is in stock, where it is stored, and what to pick for each sales order. The first customer pilot covers one warehouse and supports ready-made devices, bundles, and devices assembled to order. The initial market is Germany and Europe. German is the default language, with English and Arabic available and EUR the default company currency.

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
- Use one pilot warehouse. Compare order-import-to-pick-list time, picking errors, and physical-to-system inventory variance against the company's current process. Establish baseline values during onboarding and agree the target with the pilot owner before go-live.

## Later delivery

Live Amazon ingestion follows the file import once seller authorization and permitted recipient data are available. Other marketplaces use the same order contract behind their own connectors. The [module plan](../modules/delivery-plan.md) retains purchasing, inventory valuation, advanced manufacturing, reports, notifications, administration, and repair custody as follow-on capabilities.
