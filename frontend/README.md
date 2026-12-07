# SmartStock frontend (phase 04 receiving screen)

Vue 3.5.47, TypeScript, Vite 6 and Tailwind CSS 3.4.19, served by Frappe under `/smartstock`. Dependencies are locked in `package-lock.json`.

Deviations from the phase plan, to settle before ERP-002 acceptance: this slice does not use Frappe UI or Vue Router yet (one screen), and the Frappe `www` route and asset copy into `smartstock/public` are not written. The page must expose `window.csrf_token` for POST requests.

```sh
npm ci
npm run typecheck && npm test      # unit tests: API errors, pending store, locales
npm run build                      # production assets in dist/
./e2e/run.sh                       # browser checks against the MOCK API (needs Chrome, CHROME=/path)
```

`mock/server.mjs` imitates the `smartstock.api.v1` contract for development. It is not ERPNext. Acceptance on the pinned image is still required.
