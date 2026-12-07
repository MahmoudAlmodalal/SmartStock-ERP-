# Deployment guide

For the local Frappe image, persistent development site and disposable smoke test, follow the [ERP-002A operator guide](../../runtime/README.md). This guide covers legacy recovery and release requirements for hosted and customer-installed SmartStock. [Upstream compatibility](../architecture/upstream-compatibility.md) · [Roadmap](../roadmap.md)

## Legacy local startup

In a private working directory, retrieve the legacy bundle from the archive custodian. On the original workstation it is under `.local/archive/`. Follow the [source recovery procedure](../testing/verification-evidence.md#source-recovery-checkpoint) to verify it and create the `legacy-restored` checkout. From that checkout, use Docker Engine with Compose, Python 3, OpenSSL and curl. Choose a fresh Compose project name and an available loopback port before startup.

```sh
python3 infrastructure/setup.py
docker compose config --quiet
docker compose up --build --wait --wait-timeout 180
sh infrastructure/verify.sh
```

Open [SmartStock local login](https://smartstock.localhost:8443/login). The setup helper creates local environment and certificate material. The gateway binds to loopback and uses the dedicated `smartstock.localhost` certificate. Follow the development certificate setup in the baseline checkout when adding the hostname to your local trust configuration. Redirect test traffic to a fresh Compose project and available port using `COMPOSE_PROJECT_NAME` and `SMARTSTOCK_PORT`. The application database volume is distinct from the test database. Use `docker compose down` to stop the chosen project and retain its volumes.

## ERPNext development and release image

Maintain a separate Compose definition for development and qualification. Build a custom image from the official Frappe Docker recipe using the selected tagged Frappe and ERPNext sources and a fixed SmartStock revision. Record dependency lockfiles, image digests and release metadata. Provision the app into disposable site fixtures using `bench new-site` and `bench --site <site> install-app smartstock`. Use an HTTPS gateway, private database and Redis networks, workers, scheduler and persistent site storage. [Frappe Docker development](https://github.com/frappe/frappe_docker/blob/main/docs/05-development/01-development.md) · [Frappe Docker image build](https://github.com/frappe/frappe_docker/blob/main/docs/02-setup/02-build-setup.md)

Expose shared health checks for web readiness, database connectivity and worker throughput. Use structured logs with site, company, job and operation references. Send alerts for old queues, failed accounting transfers, stale backups and repeated errors. Keep customer PII, session credentials and API secrets outside logs. Configure separate identities and secrets for database services, jobs and third-party destinations. [Tenant isolation](../security/tenant-isolation.md)

## Backup, restore and release

- Back up each site's database, public and private files, and site configuration including its encryption key. Encrypt and retain copies outside the application host according to the customer retention policy. Rehearse restoration to an isolated target and verify roles, attachments, inventory and queues. Agree recovery point and recovery time with the pilot before go-live. [Bench backup](https://docs.frappe.io/framework/user/en/bench/reference/backup) · [Bench restore](https://docs.frappe.io/framework/user/en/bench/reference/restore)
- CI builds the versioned image, validates configuration, and runs schema, permission, workflow and browser checks. Restore an approved fixture and run an upgrade with the same image version selected for release. Back up the existing site before schema migrations and record the recovery route if the upgrade fails.
- Use the same release image in hosted and customer-installed tests. Verify HTTPS, onboarding, site upgrades and recovery in each environment. For customer installations include the supported prerequisites, Compose configuration, checksums, runbook, third-party notices and reviewed corresponding-source materials where required. [Frappe licensing and trademark policy](https://docs.frappe.io/legal/others/license-and-trademark) · [GNU GPLv3](https://www.gnu.org/licenses/gpl-3.0.en.html)
