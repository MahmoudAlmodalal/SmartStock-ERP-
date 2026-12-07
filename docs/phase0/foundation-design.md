# Foundation design proposal

ARC-002 · ARC-001 review outcome: Approved with Changes. Django and DRF are approved. The deployment, schema, contracts and policies below are proposals for the first receiving workflow.

## Application and trust boundaries

Use a Django modular monolith and PostgreSQL so posting a receipt requires one database transaction. Accounts owns identity and sessions. Companies owns tenants, membership and permissions. Products owns SKUs and units. Warehouses owns warehouses and their storage locations. Inventory alone posts movements and maintains balances. Audit records attributable administrative and security events, while the movement ledger records stock effects. Future orders, assembly and repair call inventory operations with a company, actor and source reference. None maintains its own quantity counter.

Serve Next.js/TypeScript and DRF behind one HTTPS origin. Route `/api/v1/` to Django. Next.js renders screens and sends authenticated browser requests. Django owns password checks, session rotation on login and invalidation on logout. Use a Secure, HttpOnly, SameSite=Lax session cookie and Django CSRF protection on unsafe methods, including login and logout. Bootstrap a masked CSRF token from Django and send it in the CSRF header. Validate the origin and enforce HTTPS. The session secret stays outside browser JavaScript. Same-origin routing simplifies cookies and CSRF but requires coordinated proxy settings and server-side session storage. After login, fetch a freshly masked CSRF token before the next unsafe request because login rotates the secret. Protect the login view explicitly even for anonymous callers. For development, route a single trusted local HTTPS hostname through a reverse proxy to loopback Django and Next.js dev servers, including frontend hot-reload connections. In production use the same path split at a TLS terminator with private upstreams. Preserve Host, strip client-supplied forwarding headers and set the trusted HTTPS proxy header at the edge. Keep cookies host-only. Provider and domain remain open. A split-origin deployment requires a fresh cookie, trusted-origin and CORS review.

For every tenant API and service call, including replay and background business jobs, require an active authenticated user, active membership, active company and a named capability (catalog management, location management, receive, view balances or view history). Scope querysets before lookups, joins, aggregation and pagination. Apply the same checks in service entry points. A client company selector only identifies the requested context. Jobs carry an explicit tenant and authorized principal, and recheck access when executed. Scope reports, exports and private file downloads to the company and check access at delivery. Include tenant and permission scope in cache keys. Restrict Django admin querysets, choices and writes, and require separate platform authorization and audit for exceptional staff access. Keep credentials in deployment secret storage, redact cookies, tokens and passwords from logs, and record actor, company, time, action, reference and outcome for sensitive changes.

## Conceptual data model

```mermaid
erDiagram
    USER ||--o{ MEMBERSHIP : holds
    COMPANY ||--o{ MEMBERSHIP : grants
    COMPANY ||--o{ PRODUCT : catalogs
    COMPANY ||--o{ WAREHOUSE : operates
    WAREHOUSE ||--o{ LOCATION : contains
    PRODUCT ||--o{ BALANCE : has
    LOCATION ||--o{ BALANCE : stores
    PRODUCT ||--o{ MOVEMENT : identifies
    LOCATION ||--o{ MOVEMENT : receives
    USER ||--o{ MOVEMENT : posts
```

| Entity | Required fields and constraints |
|---|---|
| Custom User | Stable ID, unique login identifier, password hash, active flag. Set AUTH_USER_MODEL and create User in the accounts initial migration before any migration referencing users. |
| Company | ID, display name, active flag. Owns each business row, including locations, balances and movements. |
| Membership | ID, company, user, role, active flag. Unique company/user pair. Roles map to server-side capabilities. |
| Product | ID, company, SKU, name, unit, active flag. Trim and uppercase SKU on write and enforce uniqueness on the canonical SKU within company. Lock unit after first movement to preserve quantity meaning. |
| Warehouse | ID, company, code, name, active flag. Unique canonical code per company. |
| Storage location | ID, company, warehouse, free-form code, optional label, active flag. Unique canonical code per warehouse. A code such as B-03 needs no rack or shelf parent. |
| Stock balance | ID, company, product, location, physical, reserved, unavailable. Unique NOT DEFERRABLE company/product/location tuple. Zero defaults. All quantities nonnegative and reserved + unavailable ≤ physical. |
| Stock movement | ID, company, product, location, actor, posting time, kind, signed physical delta, unit, operation reference and immutable canonical request fields. Unique company/operation reference for this single-movement receipt. A receipt delta must be positive. |

