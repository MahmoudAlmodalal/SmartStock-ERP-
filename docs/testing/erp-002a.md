# ERP-002A runtime qualification

**Passed on 7 December 2026 at `9b6b5bc`**, including a rebuild of the same commit. The qualification checkout is `.local/erp-002a` under the original repository root. [Rebuild results](#same-commit-rebuild-qualification) · [Operator guide](../../runtime/README.md#qualify-the-runtime)

## Preflight, 7 December 2026

The workstation reported Docker Engine 29.8.0, Buildx 0.37.0 and Compose 5.5.1. Loopback port 8443 was available before startup. The following observations are from the original demo checkout.

| Command | Observed result |
|---|---|
| `curl -fsS http://127.0.0.1:18081/api/method/ping` | Passed. `{"message":"pong"}` |
| `python3 .local/erp-001/verify-http.py` | Passed. `HTTP: anonymous Bin request denied. New session reads 2 posted receipts and 15 pieces.` |
| `docker volume ls --filter label=com.docker.compose.project=smartstock-erp001 --format '{{.Name}}'` | Found `smartstock-erp001_db-data`, `smartstock-erp001_logs`, `smartstock-erp001_redis-queue-data` and `smartstock-erp001_sites`. |

## Qualification attempts, 7 December 2026

- **Failed** at `7f83cd8`. The bench container printed `Linking fresh assets to volume...` before the requested site name. `runtime/setup-site` rejected the multi-line argument with exit status 2.
- **Passed** at `3dde848` after the startup output fix. Fresh development and disposable sites installed successfully. The scheduler and worker completed the first probe, and the ERP-001 HTTP fixture passed before and after.
- **Passed** at `08bd889` with image manifest `sha256:d6c949ed3d1fde0074f9ad2c4b837d9326b9ab80c7fbfa582ddf7091c4a8780e`. The run reused the previous development site and exercised the revised gateway and provenance checks.

## Original qualification at `f31f870`

From the original repository root, the operator created the qualification checkout with `git clone --no-hardlinks . .local/erp-002a`. The first run generated private credentials in this checkout. Each retry fast-forwarded the clone, retaining the development site, volumes and credentials. The following commands were run in `.local/erp-002a` for the reviewed candidate.

```sh
git pull --ff-only
ERP001_HTTP_CHECK='/home/mahmoud/Desktop/SmartStock ERP /.local/erp-001/verify-http.py' \
  runtime/smoke > ../erp-002a-f31f870.log 2>&1
```

| Build input or output | Observed value |
|---|---|
| SmartStock commit and image tag suffix | `f31f87075d2762d12d388ce6e807c9e0a33c6eb4` |
| Image manifest digest and local image ID | `sha256:27daf2c040b6e3eb6cc4aa70bbb8044720be98600dd7ee4472f67f61fc769284` |
| Installed Frappe | `16.63.1` at `042b58972f7c9292cbf629e4fbac336d29391195` |
| Installed ERPNext | `16.62.0` at `76df2a3f07707d8741862b28f2dfa18078763580` |
| Installed SmartStock | `0.0.1` at the local commit above |
| Database and Redis servers | MariaDB `11.8.10-MariaDB-ubu2404`. Redis `6.2.24` on both cache and queue. |

The disposable site was `smoke-00d2b93e13bb4f15af1a74fb11feb90f.smartstock.localhost`. HTTPS returned the requested site name on port 8443 for both this site and `dev.smartstock.localhost`. After the second `runtime/setup-site`, Note `p6okme3dqc` retained its title. The schema SHA-256 stayed `9d7d98b53f1a07b189c5176c2a04e877277e321c8e0a33787b7b7cfc7fcf6d2c` with `pending_patches=0`.

The worker completed the same scheduled job within the 300-second timeout. Redacted smoke output follows.

```text
PASS worker site=smoke-00d2b93e13bb4f15af1a74fb11feb90f.smartstock.localhost job_id=smoke-00d2b93e13bb4f15af1a74fb11feb90f.smartstock.localhost||scheduled_job||pe8ln9efs6 result=complete
PASS preserved development record site=dev.smartstock.localhost
HTTP: anonymous Bin request denied. New session reads 2 posted receipts and 15 pieces.
PASS ERP-002A runtime smoke
```

After cleanup, `docker exec smartstock-erp002a-backend-1 find sites -mindepth 2 -maxdepth 2 -name site_config.json` returned only `sites/dev.smartstock.localhost/site_config.json`. Its Administrator creation timestamp still matched the value read before the run. The before-and-after ERP-001 HTTP checks passed, and its four original volumes remained present. The smoke command exited 0.

The following gateway checks both returned HTTP 404 on the final candidate. The site was absent, including when the caller supplied the real development site in a header.

```sh
curl --noproxy '*' --cacert runtime/.local/tls/ca.crt \
  --resolve absent.smartstock.localhost:8443:127.0.0.1 \
  --silent --show-error --max-time 8 --output /dev/null --write-out '%{http_code}\n' \
  https://absent.smartstock.localhost:8443/_runtime/ready
curl --noproxy '*' --cacert runtime/.local/tls/ca.crt \
  --resolve absent.smartstock.localhost:8443:127.0.0.1 \
  --header 'X-Frappe-Site-Name: dev.smartstock.localhost' \
  --silent --show-error --max-time 8 --output /dev/null --write-out '%{http_code}\n' \
  https://absent.smartstock.localhost:8443/api/method/smartstock.runtime.ready
```

## Same-commit rebuild qualification

A later run at `f31f870` exited 1 at the image identity check. A regenerated BuildKit attestation changed the image index while the platform image was identical. Compose reused the original backend. Commit `9b6b5bc06172d254baf1db8792ccf487bee884b0` fixes the wrapper by resolving the commit tag to the loaded image ID before invoking Compose.

From the clean `.local/erp-002a` checkout at `9b6b5bc`, run the following in Bash with the original ERP-001 verifier. The qualification ran it twice, with an existing ERP-002A project and its development site in place.

```bash
set -o pipefail
export ERP001_HTTP_CHECK='/home/mahmoud/Desktop/SmartStock ERP /.local/erp-001/verify-http.py'
runtime/smoke 2>&1 | tee /tmp/smartstock-erp002a-9b6b5bc-first.log
runtime/smoke 2>&1 | tee /tmp/smartstock-erp002a-9b6b5bc-repeat.log
```

| Run | Build manifest list digest, loaded ID and running backend ID | Exit |
|---|---|---|
| First | `sha256:cae126498ad58841705f611434a1c8aab833317219665c41df59e428b32c0374` | `0` |
| Repeat | `sha256:9480f309a151d5ac4808875b8f520ad157cf062bf74e1f74f3c82591a4d53f3a` | `0` |

Both builds exported platform manifest `sha256:3d7e870dd2ff144dd8d8c34c60143c7cf8d204ff1747d613034d641c0a4e3333`. The repeat exported a new attestation and image index. Compose recreated the backend, scheduler and workers on the new index ID.

Both runs verified Frappe `16.63.1` at `042b58972f7c9292cbf629e4fbac336d29391195`, ERPNext `16.62.0` at `76df2a3f07707d8741862b28f2dfa18078763580`, and SmartStock `0.0.1` at `9b6b5bc06172d254baf1db8792ccf487bee884b0`. MariaDB reported `11.8.10-MariaDB-ubu2404` and both Redis services reported `6.2.24`.

Each disposable site returned its own hostname over HTTPS on port 8443. Repeat provisioning kept Notes `0fv4991d42` and `3c3umd9cl8` in their respective sites. Both runs reported `pending_patches=0` and an unchanged schema SHA-256 of `9d7d98b53f1a07b189c5176c2a04e877277e321c8e0a33787b7b7cfc7fcf6d2c`.

Redacted worker results follow. In each run the completed job ID matched the scheduler-issued ID within the 300-second timeout.

```text
PASS worker site=smoke-dbad20ee1d22404698256e11d5c25f74.smartstock.localhost job_id=smoke-dbad20ee1d22404698256e11d5c25f74.smartstock.localhost||scheduled_job||0nrva39tac result=complete
PASS worker site=smoke-82dc5ece972a45f5a3d231e55c7b1b38.smartstock.localhost job_id=smoke-82dc5ece972a45f5a3d231e55c7b1b38.smartstock.localhost||scheduled_job||3jns1kk4p0 result=complete
```

Both smoke runs dropped the disposable database and user and removed the site from the shared site volume. Both disposable HTTPS routes returned 404 after cleanup. `dev.smartstock.localhost` kept its Administrator record and answered over HTTPS before and after each run. The local environment file, TLS files, ERP-001 credentials, and all four original ERP-001 volumes matched the preflight checks. The original ERP-001 HTTP verifier twice per run rejected anonymous stock access and found two posted receipts totaling 15 pieces.
