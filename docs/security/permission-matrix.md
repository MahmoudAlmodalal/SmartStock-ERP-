# Permission matrix

Capabilities apply to the active company and are evaluated at the server. The table describes intended grants. Start the ERP-002 fixture with company owner, company administrator, warehouse employee and read-only viewer. Require explicit grants for operating capabilities when migrating a legacy warehouse employee. The old role could view the catalog without posting stock.

| Role | Scope | Allowed actions |
|---|---|---|
| Platform operator | Explicitly assigned sites | Provision, upgrade, back up and restore. Business support access requires a recorded authorization and a site-scoped identity. |
| Tenant owner | Tenant administration | Manage tenant settings, domains and company onboarding. Company operations require a company membership. |
| Company owner | Company | Manage company profile and memberships, including owner assignments. Business posting uses assigned operational capabilities. |
| Company administrator | Company | Manage profiles, non-owner memberships, catalog and locations. Owners and financial grants require the corresponding capability. |
| Inventory or warehouse manager | Company and assigned warehouses | Manage locations and inventory, approve adjustments and exceptions, review stock and audit history. |
| Warehouse employee | Assigned warehouses | View catalog, stock and job details. Receive, confirm picks, assembly steps or dispatch as specifically granted. |
| Purchasing manager | Company | Maintain suppliers, approve purchasing, and create purchase documents within assigned limits. |
| Sales manager or employee | Company | Import and manage orders. Discounts, approvals and cancellation are separately granted. |
| Finance manager | Company | Approve invoice issuance and accounting settings, inspect financial records, reconcile exports and authorize financial corrections. |
| Read-only auditor | Assigned company and report set | Read authorized documents and audit history. Export requires a separate grant. |
| Branch manager / warehouse supervisor | Assigned branches and their warehouses | Manage locations, orders (branch manager) and stock counts; approve operations within configured limits. |
| Receiver / picker / dispatcher | Assigned warehouses | Receive stock, pick orders or dispatch orders respectively; no other operational capability. |
| Purchaser / sales / cashier / technician | Company | Manage purchasing, manage orders, record payments, or configure/assemble PCs respectively. |
| Finance | Company | Manage invoices, approve operations and sensitive adjustments independently, view audit history. |

Approval policy (SS-01, `smartstock/approval_policy.py`): limits are configured by company, branch, role and operation, most specific wins and an unconfigured operation is denied. Sensitive operations (stock adjustments, financial corrections, price overrides, membership/ownership changes) always need an independent approver with the sensitive capability; self-approval is only possible for routine work within one's own limit, and approving with the requester's own delegated authority never counts as independent. Temporary delegation is time-boxed, revocable and capped at the delegator's limit; it never widens authority. Membership, branch and warehouse scope are revalidated from freshly read rows on writes, retries, downloads and company switches, so revocation takes effect immediately, and audit history keeps the original actor even when posting uses a controlled service identity.

Ordinary users receive the app's capabilities through memberships. A posting operation may use a site-local service identity with the minimal ERPNext document permissions needed for that action, after SmartStock verifies the caller, company and every target record. The service identity has neither browser sign-in nor API credentials. The original user remains in the SmartStock audit and the operation reference links the ERPNext document. [Frappe permission model](https://docs.frappe.io/framework/user/en/basics/users-and-permissions)

Component quarantine, replacement and inspected returns use the disabled `SmartStock Assembly Posting` identity. Installation and migration provision it. It can read Items for availability checks, create and submit its own transfer documents and bundles, and maintain Work Order reservations. Posting hooks restrict these writes to the authorized company and assembly warehouse. The initiating member remains the audit actor. If the identity is enabled, has a password or API credentials, or has unexpected roles, posting stops.

Membership changes require an active company and preserve an active owner. Invitations are time-limited, company-scoped and audited. Production sessions use secure, HTTP-only, host-only cookies and Frappe CSRF protection for writes. Protect sign-in and reset from abusive volume, support optional MFA where configured, restrict uploads and exports to business need, and redact credentials and buyer data from operational logs. [Tenant isolation strategy](tenant-isolation.md) · [API specification](../api/specification.md)

SS-18 core (`smartstock/security_recovery.py`): every operation exposed by `smartstock/api/v1.py` is registered with its methods, audience, kind, any-of capabilities, sensitivity and export-grant requirement, and unit tests fail if an exposed operation is unregistered or drifts. `authorize_operation` combines the registry with session checks (site/user binding, cookie flags, idle/absolute expiry, CSRF, step-up for sensitive operations) and revalidation against freshly read membership, so revocation denies the next write or download. Backup manifest/checksum verification, the restore checklist, retention/deletion policy and performance budgets are in [recovery policy](recovery-policy.md). Wiring the gate into every handler and proving it on a deployed site remain open.

## Branch approval checks

For a synthetic company, set the following private site configuration. Replace
the sample IDs with that company's IDs. Both approval endpoints read current
membership, user status and active warehouse assignments. Branch staff must
be assigned to at least one of the branch's warehouses. A missing, inactive
or cross-company warehouse disables that branch for approval checks.

```json
{
  "smartstock_branches": {"company-id": {"east": {"active": true, "warehouses": ["warehouse-id"]}}},
  "smartstock_approval_limits": {"company-id": [
    {"operation": "purchase_order", "currency": "EUR", "branch_id": "east", "role": "Branch Manager", "max_amount": "500"}
  ]},
  "smartstock_approval_delegations": {"company-id": [
    {"operation": "purchase_order", "currency": "EUR", "branch_id": "east", "delegator": "manager@example.test",
     "delegate": "supervisor@example.test", "starts_at": "2026-12-01T08:00:00+01:00",
     "ends_at": "2026-12-08T08:00:00+01:00", "max_amount": "200", "revoked": false}
  ]}
}
```

An exception requires independent approval. The requester cannot use their
own authority or delegate it to approve their own request. Only one active,
matching delegation can extend an eligible supervisor's authority. The
endpoints return decisions for routing. Each posting service must obtain
the requester and amounts from the underlying document and recheck them
at the time of posting.
