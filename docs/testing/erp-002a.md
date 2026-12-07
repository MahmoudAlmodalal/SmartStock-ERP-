# ERP-002A runtime qualification

The complete smoke run passed at `3dde848` and `08bd889`. The changes to the scheduler interval and Frappe calls at `f31f870` are under verification. The [operator guide](../../runtime/README.md#qualify-the-runtime) gives the command and timeouts.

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
  runtime/smoke > ../erp-002a-08bd889.log 2>&1
```

| Build input or output | Observed value |
|---|---|
| SmartStock commit and image tag suffix | `08bd889dc10d0a1e8fcb86d248ce3150319da294` |
| Image manifest digest and local image ID | `sha256:d6c949ed3d1fde0074f9ad2c4b837d9326b9ab80c7fbfa582ddf7091c4a8780e` |

The following gateway checks both returned HTTP 404. The site was absent, including when the caller supplied the real development site in a header.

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
