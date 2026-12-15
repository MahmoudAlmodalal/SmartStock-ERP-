// Opt-in helper for an isolated fixture harness. No app instrumentation or network access.
import { randomBytes } from "node:crypto";

const bucketUs = 5_000_000;
const allowed = new Set([
  "barcode", "search", "availability", "screen", "receipt_submit", "pick_confirm", "shipment_submit", "report",
]);

/**
 * Aggregate observed successful fixture operations over one shared monotonic clock.
 * The runner registers distinct fixture accounts, then records only confirmed operations.
 */
export function createPilotActivityObserver(originNs, now = process.hrtime.bigint) {
  if (typeof originNs !== "bigint" || originNs < 0n) throw new TypeError("Expected a shared monotonic origin.");

  const identities = new Map();
  const windows = new Map();
  const aliases = new Set();
  let previous = 0;
  function offset() {
    const current = now() - originNs;
    if (current < 0n) throw new Error("Activity predates the capture origin.");
    const elapsed = Number(current / 1000n);
    if (!Number.isSafeInteger(elapsed) || elapsed < previous) throw new Error("The activity clock moved backwards.");
    previous = elapsed;
    return elapsed;
  }

  function register(fixtureAccount) {
    if (typeof fixtureAccount !== "string" || !fixtureAccount.startsWith("fixture-") || fixtureAccount.length > 128) {
      throw new TypeError("Expected a synthetic fixture account key.");
    }
    if (!identities.has(fixtureAccount)) {
      if (identities.size >= 100) throw new Error("Too many fixture accounts.");
      let alias;
      do { alias = randomBytes(16).toString("hex"); } while (aliases.has(alias));
      aliases.add(alias);
      identities.set(fixtureAccount, alias);
    }
    const actor = identities.get(fixtureAccount);
    return function confirmed(action, ok) {
      if (!allowed.has(action) || typeof ok !== "boolean") throw new TypeError("Expected a known operation result.");
      if (!ok) return;
      const from = Math.floor(offset() / bucketUs) * bucketUs;
      if (!windows.has(from)) {
        if (windows.size >= 10000) throw new Error("Too many fixture activity windows.");
        windows.set(from, new Set());
      }
      windows.get(from).add(actor);
    };
  }

  function snapshot() {
    const nowUs = offset();
    return [...windows.entries()].filter(([from]) => from + bucketUs <= nowUs)
      .map(([from, actors]) => ({ from_us: from, to_us: from + bucketUs, actors: [...actors].sort() }));
  }

  return { register, snapshot };
}
