# Synthetic pilot latency evidence

Run the performance gate on the exact candidate commit and immutable image digest. Use a disposable, isolated fixture. This checks latency against the [engineering review budgets](review-e5bcb36.md#tenant-boundaries-recovery-and-performance-evidence); it does not approve pilot writes or measure physical picking speed.

Capture at least three independent browser sessions. In the private evidence notes, record browser/device, network, database and index size, request concurrency and how each cold/warm start was produced. Verify the declared fixture counts from the seeded application and keep the measurement method and raw capture with the run. Do not use production customer data. A distinct session identifier is only a deduplication check; it does not prove independent collection.

For each session capture at least 20 attempts per action, including both warm and cold starts. The 20-attempt floor is the local evaluator rule, not a new acceptance decision. Measure from user input to the visible result or confirmed completion, not just server response. Record attempts that error or time out with their elapsed duration and `ok: false`. Keep `search` and `availability` separate. Measure receipt submission, pick confirmation and shipment submission independently, each against the same 3 s limit. A legacy generic `write` sample is counted but cannot verify performance. Use integer microseconds and do not include URLs, scanned strings, row contents, operator names or account identifiers.

In a fixture-only Playwright harness, call `createLatencySession()` from `frontend/e2e/pilot-latency-capture.mjs` once per independently created browser session. Wrap each input and matching visible confirmation using `measure(action, start, trigger, confirmVisible)`; the confirmation callback must return `true` only after verifying the exact current result. Set a bounded Playwright timeout so failed confirmations are retained. Export each finished `snapshot()` into the capture's sessions. This helper measures attempts; it does not populate the workload, create independent sessions, or run an operational benchmark.

Before the measured run, check the seeded workload on a disposable fixture A site with tests enabled:

```sh
runtime/compose exec -T backend bench --site fixture-RUN-a.smartstock.localhost execute \
  smartstock.pilot_workload_fixture.snapshot --kwargs '{"order_day":"2026-12-15"}'
```

Substitute the fixture's actual run label and synthetic order day. The result contains only aggregate active SKUs and warehouses for fixture company A, non-cancelled orders whose original purchase string starts with that fixture day, earlier non-cancelled native ledger rows, and both active synthetic companies. Seed order timestamps with one agreed site-local day; this check does not convert mixed source timezones. Do not claim that the declared dataset minimums were met when `below_minimum` is nonempty. Retain the aggregate output privately. Fixture activity still requires the browser evidence; this command never reads operator accounts or generates orders or stock movements.

The deterministic `smartstock.pilot_workload_plan` module prepares synthetic identifiers and ordered operations for a future fixture seeder. It schedules 5,000 products, 100 order rows on the agreed day, and historical opening/transfer batches designed to produce 50,000 native ledger rows via submitted ERPNext stock documents. The two locations are in one fixture warehouse; stock is never negative in the plan. This creates no database rows. A seeder must use ERPNext's supported posting route, never write ledger rows directly, and check actual post-seed counts and balances with the fixture preflight. The Bench-only stock batch function `smartstock.pilot_workload_posting.post_batch` is restricted to a dedicated `fixture-perf-…-a.smartstock.localhost` site with tests and `smartstock_perf_fixture` explicitly enabled. It posts one selected planned batch through a native stock document, validates the exact ledger sides before committing, and verifies rather than reposts a matching existing voucher. Provision those products first in bounded slices using the equally guarded Bench function `smartstock.pilot_workload_catalog.seed_catalog(start, count)`. It uses the normal catalog path for new goods, then verifies exact barcode, prices and native stock item before accepting a replay. It does not create inventory quantities. Do not enable this flag on any operational site.

A separate opt-in smoke step (`[pilot-native-ci]` on the development branch) checks two synthetic products, one opening receipt, one transfer, and replay on a fresh dedicated fixture. It verifies six native ledger rows and exact ending shelf quantities. This does not create the large performance dataset or measure application latency.

The UTF-8 JSON capture has:

- `commit`: full 40-character Git commit; `image`: immutable `sha256:` digest.
- `workload`: `skus`, `orders_per_day`, `active_users`, `historical_movements`, `warehouses`, `companies` (integers, minimums 5000, 100, 10, 50000, 1, 2 respectively).
- `sessions`: one object per actual session, each with an anonymous `session_id` and `attempts`. Example attempt: `{"action":"barcode","start":"cold","elapsed_us":161400,"started_us":1000000,"ok":true}`. Valid actions are `barcode`, `search`, `availability`, `screen`, `receipt_submit`, `pick_confirm`, `shipment_submit`, and `report`.

```sh
python3 -m smartstock.pilot_performance capture.json --commit "$CANDIDATE_SHA" --image "$CANDIDATE_DIGEST"
```

For representative evidence, each attempt also needs `started_us`, and the capture needs sorted, non-overlapping `activity_windows` entries with `from_us`, `to_us`, and `actors` (unique random 32-character lowercase hexadecimal fixture aliases). Use the same monotonic, capture-relative microsecond timeline for windows and attempts. In a single Node harness, take one `process.hrtime.bigint()` origin and pass it to every recorder as `createLatencySession(undefined, sharedOrigin)`. The observer must use that same origin. Do not combine different process clocks without verifying their alignment. Populate the windows only from observed fixture operation activity, not account setup, open sessions or the workload declaration. Keep the raw confirmation and activity log privately with the exact candidate. Cover the entire interval of each attempt with windows showing at least ten distinct active pilot users. Adjacent qualifying windows may join. Commercial capacity needs its own 30-user measurement and is not certified by this pilot check.

A fixture harness can use `createPilotActivityObserver(sharedOrigin)` from `frontend/e2e/pilot-activity-observer.mjs`. Register each distinct synthetic fixture account once with a stable `fixture-` key, then report a successful workflow only after checking its real fixture result. Do not report sign-ins or health checks. The observer counts distinct actors who completed an operation in each five-second window, never exports account keys, and omits idle and unfinished windows. Arrange a paced workload and verify independently that these windows represent concurrent activity during capture; do not infer that ten open browser contexts imply ten active users.

A smoke capture can omit activity windows and start offsets; the evaluator still returns diagnostics without calling the result verified. An observer must validate the activity source and database counts independently; this tool can only check evidence submitted to it.

The command reports nearest-rank p95 and error counts for each action in each session, without pooling sessions or rounding against budgets. Review warm/cold counts alongside the underlying capture. Exit 0 means recorded targets met; 1 means incomplete evidence or a recorded miss; 2 means invalid capture. Until a representative run is captured, performance is **unverified**, not passed or failed.
