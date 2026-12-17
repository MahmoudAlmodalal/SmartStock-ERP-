#!/usr/bin/env bash
# Start the mock API and Vite, run the browser checks, stop both.
set -euo pipefail
cd "$(dirname "$0")/.."
export CHROME="${CHROME:-/usr/bin/google-chrome}"
export SMARTSTOCK_MOCK_PORT="${SMARTSTOCK_MOCK_PORT:-8787}"
vite_port="${SMARTSTOCK_E2E_PORT:-5173}"
export SMARTSTOCK_API="http://127.0.0.1:$SMARTSTOCK_MOCK_PORT"
export BASE="http://127.0.0.1:$vite_port/smartstock/"
logs=$(mktemp -d "${TMPDIR:-/tmp}/smartstock-e2e.XXXXXX")
node mock/server.mjs >"$logs/mock.log" 2>&1 & mock_pid=$!
./node_modules/.bin/vite --host 127.0.0.1 --port "$vite_port" --strictPort >"$logs/vite.log" 2>&1 & vite_pid=$!
trap 'kill "$mock_pid" "$vite_pid" 2>/dev/null || true' EXIT
for _ in $(seq 30); do
  kill -0 "$mock_pid" "$vite_pid" 2>/dev/null || break
  if curl -fsS --max-time 1 "http://127.0.0.1:$vite_port/api/method/smartstock.api.v1.context" >/dev/null 2>&1; then
    node e2e/company-currency.mjs
    node e2e/pc-operations.mjs
    node e2e/rtl.mjs
    node e2e/quick-order-layout.mjs
    node e2e/portal-layout.mjs
    node e2e/receiving.mjs
    node e2e/putaway-demo.mjs
    # This check starts its own Vite process with an independent fixture.
    node e2e/repair-layout.mjs chromium
    exit
  fi
  sleep 0.5
done
cat "$logs/mock.log" "$logs/vite.log" >&2
exit 1
