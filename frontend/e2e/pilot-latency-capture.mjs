// Fixture harness helper; never invoked by the application or ordinary smoke flows.
import { randomUUID } from "node:crypto";

const actions = new Set([
  "barcode", "search", "availability", "screen", "receipt_submit", "pick_confirm", "shipment_submit", "report",
]);
const maxAttempts = 10000;

/** Create one recorder per independently created fixture browser session. */
export function createLatencySession(now = process.hrtime.bigint) {
  const session_id = randomUUID();
  const attempts = [];
  let active = false;

  async function measure(action, start, trigger, confirmVisible) {
    if (!actions.has(action) || !["warm", "cold"].includes(start)
        || typeof trigger !== "function" || typeof confirmVisible !== "function") {
      throw new TypeError("Expected a known operation, cache state and two callbacks.");
    }
    if (active || attempts.length >= maxAttempts) throw new Error("Session cannot start another attempt.");
    active = true;
    const then = now();
    let ok = false;
    try {
      await trigger();
      ok = (await confirmVisible()) === true;
    } catch {
      // Failures count. Error messages and application records never enter the capture.
    } finally {
      const elapsed = now() - then;
      const elapsed_us = elapsed > 0n ? Number((elapsed + 999n) / 1000n) : 1;
      attempts.push({ action, start, elapsed_us, ok });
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
