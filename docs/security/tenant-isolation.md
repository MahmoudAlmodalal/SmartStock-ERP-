# Tenant isolation strategy

Each independent customer receives one Frappe site. The site contains its companies and users, has a separate database and file namespace, and is assigned a verified hostname. One user can hold different roles in different legal companies at the same site. [Frappe Sites](https://docs.frappe.io/framework/user/en/basics/sites)

| Consideration | Separate site per tenant, selected | Shared site with multiple companies |
|---|---|---|
| Isolation | Separate databases, database grants and file namespaces for independent customers. | Common site credentials and storage. All customer boundaries depend on document and query permissions. |
| Domains | Map each verified hostname to one site at the HTTPS gateway. | Multiple hosts can route to one shared site. Host routing provides no customer data isolation within it. |
| Recovery | Restore a site database and files to an isolated replacement, then switch that tenant. | Tenant-specific recovery requires selective extraction from a shared backup and reconciliation. |
| Cost and scaling | Site setup, upgrades, backups and recovery are per tenant. Share approved infrastructure and automate those jobs. | Fewer site operations, with more shared-data security review and larger recovery impact. |
| Cross-company use | Switching is within the tenant and requires a fresh membership check. | ERPNext company features support legal entities within a tenant. Unrelated companies still share a site. |

## Enforcement

- Route only hostnames registered to the tenant. The trusted gateway sets the site selection and forwarding metadata, including the HTTPS indicator. Reject unregistered hosts and use host-only secure session cookies. Internal web, Redis and database endpoints stay on private networks.
- Require a live session and an active user, company and membership for every company operation. Use an explicit company ID in the route and request, including independent browser tabs. Resolve referenced items, orders and locations in that company before returning or changing them.
- Apply scope to searches, counts, reports, exports and private file downloads. Carry the site and company in cache, queue and export identities. Recheck user authority when a background task acts on behalf of a user, and validate the approved company and destination for system accounting work.
- Grant employee access to narrow SmartStock operations. Use Frappe permissions and company-aware checks on any allowed direct document path. Staff are site web users, while authorized technical operators have separate Desk access. Record elevated access and the reason for it.
- Serialize ownership checks and changes using a stable company record. Check the active owner count and write the audit in the same transaction. Disabling a user with active ownership must check each affected company in a consistent lock order.

## Verification

Test two sites and two legal companies in one of them. Use the same visible SKU in both companies, give a single within-site user different roles, and exercise company switch, search, exports, private attachments, background actions and role revocation. Check that site backup and restore reproduce the intended tenant without adding access to another site's records. [Permission matrix](permission-matrix.md) · [Test strategy](../testing/strategy.md)
