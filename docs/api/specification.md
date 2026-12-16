# SmartStock API specification

This contract governs the future SmartStock browser client. The former Django routes are available in the [archived checkout](../deployment/guide.md#legacy-local-startup). Serve SmartStock's whitelisted methods under `/api/method/smartstock.api.v1.<operation>` on the same origin as the app. Each operation declares its allowed HTTP method and capability. Scope the request by site first and by the explicit `company_id` for company work. [Frappe REST API](https://docs.frappe.io/framework/user/en/guides/integration/rest_api) · [Permission matrix](../security/permission-matrix.md)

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
| Administrator | `view_catalog`, `view_stock`, `manage_company_profile`, `manage_non_owner_memberships`, `manage_catalog`, `manage_locations`, `manage_orders`, `manage_invoices`, `manage_stock_counts` |
| Warehouse Employee | `view_catalog`, `view_stock` |
| Viewer | `view_catalog`, `view_stock` |

Owners, administrators and warehouse employees can also receive `receive_stock` through an explicit company membership grant. Receiving and stock reads still check warehouse assignments.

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

For new ERP-002 receipts, the server reads the approved basic rate from the company product in company currency per stock unit. Reject a client-supplied rate as `validation_error`. If the rate is missing or nonpositive, return `receipt_rate_missing` before posting. An authorized exact replay returns its saved result even if the configured rate has changed.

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
- `get_pick_list` returns the internal list (SKU, name, shelf code, quantity) for a confirmed or picked order. `confirm_pick` moves the whole reserved order to the staging warehouse with a Material Transfer and keeps it reserved there, and a repeat returns the same result. `dispatch_order` ships a picked order through one Delivery Note from staging, and a repeat returns the same note. `cancel_order` on a picked order sets `return_pending`: the pieces stay in staging and unavailable until `confirm_return` moves them back to their shelves and closes the order. A dispatched order cannot be cancelled. All four need `manage_orders`.
- Serve order details, stock allocations and PDFs within the selected company. Use separate write operations for order confirmation, pick confirmation, assembly completion, dispatch, and invoice issuance. Validate the current state and use an operation reference for each write.
- For finance, expose the invoice and its synchronization status. Use the invoice identity and destination as the stable accounting transfer key. A manual retry is authorized and reuses that key. Ambiguous delivery requires reconciliation before retrying on a destination without idempotent delivery support.

- Short picks: `confirm_pick` takes an optional `picked` list of `{location_id, sku, quantity}`. If fewer pieces are collected than reserved, the order becomes `picking`, the rest stays reserved on the shelf, and `dispatch_order` is refused until the order is `picked`. `get_pick_list` then returns `lines` (still to collect) and `picked` (in staging). Cancelling from `picking` returns only the collected pieces.
- `print_pick_list`, `print_build_pick_list`, `print_delivery_note`, `print_invoice` and `portal_document` accept `format=html|pdf` and optional `locale=de|en|ar`. Omitting the locale keeps German. Other values return HTTP 400 with a `locale` validation error. The UI sends the active language on each request. Arabic uses right-to-left layout and isolates codes. Product names, amounts and serials come from the original records.
- HTML comes back in `html`. PDF uses the same template and returns base64 in `pdf_base64`. Rendering failure returns 503 `pdf_unavailable`. Delivery notes show recipient and shipping address without shelf codes. See [document verification](../pilot/localization.md).

## Assembly to order (phase 10)

These calls require `manage_orders` (Administrators only) and use the same error envelope as the order calls. Use POST unless marked GET.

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

- The Orders screen shows the open import review rows from `list_import_reviews` (existing API) under the import form: order reference, file row, a translated reason label and the server detail. Reasons: `malformed`, `unmapped_sku`, `archived_sku`, `over_limit`.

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
