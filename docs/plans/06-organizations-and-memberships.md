# 06 · Organizations and memberships

**Backlog TEN-002.** Requires [phase 05](05-application-foundation.md). Turn the synthetic role fixtures into tenant and company administration.

## Work

1. Add repeatable tenant site setup, verified host registration and legal-company onboarding. Reuse the site and company authorization model from phase 02.
2. Add company profile management, invitations, membership status changes and role assignments. Apply reviewed defaults so migrated employees retain their approved capabilities.
3. Implement company owner transfer, owner-count protection, and audit records. Serialize ownership changes for each company. Recheck permissions when access changes while a job or user request is pending. [Tenant isolation strategy](../security/tenant-isolation.md) · [Permission matrix](../security/permission-matrix.md)

## Acceptance

- Onboard a company, invite an employee, grant a scoped role, switch companies and then revoke the employee's access. Direct requests and pending work respect the resulting permissions.
- With two active owners, race two removals in separate connections. One succeeds and the company retains an active owner. Record who changed each membership.
- Verify unauthorized file and export reads fail across companies and sites. Handoff company administration to [phase 07](07-catalog-and-locations.md).
