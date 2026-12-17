# Subscription packaging and monetization

**17 December 2026 update.** [ADR-0007](../adr/0007-german-retail.md) selects German retail and managed subscriptions for the first launch. The following Starter prices, limits and exclusions are historical hypotheses. The [operator guide](../market-readiness/MANAGED_SUBSCRIPTIONS.md) explains the implemented register and warehouse expansion limit. No production price or trial is implied.

[Decision #13](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/13) sets the first hosted Starter experiment. Other tiers, add-ons and trial mechanics below remain proposals.

## Starter price test

| Market | Monthly base | Monthly seat 6–10, each | One-time onboarding | Monthly savings required at base |
|---|---:|---:|---:|---:|
| Palestine | USD 49 | USD 5 | USD 149 | USD 147 |
| Germany and European expansion | EUR 99 | EUR 10 | EUR 399 | EUR 297 |

These are test prices awaiting buyer evidence. Start month-to-month. Allow cancellation at any time with access through the paid period. Once retention is established, offer annual prepayment at ten monthly payments.

For the first three design partners, waive migration, warehouse configuration and training fees in exchange for structured feedback. Charge one month of Starter for the separate pilot and credit it toward the first subscription payment. The proposed free Professional trial does not apply. Track conversion and retention in the [pilot runbook](../pilot/runbook.md#buying-criteria).

Starter includes unlimited products and orders, manual entry and seller files, assembly, basic serial capture and finished-device history, one accounting destination, basic reporting, backup, export and business-hours email. See [first-offer exclusions](requirements.md#first-paid-offer).

## Packaging overview

| Item | Proposal |
|---|---|
| Delivery models covered | Hosted service and customer-installed release (same application image) |
| Primary value metric | Active warehouse per tenant |
| Secondary levers | Named-user seats, add-on modules, marketplace channels, storage and API usage |
| Tier names | Starter, Professional, Enterprise |
| Pilot footing | One warehouse and one company, so the pilot fits Starter limits but should be contracted separately |

Related: [Product requirements](requirements.md) · [Enhancement backlog](enhancement-backlog.md) · [Roadmap](../roadmap.md) · [Module delivery plan](../modules/delivery-plan.md) · [Tenant isolation](../security/tenant-isolation.md) · [Upstream compatibility](../architecture/upstream-compatibility.md) · [Risk register](../decisions/risk-register.md)

## 1. Packaging principles

### 1.1 What is never gated

A tier limit must never stop a normal working day. The following stay available in every tier, including Starter:

- Sign-in, membership checks, company switching and role enforcement.
- Receiving, picking, staging, assembly-to-order, dispatch and shipment posting.
- Issuing the sales invoice itself, and viewing its sync status.
- Amazon order-file import and manual order entry.
- Stock correctness, on-hand/reserved/available views, movement history and audit history.
- Export of the tenant's own data, and backup/restore commitments.
- Security fixes, tenant isolation and statutory record keeping (GoBD-style immutability and traceability).
- The basic operational reports a warehouse needs to close the day.

The Starter usefulness test: a one-warehouse, one-company electronics business can run the full import-to-invoice loop for unlimited orders with a small team. If Starter cannot finish a normal day, the gate is in the wrong place.

### 1.2 What is gated

Gate scale and advanced capability, not the daily loop:

- Scale: extra warehouses, companies, named users, storage and API volume.
- Advanced modules: advanced serial reporting, repairs, approval rules, customer portal, SSO, scheduled and audit reports.
- Integrations: live marketplace connectors, accounting destinations beyond one, localization packs.
- Service level: priority support, SLA, onboarding and migration services.

Never meter transactions or shipped units. A per-order meter would push customers back to spreadsheets during their busiest week and would punish the behavior the product exists to encourage.

### 1.3 Choosing the value metric

| Metric | Strengths | Problems for SmartStock | Verdict |
|---|---|---|---|
| Per named user | Familiar, easy to buy, self-scaling | Warehouse-floor adoption needs many low-authority accounts; per-user pricing suppresses exactly the usage that creates value and retention | Secondary lever only, with included seats |
| Per warehouse (recommended) | Tracks the operational footprint, grows with the customer, predictable, does not punish shop-floor adoption, matches where value and support cost live | Large warehouses are worth more than small ones; needs a fair-use definition | Primary metric |
| Per company or per site | Simple, matches legal entities and the tenant boundary | A tenant can add companies without adding operations; per-site collapses a multi-company tenant into one price and undercharges; per-company punishes legal restructuring | Included allowance, not the meter |
| Per transaction or unit | Aligns with volume | Unpredictable, seasonal, disputes over counting, discourages usage | Rejected |

Recommendation: price the tenant on a platform fee per tier plus a per-warehouse allowance and a per-warehouse overage. Charge seats beyond the included allowance, and sell add-ons on top. A warehouse is counted once per tenant even when several companies use it, which keeps the metric honest for multi-company tenants.

Bill on enabled production warehouses, not "activity", so a customer cannot park warehouses idle to dodge the meter. Allow a seasonal warehouse to be suspended for part of the year as a fair-use exception. Staging or test sites are not production warehouses.

## 2. Tiers

Draft limits for discussion. The numbers are packaging defaults, not commitments.

| Dimension | Starter | Professional | Enterprise |
|---|---|---|---|
| Warehouses (enabled, per tenant) | 1 | 5 | Custom, negotiated |
| Companies (per tenant) | 1 | 5 | Custom, negotiated |
| Named users (included) | 5 | 20 | Custom, negotiated |
| Storage (billable) | 25 GB | 150 GB | Custom, negotiated |
| API requests | 10,000 / month | 100,000 / month | Custom, negotiated |
| Sites | 1 tenant site | 1 tenant site | 1 tenant site plus an optional non-production staging site |
| Support | Email, business hours | Priority support, 8x5 | 24x7 P1, named contact |
| SLA | None | Response targets only | 99.9% uptime target with service credits (draft) |

Tier rules:

- One tenant is one Frappe site. Tiers apply to the tenant, never to a company inside it.
- A named user consumes one seat regardless of how many company memberships the person holds. Customer portal contacts do not consume seats.
- Starter includes five named users and sells seats six through ten. Upgrade to Professional for an eleventh user or second warehouse. Professional and Enterprise can add seats and warehouses.
- Enterprise limits are a negotiated schedule with floors, not unlimited by default. "Unlimited" is sold as a custom allowance with a fair-use clause.

### 2.1 Feature matrix

| Capability | Starter | Professional | Enterprise |
|---|---|---|---|
| Receiving | Included | Included | Included |
| Picking, staging and dispatch | Included | Included | Included |
| Assembly-to-order (BOM and work order) | Included | Included | Included |
| Sales invoice issuance | Included | Included | Included |
| Accounting destinations | 1 | 2 | Custom |
| Amazon order-file import | Included | Included | Included |
| Live marketplace connectors | Add-on only | 1 pack included, further packs as add-ons | All packs included |
| Serial tracking | Basic, including finished-device history | Included | Included |
| Repairs | Add-on | Add-on | Included |
| Reports | Basic operational | Saved filters, scheduled exports | Plus audit and cross-company reports |
| Customer portal | Not included | Included | Included |
| API | Included quota, read and write | Higher quota, webhooks | Custom quota |
| SSO (SAML/OIDC) and SCIM | Not included | Not included | Included |
| Approval rules | Not included | Basic single-step | Advanced multi-step |
| SLA | None | Priority response, no uptime SLA | 99.9% uptime SLA, P1 coverage |

### 2.2 Buyer profile and upgrade path

- Starter serves a single-warehouse electronics business or pilot team. Upgrade for a second warehouse or more than ten users.
- Professional: a growing multi-warehouse or multi-company tenant. Buys scale, automation and integrations. Upgrades when it needs SSO, an SLA, a multi-step approval chain or a staging site.
- Enterprise: a group with several companies, high order volume or a security review. Buys support, governance and procurement comfort. It is negotiated, including customer-installed delivery.

The pilot company fits Starter on scale, so pilot pricing should be a design-partner agreement rather than list price. That is an owner decision.

## 3. Add-on catalog

No prices are proposed here. Each add-on names its pricing lever and unit so the owner can set the number once.

| Add-on | Unit | Pricing lever | Available to | Guardrail |
|---|---|---|---|---|
| Marketplace connector pack: Amazon | Per connected seller channel, per company | Recurring per channel, with an included order-volume band and overage bands | All tiers | File import remains available; live sync depends on AMAZON-001 and seller authorization |
| Marketplace connector pack: Kaufland | Per connected seller channel, per company | Recurring per channel, volume-banded; bundle discount for two or more channels | All tiers | Reuses the external order identity contract |
| Marketplace connector pack: OTTO | Per connected seller channel, per company | Recurring per channel, volume-banded | All tiers | Same contract |
| Marketplace connector pack: eBay | Per connected seller channel, per company | Recurring per channel, volume-banded | All tiers | Same contract |
| Marketplace connector pack: Shopify | Per connected store, per company | Recurring per store, volume-banded | All tiers | Same contract |
| Repair module | Per tenant | Flat module fee plus optional repair-technician seats | Starter and Professional as add-on; Enterprise included | Repair custody stays separate from saleable stock |
| Localization pack: DATEV/GoBD Germany | Per tenant | Flat recurring per country pack, annual term | All tiers | GoBD record keeping is core; DATEV export is the convenience integration |
| Localization packs: later markets | Per tenant, per country | Flat recurring per pack | All tiers | E-invoicing that is legally mandatory belongs in core, not an add-on |
| Extra storage | Per 100 GB block | Pure usage, monthly true-up | All tiers | Warn at 80/100%, never delete data on overage |
| API overage | Per 10,000 requests | Usage-based, soft cap with opt-in overage | All tiers | UI session traffic, connector traffic and webhook deliveries are excluded |
| Extra warehouse | Per enabled warehouse | Recurring per warehouse above the tier allowance, volume-discounted | Professional and Enterprise | Starter must upgrade first |
| Extra seat | Per named user | Recurring per seat above the included allowance | All tiers | Memberships in several companies do not multiply seats |
| Priority support uplift | Per tenant | Flat recurring | Starter | Does not create an uptime SLA |

Connector packaging notes:

- Charge per connected channel, not per order, so a customer can grow into the connector without a surprise bill.
- Use order-volume bands only as a fair-use ceiling for very large sellers. Do not make the connector a per-order meter.
- Connector packs may be bundled two or more at a discount. Bundling is a lever, not a price.
- The base product imports Amazon files. The Amazon add-on buys live sync, reconciliation and status updates.

## 4. Expansion and retention levers

| Lever | Mechanic | Revenue effect |
|---|---|---|
| Free trial | 30 days of Professional features, capped at one warehouse and five users, no card required, seeded demo data plus catalog import | Converts on demonstrated time-to-first-dispatch, not on feature tours |
| Self-serve onboarding | Wizard for company, warehouse, storage locations, catalog CSV and first order import; guided checklist | Activation is the strongest retention signal; reduces paid onboarding cost |
| In-app upgrade moments | Contextual prompt at the exact limit or missing capability, with the value stated in workflow terms | Turns expansion into a product action instead of a sales call |
| Annual prepay | Lever: two months free on annual versus monthly list (roughly 17%); quarterly and monthly at list | Improves cash and reduces churn, at an explicit discount cost |
| Migration and onboarding services | Fixed-fee package: catalog cleanup, opening stock, Amazon SKU mapping, training; credited on Enterprise annual | One-time revenue and a de-risked first month |
| Priority support | Included in Professional, uplift add-on in Starter | Raises ARPU and retention for small teams |
| Enterprise SLA | 99.9% uptime target with service credits, 24x7 P1, named contact, quarterly review | Justifies Enterprise premium and procurement approval |
| Customer-installed license | Annual license plus support and update entitlement, same entitlements enforced by an offline license file | Serves customers who cannot use the hosted service; protects recurring support revenue |

In-app upgrade moments to build first:

| Trigger in the product | Offered next step |
|---|---|
| Third Amazon file import in 14 days | "Connect Amazon to stop manual imports" |
| Second warehouse created | Professional warehouse allowance |
| Sixth user invited | Additional Starter seat through ten users |
| Eleventh user invited | Professional |
| Scheduled report export requested | Professional reports |
| Portal contact invited | Customer portal (Professional) |
| Second company created | Professional company allowance |
| SSO requested | Enterprise |
| API quota at 80% | API overage or Enterprise |
| Storage at 80% | Extra storage |

Trial and conversion rules:

- A trial tenant keeps its data for 90 days after expiry and can resume by paying, without re-onboarding.
- Downgrade after trial goes to Starter, never to a locked state that prevents order dispatch.
- Do not offer a permanent free tier by default. A free Starter plan is an owner decision; if approved, it must pass the Starter usefulness test and still carry support cost.

## 5. Entitlements, limits and metering

- Entitlements are evaluated per tenant site by one capability service. Plans grant capabilities; add-ons grant capabilities with a quantity; company-level overrides are exceptions, logged and reviewed.
- Limits are soft by default: warn at 80%, warn again at 100%, allow a 14-day grace period, then restrict the specific expansion (for example, block a new warehouse) rather than the working day. Never block picking or dispatch for a billing limit.
- Metering definitions:
  - Named user: a distinct person who can sign in during the billing period. Deactivating frees the seat, but a company must keep at least one owner.
  - Warehouse: an enabled production warehouse at the start of the billing period; seasonal suspension allowed once per period.
  - Storage: attachments, generated exports and backups retained beyond the standard window; the live database and standard backup retention are not metered.
  - API request: an authenticated external request using an API key or token. UI sessions, connector traffic and outbound webhooks do not count.
- Billing runs through an external billing provider. SmartStock stores a billing reference, never card data. The Frappe site stays the tenant boundary; no customer shares a site to avoid a limit.
- Dunning: 14-day grace, then read-only access, with data export available throughout. Deleting a tenant's data requires the owner-approved retention policy.
- Customer-installed releases use the same entitlement model with an offline license file and a manual renewal path. The license must not attempt to restrict rights that the upstream GPLv3 license grants on distributed code; that is a legal review item, not a product gate.

## 6. Guardrails

- Do not gate anything on the never-gated list in section 1.1.
- Do not meter transactions, orders or shipped units.
- Do not make Starter a demo. It must run a complete day for one warehouse.
- Do not gate statutory compliance. GoBD record keeping and legally mandated e-invoicing are core; DATEV export is an add-on.
- Keep one tenant boundary per site. Companies inside a tenant count against the company allowance; memberships do not multiply seats; a staging site never processes production work.
- Hard locks are a last resort. A warehouse mid-dispatch must never be stopped by a billing event.
- Grandfather pilot terms deliberately: the pilot contract may include limits and features that later differ from list packaging.

| Owner decision | Product decision |
|---|---|
| Exact prices, currency and price localization | Which capability sits in which tier |
| Whether Starter is free or paid, and trial length | Limit defaults and overage mechanics |
| Pilot contract terms and discounts | Upgrade triggers and in-app messaging |
| Annual, multi-year and launch discounts | Metering definitions and grace periods |
| Customer-installed license model and GPL distribution strategy | Support response targets (within the support budget) |
| SLA target and credit policy | What gets instrumented and when |
| Whether repairs are included in Professional | Entitlement model and capability naming |
| Partner or reseller model | Portal contact and seat rules |

## 7. Metrics

| Metric | Definition | Why it matters |
|---|---|---|
| Activation | Tenant reaches first warehouse, catalog import, first order import, first pick list and first dispatch plus invoice within 30 days | Predicts conversion and retention better than signups |
| Time to first dispatch | Days from tenant creation to first posted dispatch | The single best onboarding target |
| Trial conversion | Trials converting to a paid tier, by trial source | Prices the trial cost |
| ARPU | MRR divided by paying tenants, split by tier | Compares tiers and discount impact |
| ARPA per warehouse | MRR divided by billed warehouses | Tests whether the value metric holds |
| Attach rate | Tenants with an add-on divided by eligible tenants, per connector, repair, localization, storage and API | Shows which add-ons deserve bundling or promotion |
| Net revenue retention | (Starting MRR + expansion - contraction - churn) divided by starting MRR, measured on 12-month cohorts | The headline for this packaging |
| Gross revenue retention | Starting MRR minus contraction and churn, divided by starting MRR | Separates leakage from expansion |
| Logo and revenue churn | Lost tenants and lost MRR per period | Different problems need different fixes |
| Churn reasons | Structured exit survey plus support tags and usage-drop signals, one primary reason per tenant | Prevents guessing |
| Expansion share | MRR from upgrades, seats and add-ons divided by total MRR | Shows whether packaging creates natural growth |
| Discount realization | Invoiced price divided by list price | Guards margin as discounts accumulate |

Instrument first, in this order:

1. Plan, entitlement and limit state per tenant (the source of truth for every other metric).
2. The activation event chain: warehouse created, product imported, order imported, pick list printed, dispatch posted, invoice issued.
3. Warehouse activity per billing period, to validate the value metric.
4. Feature gate hits and limit warnings, to see which limits actually block customers.
5. Add-on purchase and connector connection events.
6. Upgrade prompt impressions and conversions.
7. Trial start, expiry and conversion.
8. Churn survey and downgrade reasons.

Items 1-4 are needed before the first paid contract. Items 5-8 can ship with the billing integration.

## 8. Open questions for owner input

| Question | Why it matters | Suggested default |
|---|---|---|
| What are the price points per tier, per warehouse and per seat? | Only the owner can set revenue targets and margin | Set after two or three pilot conversations |
| Which discount policy applies (annual, multi-year, launch, nonprofit, partner)? | Discounts compound and are hard to withdraw | Annual only, capped, approved case by case |
| Customer-installed: annual license plus maintenance, or perpetual? How is support included? | Must fit GPLv3 obligations and still fund updates | Annual license plus support, legal review required |
| Is the DATEV localization pack included for German tenants? | Germany is the first European market. Gating it may hurt Starter. | Included in Professional, add-on in Starter |
| Is the repair module included in Professional? | Repairs are niche but high value | Add-on in Professional, included in Enterprise |
| Do shop-floor operators need cheaper seats than office users? | Affects adoption and ARPU | Keep one seat type until data disproves it |
| Is a warehouse "enabled" or "active" for billing, and how does seasonal suspension work? | The value metric depends on it | Enabled, with one seasonal suspension per period |
| What is the SLA target and credit policy? | Drives Enterprise procurement and ops cost | 99.9% monthly uptime, credits as a percentage of monthly fee |
| What happens to a tenant's data after cancellation? | Legal and trust requirement | Export available 90 days, then deletion with confirmation |
| Is there a German partner or consultant channel? | Local trust and implementation capacity | Explore after the first pilot |
| Who is the contracting entity and how is EU VAT handled? | Invoicing cannot start without it | Owner plus finance decision |
