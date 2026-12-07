# Risk register

| Risk | Owner for resolution | Mitigation and release evidence |
|---|---|---|
| A company record is exposed to users from another company or tenant | Security and platform | Separate sites for independent customers. Scope requests, search, exports and jobs on the server. Pass the two-site and two-company suite in ERP-002. |
| Concurrent changes remove the last company owner | Identity | Lock the company and verify owner count for membership edits and user disabling. Test two independent sessions and verify exactly one successful removal. |
| Receipt, order import, assembly or dispatch retry adds a second stock effect | Inventory and fulfillment | Use operation references, unique channel order keys and atomic posting. Verify replay, failure before commit and lost acknowledgement. |
| Staging transfer releases reserved stock into availability or duplicates the stock effect | Fulfillment | Qualify pick, reservation transfer, work-in-progress and dispatch on the pinned image. Compare shelf, staging and company totals against the ERPNext ledger. |
| SKU, UOM or warehouse codes collide during import | Migration | Dry-run canonicalization and map by stable source IDs. Require reviewed resolutions and reconcile inactive as well as active records. |
| Amazon integration lacks approved roles or relies on retired API calls | Integrations | Use validated seller files for the pilot. Verify marketplace authorization, data fields, retention policy and current API versions before enabling automated sync. |
| Accounting destination or supported import channel is unknown | Pilot finance owner | Identify the software, supported delivery method, account and tax mapping before FIN-001. Reconcile sample invoices and the retry behavior with Finance. |
| Legacy changes or data are lost during cutover | Migration and platform | Use the verified source checkpoint to recover legacy code. Classify deployments, rehearse a database and file restore for any customer data, and approve parity before customer cutover. |
| Backup succeeds but restoration fails | Operations | Test restore of database, public files, private files and site keys in both release environments, with documented recovery targets. |
| Customer-installed image or hosted frontend has unresolved licensing obligations | Product and qualified legal reviewer | Review the app and delivery artifacts, applicable licenses, notices, source obligations and trademark use before release. |
| Broad pilot scope slows adoption | Product and pilot operations | Start with one warehouse. Compare order-to-pick-list time, picking errors and quantity variance with the current workflow before scaling. |

Open items are tracked in the [project state](../phase0/project-state.md). Use the [test strategy](../testing/strategy.md) to record closure evidence.
