# SmartStock scenario register (SS-00, #36)

[SCENARIO_REGISTER.csv](SCENARIO_REGISTER.csv) is the central scenario
inventory for the release baseline in [BASELINE.md](BASELINE.md): candidate
`ce65c53`, captures at `0237cfc`. It connects each captured state and each
open #7–#11 acceptance criterion to a spec issue (#37–#58), an actor,
prerequisites, steps, an expected outcome, evidence, dependencies and a
priority, and it tracks implementation status separately from verification
status.

**The historical register has 740 untested rows.** For a current build, run
the [candidate evidence report](../release/acceptance-report.md). It joins
each row with its application and test paths, keeps developer previews
separate, and tracks results for one commit and image manifest. It also
lists all 30 business journeys and SS-00 through SS-20, including areas
absent from the capture inventory.

The captures are simulated
states at `0237cfc`, which predates the candidate, and the candidate
endpoints/tests named in the
[traceability matrix](REQUIREMENTS_TRACEABILITY_MATRIX.csv) are area-level
pointers. Neither establishes behaviour on `ce65c53`. A row may move to
`verified`, `failed` or `blocked` only with recorded evidence from a run on
the baseline candidate (environment, candidate revision, image digest,
result); `tests_unit/test_scenario_register.py` rejects a `verified` row
whose evidence is only a screenshot triplet.

## Contents and reconciliation

| Source | Rows in register | Reconciles against |
|---|---:|---|
| Capture IDs (`SCN-<capture_id>`) | 721 | 721 rows in `REQUIREMENTS_TRACEABILITY_MATRIX.csv`; 2,163 images (721 × Desktop/Tablet/Mobile) in `SCREEN_REVIEW_MATRIX.csv`, all at revision `0237cfc` |
| Reconciliation (`REC-*`) | 19 | Open issues #7–#11: 1 parent row for #7 plus one row per acceptance criterion of #8 (5), #9 (4), #10 (5) and #11 (4) |
| **Total** | **740** | Validated by `tests_unit/test_scenario_register.py` |

At `ce65c53` the inventories had 169 whitelisted methods and 53 entities.
The current validator compares `API_INVENTORY.csv` with method names and
line numbers in the `smartstock/api/v1.py` AST and `SCHEMA_INVENTORY.csv`
with DocType names and JSON paths. Regenerate with
`python3 tools/product_trace.py` from the repository root. The generator
refuses duplicate scenario IDs and missing candidate paths.

## Columns

| Column | Meaning |
|---|---|
| `scenario_id` | Stable ID: `SCN-<capture_id>` for captures, `REC-<issue>[-AC<n>]` for reconciliation |
| `capture_id` | Capture ID from the traceability matrix; empty on reconciliation rows |
| `source_ref` | Traceable requirement: traceability-matrix row, or GitHub issue + criterion |
| `area`, `title` | Capture area and state/step, or the reconciliation area and criterion summary |
| `spec_issue` | Primary owning spec, #37–#58, mapped by area (table below) |
| `actor` | Displayed sample account for captures (a caption, not proof of authority); the acting role for reconciliation rows |
| `prerequisites` | Candidate/capture revisions, route, permission boundary and fixture needs |
| `steps` | Reproducible actions to reach and re-read the state on the candidate build |
| `expected_outcome` | The state plus the area control, security/integrity and performance checks; historical overflow/review notes are carried over |
| `evidence_type`, `evidence_ref` | What the current evidence is and where it lives; simulated and native evidence are distinguished, and candidate code/tests are labelled as pointers, not proof |
| `implementation_status` | `implemented but unverified` (622), `partially implemented` (27), `broken` (84) or `not applicable` (7), from the traceability classification |
| `verification_status` | `untested` for all 740 rows at this baseline |
| `priority` | P0 for broken/partially implemented captures and all reconciliation rows (130); P1 for implemented-but-unverified captures (603); P2 for the not-applicable put-away preview (7) |
| `dependencies` | `#36` (this baseline) plus adjacent specs that own sub-flows in the area, and the source issues for reconciliation rows |

