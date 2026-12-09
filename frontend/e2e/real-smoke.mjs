// Browser smoke against the REAL backend: a live fixture site behind the HTTPS gateway.
// Not a mock. Run inside the erpnext-smoke CI job after runtime/verify-receiving.
// Env: SITE (fixture-ci-a.smartstock.localhost), PORT (gateway port), SMOKE_USER, PASSWORD_FILE,
//      CHROME, SHOTS (SMOKE_USER optional). Synthetic fixture data only; the receipt posts to a disposable site.
import { chromium } from "playwright-core";
import { readFileSync } from "node:fs";

const SITE = process.env.SITE ?? "fixture-ci-a.smartstock.localhost";
const PORT = process.env.PORT;
const USER = process.env.SMOKE_USER ?? "both-receiver@smartstock.example.com";
const PASSWORD = readFileSync(process.env.PASSWORD_FILE, "utf8").trim();
const SHOTS = process.env.SHOTS ?? "/tmp";
const BASE = `https://${SITE}:${PORT}`;

const browser = await chromium.launch({
  executablePath: process.env.CHROME ?? "/usr/bin/google-chrome",
  args: ["--no-sandbox", "--ignore-certificate-errors", `--host-resolver-rules=MAP ${SITE} 127.0.0.1`],
});
const results = [];
const check = (name, ok) => { results.push([name, ok]); console.log(ok ? "PASS" : "FAIL", name); };

const context = await browser.newContext({ ignoreHTTPSErrors: true, viewport: { width: 900, height: 1100 } });
const page = await context.newPage();

// Real sign-in through the app's own form on /smartstock, the same path a user takes.
await page.goto(`${BASE}/smartstock`);
await page.waitForSelector('[data-test="signin"]', { timeout: 30000 });
check("app boots against the real backend", true);
await page.fill('[data-test="usr"]', USER);
await page.fill('[data-test="pwd"]', PASSWORD);
await page.click('[data-test="signin-submit"]');

// Nav and the receiving form only render for a signed-in user; use them as the sign-in proof.
try {
  await page.waitForSelector('[data-test="nav-receiving"]', { timeout: 45000 });
} catch (error) {
  console.log("sign-in state dump: url=", page.url());
  console.log((await page.locator("body").innerText()).slice(0, 400));
  await shot("real-signin-failed");
  check("real sign-in through the login form", false);
  throw error;
}
check("real sign-in through the login form", true);
await page.waitForFunction(() => document.querySelectorAll('[data-test="product"] option').length >= 2, null, { timeout: 15000 }).catch(() => {});
const optionCount = await page.locator('[data-test="product"] option').count();
check("real products are listed", optionCount >= 2);

// One real receipt through the UI: qty 3 on the first A-01 shelf offered.
await page.selectOption('[data-test="product"]', { index: 1 });
await page.fill('[data-test="shelf-search"]', "A-01");
const shelfCount = await page.getByRole("radio").count();
check("a real shelf matches the search", shelfCount >= 1);
await page.getByRole("radio").nth(0).check();
await page.fill('[data-test="quantity"]', "3");
await page.click('[data-test="review"]');
await page.click('[data-test="confirm"]');
await page.waitForSelector('[data-test="done"]', { timeout: 30000 });
const done = await page.locator('[data-test="done"]').innerText();
check("the real receipt confirms with a non-mock reference", !/MOCK/.test(done));
await shot("real-receipt-done");

await page.reload();
await page.waitForSelector('[data-test="balance"]', { timeout: 30000 });
check("balances render from the real backend", (await page.locator('[data-test="balance"]').count()) >= 1);
const movements = await page.locator('[data-test="movement"]').count();
check("reload shows the real posting history", movements >= 1);
await shot("real-balances-after-reload");

