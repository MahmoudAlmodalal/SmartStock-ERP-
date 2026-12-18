import assert from "node:assert/strict";
import { test } from "node:test";
import { spawnSync } from "node:child_process";
import { mkdtempSync, writeFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { createLatencySession } from "./pilot-latency-capture.mjs";

test("measures from input through the confirmed visible result, without recording application data", async () => {
  let time = 0n;
  const session = createLatencySession(() => time);
  assert.equal(await session.measure("receipt_submit", "cold",
    async () => { time += 125000n; return "private-document-reference"; },
    async () => { time += 1800200n; return true; }), true);
  const capture = session.snapshot();
  assert.deepEqual(capture.attempts, [{ action: "receipt_submit", start: "cold", elapsed_us: 1926, ok: true }]);
  assert.ok(!JSON.stringify(capture).includes("private-document-reference"));
  capture.attempts[0].ok = false;
  assert.equal(session.snapshot().attempts[0].ok, true);
  assert.notEqual(createLatencySession().snapshot().session_id, capture.session_id);
});

test("records validation failure and timed-out confirmation without private error messages", async () => {
  let time = 0n;
  const session = createLatencySession(() => time);
  assert.equal(await session.measure("pick_confirm", "warm", async () => time++, async () => false), false);
  assert.equal(await session.measure("shipment_submit", "cold", async () => {}, async () => {
    time += 5000000100n;
    throw new Error("private-timeout-message");
  }), false);
  const capture = session.snapshot();
  assert.deepEqual(capture.attempts.map(row => [row.elapsed_us, row.ok]), [[1, false], [5000001, false]]);
  assert.ok(!JSON.stringify(capture).includes("private-timeout-message"));
});

test("rejects unsupported actions, overlapping attempts and mid-attempt snapshots", async () => {
  const session = createLatencySession();
  let dispatch;
  const active = session.measure("search", "warm", () => new Promise(resolve => { dispatch = resolve; }), async () => true);
  assert.throws(() => session.snapshot(), /unfinished/);
  await assert.rejects(session.measure("search", "warm", () => {}, () => true), /another attempt/);
  await assert.rejects(session.measure("write", "warm", () => {}, () => true), /known operation/);
  dispatch();
  assert.equal(await active, true);
  assert.equal(session.snapshot().attempts.length, 1);
});

test("optional offsets align distinct fixture sessions to one monotonic origin", async () => {
  let current = 1_200_100n;
  const origin = 1_000_000n;
  const first = createLatencySession(() => current, origin);
  const second = createLatencySession(() => current, origin);
  await first.measure("search", "warm", () => { current += 5_600n; }, () => true);
  await second.measure("screen", "cold", () => { current += 8_900n; }, () => true);
  assert.deepEqual([first.snapshot(), second.snapshot()].map(s => s.attempts[0].started_us), [200, 205]);
  const invalid = createLatencySession(() => 99n, origin);
  await assert.rejects(invalid.measure("screen", "cold", () => {}, () => true), /predates/);
  assert.deepEqual(invalid.snapshot().attempts, []);
});

test("registration and failed fixture operations do not count as activity", async () => {
  const { createPilotActivityObserver } = await import("./pilot-activity-observer.mjs");
  let now = 0n;
  const observer = createPilotActivityObserver(0n, () => now);
  for (let i = 0; i < 10; i++) observer.register(`fixture-account-${i}`)("search", false);
  now = 5_000_000_000n;
  assert.deepEqual(observer.snapshot(), []);
  assert.throws(() => observer.register("operator@example.com"), /synthetic fixture/);
});

test("activity windows count each synthetic account once and export only random aliases", async () => {
  const { createPilotActivityObserver } = await import("./pilot-activity-observer.mjs");
  let now = 0n;
  const observer = createPilotActivityObserver(0n, () => now);
  const first = observer.register("fixture-reference-not-to-export");
  first("search", true);
  observer.register("fixture-reference-not-to-export")("availability", true);
  for (let i = 1; i < 10; i++) observer.register(`fixture-account-${i}`)("search", true);
  now = 5_000_000_000n;
  const [window] = observer.snapshot();
  assert.equal(window.from_us, 0);
  assert.equal(window.to_us, 5_000_000);
  assert.equal(window.actors.length, 10);
  assert.ok(window.actors.every(id => /^[0-9a-f]{32}$/.test(id)));
  assert.ok(!JSON.stringify(window).includes("fixture-reference-not-to-export"));
  first("receipt_submit", true);
  assert.equal(observer.snapshot().length, 1, "unfinished window must not be exported");
  now = 10_000_000_000n;
  const next = observer.snapshot()[1];
  assert.equal(next.from_us, 5_000_000);
  assert.equal(next.to_us, 10_000_000);
  assert.equal(next.actors.length, 1);
  assert.ok(window.actors.includes(next.actors[0]));
});

test("activity windows never join across an idle interval", async () => {
  const { createPilotActivityObserver } = await import("./pilot-activity-observer.mjs");
  let now = 0n;
  const observer = createPilotActivityObserver(0n, () => now);
  const confirmed = observer.register("fixture-actor");
  confirmed("search", true);
  now = 10_000_000_000n;
  confirmed("search", true);
  now = 15_000_000_000n;
  assert.deepEqual(observer.snapshot().map(w => [w.from_us, w.to_us]), [[0, 5_000_000], [10_000_000, 15_000_000]]);
  now = 0n;
  assert.throws(() => observer.snapshot(), /moved backwards/);
});

test("recorder and observer feed the Python gate, and quiet evidence stays unverified", async () => {
  // Deterministic protocol test only. No workflow, browser load, or production data.
  const { createPilotActivityObserver } = await import("./pilot-activity-observer.mjs");
  const actions = ["barcode", "search", "availability", "screen", "receipt_submit", "pick_confirm", "shipment_submit", "report"];
  const commit = "a".repeat(40), image = "sha256:" + "b".repeat(64);
  const origin = 1_000n;
  let now = origin;
  const observer = createPilotActivityObserver(origin, () => now);
  const fixtures = Array.from({ length: 10 }, (_, n) => observer.register(`fixture-worker-not-for-export-${n}`));
  fixtures.slice(0, 9).forEach(complete => complete("search", true));
  const sessions = [];
  for (let session = 0; session < 3; session++) {
    const recorder = createLatencySession(() => now, origin);
    for (const action of actions) {
      for (let attempt = 0; attempt < 20; attempt++) {
        const submission = ["receipt_submit", "pick_confirm", "shipment_submit"].includes(action);
        assert.equal(await recorder.measure(action, attempt < 4 ? "cold" : "warm",
          () => { now += 1_100n; }, () => true, submission ? () => true : undefined), true);
      }
    }
    sessions.push(recorder.snapshot());
  }
  const data = { commit, image, workload: {
    skus: 5000, orders_per_day: 100, active_users: 10, historical_movements: 50000, warehouses: 1, companies: 2,
  }, sessions, activity_windows: [] };
  const directory = mkdtempSync(join(tmpdir(), "smartstock-pilot-contract-"));
  try {
    const file = join(directory, "capture.json");
    const evaluate = () => {
      const raw = JSON.stringify(data);
      assert.ok(!raw.includes("fixture-worker-not-for-export"));
      writeFileSync(file, raw, { mode: 0o600 });
      const result = spawnSync("python3", ["-m", "smartstock.pilot_performance", file, "--commit", commit, "--image", image], {
        cwd: fileURLToPath(new URL("../..", import.meta.url)), encoding: "utf8", timeout: 10000,
      });
      assert.ifError(result.error);
      assert.equal(result.stderr, "");
      return { exitCode: result.status, evidence: JSON.parse(result.stdout) };
    };
    // Before exporting the first complete window, capture its tenth actor separately.
    // The quiet control removes one anonymous participant from that window.
    fixtures[9]("availability", true);
    now = origin + 5_000_000_000n;
    data.activity_windows = observer.snapshot();
    const underLoad = evaluate();
    assert.equal(underLoad.exitCode, 0);
    assert.equal(underLoad.evidence.status, "targets_met");
    assert.equal(underLoad.evidence.attempts_without_load, 0);
    data.activity_windows[0].actors.pop();
    const quiet = evaluate();
    assert.equal(quiet.exitCode, 1);
    assert.equal(quiet.evidence.status, "unverified");
    assert.deepEqual(quiet.evidence.gaps, ["unverified_concurrent_load"]);
    assert.equal(quiet.evidence.attempts_without_load, 480);
  } finally {
    rmSync(directory, { recursive: true, force: true });
  }
});

test("first-post checks happen after the stop timestamp and replay success stays distinguishable", async () => {
  let now = 0n;
  const session = createLatencySession(() => now);
  const run = result => session.measure("shipment_submit", "warm", () => { now += 5000n; },
    () => { now += 3000n; return true; }, () => { now += 1000000n; return result; });
  assert.equal(await run(true), true);
  assert.equal(await run(false), true);
  assert.deepEqual(session.snapshot().attempts.map(r => [r.elapsed_us, r.ok, r.first_post]), [
    [8, true, true], [8, true, false],
  ]);
});

test("operator browser smoke matches Bench credentials and checks login identity, company and roles", async () => {
  const { createHash } = await import("node:crypto");
  const { roster, confirmedOperator } = await import("./pilot-operator-read-smoke.mjs");
  const persons = roster("a7".repeat(32));
  assert.equal(new Set(persons.map(p => p.login)).size, 10);
  assert.equal(new Set(persons.map(p => p.password)).size, 10);
  assert.equal(createHash("sha256").update(persons[0].password).digest("hex"),
    "77f865a4e9770414cefe090096ef6afa15eccede0b0940dddbc6c0d9fdaa2946");
  const company = "a0000000-0000-4000-8000-000000000001";
  const context = { user: { login: persons[0].login }, company_id: company,
    companies: [{ company_id: company, role: "Administrator" }], capabilities: ["view_stock", "manage_orders"] };
  assert.equal(confirmedOperator(context, persons[0]), true);
  assert.equal(confirmedOperator(context, persons[1]), false);
  assert.equal(confirmedOperator({ ...context, capabilities: [] }, persons[0]), false);
  assert.equal(confirmedOperator({ ...context, companies: [...context.companies, { company_id: "other" }] }, persons[0]), false);
  assert.equal(confirmedOperator({ ...context, user: { login: persons[9].login },
    companies: [{ company_id: company, role: "Warehouse Employee" }] }, persons[9]), false);
  const employee = { ...context, user: { login: persons[9].login },
    companies: [{ company_id: company, role: "Warehouse Employee" }], capabilities: ["view_stock"] };
  assert.equal(confirmedOperator(employee, persons[9]), true);
  assert.equal(confirmedOperator({ ...employee, capabilities: [] }, persons[9]), false);
  assert.throws(() => roster("invalid"));
});

test("fixture overlap requires genuinely intersecting browser-request intervals", async () => {
  const { intervalsOverlap } = await import("./pilot-write-overlap-smoke.mjs");
  const a = { started_us: 100, finished_us: 200 };
  assert.equal(intervalsOverlap(a, { started_us: 150, finished_us: 240 }), true);
  assert.equal(intervalsOverlap(a, { started_us: 200, finished_us: 240 }), false);
  assert.equal(intervalsOverlap(a, { started_us: 150, finished_us: 150 }), false);
  assert.equal(intervalsOverlap(a, { started_us: 150 }), false);
});

test("full-fixture browser smoke selects distinct seeded stock beyond the first 100", async () => {
  const { searchSkus } = await import("./pilot-operator-read-smoke.mjs");
  const full = searchSkus("full");
  assert.equal(new Set(full).size, 2);
  assert.ok(full.every(sku => /^BENCH-PILOT-[0-9]{5}$/.test(sku) && Number(sku.slice(-5)) > 100 && Number(sku.slice(-5)) <= 5000));
  assert.ok(searchSkus("small").every(sku => Number(sku.slice(-5)) <= 2));
  assert.throws(() => searchSkus("production"));
});

test("full-fixture stock results must match the exact SKU and intended warehouse shelf", async () => {
  const { matchesSeededWarehouse } = await import("./pilot-operator-read-smoke.mjs");
  const sku = "BENCH-PILOT-05000";
  const warehouse_id = "a0000000-0000-4000-8001-000000000001";
  const row = { sku, total_quantity: "1", locations: [{ warehouse_id, location_code: "A-01", quantity: "1" }] };
  assert.equal(matchesSeededWarehouse({ balances: [row] }, sku), true);
  assert.equal(matchesSeededWarehouse({ balances: [row] }, "BENCH-PILOT-0500"), false);
  assert.equal(matchesSeededWarehouse({ balances: [row, row] }, sku), false);
  assert.equal(matchesSeededWarehouse({ balances: [{ ...row, locations: [{ ...row.locations[0], warehouse_id: "other" }] }] }, sku), false);
});
