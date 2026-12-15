# Fulfillment workflow

SmartStock tracks inventory from location-level receiving through order, pick, assembly when required, dispatch and invoice. The first pilot uses one warehouse with real location codes and a designated staging location.

## Receiving

1. Authorize the user for the company and warehouse. Require a positive exact decimal quantity, valid IDs and the expected unit. The fixture uses whole `pcs`. Quantities and precision for other units require pilot approval.
2. In one transaction claim the unique company and operation reference. A repeat with the same canonical input returns the original receipt after current access is checked. A repeat with different input returns an idempotency conflict. Use current locking reads for a conflicting claim or master change.
3. Verify product, warehouse and location access and membership again as needed within the transaction. Verify the location belongs to the chosen warehouse. Check activity and compare the stored unit with the submitted unit. A unit mismatch requires a review and a newly confirmed operation for a new receipt.
4. Choose the approved product rate, enter a unit cost and currency, or select a line from an open ERPNext Purchase Order. Enter quantities in stock units. For a partial purchase, the next receipt shows the remaining units. For foreign ad-hoc costs, check the ERPNext buying rate and converted amount. An Administrator or Owner with receiving access must explicitly confirm a zero cost.
5. Submit a Purchase Receipt for a native PO or a Material Receipt Stock Entry for an ad-hoc delivery. Record the receipt snapshot and actor. The receipt, operation record and audit commit together. The product's stock unit is fixed after its first movement. A concurrent unit change follows the same product-lock discipline as receiving. [Product and location mapping](../migration/doctype-mapping.md) · [Stock Entry](https://docs.frappe.io/erpnext/stock-entry)

## Import through dispatch

| Step | SmartStock behavior | ERPNext record |
|---|---|---|
| Import | Validate approved Amazon seller file and company. Match seller SKU to the catalog. Keep unknown SKUs and malformed rows in review. Dedupe imports by company and channel order identity. | Sales Order draft after required mapping is resolved |
| Confirm | Reserve available stock for finished devices or bundle components. For a build, create the assembly requirement. Keep a shortage visible and allow an authorized retry once stock is ready. | Sales Order and Stock Reservation Entry |
| Release assembly work | At Work Order release, reserve the BOM components at their source locations in one transaction. If the full build cannot be reserved, show the shortage and hold its pick list until reservation succeeds. | Work Order and component reservations |
| Prepare picks | Use the actual bins and reserved quantities. Include SKU, name, quantity and location code in the internal `Kommissionierliste`. | Pick List, including packed components for bundles |
| Confirm picks | Verify the collected quantities. Move dispatch items to staging and preserve their allocation there. For component picks, transfer the reserved quantities to work-in-progress and keep them allocated to the Work Order. | Pick records and approved stock transfers |
| Assemble if required | Complete the released Work Order, consuming its allocated parts once and receiving the finished item into stock. Allocate the finished device to fulfillment. | Work Order, BOM and Manufacture Stock Entry |
| Dispatch | Confirm the staged items have left the company and record actual quantities. Print the external `Lieferschein` from the delivery record. | Delivery Note |
| Invoice | Issue the invoice for the dispatched quantities with `Update Stock` disabled. Queue approved invoice data for the selected accounting program after commit. | Sales Invoice and accounting transfer record |

