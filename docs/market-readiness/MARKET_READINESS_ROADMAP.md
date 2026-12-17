# German retail release gates

**17 December 2026 · Germany first · Release held pending evidence**

This roadmap applies the expanded retail decision to the earlier [delivery plans](../plans/README.md). Preserve the existing Frappe site per tenant, ERPNext ledgers, direct and imported sales, and a shared release image. The one-warehouse Starter experiment remains a historical comparison. A passing single-warehouse walkthrough is insufficient for this offer.

## P0 · Required before paid release

| Sequence and owner | Dependency | Acceptance evidence |
|---|---|---|
| 1. Engineering and QA · restore the candidate baseline | Isolated build with storage headroom | Fix the [failed capability check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49555768369). Pin SHA and image digest. Pass real backend, two-tenant, company-switching, revocation, backup and restore tests. |
| 2. Warehouse and purchasing · control stock across branches | 1 | Receive partial and serialized goods, quarantine defects, reconcile supplier bills and credits, transfer reserved units between authorized warehouses, complete independent counts and prevent competing allocations. Reconcile native ledger and physical totals. |
| 3. Sales, technicians and service · retain device history | 2 | Run stocked, bundle and custom PC sales through pick, shipment and invoice. Demonstrate failed part replacement, serial-level warranty, consent, parts, labor, return and refund. Preserve history on retries. |
| 4. Retail and Finance · operate a German register | 1 for provider evaluation, 2–3 for full rehearsal | Test two branches, concurrent cashiers, online checkout, cash plus confirmed standalone card, rejected and uncertain payments, receipts, refunds and shift close. Verify cloud TSE and fiscal export with an authorized test provider. Require approved paid terms before activation. |
| 5. Finance and specialist reviewers · reconcile the period | 3–4 | Check German VAT policy, structured inbound and outbound documents, audit retention, ledger and stock reconciliation, import of the immutable DATEV batch, rejection and repeat handling. Record independent accountant and Finance decisions under [issue 27](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/27). |
| 6. Design, QA and operations · qualify both delivery modes | Start after 1, conclude on the integrated candidate | Review all 721 steps at the captured sizes, verify each of the 141 overflow cases, then exercise all eight widths, keyboard and DE/EN/AR output. Benchmark representative load. Install, upgrade, restore and roll back hosted and installed releases. Check monitoring, privacy, security, licensing and operator-managed subscriptions. |
| 7. Product and retailer · validate the buying decision | 1–6 and explicit permission for customer use | Rehearse approved migration and stock opening. Observe scanners, receipt and document printers, standalone terminal, register close and accountant import. Record separate pilot, paid release and production decisions. |

Unknown provider, hardware or specialist outcomes remain **blocked** until evidence is supplied. Keep synthetic work moving independently. A missing critical check, unexplained financial difference or unresolved duplicate blocks release. Store signed records privately. Log the revision, environment, result, responsible role and safe evidence reference in the [execution log](EXECUTION_LOG.md).

## Commercial measurement

Reconfirm the [pilot criteria](../pilot/v1-entry-checklist.md) with the German design partner before collecting baselines. Compare two baseline weeks with four comparable evaluation weeks, at least 100 stocked orders and ten builds. Track physical picking separately from assembly and preparation. Evaluate the existing targets of at least 30% faster median picking, no worse corrected-line rate or like-for-like stock variance, and monthly savings of at least three times the subscription with seats. Report setup payback and hardware costs separately.

Add service-history lookup duration, register-close variance, unresolved payment count and rejected export rows. Compare the same task mix and retain failed attempts. An improved median does not excuse missing serials or unexplained cash. Track a separate paid subscription and continued use at 30 days under [issue 23](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/23).

## P1 and P2 · Expansion after launch

| Priority | Trigger | Decision |
|---|---|---|
| P1 | Repeated stockouts, manual reporting or support incidents | Compare replenishment suggestions, saved analytics and automation against observed time and errors. Keep stock and financial posting deterministic. |
| P1 | Repeated marketplace, terminal or offline demand | Qualify the connector and cost, fiscal behavior, recovery and duplicate prevention before changing the online checkout promise. |
| P2 | Qualified Palestinian or Saudi design partner | Reuse Arabic RTL evidence, then separately qualify each country's currency, tax, invoices, hardware and support process. Review Saudi ZATCA scope independently. |
| P2 | New European market or specialist industry | Reassess local obligations, integrations and buyer economics. Require independent evidence before adding payroll, advanced manufacturing or paid AI services. |

Review priorities against the [feature matrix](MARKET_FEATURE_MATRIX.csv) and [customer feedback process](../product/customer-feedback.md) after each pilot. Document a buyer's actual workaround and its cost before promoting an expansion item.
