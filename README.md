# SmartStock ERP

FND-001 provides a German-language starting page, two public health checks and a global email-based Django user. Project requirements and the proposed inventory contracts are in [Phase 0](docs/phase0/project-state.md).

## Local startup

From the repository root, use Docker Engine with Compose, Python 3 for the setup helper, OpenSSL and curl. Keep the directory's trailing space inside quotes when changing directories. Project runtimes and dependencies are installed inside the images.

```sh
python3 infrastructure/setup.py
docker compose config --quiet
docker compose up --build --wait --wait-timeout 180
```

Open **https://localhost:8443/**. The helper generates private random values and a self-signed localhost certificate under the ignored `.env` and `.local/tls/` paths. On existing installations, rerun the helper to append any missing database role passwords. It retains existing credentials and TLS files. A browser may ask you to accept this local certificate. The helper does not modify the system trust store. Automated checks use `curl --cacert .local/tls/localhost.crt`.

The three application services are PostgreSQL, Django/DRF and Next.js. A fourth service, Nginx, binds the only host port on loopback. It sends `/api/v1/` to Gunicorn over a private Unix socket and other requests (including development WebSockets) to Next.js. The gateway sets the forwarded scheme and removes alternate forwarding headers. Gunicorn derives the WSGI scheme from this controlled socket connection. Django uses host-only secure session and CSRF cookies and requires authenticated sessions by default.

The one-shot `provision` service uses the bootstrap account to configure database roles. On existing foundation volumes it transfers ownership of the bootstrap-owned public tables to `smartstock_migrate`. The `migrate` service applies schema changes before the web process starts. The web process receives only the `smartstock_app` credential, with table read/write and sequence usage privileges. Verification uses `smartstock_test`, which can create the separate test database and has no access to the development database.

PostgreSQL 18 uses its version-specific PGDATA inside the volume mounted at `/var/lib/postgresql`. Startup waits for database readiness, runs outstanding migrations, and launches the backend. Repeating startup preserves data. Stop with `docker compose down` to retain volumes. For a separate fresh verification stack choose a previously unused `COMPOSE_PROJECT_NAME` and available `SMARTSTOCK_PORT` in the shell or .env before running **all** Compose and verification commands. Each project owns its own named volumes.

## Verification

```sh
sh infrastructure/verify.sh
```

This runs Ruff lint and format checks, Django system and migration-drift checks, pytest against a separate PostgreSQL test database, frontend ESLint, strict type checking, a production build in a disposable frontend container, and certificate-verified HTTPS requests to the page and both API endpoints. CI uses the same startup and verification sequence. For local changes rebuild after editing dependencies, tests or image configuration. The development servers reload the mounted application source.

| GET endpoint | Healthy | Failure |
|---|---|---|
| `/api/v1/health/live/` | 200, `{"status":"live"}` without a database query | Unreachable if the process cannot serve HTTP |
| `/api/v1/health/ready/` | 200, `{"status":"ready"}` after a lightweight SQL query | 503, `{"status":"unavailable"}` on database error |

## Foundation decisions

- Email is the global login identifier. Normal writes trim, lowercase and validate the address. PostgreSQL requires a nonempty canonical email and enforces uniqueness on that column, including writes that bypass the manager. Passwords use Django hashing. Membership belongs to TEN-001. No default accounts are created.
- Development, test and production have separate Django settings. Production requires explicit allowed hosts, secret and database settings, disables debug, and redirects HTTP to HTTPS. The test configuration restricts database host and name to the Compose development conventions. Use a fresh isolated Compose project for verification.
- Backend installs use uv 0.13.10 and `backend/uv.lock`; frontend installs use `npm ci` and `frontend/package-lock.json`. The Docker build contexts exclude local environments, credentials and TLS material. Core versions and support evidence are in the [compatibility matrix](docs/phase0/compatibility-matrix.md).

If startup fails, first check `docker info` and `docker compose version`. Validate configuration with `docker compose config --quiet`. A registry or download error happens before application startup. For container failures, use `docker compose ps -a` and the affected service's logs. An unhealthy database can delay migrations and gateway startup. Choose a free loopback port for address conflicts. Keep local secrets and private keys out of diagnostic reports.
