# SmartStock ERP

FND-001 provides a German-language starting page, two public health checks and a global email-based Django user. Project requirements and the proposed inventory contracts are in [Phase 0](docs/phase0/project-state.md).

## Local startup

From the repository root, use Docker Engine with Compose, Python 3 for the setup helper, OpenSSL and curl. Keep the directory's trailing space inside quotes when changing directories. Project runtimes and dependencies are installed inside the images.

```sh
python3 infrastructure/setup.py
docker compose config --quiet
docker compose up --build --wait --wait-timeout 180
```

Open **https://smartstock.localhost:8443/**. The helper generates private random values and a self-signed smartstock.localhost certificate under the ignored `.env` and `.local/tls/` paths. On existing installations, rerun the helper to migrate the original default allowed hosts and generate the dedicated certificate. If you customized DJANGO_ALLOWED_HOSTS, include smartstock.localhost. It retains existing credentials and TLS files. A browser may ask you to accept this local certificate. The helper does not modify the system trust store. Automated checks use `curl --cacert .local/tls/smartstock.localhost.crt`.

The three application services are PostgreSQL, Django/DRF and Next.js. A fourth service, Nginx, binds the only host port on loopback. It sends `/api/v1/` to Gunicorn over a private Unix socket and other requests (including development WebSockets) to Next.js. The gateway sets the forwarded scheme and removes alternate forwarding headers. Gunicorn derives the WSGI scheme from this controlled socket connection. Django uses host-only secure session and CSRF cookies and requires authenticated sessions by default.

The one-shot `provision` service uses the bootstrap account to configure database roles. On existing foundation volumes it transfers ownership of the bootstrap-owned public tables to `smartstock_migrate`. The `migrate` service applies schema changes before the web process starts. The web process receives only the `smartstock_app` credential, with table read/write and sequence usage privileges. Verification uses `smartstock_test`, which can create the separate test database and has no access to the development database.

PostgreSQL 18 uses its version-specific PGDATA inside the volume mounted at `/var/lib/postgresql`. Startup waits for database readiness, runs outstanding migrations, and launches the backend. Repeating startup preserves data. Stop with `docker compose down` to retain volumes. For a separate fresh verification stack choose a previously unused `COMPOSE_PROJECT_NAME` and available `SMARTSTOCK_PORT` in the shell or .env before running **all** Compose and verification commands. Each project owns its own named volumes.

## Verification

### Browser sessions

Open **https://smartstock.localhost:8443/login** or select English at **https://smartstock.localhost:8443/login?lang=en**. Successful login opens `/app`. To create an ordinary local test account, run this in the same Compose project as the gateway and enter an unused email and a password at the prompts. The password prompt hides input.

```sh
docker compose exec backend python manage.py shell -c 'from getpass import getpass; from accounts.models import User; User.objects.create_user(input("Email: "), getpass("Password: "))'
```

Upgrading to the versioned session hash signs out existing sessions. Deactivating a user revokes all of their sessions, including after reactivation. The database session expires eight hours after login by default. Reading identity or refreshing a page does not extend it. The host-only session cookie persists across browser restarts until expiry or logout. Set `SESSION_COOKIE_AGE` in seconds to change the lifetime. The client requests a masked token from `GET /api/v1/auth/csrf/` before each login or logout. Login rotates the secret and returns a fresh masked token. Identity comes from `GET /api/v1/auth/me/`.

The `session-cleanup` service removes expired rows on startup and every 24 hours. New and changed passwords must contain 1 to 4,096 Unicode characters. To reset a legacy password outside that range, use the account’s email with `docker compose exec backend python manage.py changepassword 'ada@example.com'`.

Nginx shares its per-client-IP login limit across workers of the local gateway. The defaults are `LOGIN_RATE=10r/m` and `LOGIN_BURST=5`. Recreate the gateway after changing these settings. A throttled request returns 429 with a 60-second retry hint. Clients sharing an IP share its allowance.

For repeatable browser verification, use a separate Compose project with the default limiter and a free port. Install test tooling outside the application:

```sh
npm install --prefix /tmp/smartstock-browser playwright@1.63.0
/tmp/smartstock-browser/node_modules/.bin/playwright install chromium
NODE_PATH=/tmp/smartstock-browser/node_modules node infrastructure/verify-auth.cjs
```