// Warehouse screen against the real backend: shelf-first rows with live totals.
await page.click('[data-test="nav-warehouse"]');
await page.waitForSelector('[data-test="warehouse-shelf"]', { timeout: 30000 });
const warehouseTotal = Number(await page.locator('[data-test="warehouse-total-on-hand"]').innerText());
check("real warehouse totals render from the backend", warehouseTotal >= 3);
const shelfRows = await page.locator('[data-test="warehouse-shelf"]').allInnerTexts();
check("real warehouse lists shelves by code", shelfRows.some((row) => row.includes("A-01")) && shelfRows.some((row) => row.includes("B-03")));
const shelfOnHand = (await page.locator('[data-test="warehouse-shelf-on-hand"]').allInnerTexts()).map(Number);
check("real shelf shows the received quantity", shelfOnHand.some((qty) => qty >= 3));
await shot("real-warehouse");
await page.fill('[data-test="warehouse-search"]', "B-03");
await page.waitForFunction(() => document.querySelectorAll('[data-test="warehouse-shelf"]').length === 1, null, { timeout: 15000 });
check("real warehouse search narrows to one shelf", (await page.locator('[data-test="warehouse-shelf"]').count()) === 1);
await page.click('[data-test="nav-receiving"]');

async function shot(name) { await page.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: true }); }

// Catalog flow as the fixture administrator: supplier, draft order, receive onto a shelf, return.
{
  const adminCtx = await browser.newContext({ ignoreHTTPSErrors: true, viewport: { width: 900, height: 1100 } });
  const admin = await adminCtx.newPage();
  const stage = async (name) => { try { await admin.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: true }); } catch {} };
  try {
    await admin.goto(`${BASE}/smartstock`);
    await admin.waitForSelector('[data-test="signin"]', { timeout: 30000 });
    await admin.fill('[data-test="usr"]', process.env.SMOKE_ADMIN ?? "administrator@smartstock.example.com");
    await admin.fill('[data-test="pwd"]', PASSWORD);
    await admin.click('[data-test="signin-submit"]');
    await admin.waitForSelector('[data-test="nav-catalog"]', { timeout: 45000 });
    await admin.click('[data-test="nav-catalog"]');
    await admin.waitForSelector('[data-test="supplier-name"]', { timeout: 30000 });
    await admin.fill('[data-test="supplier-name"]', "Smoke Supplier");
    await admin.click('[data-test="supplier-add"]');
    await admin.waitForSelector('[data-test="supplier"]', { timeout: 30000 });
    check("real: a supplier is added", true);
    await admin.selectOption('[data-test="order-supplier"]', { label: "Smoke Supplier" });
    await admin.selectOption('[data-test="order-product"]', { index: 1 });
    await admin.fill('[data-test="order-qty"]', "4");
    await admin.click('[data-test="order-add"]');
    await admin.waitForSelector('[data-test="supplier-order"]', { timeout: 30000 });
    check("real: a draft supplier order is created", true);
    const order = admin.locator('[data-test="supplier-order"]').last();
    await order.locator('[data-test="order-shelf"]').selectOption({ index: 1 });
    await order.locator('[data-test="order-receive"]').click();
    await order.locator('[data-test="order-return"]').waitFor({ timeout: 45000 });
    check("real: the order is received onto a shelf (invoice and return controls appear)", true);
    await order.locator('[data-test="order-return"]').click();
    await admin.waitForFunction(() => [...document.querySelectorAll('[data-test="supplier-order"]')].pop()?.textContent?.includes("returned"), null, { timeout: 45000 });
    check("real: the received order is returned", true);
    await stage("real-catalog-supplier-returned");
  } catch (error) {
    console.log("catalog flow failed:", String(error).slice(0, 300));
    console.log((await admin.locator("body").innerText()).slice(0, 600));
    await stage("real-catalog-failed");
    check("real: catalog supplier flow", false);
  }
}

await browser.close();
const failed = results.filter(([, ok]) => !ok);
console.log(`${results.length - failed.length}/${results.length} real-backend checks passed`);
if (failed.length) process.exit(1);