## Area to spec mapping

Primary ownership is by capture area. Adjacent specs appear in each row's
`dependencies` because they own sub-flows inside the area (for example
purchasing inside Catalog, picking/assembly/returns inside Orders).

| Area | Captures | Primary spec | Adjacent specs in dependencies |
|---|---:|---|---|
| Sign-in and invitations | 13 | #37 SS-01 Companies, Branches, Roles and Approval Policies | #54 |
| Members and company | 22 | #37 SS-01 | #54 |
| Catalog and purchasing | 160 | #38 SS-02 Product Catalog, Barcode Management and Pricing | #39, #40 |
| Receiving | 76 | #40 SS-04 Receiving, Inspection, Quarantine and Put-away | #37, #39 |
| Put-away preview | 7 | #40 SS-04 (developer preview; not applicable as production UI) | #41, #53 |
| Stock | 11 | #41 SS-05 Reservations and Inter-Warehouse Transfers | #38, #42, #51 |
| Warehouse | 11 | #41 SS-05 | #37, #40, #47 |
| Blind count | 27 | #42 SS-06 Blind Counts and Inventory Discrepancy Resolution | #41 |
| Orders and assembly | 203 | #43 SS-07 Customers, Quotes, Sales Orders and Amendments | #44, #45, #47, #48 |
| Quotes and customers | 37 | #43 SS-07 | #38, #48 |
| Repairs | 87 | #46 SS-10 Repairs, Warranty and Customer Device Custody | #41, #47, #48 |
| Finance | 13 | #48 SS-12 Finance, Receivables, Payables and Reconciliation | #50 |
| Home and navigation | 30 | #51 SS-15 Reporting, Dashboards and Business Analytics | #37, #53 |
| Reports | 11 | #51 SS-15 | #42, #48, #49 |
| Customer portal | 9 | #52 SS-16 Customer Portal, Notifications and External Integrations | #43, #46, #47 |
| Print views | 4 | #53 SS-17 User Experience, Localization, Accessibility and Devices | #44, #48 |

Specs with **no primary capture area** — #39 (purchasing), #44 (picking and
dispatch), #45 (assembly), #47 (returns/RMA), #49 (POS), #50 (German fiscal
and DATEV), #54 (security/performance/recovery), #55 (subscriptions), #56
(migration and launch), #57 (commercial expansion) and #58 (future markets) —
are reached only through `dependencies` or have no captures at all. That is
a coverage gap to close by splitting rows or adding scenarios under those
specs, not evidence that the workflows work. In particular there are no POS
checkout, fiscal-close, subscription-lifecycle or recovery scenarios in the
capture set.

## Reconciliation of #7–#11

Issues #7–#11 (ERP-002B tenant fixtures and receiving access) are still open
with unchecked acceptance criteria, while candidate code and scripts exist
(`runtime/setup-tenant-fixtures`, `runtime/verify-tenant-fixtures`,
`runtime/verify-receiving`, `smartstock/access.py`, `smartstock/api/v1.py`).
The 19 `REC-*` rows therefore record `implemented but unverified` /
`untested`: reconciliation means re-running each criterion on the candidate
image and recording pass/fail, then closing or re-scoping the issues from
that evidence. Code presence alone must not close them, and no overlapping
tenant/receiving work should start before the reconciliation result is
known. Rows map to #37 (company context and tenant isolation, #8/#9) and
#40 (receiving authorization and posting identity, #10/#11).

## Updating the register

1. Change the generator (`tools/product_trace.py`), not the CSV by hand, for
   capture-derived fields; reconciliation rows are edited in its
   `RECONCILIATION` table.
2. Run `python3 tools/product_trace.py`, then
   `python3 -m unittest discover -s tests_unit -p test_scenario_register.py -v`.
3. Keep observed results in an immutable private JSON evidence list for
   each candidate run. The [report](../release/acceptance-report.md) reads
   that list alongside the CSV, so regenerating the CSV preserves observations.
4. Save failed and blocked runs separately. Collect fresh evidence after
   changing the candidate, image or fixtures.
