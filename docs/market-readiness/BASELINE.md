# SmartStock release baseline (SS-00, #36)

One candidate identity for comparable scenario results. The register that
uses this baseline is [SCENARIO_REGISTER.md](SCENARIO_REGISTER.md) /
[SCENARIO_REGISTER.csv](SCENARIO_REGISTER.csv) (740 rows, all
`verification_status=untested` at this baseline).

## Candidate identity

| Item | Value | State |
|---|---|---|
| Candidate revision | `ce65c539263804c8054be3c8f98bafa45b86f2c4` (`ce65c53`, `main`, "Strengthen warehouse access, German retail finance and release verification", 2026-12-17) | Recorded |
| Capture revision | `0237cfc0eab09baf47a7577897bab4beb15eeed1` (`0237cfc`, 2026-12-15); all 2,163 screen-matrix images carry this revision | Recorded; predates the candidate, so captures are simulated-state evidence only |
| Frappe | 16.63.1 (Frappe 16.63.1) | Pinned in `runtime/image/Dockerfile` / `runtime/image/apps.json` |
| ERPNext | 16.62.0 (ERPNext 16.62.0) | Pinned base image `frappe/erpnext:v16.62.0@sha256:9126e46a87c021049d1a2db50c4725e22318861806fa02b8a9efc0567e37abf6` |
| Candidate image digest | **TBD** — the built `smartstock-erp002a:<full-revision>` manifest digest and local image ID from `runtime/build` output are not yet recorded for `ce65c53` | Must be recorded from the first baseline build before any row is marked verified |
| CI run | **TBD** — no CI run for this baseline is recorded here | Record the `erp-002-smoke` run URL/ID and outcome for `ce65c53` when it exists; do not substitute runs from other revisions |
| Node | Node 22 in CI (`actions/setup-node`, node-version 22); frontend build stage `node:22.23.5-bookworm-slim` pinned by digest in the Dockerfile | Recorded |
| Python | Python 3.13 in CI for the unit/frontend lane (`actions/setup-python`, python-version 3.13) | Recorded; note `pyproject.toml` declares `requires-python = ">=3.14"` for the app inside the Frappe image, so the 3.13 lane is test tooling, not the runtime interpreter — record the image's Python version with the image digest |
| Database / cache | MariaDB 11.8 and Redis 6.2-alpine, both digest-pinned in `runtime/compose.yaml` | Recorded |

Inventory counts at this baseline: 721 captured states, 2,163 images,
169 documented API methods (`smartstock/api/v1.py`), 53 SmartStock
DocTypes. These reconcile in `tests_unit/test_scenario_register.py` against
the source CSVs, the v1.py AST and the DocType JSONs.

## Reproduction commands

Register and inventories (no services needed):

```sh
python3 tools/product_trace.py
python3 -m unittest discover -s tests_unit -p test_scenario_register.py -v
```

Expected generator output at this baseline:
`721 capture sets, 169 v1 methods, 53 SmartStock DocTypes, 740 scenarios (721 captures + 19 reconciliation)`.

Unit and frontend lane (CI `frontend-and-unit`, Node 22 / Python 3.13):

```sh
python -m unittest discover -s tests_unit -v
cd frontend && npm ci && npm run typecheck && npm test && npm run build
```

Candidate image and tenant fixtures (disposable synthetic data only; see
`runtime/README.md` for the full qualification flow and credential hygiene):

```sh
runtime/build            # record image tag, manifest digest and local image ID
runtime/init
runtime/compose config --quiet
runtime/compose up -d --wait
runtime/setup-tenant-fixtures <run-id>
runtime/verify-tenant-fixtures <run-id>
python3 runtime/verify-receiving <run-id>
runtime/compose exec -T backend cat /home/frappe/frappe-bench/revisions.txt
```

The image build and the ERPNext smoke workflow were **not** run for this
register slice; that is why the image digest and CI run above are TBD and
every scenario row remains untested.

## Evidence and invalidation rules

- A scenario result counts only for the exact candidate revision and image
  digest it ran on. Record revision, digest, environment, command/workflow
  and redacted outcome in the register's `evidence_ref` when updating
  `verification_status`.
- Simulated captures (`0237cfc`), mock-API browser checks and area-level
  candidate tests never verify a row by themselves.
- Changing the candidate, the Frappe/ERPNext pins or the fixture data
  invalidates affected results: establish a new baseline entry rather than
  carrying statuses forward silently.
- Keep credentials, session cookies, private keys and customer data out of
  all recorded evidence; fixtures are synthetic and disposable.
- Divergence between `main` (`ce65c53`) and `dot/smartstock-hardening`
  must be reviewed before integrating hardening changes into a new
  baseline; this baseline does not include that branch.
