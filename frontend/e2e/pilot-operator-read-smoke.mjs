// Verify actual logins, expected roles, and read-only activity on a disposable fixture.
import { createHmac } from "node:crypto";
import { readFileSync, statSync, writeFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { setTimeout as delay } from "node:timers/promises";
import { createPilotActivityObserver } from "./pilot-activity-observer.mjs";

const FIXTURE = /^fixture-perf-[a-z0-9](?:[a-z0-9-]{0,32}[a-z0-9])?-a\.smartstock\.localhost$/;
const COMPANY_A = "a0000000-0000-4000-8000-000000000001";
const WAREHOUSE_A1 = "a0000000-0000-4000-8001-000000000001";
const FIRST_PAGE_SKU = "BENCH-PILOT-00002";

export function searchSkus(profile) {
  if (profile === "small") return ["BENCH-PILOT-00001", FIRST_PAGE_SKU];
  if (profile === "full") return ["BENCH-PILOT-02501", "BENCH-PILOT-05000"];
  throw new Error("Unknown disposable fixture profile.");
}

export function roster(seed) {
  if (typeof seed !== "string" || !/^[0-9a-f]{64}$/.test(seed)) throw new Error("Private fixture seed required.");
  const key = Buffer.from(seed, "hex");
  return Array.from({ length: 10 }, (_, index) => {
    const login = `fixture-pilot-operator-${String(index + 1).padStart(2, "0")}@smartstock.example.com`;
    return {
      login,
      password: `Fx!${createHmac("sha256", key).update(login, "ascii").digest("hex")}`,
      role: index < 3 ? "Administrator" : "Warehouse Employee",
    };
  });
}

export function confirmedOperator(message, operator) {
  if (message?.user?.login !== operator.login || message.company_id !== COMPANY_A
      || message.companies?.length !== 1 || message.companies[0].company_id !== COMPANY_A
      || message.companies[0].role !== operator.role || !Array.isArray(message.capabilities)
      || !message.capabilities.includes("view_stock")) return false;
  return message.capabilities.includes("manage_orders") === (operator.role === "Administrator");
}

export async function openOperator(browser, url, operator, authorizeFixturePost) {
  const context = await browser.newContext({ locale: "en", ignoreHTTPSErrors: true, serviceWorkers: "block" });
  context.setDefaultTimeout(15000);
  let loginPosts = 0;
  await context.route("**/*", async route => {
    const target = new URL(route.request().url());
    const method = route.request().method();
    if (target.origin !== url.origin) return route.abort("blockedbyclient");
    if (method === "GET" || method === "HEAD") return route.continue();
    if (method === "POST" && target.pathname === "/api/method/login" && loginPosts === 0) {
      loginPosts++;
      return route.continue();
    }
    if (method === "POST" && authorizeFixturePost && await authorizeFixturePost(route.request())) return route.continue();
    return route.abort("blockedbyclient");
  });
  const page = await context.newPage();
  await page.goto(url.href);
  await page.locator('[data-test="usr"]').fill(operator.login);
  await page.locator('[data-test="pwd"]').fill(operator.password);
  await page.locator('[data-test="signin-submit"]').click();
  await page.locator('[data-test="nav-stock"]').click();
  const info = await page.evaluate(async company => {
    const response = await fetch(`/api/method/smartstock.api.v1.context?company_id=${company}`);
    return response.ok ? (await response.json()).message : null;
  }, COMPANY_A);
  if (loginPosts !== 1 || !confirmedOperator(info, operator)) throw new Error("Unexpected fixture operator context.");
  const products = page.locator('[data-test="balance"]');
  await products.filter({ hasText: FIRST_PAGE_SKU }).waitFor();
  return { page, login: operator.login };
}

export function matchesSeededWarehouse(message, sku) {
  const balances = message?.balances;
  if (!Array.isArray(balances) || balances.length !== 1 || balances[0].sku !== sku) return false;
  const row = balances[0];
  if (Number(row.total_quantity) !== 1 || !Array.isArray(row.locations) || !row.locations.length
      || row.locations.some(location => location.warehouse_id !== WAREHOUSE_A1)) return false;
  const stocked = row.locations.filter(location => Number(location.quantity) !== 0);
  return stocked.length === 1 && stocked[0].location_code === "A-01" && Number(stocked[0].quantity) === 1;
}

async function visibleSearch(page, url, sku, profile) {
  const reply = page.waitForResponse(response => {
    const target = new URL(response.url());
    return target.origin === url.origin && target.pathname.endsWith(".list_balances") && target.searchParams.get("search") === sku;
  }).catch(() => null);
  await page.locator('[data-test="stock-filter"]').fill(sku);
  const result = await reply;
  if (!result?.ok()) throw new Error("Expected a successful fixture search response.");
  if (profile === "full" && !matchesSeededWarehouse((await result.json()).message, sku)) {
    throw new Error("Full-fixture search did not return the expected exact shelf balance.");
  }
  await page.waitForFunction(expected => {
    const rows = document.querySelectorAll('[data-test="balance"]');
    return rows.length === 1 && rows[0].querySelector(".balance-line .code")?.textContent.trim() === expected;
  }, sku);
}

let progress = "configuration";
let openedCount = 0;
let visibleCount = 0;

async function run() {
  const { PILOT_FIXTURE_SITE: host, PILOT_FIXTURE_PORT: port, PILOT_OPERATOR_SEED_FILE: path,
    PILOT_OPERATOR_RESULT: output } = process.env;
  if (!FIXTURE.test(host ?? "") || !/^[0-9]{1,5}$/.test(port ?? "") || Number(port) < 1 || Number(port) > 65535
      || !path || !output) throw new Error("Disposable fixture config required.");
  const file = statSync(path);
  if (!file.isFile() || (file.mode & 0o077) !== 0) throw new Error("Private fixture seed file required.");
  const profile = process.env.PILOT_OPERATOR_STOCK_PROFILE ?? "small";
  const skus = searchSkus(profile);
  const people = roster(readFileSync(path, "utf8").trim());
  const url = new URL(`https://${host}:${port}/smartstock?company=${COMPANY_A}`);
  const { chromium } = await import("playwright-core");
  progress = "browser_start";
  const browser = await chromium.launch({
    executablePath: process.env.CHROME ?? "/usr/bin/google-chrome",
    args: ["--no-sandbox", `--host-resolver-rules=MAP ${host} 127.0.0.1`],
  });
  try {
    const ready = [];
    progress = "fixture_login_and_stock_page";
    for (const person of people) {
      const active = await openOperator(browser, url, person);
      if (profile === "full") {
        const initial = await active.page.locator('[data-test="balance"] .balance-line .code').allTextContents();
        if (!initial.length || skus.some(sku => initial.includes(sku))) {
          throw new Error("Full-fixture search targets must not appear on the initial stock page.");
        }
      }
      ready.push(active);
      openedCount++;
    }
    if (new Set(ready.map(({ login }) => login)).size !== 10) throw new Error("Expected ten distinct authenticated accounts.");
    const observer = createPilotActivityObserver(process.hrtime.bigint());
    const observe = ready.map(({ login }) => observer.register(login));
    progress = "confirmed_stock_searches";
    for (const sku of skus) {
      await Promise.all(ready.map(async ({ page }, index) => {
        await visibleSearch(page, url, sku, profile);
        observe[index]("search", true);
        visibleCount++;
      }));
    }
    await delay(5100);
    const peak = Math.max(0, ...observer.snapshot().map(window => window.actors.length));
    writeFileSync(output, JSON.stringify({
      mode: profile === "full" ? "full_fixture_read_smoke_only" : "operator_read_smoke_only", authenticated_operators: ready.length, confirmed_searches: visibleCount,
      peak_inspected_5s_window: peak,
    }, null, 2) + "\n", { mode: 0o600, flag: "wx" });
    if (profile === "full") {
      console.log("PASS complete-fixture stock search smoke: ten authenticated accounts, 20 off-page searches, no business writes");
    } else {
      console.log("PASS disposable pilot operator browser smoke: ten authenticated accounts, 20 confirmed searches, no business writes");
    }
  } finally {
    await browser.close();
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  run().catch(() => {
    // Never report account names, credentials, page data, cookies, or network errors.
    console.error(`Dedicated pilot operator browser smoke failed at ${progress} (authenticated=${openedCount}, confirmed=${visibleCount}).`);
    process.exitCode = 1;
  });
}