Run from the repository root with the same `COMPOSE_PROJECT_NAME` used for startup. The check discovers the published loopback port, pins the local certificate's public key, creates and removes a temporary ordinary user, and exercises both languages, refresh, logout, browser Back and a gateway 429. Allow a minute for the default limiter to refill before rerunning.

### Foundation and application checks

```sh
sh infrastructure/verify.sh
```

This runs Ruff lint and format checks, Django system and migration-drift checks, pytest against a separate PostgreSQL test database, frontend ESLint, strict type checking, a production build in a disposable frontend container, and certificate-verified HTTPS requests to the page and both API endpoints. CI uses the same startup and verification sequence. For local changes rebuild after editing dependencies, tests or image configuration. The development servers reload the mounted application source.

| GET endpoint | Healthy | Failure |
|---|---|---|
| `/api/v1/health/live/` | 200, `{"status":"live"}` without a database query | Unreachable if the process cannot serve HTTP |
| `/api/v1/health/ready/` | 200, `{"status":"ready"}` after a lightweight SQL query | 503, `{"status":"unavailable"}` on database error |

## Foundation decisions

- Email is the global login identifier. Normal writes trim, lowercase and validate the address. PostgreSQL requires a nonempty canonical email and enforces uniqueness on that column, including writes that bypass the manager. Passwords use Django hashing. CompanyMembership holds the tenant-specific role. No default accounts are created.
- Development, test and production have separate Django settings. Production requires explicit allowed hosts, secret and database settings, disables debug, and redirects HTTP to HTTPS. The test configuration restricts database host and name to the Compose development conventions. Use a fresh isolated Compose project for verification.
- Backend installs use uv 0.13.10 and `backend/uv.lock`; frontend installs use `npm ci` and `frontend/package-lock.json`. The Docker build contexts exclude local environments, credentials and TLS material. Core versions and support evidence are in the [compatibility matrix](docs/phase0/compatibility-matrix.md).

If startup fails, first check `docker info` and `docker compose version`. Validate configuration with `docker compose config --quiet`. A registry or download error happens before application startup. For container failures, use `docker compose ps -a` and the affected service's logs. An unhealthy database can delay migrations and gateway startup. Choose a free loopback port for address conflicts. Keep local secrets and private keys out of diagnostic reports.

## Company setup and use

Start the stack using the local startup commands above. Create the first Owner's ordinary global account using the prompt under **Browser sessions**, or use an existing active account. From the repository root, generate and retain one UUID per new company. Substitute the account email, company name and your operator identity.

```sh
company_id=$(python3 -c 'import uuid; print(uuid.uuid4())')
echo "$company_id"
docker compose exec backend python manage.py bootstrap_company \
  --id "$company_id" --name "Example Electronics" \
  --owner-email "owner@example.com" --operator "your-operator-id"
```

The command prints the company UUID. Retry with the same UUID. An occupied UUID returns `company_id_in_use` without changing the company or its owners. A new UUID deliberately creates another company, even with the same name. Both bootstrap events identify the command and operator. Browser mutations record the signed-in user.

Sign in at [the local login](https://smartstock.localhost:8443/login), choose a company and bookmark its route. Language links switch between German and English. Each tab keeps its company in the URL. An Owner or Admin can rename the company and manage members by exact account email. Only an Owner can assign or modify an Owner. Warehouse Employee and Viewer can read the company profile. Users without memberships see an administrator-contact message.

Removing access deactivates the membership. Repeating an authorized deactivate, reactivate or same-role change succeeds without another audit record. Demote or deactivate a user's active Owner memberships before deactivating the global account. Each company must retain at least one active Owner. Referenced accounts are protected from deletion. The Django admin is disabled.

The API root is `/api/v1/companies/`. Write JSON to the company or its membership action URL using the session and CSRF token. Unknown and inaccessible company UUIDs both return `403 permission_denied`. A missing or foreign membership under an authorized company returns `404 membership_not_found`. Adding a duplicate returns `409 duplicate_membership`. Removing the last active Owner returns `409 last_owner_required`.

For browser verification, start a dedicated stack with `COMPOSE_PROJECT_NAME=smartstock-ten-check` and `SMARTSTOCK_PORT=20443` exported. Run `NODE_PATH=/tmp/smartstock-browser/node_modules node infrastructure/verify-companies.cjs` with the Playwright setup above. It retains random fixture accounts and their audit history in that project's volume. Run the session browser check afterwards because it deliberately exercises the login limiter.
