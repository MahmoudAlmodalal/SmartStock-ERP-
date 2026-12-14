# SmartStock workspace enhancements

14 December 2026 · Local implementation and verification

## Local evidence

| Check | Observed result |
|---|---|
| Vue type checking and production build | Passed |
| Vitest | 15 passed |
| Chromium with the development API | 152 passed, including offline queue sync, shared-device idle lock, partial catalog updates, Excel download and Arabic phone navigation beyond 100 products |
| Python 3.14 unit tests | 55 passed |
| Frappe integration tests | 200 passed in the complete run against an isolated migrated site. The enhancement module passed all seven tests after the transaction retry change, including the added retry regression test. |
| Simultaneous receipt confirmation | Four successful two-process runs after the retry change. Both sessions received the same movement ID and the database contained one receipt per reference. |

The browser and Frappe suites exercised separate environments. They do not establish end-to-end deployment readiness. No production site was changed.

## Try the workflows

- Open Home, choose a job view, then expand **Customize metrics**. Hide, widen or move a metric. Save the layout to use it in another browser. Owners and Administrators can publish one company template per job view. Applying a template changes the preview. Save to make it personal.
- Press **Ctrl K** or **⌘ K** to search. Choose a product, shelf, order, repair or quote. Open a Stock shelf to inspect its warehouse and return with Back. The separate customer portal searches within the current account.
- In Catalog, use **Current page** to combine filters, sort columns in priority order, change widths and pin a column. Header clicks cycle ascending, descending and unsorted. Saved columns and ordering are personal. Page filters apply to displayed rows. **All matches** uses the server search, independent of page filters. Review the selection before archiving or restoring. If a revision changed, cancel the failed preview, refresh the record and select it again. CSV and print use the selected browser rows. Excel rereads up to 5,000 IDs on the server.
- Under Receiving, expand **Shared receiving**, choose a shelf and start a delivery. Another authorized receiver can open the same delivery ID in that warehouse. Scan or enter a SKU, set the quantity and add it to the delivery. Choose **Confirm my lines** after checking the counts. A failed line stays editable. Supervisors can transfer responsibility with a reason. Legacy pending receipts use the original recovery flow.
- Open the bell to see current receiving assignments, waiting orders, service jobs ready for handover, pending purchases and DATEV work according to access. Read state and muted categories follow the membership. These are live work lists. Completed work can disappear from the list.
- Use Reports to compare equivalent periods by currency. Backlog counts are measured at site midnight and the latest 90 recorded days are shown. A gap means the corresponding measurement is unavailable. Invoice totals use posting dates. Current stock totals describe the present.
- Select shared device at sign-in to use five-minute idle sign-out. A disconnected locked device needs connectivity to end the session. Do not enable shared-device use in production without credential isolation and device testing.

## Operational boundaries

Apply the additive DocTypes and membership and assignment fields with a site migration before enabling this client. Use matching backend, scheduler, gateway and static builds. The scheduler runs `smartstock.workspace.snapshot`. The gateway supplies the scope header for the staff service worker. Open the staff app at `/smartstock/`. The worker caches only public icons and the neutral fallback page. It excludes the authenticated entry document and API responses.

For receiving, open the assigned warehouse online before disconnecting. Product lookup during a connection loss uses the items already loaded. Add provisional lines explicitly. Local draft mutations use IndexedDB with a per-site, membership and assignment key obtained online. The in-memory queue accepts new writes for four hours after opening the warehouse. Keep the tab open for foreground synchronization. After reopening online, select the same warehouse to review queued work. A failed sync leaves the mutation for review or explicit discard. Reassignment, clearing storage or rotating site keys can prevent local recovery. Final posting is always explicit. Never clear browser storage as a retry step.

Quote, product, purchase and finance form drafts use private revisioned server records. Repair intake has one company service draft. Save conflicts preserve the open form for manual review. Verify the saved status before leaving. There is no offline financial submission.

## Remaining rollout work

- Extend the page-level table controls to remaining modules, including full-dataset multi-sort, named views, inline editing, durable bulk jobs and expiring background exports.
- Add compact create dialogs, explicit quote and purchase draft sharing, field-level conflict resolution and multiple simultaneous repair drafts.
- Finish scanner ambiguity selection, line editing leases, abandoned serial release and linked deliveries spanning warehouses. Validate camera and hardware scanning and realtime delivery through the production gateway.
- Expand the widget library, multiple named personal layouts, historical inventory reconstruction, stock and repair snapshots, and reconciliation across tenant time zones.
- Add persistent notification history, priority, low-stock and system events, quiet hours, push, email and digest delivery. Existing dispatch messages remain separate.
- Verify installation and upgrades on target devices, same-employee offline unlocking and encrypted reference data, then test revocation, storage loss, device handover, two-tenant isolation and rollback before a pilot.
