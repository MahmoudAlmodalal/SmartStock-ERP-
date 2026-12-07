# ERP-002A runtime qualification

**Passed on 7 December 2026 at local commit `f31f870`.** The persistent `dev.smartstock.localhost` site is ready for phase 02. Its checkout on the qualification host is `.local/erp-002a` under the original repository root. [Operator guide](../../runtime/README.md#qualify-the-runtime)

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

## Clean checkout of the reviewed candidate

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
