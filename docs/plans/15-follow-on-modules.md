# 15 · Follow-on modules

The priority backlog below extends the pilot. Select one work package at a time once its dependencies are available. [Module delivery plan](../modules/delivery-plan.md) · [Roadmap](../roadmap.md#priority-backlog)

| Work package | Prerequisite | Smallest delivery and check |
|---|---|---|
| INV-003 | FUL-001 inventory flows | Add one stock count and reconciliation workflow. Compare counted, corrected and posted quantities before expanding to valuation, aging, batches and serials. |
| BUY-001 | Catalog, warehouses and inventory | Add one supplier order, receipt and payable workflow. Confirm the receipt adds stock once and the invoice matches the order. |
| MFG-001 | Assembly-to-order acceptance | Add work-order planning and costing for one product family. Reconcile planned and actual components and finished units. |
| RPT-001 | Accepted source module | Ship one company-scoped report or export and reconcile its totals with ERPNext. Recheck permissions at file download. |
| NTF-001 | Active order and identity flows | Deliver one opted-in event with a company-scoped message. Retry its delivery without sending duplicate notifications. |
| ADM-001 | Organization management and the related module | Expand one setting or approval rule with authorization, validation and audit evidence. |
| AMAZON-001 | Seller file flow and marketplace authorization | Qualify the current SP-API for one seller and marketplace. Reconcile intake retries, SKU mapping, cancellation and status updates against the source. |

Plan customer-device repair custody separately after the product owner confirms its order relative to advanced manufacturing. Define custody status and permissions before connecting repair stock movements. [Product requirements](../product/requirements.md#later-delivery)

## Evidence: INV-003 minimal stock count

- smartstock/stock_count.py with doctype SmartStock Stock Count and the API `count_stock` and `list_counts`. CI run 48159084132: 111 tests, OK, on ERPNext. Five new tests cover surplus and shortage with balance equals count, no posting on a match, replay, empty shelf and reserved-quantity refusal, bad input and roles.
- Screen: a "Count stock" panel on the Catalog screen (administrators pick product and shelf there, because they have no assigned shelves on the stock screen). Checked on the mock server only (79 e2e checks).
- Chosen by me as the only package whose prerequisites exist. Not chosen by the owner.

## Evidence: RPT-001 minimal stock report

- smartstock/stock_report.py, API `stock_report_csv`, and a download button on the Stock screen. CI run 48167094366 (backend): 115 tests, OK, on ERPNext. Four new tests: totals match the ERPNext bin and the stock view, a count correction shows up, scope per role, formula-safe cells.
- The button was checked on the mock server only (80 e2e checks).
- Chosen by me, not by the owner. Reconciliation against ERPNext covers stock quantities only. Money totals and tax are not in this report.

## Evidence: NTF-001 minimal dispatch notification

- smartstock/notifications.py with doctype SmartStock Notification (the outbox), a `notify_dispatch` check on the company, the API `set_notifications`, a queue step inside the dispatch transaction, and `scan` on the scheduler. CI run 48172505459: 126 tests, OK, on ERPNext. Eight new tests: opted out gets nothing, one pending row at dispatch and no second on a repeat, the scan sends once, no contact email queues nothing, no channel sends nothing, a lost acknowledgement on a channel without a key waits as needs_check and is never resent, an idempotent channel is retried with the same key, and only Owner or Administrator can change the opt-in.
- The channel is synthetic in tests. Nothing real is sent: no email, no SMS, no webhook. A real channel is a one-line site config entry plus a callable, and none is configured.
- No UI toggle yet; the opt-in is API-only. Chosen by me, not by the owner.

## Evidence: ADM-001 minimal order line limit

- smartstock/settings.py with the API `set_order_limit`, a `max_line_quantity` field on the company, and enforcement in the order import. CI run 48175986010: 130 tests, OK, on ERPNext. Four new tests: Owner and Administrator can change the limit and each change is audited, bad values and other roles are rejected, a line over the limit goes to review and nothing is imported while a line at the limit imports, and 0 means no limit.
- The import review reason list gained `over_limit`. Chosen by me as the smallest useful company rule, not by the owner.

## Evidence: notification opt-in on the company profile screen

- The profile read exposes `notify_dispatch`, and the company profile form saves it through `set_notifications`. CI run 48178081144: 130 backend tests, OK, on ERPNext; frontend and unit green. The mock server implements `set_notifications`; the e2e checks the opt-in survives a reload (81 checks).
- The screen was checked on the mock server only. The checkbox is mock-verified, not verified against the real backend.

## Evidence: order line limit on the company profile screen

- The profile read exposes `max_line_quantity`, and the company profile form saves it through `set_order_limit`. CI run 48180019177: 130 backend tests, OK, on ERPNext; frontend and unit green. The mock server implements `set_order_limit`; the e2e checks the limit survives a reload (82 checks).
- The screen was checked on the mock server only.

## Evidence: import review on the Orders screen

- The Orders screen lists open import review rows, so over_limit lines from ADM-001 are visible. CI run 48182227900: 130 backend tests, OK, on ERPNext; frontend and unit green. The mock records review rows on import; the e2e checks the panel lists the bad line (83 checks).
- The screen was checked on the mock server only.

## Evidence: resolving an import review row

- `resolve_import_review` with authorization, a not-found error and an audit entry, plus a "Mark resolved" button per row. CI run 48184173502: 131 backend tests, OK, on ERPNext. One new test: resolving closes the row once, a repeat is harmless, the audit entry exists, a wrong id is not found and a Viewer is denied. The e2e checks the panel clears after resolving (84 checks).
- The button was checked on the mock server only.

## Evidence: supplier list (BUY-001, first step)

- smartstock/suppliers.py with doctype SmartStock Supplier, the APIs `add_supplier` and `list_suppliers`, and a Suppliers section on the Catalog screen. CI runs 48185702374 (backend) and 48187440163 (UI): 134 tests, OK, on ERPNext. Three new tests: add and list with an audit entry, duplicates and bad values refused, other roles cannot add while a Viewer can list. The e2e adds a supplier and checks the list (85 checks).
- The screen was checked on the mock server only. Suppliers use `manage_catalog`, chosen by me, not by the owner. This is only the supplier list; the supplier order, receipt and payable workflow of BUY-001 is not started and needs the owner's scope decision.

## Evidence: draft supplier orders (BUY-001, second step)

- Doctype SmartStock Supplier Order, the APIs `create_supplier_order` and `list_supplier_orders`, and a Supplier orders section on the Catalog screen. CI runs 48188894258 (backend) and 48190613598 (UI): 137 tests, OK, on ERPNext. Three new tests: create and list with an audit entry, bad supplier, product and quantity refused, other roles cannot create while a Viewer can list. The e2e creates a draft and checks the list (86 checks).
- The screen was checked on the mock server only. Drafts only: no receipt, no payable, no stock effect. Uses `manage_catalog`, chosen by me, not by the owner. The BUY-001 core (receipt adds stock once, invoice matches the order) is not started.

## Evidence: receiving a supplier order (BUY-001, core)

- `receive_supplier_order` posts one Material Receipt onto the chosen shelf and marks the draft received, once. CI runs 48194843660 (backend) and 48196733234 (UI): 140 tests, OK, on ERPNext. Three new tests: the receipt adds the stock once and a repeat returns the same stock entry, a wrong order or shelf is refused and other roles cannot receive, and a product without an approved rate fails with `receipt_rate_missing`. The e2e receives a draft and checks the status (87 checks).
- The button was checked on the mock server only. The administrator picks the shelf, chosen by me, not by the owner. BUY-001 still lacks the payable: no supplier invoice matches the order yet.

## Evidence: supplier invoice match (BUY-001, last minimal step)

- `record_supplier_invoice` checks the invoice against the order and records it once, plus the form on received rows. CI runs 48199672588 (backend) and 48201285136 (UI): 142 tests, OK, on ERPNext. Two new tests: the amount must match quantity x approved rate, the record happens once with idempotency_conflict on different values, and only a received order can be billed by the right role. The e2e records an invoice and checks it shows (88 checks).
- The form was checked on the mock server only. The amount rule is an assumption (no tax, no currency conversion, no partial invoices). No ERPNext Purchase Invoice is created. Uses `manage_invoices`, chosen by me, not by the owner.
- BUY-001 minimal loop is complete: supplier list, draft order, receipt onto a shelf, invoice match. What is missing against the full package: multi-line orders, partial receipts, a real Purchase Invoice, and payment.
