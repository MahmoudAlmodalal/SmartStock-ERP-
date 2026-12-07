# 02 · Tenant fixtures and access

**Backlog ERP-002B.** Requires [phase 01](01-runtime-and-app.md). Establish the authorization model with small synthetic fixtures.

## Work

1. Create two test sites with separate databases. Put two legal companies in Site A and one in Site B. Create two physical warehouses in the first Site A company and assign the receiver to the first warehouse only. Give a second test receiver access to both for the shelf selection check. Seed `RAM-001` independently in the companies at Site A, with distinct public product IDs and internal ERPNext Items.
2. Add company memberships and capability checks for owner, administrator, warehouse receiver and viewer. Seed one active user with different roles in the two Site A companies. Use one constrained site-local posting identity for approved stock operations and preserve the real actor for audit.
3. Implement `context` and the application authorization check used by receiving. Resolve the tenant from the verified site host before resolving the company. [Tenant isolation strategy](../security/tenant-isolation.md) · [Permission matrix](../security/permission-matrix.md) · [API contract](../api/specification.md#erp-002-interface)

## Acceptance

- An authenticated user gets only their active company memberships. Selecting the other allowed company changes the capabilities returned by `context`.
- The single-warehouse receiver passes the authorization check for the first warehouse and fails it for the second warehouse in that same company. A viewer, revoked membership, unknown site and forbidden company are denied. Exercise a company ID from Site A through Site B and confirm Site B exposes no source records.
- Confirm both `RAM-001` fixtures resolve to their own company's item. Handoff the fixtures and authorization boundary to [phase 03](03-receipt-and-inventory-api.md).