Give tenant-owned parent tables a unique (company, ID) target. Use database composite foreign keys for location → warehouse and balance/movement → product and location, each including company. Use Django UniqueConstraint for each parent target and the balance tuple (omit deferrable). Add named composite foreign keys in reversible RunSQL migrations after their parent keys exist. Keep scalar IDs and ordinary ORM relations aligned with the database. ForeignObject alone creates no database constraint. Inspect the migrated catalog and test cross-tenant rejection and migration reversal. See the [compatibility matrix](compatibility-matrix.md). Derive warehouse from location for stored stock rows. A service additionally verifies the warehouse selected on the request. Shared tables reduce operational overhead, but foreign keys enforce relationship integrity only. An unscoped read can still disclose data. Review all query paths and test isolation with two tenants.

Archive master data and deactivate users. Protect referenced company, product, location, warehouse and actor records from deletion. Keep location ownership and warehouse association stable once used. Posted movements are append-only. Correct mistakes through a separately authorized, documented compensating movement referencing the original. Preserve who posted each entry even if membership later ends.

One receipt produces one movement. Before transfers or assembly, distinguish the business operation reference from each movement ID so a single operation can post multiple entries atomically. Revisit receipt-only uniqueness at that boundary. Reservation, release and unavailable-stock operations must record their respective quantity effects even when the physical delta is zero. Future operation tables are outside this design.

Each balance represents one product in one location. A product can occupy several locations and each location can hold several products. Physical is on hand, reserved is allocated, and unavailable is on hand but unusable. Reserved and unavailable are disjoint. Available = physical - reserved - unavailable. Damaged units, when supported, are included in unavailable once. Use exact decimals, proposed numeric(18,3), with integer pieces and up to three decimals for approved fractional units. Reject excess precision and overflow without rounding. Sum each quantity across locations per product and unit.

## Receipt contract and transaction

All paths below are relative to `/api/v1/companies/{company_id}/`. Catalog and location writes require the corresponding manage capability. Reads require an authorized view capability. Receiving operators need read access to destination and product choices.

| Path | Methods and result |
|---|---|
| products/ | GET searchable by SKU/name, POST SKU, name and allowed unit. GET/PATCH products/{id}/ for details, updates and archiving. Duplicate canonical SKU returns 409. |
| warehouses/ and warehouses/{id}/locations/ | GET lists, POST code, name (warehouse) or optional label (location). GET/PATCH each detail for editing and archiving. Filter by active status for intake. |
| stock-balances/ | GET only. Page by product, search by SKU/name, return product, unit, all location rows with warehouse/location identifiers and codes, plus totals for physical, reserved, unavailable and available. Aggregate over the full product before pagination. |
| stock-movements/ | GET only. Page by posting time and ID, newest first. Filter by product, warehouse or location. Return ID, time, actor, kind, reference, SKU, location, unit and signed delta. |
| stock-receipts/ | POST with receive permission. Required fields are operation_ref (client-generated UUID), product_id, warehouse_id, location_id quantity (decimal string) and expected_unit_code (the exact unit code displayed to the operator). |

1. Authenticate and authorize the caller for this company. Check membership before revealing company activity. Parse required fields, including a nonempty allowed expected_unit_code. Canonicalize IDs and exact decimal quantity (10 equals 10.0). The immutable comparison includes product, warehouse, location, quantity and expected_unit_code.
2. Inside one Django atomic transaction at READ COMMITTED, acquire a transaction-scoped advisory lock on a deterministic hash of company and operation_ref. In a **subsequent SQL statement** read the movement for that pair so the snapshot includes a concurrent winner's commit. On a match return the original receipt, including after archival. A different canonical request returns 409 idempotency_conflict. Replay requires current access.
3. For new receipts acquire tenant-scoped master rows in product, warehouse, location order, ascending ID within each type. Use parameterized SELECT … FOR SHARE through the Django connection and retain locks until commit. FOR KEY SHARE permits changes to mutable fields. All competing edit paths follow the same order. Read active flags, actual unit and relationships from the locking reads; discard any earlier ORM values. Reject inactive or mismatched destinations. Compare expected_unit_code with the locked product unit before validating unit-specific precision. Mismatch returns 409 product_unit_changed with no writes. Unit edits take an exclusive product lock and check history in a subsequent statement before changing the unit. Once a movement exists the unit is fixed.
4. Validate positive finite quantity, numeric range and permitted scale without rounding. Use a parameterized PostgreSQL INSERT … ON CONFLICT on the NOT DEFERRABLE balance tuple. On insert initialize physical to the receipt quantity. On conflict add the incoming delta to the **current stored physical** in the update expression. Preserve reserved and unavailable. Check that the resulting total fits numeric(18,3), mapping overflow to a field error after rollback. Append one immutable movement in the same transaction and commit before acknowledging success.
5. First success returns 201, replay returns 200 with the same fields from the original movement: movement_id, operation_ref, product_id, warehouse_id, location_id, quantity, unit and posted_at. Read current balances separately. Retain the reference with the movement. On timeout or an unknown outcome retry the same reference and payload.

