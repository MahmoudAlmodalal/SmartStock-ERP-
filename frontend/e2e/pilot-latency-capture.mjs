// Fixture harness helper; never invoked by the application or ordinary smoke flows.
import { randomUUID } from "node:crypto";

const actions = new Set([
  "barcode", "search", "availability", "screen", "receipt_submit", "pick_confirm", "shipment_submit", "report",
]);
const maxAttempts = 10000;

/** Create one recorder per independently created fixture browser session. */
export function createLatencySession(now = process.hrtime.bigint, originNs = undefined) {
  if (originNs !== undefined && (typeof originNs !== "bigint" || originNs < 0n)) {
    throw new TypeError("The shared monotonic origin must be a nonnegative bigint.");
  }
  const session_id = randomUUID();
  const attempts = [];
  let active = false;

  async function measure(action, start, trigger, confirmVisible) {
    if (!actions.has(action) || !["warm", "cold"].includes(start)
        || typeof trigger !== "function" || typeof confirmVisible !== "function") {
      throw new TypeError("Expected a known operation, cache state and two callbacks.");
    }
    if (active || attempts.length >= maxAttempts) throw new Error("Session cannot start another attempt.");
    const then = now();
    if (originNs !== undefined && then < originNs) throw new Error("The attempt predates the capture origin.");
    active = true;
    let ok = false;
    try {
      await trigger();
      ok = (await confirmVisible()) === true;
    } catch {
      // Failures count. Error messages and application records never enter the capture.
    } finally {
      const finished = now();
      const begin = originNs === undefined ? 0n : (then - originNs) / 1000n;
      const floorOrigin = originNs ?? then;
      const end = (finished - floorOrigin + 999n) / 1000n;
      const elapsed_us = Math.max(1, Number(end - begin));
      const timing = originNs === undefined ? {} : { started_us: Number(begin) };
      attempts.push({ action, start, elapsed_us, ok, ...timing });
      active = false;
    }
    return ok;
  }

  function snapshot() {
    if (active) throw new Error("Cannot export an unfinished attempt.");
    return { session_id, attempts: attempts.map(attempt => ({ ...attempt })) };
  }

  return { measure, snapshot };
}
