# SmartStock API specification

This contract governs the future SmartStock browser client. The former Django routes are available in the [archived checkout](../deployment/guide.md#legacy-local-startup). Serve SmartStock's whitelisted methods under `/api/method/smartstock.api.v1.<operation>` on the same origin as the app. Each operation declares its allowed HTTP method and capability. Scope the request by site first and by the explicit `company_id` for company work. [Frappe REST API](https://docs.frappe.io/framework/user/en/guides/integration/rest_api) · [Permission matrix](../security/permission-matrix.md)

## Direct sales, currencies and finance

All calls below take `company_id`. Run the Frappe site migration before deploying the matching frontend. The migration adds optional fields and SmartStock Accounting Export Batch. Existing companies retain their ERPNext base currency, historical orders, connector state and DATEV files.

### Store setup

For a German site configure Europe/Berlin in Frappe and EUR in the ERPNext company before launch. In Finance, the German preset prepares DE, EUR-only sales and purchases, and DATEV for an eligible EUR company. It does not save automatically. Server validation requires an approved private DATEV profile. The preset does not assign a VAT rate or clear an active local tax template.

The selected company context includes the site's IANA `site_timezone`. Movement timestamps use UTC. Audit creation times and invitation expiry fields use unzoned site-local time. Changing the interface language must not shift the business date.

Choose the company base currency in ERPNext Company setup before posting stock or accounting transactions. For a Palestinian company choose ILS and enable **Allow Multi Currency Invoices Against Single Party Account** in ERPNext Accounts Settings when using shared receivable accounts. Create Currency Exchange entries from each transaction currency to base, with the correct buying or selling flag. Configure a company Sales Taxes and Charges Template with all taxes included in the price. In Finance apply the Palestine defaults, select the approved template and save. The preset enables ILS, USD and EUR, with ILS sales and USD purchases. Applying the preset does not convert existing books or assign a tax percentage.

### Customer payments, deposits and balances

Run the site migration to install SmartStock Customer Payment. Configure `smartstock_receivables` in the site's private configuration. Replace the sample company ID, account names and modes with approved ERPNext values. Repeat the currency block for USD and each other accepted selling currency.

```json
{
  "smartstock_receivables": {
    "<company_id>": {
      "ILS": {
        "cash": {"mode": "Cash", "account": "Cash ILS - CO"},
        "bank_transfer": {"mode": "Bank Transfer", "account": "Bank ILS - CO"},
        "check": {"mode": "Cheque", "account": "Checks received ILS - CO"}
      }
    }
  }
}
```

Use active, non-group accounts belonging to the mapped ERPNext company in the selected currency. The mode and account types must both be Cash for cash and Bank for transfers and checks. Missing mappings block posting. Checks reduce the balance immediately upon receipt.

`POST record_customer_payment` requires `manage_invoices`. Send `company_id`, `order_id`, a fresh UUID `operation_reference`, a positive decimal string `amount` with at most two decimal places in order currency, and `payment_method` from the keys above. Send `reference_number` for transfers and checks and `reference_date` (YYYY-MM-DD) for checks. Retry uncertain submissions with the same body and operation reference. Reusing that reference for different details returns 409.

Receipts settle open invoices oldest first. Any remainder becomes an advance for that order. Shipment invoices apply linked advances as they are issued. Reverse active advances in ERPNext before cancelling an order. Overpayments are rejected.

The optional `card_terminal` method uses a company-specific Bank mapping. It is limited to posted invoices. Where available, `terminal_due` is the maximum billed outstanding amount in order currency. Require `terminal_confirmed: true` and a unique terminal transaction ID in `reference_number`. Never send card data. This records a payment confirmed on a separate device. It does not charge a card or issue a fiscal receipt.

The response includes `payment_entry` and the same balance fields as `list_orders`, `issue_invoice` and `get_invoice`. Amounts are decimal strings in `currency`. The fields are `total_amount`, `paid_amount`, `outstanding_amount` and `payment_status` (unpaid, partial, paid). They are null for orders with no reliable total. Applied credits reduce outstanding debt without counting as cash received. Each Delivery Note shows the entire order balance. Invoice views show only the individual invoice balance.

### Daily cash and terminal receipts

`GET daily_receipts(company_id, day)` requires an active browser session and `manage_invoices`. Supply a site-local posting date in YYYY-MM-DD format through today. The response contains `day` and `totals` grouped by payment method and currency, with a decimal-string amount, document count and number of inconsistent Payment Entries. An empty array indicates no matching receipts.

Count SmartStock cash and standalone terminal receipts linked to submitted ERPNext Payment Entries for the same company and day. Count a split payment once per tender. Cash includes advances. Compare against gross receipts before fees and refunds. The comparison amount stays in the browser. No journal, settlement or register close is posted.

### Order and maintenance numbers

Order and repair listings, portal records, direct sales, converted quotes and repair intake responses expose `display_code`. Display this value and use it for search and notification links. An order number such as `SO-2026-0104` is scoped to the company and site-local creation year. A maintenance number such as `MNT-0042` continues across years within a company. Both expand past four digits. The post-model-sync patch backfills existing records using their creation timestamps.

Keep `order_id`, `repair_id` and `operation_reference` internal. Continue to submit them with API calls and retries. Seller references remain searchable separately. A display code grants no access.

### Ordering

The following operations require `manage_orders`.

| Method | Operation | Contract |
|---|---|---|
| GET | `get_currency_rate` | Returns base, enabled and default currencies. Optional `currency` returns its rate to base. Set `buying=1` for purchase rates. |
| GET | `search_sales_customers` | Search by name or phone using `search`. |
| GET | `search_order_products` | Supply `currency` and `search`. Returns active products, suggested selling price and currently available shelf quantities. |
| POST | `create_direct_order` | Send a UUID `operation_reference`, `source` (whatsapp, store, instagram, website), `currency`, optional `expected_rate` and `notes`, and `customer_id` or a `customer` with display_name, phone and optional shipping_address. Each line in `lines` has product_id, whole quantity, inclusive unit_price and optional discount_percent. |

The order reference is retry-safe within the company. A different payload on replay conflicts. The server rounds each discounted unit price to two decimals, snapshots the exchange rate and immediately attempts reservation. The response contains order_id, status, sales_order and shortages. A shortage leaves the saved order unreserved. Retry via `confirm_order` after replenishment. Manual dispatch and pickup support phone-only customers. Carrier quotes require a recipient address. A missing rate raises `exchange_rate_missing` before any posting.

Quotes accept an optional enabled currency. For `create_supplier_order`, send `currency` and a `unit_cost` on every line to lock the buying rate and cost. These orders use the stored cost for receipts and bills. Legacy orders use approved product rates. ERPNext payable profiles support `payable_accounts` and `payment_accounts` keyed by currency, with the existing single-account settings as fallback.

### Finance

The following operations require `manage_invoices`.

| Method | Operation | Contract |
|---|---|---|
| GET | `get_accounting_settings` | Returns provider, currency defaults, country, available tax templates, selected template, delimiter and ordered columns. |
| POST | `save_accounting_settings` | Save writable settings only. Provider is generic, datev or legacy. Each column has key, title and enabled. |
| POST | `preview_accounting_batch` | Supply provider, period_start and period_end as inclusive ISO dates, file_format (csv or xlsx) and optional resolutions keyed by invoice and field. Review invoice and credit counts, signed totals, skipped documents and issues. |
| POST | `create_accounting_batch` | Same inputs. Rechecks eligibility under the company lock. Select a posted account and cost_center for mixed documents. DATEV retains its EUR and calendar-year restrictions. |
| GET | `list_accounting_batches` | Returns recent batches for both providers, including historical DATEV files. |
| GET | `download_accounting_batch` | Supply batch_id. Returns filename, original file_base64 and file_sha256. |
| POST | `decide_accounting_batch` | Supply batch_id, status and reference. Accepted is final. Only rejected batches can be voided to release documents. |

CSV output includes a UTF-8 BOM. Generic exports use one row per submitted SmartStock invoice or credit, including split shipments and repairs. Monetary totals are grouped by transaction currency and summed separately in posted base currency. Verify the column mapping and reconcile a sample import in the target accounting program before production use.

## ERP-002 interface

| Method | Operation | Input and result |
|---|---|---|
| GET | `context` | Returns the current user, their active companies, capabilities and any authorized saved dashboard view for the selected company. |
| POST | `set_dashboard_view` | Accepts `company_id` and `view`. Saves the signed-in user's dashboard choice for that membership and returns `dashboard_view`. |
| GET | `list_products` | Company, optional search and active status, and pagination. Returns public product IDs, SKUs, names, unit codes and active flags. |
| GET | `list_locations` | Company and optional warehouse ID, search and pagination. Each authorized location returns `location_id`, `warehouse_id`, `warehouse_name`, `location_code`, `label` and `active`. Submit the two UUIDs from the selected row. |
| GET | `list_balances` | Company with optional product, warehouse and location filters. Returns per-location quantities, product-wide totals and unit codes. A company-wide view with no warehouse or location filter also returns `staged_quantity` (pieces in the staging warehouse). |
| GET | `list_movements` | Company and optional product, warehouse and location filters. Returns movement ID, timestamp, actor or approved display name, type, operation reference, unit and signed quantity. |
| POST | `post_receipt` | Company, product, warehouse, location, operation reference, quantity and expected unit. New receipt returns HTTP 201. An authorized exact replay returns HTTP 200 and the same body. |

Use UUIDs for public entity IDs and operation references. Send exact decimal strings for quantities and ISO 8601 UTC timestamps. The initial `context` request may omit `company_id` to discover memberships, and company operations require it. Paginated operations accept `page` and `page_size` with defaults 1 and 25 and a maximum page size of 100. Apply filters and authorization before counts and pagination. Product search orders by canonical SKU and ID. Movement search orders by posting time and ID newest first. Scope location, balance and movement reads to assigned warehouses, including rows, counts and totals. Aggregate the full authorized product balance before paginating the results at product level.

`GET context` requires a live Frappe session cookie on the verified tenant site. Its `message` contains `user` with the site-local `login` and display `name`, and `companies` with the active membership choices. Each choice contains `company_id`, `name` and `role`. Supplying an allowed `company_id` adds that UUID and its `capabilities` array to `message`. The selection applies to the individual request so that each tab can use its own company.

A selected company may also return `dashboard_view`. All active memberships support `overview` and `inventory`. The `sales` and `finance` views require `manage_orders` and `manage_invoices` respectively. The server rejects unauthorized views with `permission_denied` and omits a saved view after access changes. Clients default to `overview` when no value is returned. Only explicit dashboard selections change the saved preference. The last successful write wins across devices.

| Membership role | Capabilities |
|---|---|
| Owner | `view_catalog`, `view_stock`, `manage_company_profile`, `manage_memberships`, `manage_owner_assignments` |
| Administrator | `view_catalog`, `view_stock`, `manage_company_profile`, `manage_non_owner_memberships`, `manage_catalog`, `manage_locations`, `manage_orders`, `manage_invoices`, `manage_stock_counts`, `configure_pc`, `assemble_pc` |
| Warehouse Employee | `view_catalog`, `view_stock` |
| Viewer | `view_catalog`, `view_stock` |

Owners, administrators and warehouse employees can also receive `receive_stock` through an explicit company membership grant. Receiving and stock reads still check warehouse assignments.

`update_member` accepts independent `pick_orders` and `dispatch_orders` flags for active owners and warehouse employees. These flags default to zero. Deactivation and role changes clear them unless the new eligible role receives an explicit grant. `list_members` returns both flags. Administrators continue to use `manage_orders`. Neither grant includes sales management, financial records, customer contact details or access to unassigned warehouses. Migrate the site before serving this version to add the membership fields.

Owners and warehouse employees can receive either PC permission independently. Viewers remain read-only.

Context errors include an `error` object with `code` and `message`. Missing sessions and disabled users return HTTP 401 with `authentication_required`. A malformed `company_id` returns HTTP 400 with `validation_error` and `error.fields.company_id`. A request for an inactive company returns HTTP 403 with `company_inactive` after checking active membership. Forbidden selections return HTTP 403 with `permission_denied`.

```json
{
  "company_id": "e7470979-e67e-4a0b-85e8-3b1104d9811f",
  "product_id": "41036d5a-29e3-4d2b-9c99-3d28600e0698",
  "warehouse_id": "223dcb9c-0001-43e2-a5e5-d6e779c1a665",
  "location_id": "be88b4f8-f91e-440d-866f-f5ffd5b5b337",
  "operation_ref": "3ac66306-b146-4bef-89df-a3f26754d4d2",
  "quantity": "10",
  "expected_unit_code": "pcs"
}
```

GET `receipt_terms` takes `company_id`, `warehouse_id`, `product_id` and optional `currency`. It returns the base currency, buying exchange rate, zero-cost confirmation permission and open ERPNext Purchase Order lines in stock units. Receiving permission and warehouse assignment are required.

POST `post_receipt` accepts one pricing choice per operation.

| Additional fields | Posting |
|---|---|
| None | Material Receipt at the positive approved product rate |
| `unit_cost` as a decimal string and `purchase_currency` as a three-letter code | Material Receipt converted at the ERPNext buying rate on the posting date |
| `purchase_order` and `purchase_order_item` | Purchase Receipt against the locked outstanding quantity, with native PO terms |

Only an authorized Administrator or Owner can explicitly send `confirm_zero_cost: true` for zero cost. A missing approved rate or unavailable exchange rate blocks posting. The server determines valuation. The client cannot supply a valuation or exchange rate. Pricing and tracking inputs participate in the operation hash. Exact authorized replays reuse the original result.

Use `serial_numbers` with one unique identifier per tracked stock unit and `batch_number` when required. The same fields are accepted on individual `receive_supplier_order.lines` with an operation `reference`. A tracked pick requires explicit `picked` rows with matching serial arrays. Dispatch checks the staged reservation and posted ledger identities for each delivery.

GET `lookup_serial` takes `company_id` and `serial` and requires `manage_orders`. The result includes the SKU, device serial, original build, component changes, sales ordered by latest shipment, returns and repair history. Each sale includes its invoice name, customer, posting date, expiry, days remaining and coverage state. A missing sale returns an empty sales array. Unknown coverage has no remaining-day count.

A success body contains `movement_id`, `operation_ref`, `product_id`, `warehouse_id`, `location_id`, `quantity`, `unit` and `posted_at`. Preserve the snapshot with the receipt. Read current balances separately. Use Frappe's success envelope and keep application codes stable. Normalize framework-originated auth and CSRF errors in the frontend API client. [Receiving requirements](../modules/fulfillment.md#receiving)

| Status | Application codes |
|---|---|
| 400 | `validation_error` with field details for invalid input, inactive selections, warehouse/location mismatches or out-of-range quantities. |
| 401 or 403 | `authentication_required`, `csrf_failed`, `permission_denied` or `company_inactive` as applicable. Check membership before exposing company activity. |
| 404 | `product_not_found`, `location_not_found` or `order_not_found` within an authorized company. |
| 409 | `receipt_rate_missing` when the company product lacks an approved positive receipt rate, `duplicate_sku`, `idempotency_conflict`, `product_unit_changed`, `last_owner_required` an invalid business state change, `order_state` when an order cannot take the requested change (for example confirming a cancelled order), `reservation_disabled` when ERPNext stock reservation is off for the site, or `reservation_failed` when the reserved quantity does not match the order. |
| 503 | `transaction_retryable` for an exhausted transient database retry, with a correlation ID. |

Require an authenticated session and CSRF validation on writes. On a transport error, reuse the original reference and input. A replay rechecks current user and company access even if the original product is archived. An authorized replay compares canonical quantities, so `10` and `10.0` represent the same quantity. Limit whole-transaction retries to three attempts for transient lock or deadlock failures. Preserve the original operation after an exhausted retry. [Tenant isolation strategy](../security/tenant-isolation.md)

## Fulfillment and billing operations

- `import_orders` accepts one company, approved seller account and validated file. Returns counts for new orders, duplicates and rows requiring review. A key consisting of company, channel, seller account, marketplace and external order ID identifies an imported order. When the seller file carries Amazon address columns (`buyer-name` or `recipient-name`, `ship-address-1/2/3`, `ship-city`, `ship-state`, `ship-postal-code`, `ship-country`), the recipient name and address are kept on the order and printed on its delivery note. Old files without these columns import as before.
- `confirm_order` reserves stock for a whole order or none of it. It creates and submits an ERPNext Sales Order whose item rows name the shelves, so reservations carry the shelf. When any line is short it creates nothing, sets the order to `shortage` and returns the missing quantities. It can be repeated after stock arrives. `cancel_order` releases the reservations and cancels the Sales Order, and repeating it is safe. Both need `manage_orders`.
- GET `assigned_pick_list(company_id, reference)` accepts an exact display code or external order reference and returns the same internal lines as `get_pick_list`. Missing, ambiguous or unassigned references return `order_not_found`. Every source shelf must be active and assigned, including previously picked lines. Orders staged directly from assembly and split shipments require a manager.
- `pick_orders` permits viewing, printing and confirming assigned picks. `dispatch_orders` permits viewing a staged pick and dispatching the entire order. `confirm_pick` moves the reserved units to staging with a Material Transfer and keeps them reserved there. `dispatch_order` posts one Delivery Note. Repeating a completed full pick or dispatch returns its existing result. After a lost response, look up the order again before acting.
- `manage_orders` retains all picking and dispatch actions, cancellation and return confirmation. `cancel_order` on a picked order sets `return_pending`. The pieces stay in staging and unavailable until `confirm_return` moves them back to the shelves and closes the order. A dispatched order cannot be cancelled.
- Serve order details, stock allocations and PDFs within the selected company. Use separate write operations for order confirmation, pick confirmation, assembly completion, dispatch, and invoice issuance. Validate the current state and use an operation reference for each write.
- For finance, expose the invoice and its synchronization status. Use the invoice identity and destination as the stable accounting transfer key. A manual retry is authorized and reuses that key. Ambiguous delivery requires reconciliation before retrying on a destination without idempotent delivery support.

- Short picks: `confirm_pick` takes an optional `picked` list of `{location_id, sku, quantity}`. If fewer pieces are collected than reserved, the order becomes `picking`, the rest stays reserved on the shelf, and `dispatch_order` is refused until the order is `picked`. `get_pick_list` then returns `lines` (still to collect) and `picked` (in staging). Cancelling from `picking` returns only the collected pieces.
- `portal_orders` and `portal_repairs` support searching by `display_code`. Each company numbers orders by creation year (`SO-2026-0104`) and maintenance tickets continuously (`MNT-0042`). `reference` preserves readable external order references and otherwise uses the display code. Keep `order_id` and `repair_id` for API actions.
- `print_pick_list`, `print_build_pick_list`, `print_delivery_note`, `print_invoice` and `portal_document` accept `format=html|pdf` and optional `locale=de|en|ar`. Omitting the locale keeps German. Other values return HTTP 400 with a `locale` validation error. The UI sends the active language on each request. Arabic uses right-to-left layout and isolates codes. Product names, amounts and serials come from the original records.
- HTML comes back in `html`. PDF uses the same template and returns base64 in `pdf_base64`. Rendering failure returns 503 `pdf_unavailable`. Delivery notes show recipient and shipping address without shelf codes. See [document verification](../pilot/localization.md).

## Customer sharing and estimated profit

- Staff can open a prefilled Arabic WhatsApp message from a saved quotation, confirmed order, cleared pickup or invoiced repair. The browser asks for an international number when the stored phone lacks a clear prefix. It never saves the correction or sends a message automatically.
- `list_sales` includes customer phones and a company product `pricing` map for authorized managers. Quotes carry `base_currency` and `locked_rate`. Drafts use the current selling exchange rate. The estimate subtracts current approved costs from net sales and divides the difference by net sales for the margin. Missing rates or costs leave the estimate unavailable.
- `list_orders` supplies `customer_phone` with a linked-customer fallback and `sale` with the submitted Sales Order total and currency. A completed build must be picked, free of holds and cleared under the company inspection policy for `ready_for_pickup` to be true.
- `repair_detail` supplies `customer_phone` and a nullable `invoice_summary` containing submitted invoice total, currency and billed item names and quantities. Messages exclude internal costs, margins, serials, notes and diagnoses.

## Assembly to order (phase 10)

Static BOM release requires `manage_orders`. Administrators also have both PC permissions. Membership updates accept `configure_pc` and `assemble_pc` flags independently. The PC permissions grant access only to their respective steps. Supervisor controls remain in force. Use POST unless marked GET.

- GET `pc_workspace(company_id)` lists eligible orders and build details. Configurators receive customer and product choices with stock availability. Only Owner and Administrator memberships with configuration access receive component costs. Orders include their locked rate and base currency.
- `create_pc_order` takes `company_id`, `customer_id`, `product_id` and a UUID `operation_ref`. It creates and converts a one-device quote using the company-currency selling price.
- `assemble_order` accepts `components` in place of `bom`. Each row contains `product_id` and a positive integer `quantity`. Set `save_only` to true for a draft. Shortages include `item_code`, `required`, `available` and `missing`. Only the configuration survives a shortage.
- `assemble_pc` allows picking, component changes and completion of configured builds. A paused build exposes `replacement` with the reserved shelf and serial when available. Confirm that unit with `replace_build_component`. A null replacement means the technician must wait for stock.

- `release_build` `{company_id, bom, quantity}`: checks the BOM is active, submitted and of the company, plans every component over the shelves, then creates and submits one Work Order and reserves each component against it. If the finished item or any component is serialized, request one finished unit per Work Order. This also applies to scheduled builds and `assemble_order`. If any component is short it reserves nothing, creates no Work Order and returns `awaiting_stock` with the missing quantity per component.
- `pick_build` `{company_id, work_order, operation_reference, serial_numbers?}`: moves the reserved components to the "SmartStock Assembly" warehouse with a Material Transfer for Manufacture and keeps them reserved there. For serialized components, scan each physical serial on the parts list. The array must match the reserved serials exactly, in any order. Missing, duplicate or unexpected serials fail before stock moves. Omit the array or send an empty list for untracked parts. A repeat returns the same state.
- `complete_build` `{company_id, work_order, operation_reference, device_serial?}` requires a scanned `device_serial` for a single serial-tracked finished unit without batch tracking. Omit it for untracked units. The server verifies the posted serial against the scan. Completion consumes the components once with the Manufacture entry and receives the finished item into staging. A repeat returns the same entry. If an order is waiting for this build, the finished device is allocated to a new Sales Order from staging and the order becomes `picked`.
- `list_orders` (GET) includes a nullable `build` with status, components, serials, `reserved_serials` for collection, shortages, failure history and `can_cancel`. The order stays in assembly while a component is missing after picking.
- `fail_build_component` takes `{company_id, work_order, item_code, serial?, reason, operation_reference}`. Identify one picked unit by serial when tracked. Quarantine pauses the build, retains other parts and blocks completion. Resolve one failure at a time during assembly. During `return_pending` a supervisor may report each damaged unit without replacing it. The build stays in inspection until the supervisor confirms the remaining parts.
- `replace_build_component` takes `{company_id, work_order, item_code, serial?, operation_reference}`. Supply the same item code and an available replacement serial when tracked. The replacement moves into assembly and the build resumes as `picked`. Retry component actions with the original reference and unchanged inputs.
- `cancel_build` takes `{company_id, work_order}`. Supervisors with `manage_stock_counts` can release reservations before picking. After picking, cancellation starts `return_pending`. Inspect the remaining components before calling `confirm_build_return` with `{company_id, work_order, inspected: true, return_revision}`. The Orders build summary includes `return_revision` while waiting for the return. If it changes, the server returns `build_return_changed` before posting; reload and inspect the new list. The revision remains optional by default for existing API clients. A site administrator can require it per SmartStock company by setting the company's entry in the `smartstock_require_build_return_revision` site-config map to `true`. Enable only after all returning clients send the revision. Missing or stale revisions then produce `build_return_changed` without a stock movement. Usable parts return to their shelves. Failed units stay quarantined. Completed builds cannot be cancelled.
- `assemble_order` `{company_id, order_id, bom?}`: for an imported order with one line. Without `bom` it uses the single active, submitted default BOM of the ordered product (`bom_not_found` otherwise); a BOM for another product gives `bom_mismatch`. The order becomes `assembling` and stores the Work Order. A shortage leaves the order as it was. `cancel_order` on an `assembling` order is refused with `order_state`.
- After completion the order follows the normal flow: `dispatch_order` ships the finished device. Cancelling the picked order and confirming the return releases the finished device for sale and does not turn it back into parts.
- `print_build_pick_list` (GET) takes `{company_id, work_order, format=html|pdf, locale=de|en|ar}`. It lists reservations before picking. After picking it reflects quarantine and replacements. A paused build lists the missing unit separately with a translated replacement notice in place of a shelf. Printing changes no stock.

## Invoice issuance (phase 11)

All calls need `manage_invoices` (Administrators only) and use the same error envelope as the order calls. The documents mention a Finance capability, but no Finance role exists yet, so Administrators hold it. This is an assumption waiting for Finance.

- `issue_invoice` `{company_id, order_id, operation_reference}`: for a dispatched order. Creates one Sales Invoice from its Delivery Note with `Update Stock` off, for the dispatched quantities, and returns it. A repeat returns the original invoice and creates no second invoice or stock movement. The rate of each line is the approved rate of the product, because no selling price exists yet. A product without an approved rate gives `invoice_rate_missing`. In the same transaction one `SmartStock Accounting Transfer` row is inserted with the key `company:invoice:destination`, status `pending` and the approved invoice data. A rollback removes both. Nothing is sent yet: the connector is phase 12.
- `get_invoice` (GET) `{company_id, order_id}`: the invoice, its lines, the Delivery Note and Sales Order it came from, and `synchronization` (`pending`, `in_flight`, `confirmed`, `needs_reconciliation`, or `none`).
- After an explicit rejection, `synchronization` and the `retry_transfer` response include `last_failure_code` while pending. Connectors can raise `DeliveryRejected("missing_account_mapping")` or `DeliveryRejected("closed_period")`. Other explicit rejections report `destination_rejected`. A new delivery attempt clears the code.
- `retry_transfer` `{company_id, invoice, operation_reference, earlier_posting?, external_reference?}`: needs `manage_invoices`. A pending transfer is sent again with the same key. After an unclear outcome on a destination that does not enforce the key, the status is `needs_reconciliation`: Finance states `earlier_posting` as `posted` (with the earlier `external_reference`) or `not_posted` before anything is sent again. An in-flight or confirmed transfer gives `transfer_not_retryable`. The destination is the callable in site config `smartstock_accounting_destination`; a scan every 5 minutes also sends pending transfers and settles claims stuck in flight for 10 minutes.
- `return_shipment` `{company_id, order_id, operation_reference}`: needs `manage_invoices` and `manage_orders`. For a dispatched order it creates a Delivery Note return linked to the original note and, if invoiced, a credit note linked to the original invoice, then sets the order to `returned`. The goods come back into staging, free for sale. Whole order only. A repeat returns the same documents. `cancel_order` on a returned order gives `order_state`.

## Stock count (INV-003, minimal)

Needs `manage_stock_counts` (Administrators only, an assumption like `manage_invoices`). Other roles get `permission_denied`.

- `count_stock` `{company_id, location_id, product_id, counted_quantity, operation_reference}`: counts one product at one shelf. It compares the counted whole number with the ERPNext balance of that shelf and posts the difference with one Stock Entry (Material Receipt for a surplus at the approved rate, Material Issue for a shortage). A difference of zero posts nothing. A count below the quantity reserved for orders gives `count_below_reserved` and posts nothing. A surplus of a product without an approved rate gives `count_rate_missing`. A repeat with the same `operation_reference` returns the first result with `replayed: true` and posts no second entry. Returns `{count_id, location_id, product_id, system_quantity, counted_quantity, difference, stock_entry, replayed}`.
- `list_counts` (GET) `{company_id, location_id?}`: the last 100 counts, newest first, each with `quantity_now`, the quantity the system holds at that shelf today.

Not covered: batches, serials, valuation, aging, counting several shelves at once, approval of large differences.

## Stock report (RPT-001, minimal)

- `stock_report_csv` (GET) `{company_id}`: needs `view_stock`, checked again on every call, so a revoked member gets nothing at the next download. Administrators (`manage_catalog`) get every shelf of the company. Everyone else gets only the warehouses they are assigned to, the same scope as the stock view. Returns `{filename, content_type, rows, total_on_hand, total_reserved, csv}`. Columns: `warehouse, shelf, sku, unit, on_hand, reserved, available`. Cells that start with `=`, `+`, `-` or `@` get a leading apostrophe so a spreadsheet does not run them. Shelves with no stock are left out.

Not covered: valuation, other formats, scheduled or emailed reports, report history.

## Shelf-first warehouse view

- `list_shelf_contents` (GET) `{company_id, warehouse_id?, search?, page?, page_size?}`: needs `view_stock`. Returns one row per shelf in scope with `location_id`, `location_code` (for example `40-10-2`), `label`, `warehouse_id`, `warehouse_name`, `active`, the `items` on it (`product_id`, `sku`, `name`, `unit_code`, `quantity`, `reserved_quantity`, `available_quantity`) and the shelf `totals` (`lines`, `on_hand`, `reserved`, `available`). The response `totals` adds `shelves` and sums the whole filtered result before pagination.
- Quantities come from the ERPNext Bin rows, so a pick, dispatch, count correction or supplier return lowers the shelf and warehouse totals on the next read. Reserved and available use `Bin.reserved_stock`, the same field as the stock view.
- Without a `warehouse_id` filter, `staging` carries the pieces already picked for orders in the staging warehouse, with the same item fields and its own totals. It is `null` when the filter is set or nothing is staged. Search applies to staging SKU and product name too.
- Administrators (`manage_catalog`) see every shelf of the company. Everyone else sees only assigned warehouses, and an explicit unassigned `warehouse_id` returns `permission_denied`. Empty shelves are listed with zero totals; archived shelves stay visible with `active: false`.
- `search` matches a shelf code, label or warehouse name (keeping the whole shelf) or a SKU or product name (keeping only the matching items).
- Staged stock is not a shelf and is not part of this view; use `list_balances` or the picking screen for it.

## In-app notifications

- `inbox` (GET) takes `company_id` and returns up to 100 authorized events, newest first. Each has an opaque `id`, a `kind`, a destination `view`, a UTC `time`, and context for localized summaries. Use the supplied routing fields (`query`, `record`, `product`, `invoice`, `delivery`, `shelf`) independently of the display label.
- Routine kinds are `order`, `purchase`, `repair`, `receipt`, and `export`. Receiving visibility follows warehouse and assignment permissions. The personal `alerts` workspace preference stores read IDs and muted views or alert kinds.
- Inventory managers see `lowStock` when active shelf stock less reservations falls below the configured minimum, excluding incoming orders. They see `quarantine` for remaining units held longer than seven days, consuming receipts oldest first within each item, serial and batch.
- Invoice managers see `sync` for rejected DATEV or generic export batches, pending transfers with a recorded failure, and transfers requiring reconciliation. Unknown outcomes require verification before retry. The inbox never submits or retries a transfer.

## Dispatch notifications (NTF-001, minimal)

- `set_notifications` (POST) `{company_id, notify_dispatch}`: needs `manage_company_profile` (Owner or Administrator). Opts the company in or out of the dispatch message. Writes an audit entry. Returns `{company_id, notify_dispatch, recipient}` where the recipient is the company contact email.
- When an order is dispatched and the company has opted in and has a contact email, one pending row is written to the outbox (SmartStock Notification) inside the dispatch transaction, keyed by `company_id:order_dispatched:<order>`. A repeated dispatch adds no second row. The message is company-scoped: "Order <reference> was dispatched."
- The channel is a callable named in site config `smartstock_notification_channel`, called as `channel(event_key, recipient, message)` and returning a reference. It raises `NotificationRejected` when it is sure nothing was sent (the row goes back to pending). Any other error means the outcome is unclear: a channel that enforces the event key sets `idempotent = True` and the same key is tried again; otherwise the row waits as `needs_check` and is never resent, because resending could notify twice. Without a configured channel nothing is sent and rows stay pending.
- The scheduled job runs `notifications.scan`: stale in-flight rows are settled by the same rule and pending rows are delivered in order, each at most once.
- Statuses: `pending` (waiting or retryable), `in_flight` (being sent), `sent` (acknowledged), `needs_check` (outcome unclear, no automatic resend).

## Order line limit (ADM-001, minimal)

- `set_order_limit` (POST) `{company_id, max_line_quantity}`: needs `manage_company_profile` (Owner or Administrator). Sets the maximum pieces allowed on one imported order line; 0 means no limit, the maximum is 100000. Every change writes an audit entry with the old and new value.
- Order import enforces the limit: a line over it goes to import review with the reason `over_limit` and the order is not created, exactly like an unmapped SKU. Lines at or under the limit import as before.

## Notification opt-in on the company profile screen

- `get_company_profile` and `update_company_profile` now include `notify_dispatch` (read-only there). The flag itself changes only through `set_notifications`.
- The company profile form on the Members screen has an "Email the contact address when an order is dispatched" checkbox (EN, DE, AR). Saving the profile also saves the opt-in. Owners and Administrators see it; other roles do not see the profile form.

## Order line limit on the company profile screen

- `get_company_profile` and `update_company_profile` now include `max_line_quantity` (read-only there). The value changes only through `set_order_limit`.
- The company profile form has a "Maximum pieces per order line" number field (EN, DE, AR) with a hint that 0 means no limit and over-limit lines go to review at import. Saving the profile also saves the limit.

## Import review on the Orders screen

- The Orders screen shows the open rows from `list_import_reviews` under the import form with an order reference, file row, translated reason and server detail. Reasons include `malformed`, `unmapped_sku`, `archived_sku`, `over_limit`, `marketplace_review` and `changed_order`.
- Migrate the site before deploying the seller import changes. New orders retain a fingerprint of item IDs, purchase timestamps, normalized SKUs, quantities and recipient address. Reordering rows preserves the fingerprint. A different fingerprint or a legacy order without one requires review. Preview is read-only. Saving creates a `changed_order` review and preserves the original order. An open review blocks confirmation, assembly start, picking and dispatch through the marketplace clearance check. Compare the source with the original before resolving. Resolution releases this hold without applying edits or clearing a separate marketplace hold.

## Resolving an import review row

- `resolve_import_review` (POST) `{company_id, review_id}`: needs `manage_orders`. Closes one open review row by hand, for example after the file was fixed outside the import. A repeat returns the current status. Writes an audit entry. Errors: `review_not_found` when the row is not in this company.
- Each review row on the Orders screen has a "Mark resolved" button (EN, DE, AR) that calls it.

## Suppliers (BUY-001, first step)

- `list_suppliers` (GET) `{company_id}`: needs `view_catalog`. Returns the company's active suppliers as `{supplier_id, name, email, active}`.
- `add_supplier` (POST) `{company_id, name, email?}`: needs `manage_catalog`. Adds a supplier with a company-unique name, an optional email and an audit entry. Duplicates and bad values are refused with `validation_error`.
- The Catalog screen has a Suppliers section with the list and an add form (EN, DE, AR).

## Supplier orders (BUY-001, drafts)

- `reverse_supplier_order` (POST) `{company_id, order_id, action, expected_status, stock_entry?, invoice_reference?, payment_entry?}`: needs `manage_catalog`. Send `action: "cancel"` for an observed `draft`, or `action: "return"` for an observed `partial` or `received` order. Include the current stock, invoice, and payment references from the order row (omit nulls). A change to the observed state or references returns `supplier_order_changed` (409) with no writes; refresh before trying again. Cancellation never reverses stock. Returning issues the received stock from its original shelves and fails with `stock_in_use` (409) if that stock is no longer free. Returning an invoiced order also requires `manage_invoices`, voids the invoice record and posts an ERPNext purchase credit when applicable. Repeating the same completed action returns the row without another write. For new returns, the order row includes `return_stock_entry` for the posted Material Issue, separate from the latest receipt in `stock_entry`. Older orders may not have a return reference.
- `list_supplier_orders` (GET) `{company_id}`: needs `view_catalog`. Returns company-scoped order rows with `order_id`, supplier, lines, quantity and status. Each line includes its SKU and product name even if the product is outside the initial Catalog page. `receipt_stock_entries` lists the original receipt movement identifiers, including after a return; older orders without receipt rows fall back to the original header `stock_entry`. Full receipts are available separately.
- `create_supplier_order` (POST) `{company_id, supplier_id, product_id, quantity}` or `{company_id, supplier_id, lines: [{product_id, quantity}]}`: needs `manage_catalog`. Creates a draft supplier order for one active supplier and one to 20 lines of distinct active products of the company, quantity 1 to 1000000 each (sending both forms is refused), with an audit entry. An optional UUID `operation_reference` makes a manual creation retry-safe. An identical supplier and set of lines in the same company returns the existing order without another audit entry; a different supplier or quantities under that UUID return `idempotency_conflict` (409). Use a new reference for an intentional new order. The row carries `lines` and `quantity` as the total. Receipt posts one Material Receipt with all lines on one shelf and needs an approved rate on every line (`receipt_rate_missing` otherwise, nothing posted). The supplier invoice must equal the sum of quantity x approved rate over the lines. A return issues all lines at once and needs every line free on the shelf. Orders made before multi-line support read as one line.
- The Catalog screen has a Supplier orders section with the list and a create form (EN, DE, AR).

## Receiving a supplier order (BUY-001, core)

- `receive_supplier_order` (POST) `{company_id, order_id, location_id, lines?, reference?}`: needs `manage_catalog`. Receives onto one active shelf of the company: one ERPNext Material Receipt per call, valued at each product's approved rate. Without `lines` everything still open is received. With `lines` (`[{product_id, quantity}]`, each product once, at most the open quantity, else `receipt_exceeds_order` 409) only those quantities are received, and a `reference` (1 to 64 characters) is required. The order is `partial` until every line is fully received, then `received`. Each line of the returned order carries `received_quantity` and `remaining_quantity`. A repeat of the same `reference` and content adds no stock. The response contains the current order state and a separate `receipt_stock_entry` matching the original receipt, even after another delivery has changed the order's latest `stock_entry`. Matching a receipt reference does not bypass validation of explicit lines: malformed or duplicate lines give `validation_error` (400). A well-formed but different shelf or set of quantities for the same reference gives `idempotency_conflict` (409). Each receipt is stored as a SmartStock Supplier Receipt. Errors: `order_not_found`, `location_not_found`, `order_state` for a cancelled or returned order, `receipt_rate_missing` when a received product has no approved rate. A `partial` order cannot be invoiced (`order_state`); `reverse_supplier_order` returns everything received so far (all receipts, each shelf must have the goods free).
- Each draft row in the Supplier orders section has a shelf picker and a Receive button (EN, DE, AR).

## Recording the supplier invoice (BUY-001, invoice match)

- `record_supplier_invoice` (POST) `{company_id, order_id, amount, reference}`: needs `manage_invoices`. Records the supplier's invoice against a received order. The amount must equal quantity x the product's approved rate, to the cent; a mismatch is refused with `validation_error`. A repeat with the same values returns the same record; different values give `idempotency_conflict`. A draft order gives `order_state`. Writes an audit entry.
- This records the payable on the order only; it does not create an ERPNext Purchase Invoice. The amount rule (quantity x approved rate, no tax) is an assumption, like the sales invoice rule from phase 11.
- Received rows without an invoice show amount and reference fields with a Record invoice button (EN, DE, AR).
