# SmartStock V1 | Pilot entry and paid release checklist

**Engineering recommendation for pinned main e5bcb36: NO-GO for customer writes and paid release.** An isolated synthetic walkthrough may continue. This recommendation is not an owner decision; no launch, data import, outreach, or pilot commitment is recorded.

The first target is a Palestinian PC retailer, one warehouse, at least 20 orders/day and 500 active SKUs. Germany is the first European launch. [V1 review](review-e5bcb36.md) · [Owner's review gates](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/15#issuecomment-7673243190) · [Buyer and pilot gates](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/23)

## What already passed

Pinned-main CI: [230 Frappe tests, 124/124 ERPNext browser checks and a second-site restore](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49114270343) using disposable fixture sites. A clean local export also passed 32/32 migration tests. These results do not prove a retailer's workflows, destination ledger, operating load, recovery plan, or acceptance.

[Synthetic reference sales and expected stock](fixtures/README.md) are available for isolated walkthroughs. The description below records the original pinned-main review, not the current development branch.

On the development branch, [the recent verified synthetic builds](acceptance-evidence.md#recent-verified-development-builds) exercise both reference sale paths, verify Arabic, English and German printouts, restore a disposable site, and check selected supplier and freight workflows. These results address parts of the earlier engineering findings in the table but do not change the entry or paid-release decision. Use the retailer's observed workflows, physical printouts, accounting records and named sign-offs to close the gates on an exact approved candidate.

## Before opening customer writes: original pinned-main findings

| Gate | Required evidence | Decision owner | Status |
|---|---|---|---|
| Correct stock and serial handling | Reference stocked sale and reference PC from approved intake through staging, dispatch and invoice. For the PC, demonstrate shortage, failed GPU quarantine and replacement, and supervised cancellation. Check serial history, stock and reservations after a retry. | Warehouse lead + engineering | Blocked: critical proof incomplete |
| Blind floor counts and stock holds | Compare serial identities, protect disputed stock, recount independently before one approved discrepancy correction, and keep unaffected work available. Confirm reserved moves, put-away and receiving on phone and desktop. | Warehouse lead + engineering | Blocked: quantity-only count posts directly; pilot controls not evidenced |
| Least privilege and tenant boundaries | Assigned operator can receive, pick, assemble and dispatch without unnecessary Administrator access. An unassigned/revoked user cannot view, export, download or mutate another company's records. Prove scoped background/destination behavior. | Warehouse lead + engineering | Blocked: key staff flows lack agreed role evidence |
| English and Arabic pilot output | Both screen journeys and all four printouts in English and Arabic RTL with mixed SKU/serial/quantity/location data on HTML and PDF. German acceptance is for the later German launch. | Warehouse lead + Finance | Blocked: four current prints use German labels |
| Finance integrity | Confirm real business currency, approved policy/mappings and test destination. Reconcile split shipments, freight, partial credit and ambiguous delivery with real external references and no duplicate entry. Blank acknowledgement must not result in confirmed status. | Finance | Blocked: destination unverified; invalid acknowledgement reproduced with fake adapter |
| Opening stock and safe recovery | Approved sample, counts and valuation per SKU/shelf, serial/batch identities when applicable, one-business-day isolated migration and replay, exact restore and documented rollback before/after target writes. No live integrations enabled on rehearsal target. | Warehouse lead + Finance + engineering | Blocked: customer-specific evidence and tracked opening path missing |
| Performance and supervised use | Meet agreed [p95 budgets on pinned synthetic pilot workloads](performance.md). Record an observed walkthrough. Train for no more than two hours, then demonstrate three consecutive independent error-free attempts per routine receiving, transfer, count and pick workflow, including manual entry. | Engineering + warehouse lead | Timing and representative walkthrough unverified |

Use review severity independently of implementation status. P0 or missing critical evidence cannot be waived. A noncritical P1 may only support a conditional pilot with a named owner, approved workaround, risk, expiry and verification plan. No conditional paid release. Do not create follow-up defect issues until the review is approved; the checklist itself does not authorize a workaround.

### Assigned staff picking: separate from the timing smoke

The [warehouse decision](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/16#issuecomment-7673361324) requires staff to pick on a phone within their assigned warehouse. The ten-account stock-search smoke proves read access; the pick/dispatch overlap smoke uses two explicitly authorized Administrators. Neither is floor-role sign-off. Do not promote warehouse staff to Administrator as a workaround.

The [dedicated Arabic-phone fixture](acceptance-evidence.md#assigned-picking-on-an-arabic-phone-read-only-fixture) verifies a scoped preview and a time-limited supervisor code, not an employee posting a pick. It adds evidence for the read-only part of this gate; the write and actor checks below remain open.

Confirm with the warehouse lead which role may pick, who may dispatch, and which warehouses each may work in. Test an ordinary assigned picker on a phone: show only the needed pick data, complete a permitted pick through staging, verify the exact native movement and actor record, and verify that retry does not repeat it. Test a different warehouse, a mixed-scope order, a revoked assignment and an unrelated tenant: no out-of-scope quantities, shelf identifiers, print data or new stock movement may be exposed. Confirm that the picker cannot dispatch merely because they can pick, and cannot manage invoices, catalog entries or membership. Exercise a separately authorized dispatch role if the duties differ. Keep this gate pending until those outcomes are independently verified; do not infer approval from the administrator timing run.

### One of two serialized units returned before billing

The [owner's fulfillment decision](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/18#issuecomment-7673511396) and [returns specification](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/47) require a Finance review before billing an uninvoiced return. This is an additional development acceptance case, not a result of the pinned-main review. The current selected-item flow requires an issued invoice. If only one of two units has arrived, keep it segregated and escalate through the authorized warehouse lead and Finance. Do not record a full-shipment return or issue an invoice solely to open the partial-return selector.

Use two separately identifiable SSDs on one synthetic delivery, with neither yet invoiced. Return exactly one original serial. The future workflow must create one linked quarantine receipt, leave the other serial dispatched, and recover the same receipt after a lost reply without posting again. Receipt alone must create no sales invoice, credit or refund. Before billing, Finance must see the exact delivery and return, and approve the treatment of the kept unit without charging for the returned unit or creating another stock movement. Record the actor, vouchers and before/after quantities from an isolated rehearsal. Warehouse and Finance sign-off remain pending; a test showing that the current flow refuses selection does not satisfy this gate.

## Later decisions, kept separate

1. **Pilot business outcome:** two baseline and four comparable evaluation weeks, at least 100 stocked orders and 10 builds. Both reference orders through Finance. Median physical picking at least 30% faster without worse corrected-line rate or same-rate absolute count variance; monthly savings at least 3× subscription including seats. Record setup payback and year-one hardware costs. Apply only the explicitly defined extension rules.
2. **Paid release:** all applicable technical and business gates, including the approved partial-lot purchasing requirements once scoped under #22, exact-image hosted and customer-installed install/upgrade/restore, and owner decision. Keep buyer invoicing and subscriptions separate from warehouse-system Finance acceptance.
3. **Commercial outcome:** record paid conversion and verified 30-day continued subscription use after conversion. Payment of a pilot fee alone does not meet this gate.

Record each decision with the candidate commit and image, evidence links, names/roles, open exceptions, decision date and final scope. Keep customer identifiers and operating records outside the repository.
