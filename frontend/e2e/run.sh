#!/usr/bin/env bash
# Start the mock API and Vite, run the browser checks, stop both.
cd "$(dirname "$0")/.."
node mock/server.mjs >/tmp/mock.log 2>&1 & MOCK=$!
npx vite --host 127.0.0.1 --port 5173 >/tmp/vite.log 2>&1 & VITE=$!
trap 'kill $MOCK $VITE 2>/dev/null' EXIT
for _ in $(seq 30); do curl -sf http://127.0.0.1:5173/smartstock/ >/dev/null && break; sleep 0.5; done
node e2e/receiving.mjs
