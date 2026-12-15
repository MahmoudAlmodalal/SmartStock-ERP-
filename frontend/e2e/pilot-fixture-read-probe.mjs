// Read-only timing smoke against a dedicated disposable workspace through localhost.
import { chromium } from "playwright-core";
import { readFileSync, writeFileSync } from "node:fs";
import { createLatencySession } from "./pilot-latency-capture.mjs";

const SKUS = ["BENCH-PILOT-00001", "BENCH-PILOT-00002"];
const HOST = process.env.PILOT_FIXTURE_SITE;
const PORT = process.env.PILOT_FIXTURE_PORT;
const OUTPUT = process.env.PILOT_READ_CAPTURE;
const FIXTURE = /^fixture-perf-[a-z0-9](?:[a-z0-9-]{0,32}[a-z0-9])?-a\.smartstock\.localhost$/;
const ADMIN = "administrator@smartstock.example.com";

function validEnvironment() {
  return typeof HOST === "string" && FIXTURE.test(HOST)
    && /^[0-9]{1,5}$/.test(PORT ?? "") && Number(PORT) > 0 && Number(PORT) <= 65535
    && Boolean(OUTPUT) && Boolean(process.env.PILOT_FIXTURE_PASSWORD_FILE);
}

async function run() {
  if (!validEnvironment()) throw new Error("Fixture-only configuration required.");
  const password = readFileSync(process.env.PILOT_FIXTURE_PASSWORD_FILE, "utf8").trim();
  if (!/^[0-9a-f]{64}$/.test(password)) throw new Error("Generated fixture password required.");
  const url = new URL(`https://${HOST}:${PORT}/smartstock`);
  const browser = await chromium.launch({
    executablePath: process.env.CHROME ?? "/usr/bin/google-chrome",
    args: ["--no-sandbox", `--host-resolver-rules=MAP ${HOST} 127.0.0.1`],
  });
  const sessions = [];
  const origin = process.hrtime.bigint();
  try {
    for (let index = 0; index < 3; index++) {
      const context = await browser.newContext({ locale: "en", ignoreHTTPSErrors: true, serviceWorkers: "block" });
      context.setDefaultTimeout(10000);
      try {
        let loginRequests = 0;
        await context.route("**/*", route => {
          const target = new URL(route.request().url());
          const method = route.request().method();
          if (target.origin !== url.origin) return route.abort("blockedbyclient");
          if (method === "GET" || method === "HEAD") return route.continue();
          if (method === "POST" && target.pathname === "/api/method/login" && loginRequests === 0) {
            loginRequests++;
            return route.continue();
          }
          return route.abort("blockedbyclient");
        });
        const page = await context.newPage();
        await page.goto(url.href);
        await page.locator('[data-test="usr"]').fill(ADMIN);
        await page.locator('[data-test="pwd"]').fill(password);
        await page.locator('[data-test="signin-submit"]').click();
        await page.locator('[data-test="nav-catalog"]').click();
        const search = page.locator('[data-test="catalog-search"]');
        const products = page.locator('[data-test="product"]');
        await products.filter({ hasText: SKUS[1] }).waitFor();
        const capture = createLatencySession(undefined, origin);
        for (const [round, sku] of SKUS.entries()) {
          let server;
          const ok = await capture.measure("search", round === 0 ? "cold" : "warm", async () => {
            server = page.waitForResponse(response => {
              const u = new URL(response.url());
              return u.origin === url.origin && u.pathname.endsWith(".list_products") && u.searchParams.get("search") === sku;
            }).catch(() => null);
            await search.fill(sku);
          }, async () => {
            if (!(await server)?.ok()) return false;
            await products.filter({ hasText: sku }).waitFor();
            await page.waitForFunction(expected => {
              const rows = document.querySelectorAll('[data-test="product"]');
              return rows.length === 1 && rows[0].textContent.includes(expected);
            }, sku);
            return true;
          });
          if (!ok) throw new Error("A fixture search did not visibly complete.");
        }
        sessions.push(capture.snapshot());
      } finally {
        await context.close();
      }
    }
    writeFileSync(OUTPUT, JSON.stringify({ mode: "smoke_only", sessions }, null, 2) + "\n", { mode: 0o600, flag: "wx" });
    console.log("PASS dedicated read timing smoke: three isolated browser contexts, six visible searches, no business writes");
  } finally {
    await browser.close();
  }
}

run().catch(() => {
  // Credentials, page text and private request data must not enter CI logs.
  console.error("Dedicated fixture search timing smoke failed.");
  process.exitCode = 1;
});
