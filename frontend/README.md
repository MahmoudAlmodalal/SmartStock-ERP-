# SmartStock frontend

The Vue application serves the staff workspace at `/smartstock` and a separate customer portal at `/smartstock-portal`. The staff router supports `#/<company-id>/<view>` links. Opening the app without a destination loads Home. The selected dashboard is scoped to the current user and company. Receipt recovery stays in the original browser.

## Development and verification

Use the locked dependencies with Node 22. Run these commands from `frontend`.

```sh
npm ci
npm run typecheck
npm test
npm run build
SHOTS=/tmp/smartstock-screens bash e2e/run.sh
```

The browser suite expects Chrome at `/usr/bin/google-chrome`. Set `CHROME` to use a different executable. The suite starts Vite and the development mock, exercises staff and customer workflows, and saves screenshots. Use separate ports through `SMARTSTOCK_MOCK_PORT` and `SMARTSTOCK_E2E_PORT` if needed.

## Release order

1. Build the frontend into `smartstock/public/frontend/`. Keep the previous asset bundle available for rollback.
2. Deploy the matching backend and run `bench --site <site> migrate` for each target site before serving requests with the new context handler. Migration adds the optional `dashboard_view` field to SmartStock Company Membership.
3. On a disposable fixture site, run `bench --site <site> run-tests --app smartstock --module smartstock.test_dashboard`. Follow the runtime smoke procedure for real receiving and purchasing. Check Sales in two signed-in Administrator sessions, then verify a Viewer sees only permitted views. Confirm a direct module link leaves the saved dashboard unchanged.
4. Publish the matching frontend assets and verify both entry points. The previous frontend can ignore the extra context field if a rollback is needed.

See [workspace workflows, local verification and remaining release checks](../docs/testing/workspace-enhancements.md).
