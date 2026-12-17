# SmartStock development runtime

Run the following commands from the repository root on Linux with Git, Docker Engine and its Compose and Buildx plugins, Bash, Python 3, OpenSSL and curl. The build needs access to the container and Python package registries. Keep the checkout and its generated credentials for as long as you use the development site.

## Build an unpublished commit

Commit the SmartStock changes you want to test. To build that exact revision alongside a dirty working tree, create a sibling checkout. This uses the local Git object database and works before you push.

```sh
git worktree add --detach ../smartstock-erp002a-run HEAD
cd ../smartstock-erp002a-run
runtime/build
runtime/init
```

The build extends the digest-pinned production image from the official Frappe Docker recipe with Frappe 16.63.1 and ERPNext 16.62.0. It checks the upstream app manifest supplied as a BuildKit secret and installs SmartStock from the local commit. Record the image tag, manifest digest and local image ID from the build output. The tag includes the full local commit ID. To read the three revisions from the running image, use `runtime/compose exec -T backend cat /home/frappe/frappe-bench/revisions.txt`.

The base image's BuildKit provenance identifies `images/production` at Frappe Docker commit `d2593e8384f725f615e70d0ba236112512c181bb` and its Frappe input tag `v16.63.1`. The upstream tag resolves to `042b58972f7c9292cbf629e4fbac336d29391195`. The build checks the manifest against that commit and the installed Frappe package entry point against its Git blob `8861a654e4cc4c54bceaef8b25a0705036727da8`. For ERPNext it checks the commit reported by Bench. To reproduce the upstream provenance checks when changing the base image, run:

```sh
docker buildx imagetools inspect frappe/erpnext@sha256:9126e46a87c021049d1a2db50c4725e22318861806fa02b8a9efc0567e37abf6 --format '{{json .Provenance}}'
git ls-remote https://github.com/frappe/frappe.git refs/tags/v16.63.1
curl -fsSL https://raw.githubusercontent.com/frappe/frappe/042b58972f7c9292cbf629e4fbac336d29391195/frappe/__init__.py | git hash-object --stdin
```

## Start and use the development site

For a separate qualification run, use a clean checkout with no generated settings and export
`SMARTSTOCK_RUNTIME_PROJECT=smartstock-qa-$(openssl rand -hex 8)` before `runtime/init`.
Keep that value exported for every runtime command in that checkout, including shutdown.
Record the project name with the run. This scopes the volume check in `runtime/init` and the
project selected by `runtime/compose`. The image still comes from the checkout's commit.
Each checkout needs its own `runtime/.env` and TLS files. The default name is
`smartstock-erp002a`. Initialization records the project under `runtime/.local/runtime-project`.
Future commands fail if the selected name differs, including when an override is lost.

`runtime/init` uses `runtime/.env.example` to generate private credentials in `runtime/.env` and creates the development TLS files. It selects port 8443 when available and otherwise chooses a free loopback port. Read `HTTPS_PORT` in the generated file for the port selected. The default site is `dev.smartstock.localhost`. The Compose wrapper selects the `smartstock-erp002a` project and its volumes. ERP-001 has its own project and listens on `127.0.0.1:18081`.

If a previous checkout already created this project's database volume, copy its `runtime/.env` into the new checkout with mode `0600` before running `runtime/init`. To keep browser trust, also copy its private `runtime/.local/tls` directory. The initializer stops when the database volume exists and `runtime/.env` is missing. An existing file must contain the credentials used to create that volume.

```sh
runtime/compose config --quiet
runtime/compose up -d --wait
runtime/setup-site dev.smartstock.localhost
runtime/compose exec -T backend bench --site dev.smartstock.localhost list-apps
```

Fresh setup installs ERPNext before SmartStock. Rerun `runtime/setup-site dev.smartstock.localhost` to migrate an existing site. `up --wait` checks the services, including gateway process liveness. To check the running application through HTTPS with the configured hostname and port, run the following in the checkout.

```sh
(
  . ./runtime/.env
  curl --noproxy '*' --fail --silent --show-error --cacert runtime/.local/tls/ca.crt \
    --resolve "$DEV_SITE:$HTTPS_PORT:127.0.0.1" \
    "https://$DEV_SITE:$HTTPS_PORT/api/method/smartstock.runtime.ready"
)
```

The response should identify the development site. Open its HTTPS URL in a browser that trusts `runtime/.local/tls/ca.crt`, then sign in as `Administrator` with the locally generated `ADMIN_PASSWORD`.

## Qualify the runtime

Run `runtime/smoke` from a clean local checkout. It builds the current commit, starts the project, prepares the persistent development site and exercises a separate disposable site. The existing ERP-001 demo must be running at `127.0.0.1:18081` for its before-and-after HTTP ping and anonymous stock-access checks. For the full historical stock check, set `ERP001_HTTP_CHECK` to the existing verifier's absolute path as shown below. It reads its adjacent credential file to verify both posted receipt rows and the 15-piece balance. In Bash, `pipefail` preserves the smoke command's exit status when saving its output.

```bash
set -o pipefail
export ERP001_HTTP_CHECK='/absolute/path/to/original/checkout/.local/erp-001/verify-http.py'
runtime/smoke 2>&1 | tee /tmp/smartstock-erp002a-smoke.log
```

Allow time for the image build and first installation. Once the site is started, the HTTPS readiness budget is 120 seconds. Once the scheduled probe is armed, a worker has 300 seconds to complete its job. A passing run verifies the routed site, installed apps, repeat provisioning with a preserved record, schema state, worker job ID and result, development data and the ERP-001 demo. Copy the redacted observations, tested revision and digest into the [qualification record](../docs/testing/erp-002a.md) before handing off to phase 02. Keep passwords, session cookies, private keys and the generated environment file out of shared evidence.

## Provision disposable tenant fixtures

Build and start the runtime for the SmartStock revision under test. From the checkout with the private settings and TLS files, choose a fresh run ID and provision the fixtures twice.

```sh
runtime/setup-tenant-fixtures erp002b
runtime/setup-tenant-fixtures erp002b
runtime/verify-tenant-fixtures erp002b
runtime/compose exec -T backend bench --site fixture-erp002b-a.smartstock.localhost run-tests --app smartstock
```

The setup command prepares `fixture-erp002b-a.smartstock.localhost` and `fixture-erp002b-b.smartstock.localhost`. It checks that the sites have separate databases and the expected record counts and enables Bench tests on Site A. Reusing the run ID in the same checkout migrates and reseeds the same pair. Use a different run ID for an independent pair. The command stores the generated staff login password in `runtime/.local/tenant-fixtures/erp002b/password` with mode `0600`. The HTTPS verifier reads that file and trusts the runtime CA.

The verification record includes the tested revision and the fixture and authorization contracts for Phase 03. [ERP-002B verification record](../docs/testing/erp-002b.md)

## Stop and resume

```sh
runtime/compose down
runtime/compose up -d --wait
```

`down` retains the databases and site files in named volumes. Keep using the same checkout and generated credentials when testing a later commit against these volumes. A fresh `.env` contains different database credentials.
