# SmartStock product inventory

**17 December 2026.** The simulated English gallery represents commit `0237cfc`. The tables below describe the implementation under review including the local changes. Use the [screen matrix](SCREEN_REVIEW_MATRIX.csv) for one row per image and the [traceability matrix](REQUIREMENTS_TRACEABILITY_MATRIX.csv) for one row per captured state. The displayed sample account is evidence of a screen, never proof of authority.

## How to trace a workflow

Start at a capture ID. Find its area, state, access caption, route and original JPEG paths. Use the related Vue entry point, v1 method candidates, DocTypes and test modules to locate the implementation. The links are at area level. Only a named test result or recorded walkthrough establishes behavior for a specific case.

For example, B0202 maps to the restricted repair actions. Its three original widths and reproduced combinations appear in the [responsive audit](RESPONSIVE_AUDIT.md). The browser test checks layout and keyboard activation. The Frappe repair tests separately cover access and ledger effects.

## Surfaces and controls

| Workspace | Sets | Responsible user and boundary | Capability and status | Key residual risk |
|---|---:|---|---|---|
| Sign-in and invitations | 13 | Staff with individual accounts or a scoped invitation | Implemented. Session, expiry and invitation cases have tests | External mail delivery, MFA and physical shared devices need acceptance |
| Home and navigation | 30 | Active company membership | Role navigation, inbox, preferences, search and shortcuts implemented | Verify stale tabs during revocation and company switching |
| Stock | 11 | Stock reader with assigned warehouses or catalog administration | Balances, movements and CSV implemented | High-volume scans and drill-down pagination need measurement |
| Receiving | 76 | Explicit receiving assignment | Receipt, replay, scan and delivery line paths implemented | Physical devices, disconnected drafts and exception handling |
| Warehouse | 11 | Assigned employees and supervisors | Shelf lookup and RMAs implemented. Transfers and put-away partial | A rehearsal must not post against customer stock |
| Catalog and purchasing | 160 | Catalog and purchasing administration | Product, supplier, partial receipt, billing and price review implemented in part | Confirm invoice matching, trade discounts, delegated authority and receiving races |
| Blind count | 27 | Counter and independent reviewer | Count, hold, recount and review partial | Independent resolution and audited stock correction still required |
| Orders and assembly | 203 | Sales, assembly, explicitly granted pickers and dispatchers | Direct and seller-file intake, reservations, PC assembly, dispatch, invoice and returns implemented | Branch concurrency and cashier workflows require independent evidence |
| Quotes and customers | 37 | Sales administrators | Quotes, conversion, prices and contact grants implemented | Customer credit controls and CRM pipeline incomplete |
| Repairs | 87 | Authorized service personnel under configured policies | Custody, consent, parts, labor, invoices and warranty partially qualified | Service-desk role separation and physical handover |
| Finance | 13 | Invoice managers | Exports, allocations, terminal confirmation and gross receipt comparison implemented | External acceptance and fiscal checkout outstanding |
| Reports | 11 | Authorized administrators | Scoped summaries, history, ageing and audit implemented | Large data, scheduled exports and reproducibility |
| Members and company | 22 | Owner or administrator according to target role | Ownership, invitations and separate picking and dispatch grants implemented | Broader finance and purchasing delegation |
| Customer portal | 9 | Granted customer contacts | Account-scoped orders, repairs, warranty, downloads and returns implemented | Unlinked contacts, late replies, browser permission changes |
| Print views | 4 | Authorized staff on source document | Native PDFs tested separately from minimal gallery samples | Real printers, fonts, tax and layout sign-off |
| Put-away preview | 7 | Development only | Simulation. Not applicable as a production interface | Keep out of production until operator posting and recovery are qualified |

## Implementation outside the captures

- [API inventory](API_INVENTORY.csv) enumerates the 169 whitelisted methods in `smartstock.api.v1`, verb, framework guest routing and handler expressions. Frappe authentication, private Bench commands and other framework routes have separate boundaries.
- [Schema inventory](SCHEMA_INVENTORY.csv) enumerates 53 SmartStock DocType definitions, declared links and unique fields. Native ERPNext tables, applied indexes and actual customer sites require independent checks.
- [Managed subscriptions](MANAGED_SUBSCRIPTIONS.md) describes the private administrator interface. [Architecture review](ARCHITECTURE_REVIEW.md) covers workers, tenant sites, migrations and integrations.
- The idle lock, real authorization dialogs, scanner cameras, native printing and provider screens are absent or simulated in the archive. Track these separately. No operational records or credentials belong in this evidence directory.

## Rebuild the inventories

Use the archive at `output/SmartStock-ERP-Full-Documentation.zip`. Follow [screen_audit.py](../../tools/screen_audit.py) to verify hashes, decode the images and generate the contact sheets. Run `node tools/screen_audit_gallery.mjs` with the frontend dependencies installed. Then run `python3 tools/product_trace.py` to validate the image triplets and generate the trace, schema and method inventories. The original archive stays outside version control.
