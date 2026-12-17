# SmartStock performance evidence

## Baseline · 17 December 2026

**Representative latency and capacity remain unverified.** [CI job 152581830456](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49555768369/job/152581830456) built commit `0237cfc0eab09baf47a7577897bab4beb15eeed1` with Vite 6.4.6. Its production bundle report measured the following assets.

| Asset | Minified kB | Gzip kB |
| --- | ---: | ---: |
| app.js | 829.57 | 239.07 |
| app.css | 37.72 | 8.82 |
| thermalLabel.js | 168.16 | 62.20 |

The local implementation build on Node 22 and Vite 6.4.6 measured 849.33 kB (244.79 kB gzip) for app.js and 37.77 kB (8.81 kB gzip) for app.css. The label chunk was unchanged. The gzip JavaScript increase is 5.72 kB. This measures the working tree with daily receipts and terminal payments, using a different runner from the CI baseline.

The stock summary now aggregates scoped bins in MariaDB without building a CSV or fetching one warehouse name per row. Financial totals deduplicate posted invoice references before aggregation. Verify query plans on an isolated representative workload before claiming faster response times.

Vite flagged the main JavaScript chunk above its 500 kB warning threshold. These are build artifact sizes. Measure route loading and interaction delays on representative devices before changing import boundaries. Repeat the same CI build for the proposed release. Local free space fell below 10 GB during preflight. Large synthetic data creation and an independent full-size restore need separate capacity checks.

## Evidence and limits

| Check | Status | Interpretation |
| --- | --- | --- |
| Offline timing evaluator | Verified with 16 Python tests | Checks metric arithmetic, load evidence, first-post rules, retries, malformed inputs and the existing release gate |
| Pilot response times | Untested at representative load | A browser smoke or a successful dependency check cannot measure this target |
| 30 active users and multi-warehouse activity | Untested | Requires independent run with observed operator activity |
| 100,000 products, 1,000,000 movements, 100,000 invoices | Untested | Requires a larger isolated fixture with verified document and ledger counts |
| Concurrent POS checkout and terminal reconciliation | Blocked pending the complete checkout path and authorized test environment | Keep provider calls disabled until the sandbox and test credentials are approved |
| CPU, memory, I/O, SQL, API and worker saturation | Untested under representative load | Capture from the same run as the browser workload |

## How to measure

Use the [existing fixture and capture protocol](../pilot/performance.md) with an immutable candidate image. Start with 5,000 SKUs, 50,000 historical ledger movements, 100 daily orders, two companies, one warehouse and ten active users. Reconcile stock and posted documents before timing. Use at least three independent sessions with at least 20 attempts per action in each, including both cold and warm starts. Keep at least ten users demonstrably active for each measured interval. Separate new writes from retries and verify the exact stock or ledger effect outside the timer.

| Browser action | Existing p95 limit |
| --- | ---: |
| Barcode | 300 ms |
| Search or availability, measured separately | 500 ms |
| Screen | 2,000 ms |
| Receipt, pick confirmation or shipment, measured separately | 3,000 ms |
| Report | 5,000 ms |

Run the evaluator against the private UTF-8 capture and the recorded commit and digest.

```bash
python3 -m smartstock.pilot_performance "$CAPTURE" --commit "$CANDIDATE_SHA" --image "$CANDIDATE_DIGEST"
```

The [evaluator](../../smartstock/pilot_performance.py) now reports nearest-rank p50, p95 and p99 in microseconds per action and session. Failed samples stay in the latency distribution. The error rate is failures divided by included attempts, expressed as a fraction. The action window spans the earliest start to the latest finish, including idle time and overlapping requests. Throughput counts successes per second in that window. Missing timestamps leave the window and throughput null. Empty samples also leave percentiles and error rate null. A p99 computed from just 20 observations is the sample maximum and provides limited tail evidence.

The p95 gate and evidence requirements are unchanged. A session with an error or an over-budget p95 misses its target. Missing evidence keeps the result unverified. Successful unproven reposts cannot contribute to the first-post figures. Per-session throughput excludes unrecorded background activity. Measure system-wide throughput separately using one aligned interval and deduplicated completions.

For the larger workload, ramp verified native ERPNext postings in bounded batches on a dedicated runner. Capture observed concurrent users, throughput, per-route percentiles, SQL query counts, wait time, queue delay, process CPU, peak memory and storage utilization alongside test inputs. Compare simultaneous picking and dispatch against sequential work, including independent orders sharing a company. Confirm resulting quantities, memberships, serial histories and ledger postings. Repeat after each optimization at the same scale. Store only aggregate results publicly and retain private traces without credentials or buyer data.