Use stable machine codes and localize display text. With DRF SessionAuthentication as the only authenticator, missing or expired sessions return 403 authentication_required. Missing membership or capability returns 403 permission_denied. An authorized member of a disabled company receives 403 company_inactive. CSRF rejection returns 403 csrf_failed. Map authentication, permission and CSRF failures at their respective boundaries, including the Django login view. No Basic authentication or challenge is needed. Return 400 validation_error with field details for malformed quantities, inactive selections or mismatched destinations, and 404 for missing or foreign IDs. The two 409 codes distinguish unit changes from reference conflicts. Retry only transient lock/deadlock or serialization failures, up to three whole transaction attempts with jitter. On exhaustion return 503 transaction_retryable with a correlation ID. On transport loss retry the identical pending reference and payload. Permanent errors receive no automatic retry. Roll back all failed writes and omit internal database details.

## Screens and acceptance

| Screen | Fields and actions |
|---|---|
| Products | Search SKU/name, page results, create or edit SKU, name and unit, archive. Show field errors, including duplicate SKU. |
| Warehouses and locations | Select warehouse, list/search locations, create or edit codes and names/labels, archive. Keep warehouse context visible where location codes repeat. |
| Receive stock | Select product by SKU/name, show unit, select warehouse then active location, enter quantity, review and submit. Persist the displayed expected_unit_code, quantity, selected IDs and reference together across refresh and retry. Never substitute a refreshed unit during retry. On product_unit_changed reload the product and require explicit quantity and unit review before submitting a newly confirmed operation. Show “Die Produkteinheit wurde geändert. Bitte Menge und Einheit prüfen.” or “The product unit changed. Review the quantity and unit.” Clear it after acknowledged success. After an uncertain outcome, resolve the original submission before editing it as a new receipt. |
| Inventory | Search and page products, show product totals and expand location rows with warehouse/code and four labeled quantities. Display units at both levels. |
| History | Filter and page dated entries. Show actor, product, location, signed quantity, unit and reference so staff can reconcile a receipt. |

Use German labels and localized number/date input and display by default, with English available. Send canonical decimals and timestamps on the wire. Provide keyboard-accessible desktop forms, labeled touch targets on tablets, loading feedback, distinct empty and filtered-empty results, inline validation and retryable error states. Confirm success with quantity, location and receipt reference. Search and pagination run on the server.

**Fictional acceptance example.** Create RAM 16GB (RAM-001, pieces). Receive 10 at A-01 and 5 at B-03. Inventory shows both rows and a physical total of 15. With zero reserved and unavailable the available total is also 15. History has two receipts.

Order entry and picking-list printing leave physical stock unchanged. Reservations affect availability. Issuance records the physical departure. Assembly must define when components are consumed and finished devices received so selling a finished device cannot also deduct its components. Keep customer-owned repair devices in custody records distinct from company-owned saleable stock and spare parts.

## Future test matrix

| Scenario | Acceptance evidence for implementation |
|---|---|
| Valid and invalid input | Exact fractional receipt for an allowed unit succeeds. Fractional pieces, zero, negatives, overflow, excess scale and inactive items fail without writes. Duplicate SKU fails within one tenant and succeeds across tenants. |
| Idempotency | Sequential and simultaneous identical submissions yield one movement and one delta. Replay after a lost response or archival returns original fields. Changed valid payload returns 409. Another company can use the same reference. |
| Concurrency | On PostgreSQL, independent connections synchronize two distinct receipts at an existing balance and at a missing balance. Both commit once, one row holds their sum. |
| Stale unit and master-data races | Changing the unit between form load and first receipt yields 409 product_unit_changed and zero writes. Race archival or a unit edit against posting using independent PostgreSQL connections. A prior edit is visible under lock, a prior receipt prevents a later unit change, and a later archive preserves history. |
| Inactive company and replay | With active user and membership, disable the company and verify new receipts, replay and background business work are denied. Revoke membership after posting and verify replay returns no original data. |
| Session and CSRF | Verify all distinct 403 codes. Immediately after login an unsafe request with the refreshed token succeeds and the pre-login token fails. |
| Atomic failure | On PostgreSQL inject failure after balance write. Both balance and history revert and a same-reference retry posts once. |
| Access and isolation | Exercise missing session, CSRF, inactive membership, read-only role, foreign product/location, warehouse mismatch and scoped list/totals/history. Attempt a cross-tenant insert directly and verify database rejection. |
| UI through API | In German and English run the fictional two-location example, reload, search and paginate. Verify history, totals, tablet submit/retry and two products sharing one location. |

Use PostgreSQL for all transaction and concurrency tests. This matrix is planned verification.
