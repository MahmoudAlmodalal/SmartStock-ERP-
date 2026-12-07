# 01 · Frappe runtime and app

**ERP-002A passed local qualification on 7 December 2026.** The isolated development site runs ERPNext and `smartstock` and is ready for phase 02. [Commands and results](../testing/erp-002a.md)

## Work

1. Add a repository-owned custom image build based on the official Frappe Docker recipe. Start with the reference pair Frappe `16.63.1` and ERPNext `16.62.0`. Record the resolved revisions, image digest and MariaDB and Redis versions. [Upstream compatibility](../architecture/upstream-compatibility.md)
2. Scaffold the `smartstock` app and install ERPNext then SmartStock on a fresh site. Include the web service, workers and scheduler. Use a separate Compose project, volumes and an available local port. Generate credentials locally from a documented environment template.
3. Document the build, start, health, migration and stop commands. Run the install-and-worker smoke test on a separate disposable site. Preserve the development site and its data for phase 02. [Deployment guide](../deployment/guide.md)

## Acceptance

- Build the image from a clean checkout of a local SmartStock commit. A developer can qualify that commit before pushing it to GitHub. Record its commit ID alongside the resulting image digest.
- A clean checkout can build the image and create a fresh site. Running site setup and migration again preserves the site and yields no pending schema changes.
- Verify installed app and runtime versions and HTTP readiness. On the disposable site, verify that the scheduler enqueues a job and a worker completes that same job within a documented timeout. Record the site, job ID and result with the verification commands and output.
- The ERP-001 demo and its existing volumes remain available for comparison. The output of this phase is the runtime used by [phase 02](02-tenant-fixtures-and-access.md).
- Phase 02 can start once a local run from a clean checkout meets these acceptance criteria and the commands and redacted results are recorded in [verification evidence](../testing/verification-evidence.md). A GitHub Actions run is optional for this handoff.
