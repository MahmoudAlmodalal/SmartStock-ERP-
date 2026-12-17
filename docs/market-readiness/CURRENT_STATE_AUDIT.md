# SmartStock current state · 17 December 2026

**Engineering assessment — hold German launch.** SmartStock has operational inventory, assembly, fulfillment, purchasing, repair and financial paths built on ERPNext. It still needs a complete fiscal register and external commercial verification. See [release readiness](RELEASE_READINESS.md) and the [execution record](EXECUTION_LOG.md) for the distinction between local tests and release acceptance.

## Evidence and limitations

| Evidence | What was examined | Limitation |
|---|---|---|
| Supplied archive | All 2,170 manifest entries matched SHA-256. The offline gallery exposed 721 three-device states. All 2,163 JPEGs decoded, with 2,112 distinct file hashes. | English Chromium simulation at `0237cfc`. Contact sheets cover every image, with selected full-size review. Hidden controls and hardware actions cannot be certified by images. |
| Source | Vue entry points, Frappe v1 methods, custom schemas, deployment recipes, test harnesses, repository decisions and recent Git changes | [Traceability](REQUIREMENTS_TRACEABILITY_MATRIX.csv) records candidate handlers and tests per area. It is not a coverage percentage. |
| Previous CI | The [baseline run](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49555768369) failed the administrator grant equality check | Local changes require publication and a new clean CI result before promotion. |
| Local native tests | Separate private Docker project, two new databases, test-only hostnames and credentials. Matching upstream Frappe and ERPNext revisions with the working source copied into a read-only mount. | The already running deployment was left untouched. The cached upstream image and mounted candidate are different artifacts from the eventual release image. |
| Commercial evidence | [Thirteen alternatives](COMPETITIVE_ANALYSIS.md), prior requirements, pilot criteria and open GitHub issues | Public desk research and engineering evidence cannot prove willingness to pay, certified operation, production throughput or legal compliance. |

## Findings and changes

1. **Tenant context and operational grants.** Fixture expectations had drifted from the documented administrator role. The verifier now checks both PC grants while rejecting missing, duplicate and unexpected capabilities. Independent picking and dispatch are opt-in. Delegated staff must be assigned to every source shelf and cannot make split dispatch decisions, issue invoices or open sales administration. A fixture test previously left configuration grants behind. Re-seeding now explicitly clears the four operational flags and the component-cost test closes its own session.
2. **Recovery and responsive interfaces.** All 141 historical overflow records map to nine populated repair combinations. Shared action wrapping and the compact order form were fixed. The customer portal now separates loading, failed, unlinked, empty and filtered states. A failed concurrent account read cannot overwrite a later selection. Receipt acknowledgement requires the matching operation and a nonempty movement ID. See [responsive evidence](RESPONSIVE_AUDIT.md).
3. **Accounting controls.** DATEV checks position, currency, account mappings, ledger-to-document agreement and stored file integrity. A separately approved card payment needs an explicit transaction reference and billed balance. The daily receipt comparison splits cash and cards by currency and flags ledger mismatches. It is not a bank reconciliation or fiscal close. See [financial controls](FINANCIAL_RECONCILIATION.md).
4. **Reporting.** Stock totals share the CSV authorization scope and use database aggregation. Financial reports deduplicate source references and aggregate submitted invoices by date and currency. The [performance report](PERFORMANCE_REPORT.md) separates bundle measurements from representative latency.
5. **Commercial operation.** An opt-in [subscription register](MANAGED_SUBSCRIPTIONS.md) tracks operator-recorded EUR invoices and payments, term, grace, suspension and warehouse allowance. It protects new SmartStock warehouse creation. Privileged direct ERPNext provisioning, seat limits, automated billing and a central management dashboard remain separate concerns.
6. **Release engineering.** Added isolated runtime project selection, queue and database verification, explicit read methods and test fixtures. The PDF check validates both the paid/outstanding row and the three accounting summary rows. Raw data and service secrets stay out of the reports.

## Remaining exposure

The [gap analysis](FEATURE_GAP_ANALYSIS.md) covers the ERP modules and deferred capabilities. The [security assessment](SECURITY_ASSESSMENT.md) is targeted. Operator permissions, recovery, monitoring, accessibility, all-device behavior beyond tested paths, performance and German fiscal processing need representative validation. Do not infer a release date, subscription price or accounting approval from this audit.
