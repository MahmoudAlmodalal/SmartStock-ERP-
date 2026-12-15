import assert from "node:assert/strict";
import { test } from "node:test";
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