ERP-002 proves receiving and access. A pick confirmation succeeds only when its stock transfer and allocation state agree. Partial collection remains visible in the pick list. Once picking is complete, select the quantities for a split shipment or dispatch the whole order. Unshipped units remain reserved in staging. Each split shipment has a delivery note and can be invoiced or returned independently from the order screen. Returns go through quarantine and inspection, and their credits follow the original shipment invoice. Split shipment quantities are whole stock units for individually shipped items. [Pick List](https://docs.frappe.io/erpnext/pick-list) · [Stock Reservation](https://docs.frappe.io/erpnext/stock-reservation) · [Work Order](https://docs.frappe.io/erpnext/work-order) · [Delivery Note](https://docs.frappe.io/erpnext/delivery-note)

## Carrier labels

Companies can connect DHL, DPD Germany or UPS through Shippo. Enable the company's entry in `smartstock_shippo` in site configuration. Set `token_env` to the environment variable holding its Shippo API token. Add a structured `sender` address with `name`, `street1`, `zip`, `city` and two-letter `country`. Add optional `company`, `street2`, `state`, `phone` and `email` as required by the carrier. Under `accounts`, use the keys `DHL`, `DPD` and `UPS` for the company's connected carrier accounts. Each entry takes its Shippo carrier `account_id` and an optional `service` token. SmartStock offers the lowest matching EUR rate for the chosen carrier. Use a test token during setup. Set `allow_live_purchases` to true when the company approves live label purchases.

In Orders, open Shipping label on the delivery note, enter the recipient and one parcel, and request a quote. Buy the label after checking the displayed rate. SmartStock records the tracking number on that delivery note and includes it on the printout. Load the PDF from Shippo when needed. If a purchase outcome is unclear, locate the reference in Shippo and check its transaction from the same order screen. A purchase in this state cannot be repeated from SmartStock. The label flow has been exercised against a synthetic Shippo API. Confirm actual rates, labels and tracking with each connected carrier before live use. [Shippo carriers](https://goshippo.com/carriers/) · [Shippo API](https://docs.goshippo.com/)

## Inventory traceability

Enable **Activate Serial / Batch No for Item** and automatic outbound serial and batch bundle creation in ERPNext Stock Settings before onboarding tracked products. Set a tracking mode when creating a product in Catalog. Receiving accepts a serial number per unit and the supplier's lot number where required. SmartStock posts those identities to the ERPNext stock ledger. Use **Serial and batch trace** in Catalog to view movements, the linked sales invoices and work order references, and the native warranty expiry when present.

Scan or enter one serial per line on the order's pick list. SmartStock validates the serials against the shelf and other reservations, then reserves those same devices in staging for delivery. Invoice printouts include the serials and lots recorded on the delivery note.

For a partial return, use **Select items to return** on the shipment and choose the returned serials or enter the quantities received from each original lot. The form shows identities still eligible for return. A complete return receives all remaining identities. Returned goods go to quarantine. After inspection, SmartStock posts the same identities to the selected shelf or to scrap, and links the credit to the original invoice when one was issued. Return history shows the received serials and lots. The supplier receiving screen supports one lot per receipt. [Serial and Batch Bundle](https://docs.frappe.io/erpnext/serial-and-batch-bundle/)

## Custom PC assembly

After deploying the updated app, run `bench --site SITE migrate` and serve the rebuilt frontend. Assign **Configure PCs** to sales staff and **Assemble PCs** to technicians in Members. Administrators have both permissions. Set the finished SKU to serial tracking without batch tracking, set its selling price, and enter warranty periods in days on the ERPNext Items.

1. In Orders or Quotes, open **Custom PC assembly**. Create a single-device order for an existing customer or select an unfulfilled PC order. Search for components, set quantities and save the configuration.
2. Start the build. If a component is short, replenish stock and retry. The saved configuration remains available and the build holds no stock until every part can be reserved.
3. Scan the reserved components. On failure, select the faulty unit and record the reason. Leave it in Quarantine. Collect the reserved replacement from the displayed shelf and scan its serial. If no replacement is available, the build stays paused until stock arrives.
4. Scan the finished device serial and complete the build. Follow the existing inspection and dispatch process. The Delivery Note and Sales Invoice show the shipped serials.
5. In Orders or Repairs, scan a finished device or installed component in **Find sale and warranty**. Check the invoice and customer before taking a return. Coverage starts on the invoice date. The component period takes priority, with the PC period as fallback. Older sales without reliable evidence show unknown coverage.

For a valuation check, receive four units at 100 in company currency on an empty shelf. The Dashboard inventory value should increase by 400 and today's Stock Ageing export should show 400 in the first age band. Compare both to the submitted stock ledger entry.

## Manufacturing schedule and costs

In Reports, choose **Schedule a build**, select the approved bill of materials and enter a quantity and local start time. SmartStock reserves the component stock before releasing the work order. With **Enable Operations & Job Cards** active in ERPNext Manufacturing Settings, ERPNext creates job cards for the BOM operations and schedules them according to the workstation configuration. Configure BOM operations, working hours, holidays and capacity in ERPNext, and record actual job card time there.

The report shows the work orders and job card slots in the selected period. Daily workstation load uses the scheduled minutes from those slots and the workstation's working hours and parallel capacity. Each work order compares BOM material estimates and planned operating costs with material consumption posted to its stock ledger, actual job card costs and any additional costs. Costs cover the work order as a whole. [Work Order](https://docs.frappe.io/erpnext/work-order) · [Workstation](https://docs.frappe.io/erpnext/workstation) · [Job Card](https://docs.frappe.io/erpnext/job-card)

## Customer portal

Provision an active ERPNext Website User for the customer's contact. In Quotes, grant this user portal access for the specific SmartStock customer. The contact signs in at `/smartstock-portal` on the same tenant site and sees the direct orders linked to that customer. For dispatched shipments, they can download the delivery note and invoice, look up the delivered serials and recorded warranty expiry, and request a return.

In Orders, review the customer request and authorize or reject it. Authorization gives the customer a status update in the portal. Receive and inspect the physical return through the warehouse workflow. The portal updates as the shipment is received and inspected. Revoke access in Quotes when a contact leaves. [ERPNext users](https://docs.frappe.io/erpnext/adding-users)

## Repairs and servicing

Use Repairs to record custody of a customer's device with its serial number and condition. Start the repair, issue parts from unreserved shelf stock, and record labor minutes and hourly cost. Record the diagnosis and work performed before marking the device ready. Confirm handover when the customer collects it. Issuing parts posts an ERPNext Material Issue. Intake and handover do not put the customer's device into company stock.

For service billing, set the company's `service_item` under `smartstock_repairs` in site configuration to an active ERPNext non-stock sales item. Use the company's approved sales billing profile for service invoices. The operator records the approved service fee and can issue one posted invoice per completed repair. Repair invoices are included in DATEV and the operations sales report. An authorized customer portal contact sees the repair status and can download their service invoice.

## Inventory and corrections

- Reserving 1 of 5 pieces at `40-10-2` leaves 5 on hand and 4 available. Picking leaves 4 on the shelf and 1 allocated in staging. Dispatch leaves 4 on hand across the company. Printed documents and read requests have zero stock effect.
- A ready-made device ships as stock for one finished item. A bundle ships its component items. An assembled device consumes components when the work order is completed and ships as a finished item. A canceled order may release a finished device for sale. It does not convert finished stock back into parts.
- For cancellation before dispatch, release unused reservations and confirm the physical return of staged pieces or unconsumed work-in-progress through a transfer. Pending return pieces remain unavailable for sale. Correct posted deliveries and invoices through authorized ERPNext return and credit documents linked to the originals.
- Inventory uses on-hand minus reserved minus unavailable to show available quantity. A quarantined unit belongs to unavailable only once. Derive all quantities from the validated ERPNext records. Retain source references and actor details for each operation. [Product Bundle](https://docs.frappe.io/erpnext/product-bundle) · [Sales Invoice](https://docs.frappe.io/erpnext/sales-invoice)

### Supplier RMA tracking and thermal labels

After migration, catalog managers can open the company-wide Warehouse view and search quarantine by SKU, batch or serial. Select the original receipt if several match, then use **تحويل لمرتجع مورد (RMA)** when the item is sent. The receipt determines the supplier. Native purchases use the Purchase Receipt and SmartStock supplier orders use their Material Receipt. Receipts without a supplier remain visible without a send action. For unnumbered stock, check the receipt against the physical paperwork before sending.

Record **تم الاستبدال** or **إشعار دائن** to close the case. These actions track the outcome only. Post physical movements and financial credits separately in ERPNext. The quarantine balance continues to follow the stock ledger.

Use **طباعة ملصق** on a shelf or a received or assembled serial. Select 50 × 30 mm media at actual size with printer headers and footers off. The barcode contains the shelf code or serial exactly as shown. Long identifiers use Data Matrix and require a 2D scanner. Short identifiers use Code 128.
