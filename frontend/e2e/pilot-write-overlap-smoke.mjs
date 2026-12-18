// Compare two authorized synthetic ERP requests with a fresh sequential control.
import { statSync, readFileSync, writeFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { openOperator, roster } from "./pilot-operator-read-smoke.mjs";

const FIXTURE = /^fixture-perf-[a-z0-9](?:[a-z0-9-]{0,32}[a-z0-9])?-a\.smartstock\.localhost$/;
const COMPANY = "a0000000-0000-4000-8000-000000000001";
const SELLER = "Synthetic Overlap Control";
const METHOD = { pick: "confirm_pick", ship: "dispatch_order" };
const BEFORE = { pick: "confirmed", ship: "picked" };
const AFTER = { pick: "picked", ship: "dispatched" };

export function intervalsOverlap(a, b) {
  return [a.started_us, a.finished_us, b.started_us, b.finished_us].every(Number.isSafeInteger)
    && a.started_us >= 0 && b.started_us >= 0 && a.started_us < a.finished_us && b.started_us < b.finished_us
    && Math.max(a.started_us, b.started_us) < Math.min(a.finished_us, b.finished_us);
}

function twoPartyBarrier() {
  let waiters = 0;
  let timer;
  let resolve;
  const ready = new Promise(r => { resolve = r; });
  return async () => {
    if (++waiters === 1) timer = setTimeout(() => resolve(false), 12000);
    if (waiters === 2) {
      clearTimeout(timer);
      resolve(true);
    }
    return ready;
  };
}

async function observedOrder(page, reference, initial) {
  const orders = await page.evaluate(async ({ company, reference }) => {
    const params = new URLSearchParams({ company_id: company, search: reference });
    const response = await fetch(`/api/method/smartstock.api.v1.list_orders?${params}`);
    return response.ok ? (await response.json()).message?.orders : null;
  }, { company: COMPANY, reference });
  const exact = orders?.filter(order => order.external_order_id === reference && order.seller_account === SELLER) ?? [];
  if (exact.length !== 1 || exact[0].marketplace !== "DE" || exact[0].status !== initial
      || !/^[0-9a-f-]{36}$/i.test(exact[0].order_id)) throw new Error("Unexpected synthetic order.");
  const row = page.locator('[data-test="order"]').filter({
    has: page.getByText(reference, { exact: true }),
  });
  await row.locator(`[data-test="order-status"][data-status="${initial}"]`).waitFor();
  return { id: exact[0].order_id, row };
}

async function run() {
  const { PILOT_FIXTURE_SITE: host, PILOT_FIXTURE_PORT: port, PILOT_OPERATOR_SEED_FILE: key,
    PILOT_OVERLAP_RESULT: output } = process.env;
  if (!FIXTURE.test(host ?? "") || !/^[0-9]{1,5}$/.test(port ?? "") || Number(port) < 1 || Number(port) > 65535
      || !key || !output) throw new Error("Disposable fixture-only configuration required.");
  const file = statSync(key);
  if (!file.isFile() || (file.mode & 0o077) !== 0) throw new Error("Private fixture seed file required.");
  const people = roster(readFileSync(key, "utf8").trim()).slice(0, 2);
  const url = new URL(`https://${host}:${port}/smartstock?company=${COMPANY}`);
  const { chromium } = await import("playwright-core");
  const browser = await chromium.launch({
    executablePath: process.env.CHROME ?? "/usr/bin/google-chrome",
    args: ["--no-sandbox", `--host-resolver-rules=MAP ${host} 127.0.0.1`],
  });
  const diagnostics = [];
  const origin = process.hrtime.bigint();
  const now = () => Number((process.hrtime.bigint() - origin) / 1000n);
  async function operator(person) {
    let armed;
    const ready = await openOperator(browser, url, person, async request => {
      const attempt = armed;
      if (!attempt || attempt.sent) return false;
      const path = new URL(request.url()).pathname;
      if (path !== `/api/method/smartstock.api.v1.${METHOD[attempt.action]}`) return false;
      let body;
      try { body = request.postDataJSON(); } catch { return false; }
      if (body?.company_id !== COMPANY || body.order_id !== attempt.id
          || Object.keys(body).some(key => !["company_id", "order_id"].includes(key))) return false;
      attempt.sent = true;
      if (!await attempt.release()) return false;
      attempt.result.started_us = now();
      return true;
    });
    await ready.page.locator('[data-test="nav-orders"]').click();
    return {
      async action(group, type, release = async () => true) {
        const result = { group, operation: type, confirmed: false };
        diagnostics.push(result);
        try {
          const ref = `BENCH-${group.toUpperCase()}-${type.toUpperCase()}`;
          const order = await observedOrder(ready.page, ref, BEFORE[type]);
          armed = { action: type, id: order.id, release, result, sent: false };
          const reply = ready.page.waitForResponse(res => new URL(res.url()).pathname
            === `/api/method/smartstock.api.v1.${METHOD[type]}` && res.request().method() === "POST")
            .then(res => ({ res, finished: now() })).catch(() => null);
          await order.row.locator(type === "pick" ? '[data-test="order-pick"]' : '[data-test="order-dispatch"]').click();
          const reached = await reply;
          if (!reached || !Number.isSafeInteger(result.started_us)) throw new Error("Fixture write did not reach ERPNext.");
          result.finished_us = reached.finished;
          const body = reached.res.ok() ? (await reached.res.json()).message : null;
          if (body?.status !== AFTER[type]) throw new Error("Fixture write did not finish.");
          await order.row.locator(`[data-test="order-status"][data-status="${AFTER[type]}"]`).waitFor();
          result.confirmed = true;
        } catch {
          result.failure = "fixture_operation_unconfirmed";
        } finally {
          armed = null;
        }
        return result;
      },
    };
  }
  try {
    const pick = await operator(people[0]);
    const ship = await operator(people[1]);
    await pick.action("control", "pick");
    await ship.action("control", "ship");
    const barrier = twoPartyBarrier();
    const [first, second] = await Promise.all([pick.action("overlap", "pick", barrier), ship.action("overlap", "ship", barrier)]);
    const overlap = intervalsOverlap(first, second);
    writeFileSync(output, JSON.stringify({ mode: "write_overlap_smoke_only", browser_request_overlap: overlap,
      attempts: diagnostics }, null, 2) + "\n", { mode: 0o600, flag: "wx" });
    if (diagnostics.length !== 4 || diagnostics.some(x => !x.confirmed) || !overlap) {
      throw new Error("The bounded write overlap proof was inconclusive.");
    }
    console.log("PASS write-overlap browser smoke: one fresh pick and dispatch overlapped; sequential control also confirmed");
  } finally {
    await browser.close();
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  run().catch(() => {
    // Do not emit links, orders, credentials, response data or cookies.
    console.error("Dedicated pilot write overlap smoke was inconclusive or failed.");
    process.exitCode = 1;
  });
}
