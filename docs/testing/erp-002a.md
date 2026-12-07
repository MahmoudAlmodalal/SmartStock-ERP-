# ERP-002A runtime qualification

**Phase 02 handoff is pending.** The acceptance run requires a clean checkout of the local candidate commit, an assembled Docker runtime and the existing ERP-001 HTTP fixture. The [operator guide](../../runtime/README.md#qualify-the-runtime) gives the command and timeouts.

## Preflight, 7 December 2026

The workstation reported Docker Engine 29.8.0, Buildx 0.37.0 and Compose 5.5.1. Loopback port 8443 was available before startup. The following observations are from the original demo checkout.

| Command | Observed result |
|---|---|
| `curl -fsS http://127.0.0.1:18081/api/method/ping` | Passed. `{"message":"pong"}` |
| `python3 .local/erp-001/verify-http.py` | Passed. `HTTP: anonymous Bin request denied. New session reads 2 posted receipts and 15 pieces.` |
| `docker volume ls --filter label=com.docker.compose.project=smartstock-erp001 --format '{{.Name}}'` | Found `smartstock-erp001_db-data`, `smartstock-erp001_logs`, `smartstock-erp001_redis-queue-data` and `smartstock-erp001_sites`. |

## Evidence to retain from the run

Record the exact command and date, clean commit ID, image manifest digest, resolved Frappe, ERPNext and SmartStock revisions, and MariaDB and Redis versions. Include the disposable site name, installed applications, HTTPS response, surviving record after repeat migration, schema result, scheduler job ID and worker result. Record the development-site preservation check and the ERP-001 HTTP results from before and after the run. For a failure, include the first failed command and redacted error, and identify which checks it prevented.
