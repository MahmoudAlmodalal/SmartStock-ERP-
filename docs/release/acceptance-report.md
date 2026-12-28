# Candidate acceptance report

Use a clean checkout of the selected commit and the manifest digest from
its `runtime/build` output. Keep reports and evidence outside the checkout.
The command reads local inventories and JSON. It never posts transactions,
contacts providers, approves a release or changes GitHub.

```sh
python3 -m tools.release_report --commit "$(git rev-parse HEAD)" \
  --image "$MANIFEST_DIGEST" > "$PRIVATE_DIR/inventory.json"
python3 -m tools.release_report --commit "$(git rev-parse HEAD)" \
  --image "$MANIFEST_DIGEST" --evidence "$PRIVATE_DIR/results.json" \
  --require-complete > "$PRIVATE_DIR/review.json"
```

The first command creates a checklist. For the second, prepare an array of
reviewed evidence records. Each record carries the full commit and digest.
This example uses synthetic IDs and a synthetic image identity.

```json
[
  {
    "id": "E2E-010",
    "candidate_revision": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "image_digest": "sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    "status": "passed",
    "environment": "rehearsal",
    "source": "browser_erpnext",
    "evidence": "RUN-61/terminal-lost-response",
    "readback": "RUN-61/independent-ledger-check"
  }
]
```

Use opaque reference IDs. Store the command, environment, actor, test data
version, outcome and redacted artefacts behind those references. Keep
credentials, personal information, raw traces and customer data private.
Use one record per ID per report. Retain previous attempts separately.

## What a complete index requires

| Group | Evidence |
|---|---|
| Scenarios | All 740 rows include historical implementation labels and candidate paths. The 130 P0 rows require a current result. The seven developer previews never count as operational put-away evidence. |
| Specifications | A review of each P0 scope in SS-00 through SS-20. Inspect the application, preview and tests independently. Include the review of all 721 screen states in SS-17, including the 141 historical overflow records. |
| Journeys | Every [mandatory journey](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/56) from E2E-001 through E2E-030 needs an employee browser record and a distinct independent readback of ERPNext documents, balances or access state. |
| Criteria | The eleven criteria in `smartstock.migration_validation`. Attach actual migration validation and reconciliation output. Include both deployment modes and the off-host recovery timings. Obtain provider, Finance, device and commercial decisions separately. |
| Approvals | Engineering, operations, Finance and commercial reviewers each record an independent sign-off for this candidate. Production authorization remains separate. |

Supply the exact `required_source` shown for each passing entry. Environments
are `ci`, `rehearsal` and `staging`. CI cannot supply human approvals or
external acceptance. A missing result stays `untested`, with external
criteria and approvals starting as `blocked`. Required entries with statuses
`skipped`, `partial`, `failed`, `untested` or `blocked` stay in `blockers`.
The 196 required entries overlap by design. They count evidence records,
not unique defects or remaining engineering tasks.

The CLI checks index completeness and identity consistency. Reviewers must
verify the referenced artefacts and signatories independently. The report
does not fetch private evidence or attest to its truth. `launch_authorised`
always remains false. Exit 2 indicates invalid input. With
`--require-complete`, exit 1 indicates missing or non-passing requirements.

## Manual CI profiles

Select the reviewed revision in **ERP-002 smoke** and run the desired
workflow_dispatch profile. Each run provisions synthetic sites from scratch.
Keep the generated native-checks.json and acceptance-inventory.json from
the candidate-evidence artifact. The inventory starts without human evidence.
The native summary includes skipped probes and does not promote them.

| Profile | Additional checks |
|---|---|
| standard | Existing build, unit, browser, PDF and restore checks |
| release | Concurrent receiving and supplier billing, split put-away, tracked HTTPS counts, operator overlap and preview controls |
| rates | Distinct supplier receipt rates and browser preview |
| seed | Synthetic 5,000-product seed, reconciliation and off-page searches |
| width | Replayed full-width posting batch |
| sale | First pick, dispatch, replay and stock reads |
| mobile | Assigned employee and supervisor handoff on an Arabic phone viewport |
| register | Dedicated EUR mixed tender, dropped browser acknowledgement, native payment, independent variance review, live cashier revocation and revoked portal download |

Use separate runs because scenarios can change the same initial records.
Only combine evidence with identical manifest digest and Git revision.
A successful profile cannot establish the full 30-journey acceptance suite.
