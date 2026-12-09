// Browser smoke against the REAL backend: a live fixture site behind the HTTPS gateway.
// Not a mock. Run inside the erpnext-smoke CI job after runtime/verify-receiving.
// Env: SITE (fixture-ci-a.smartstock.localhost), PORT (gateway port), USER, PASSWORD_FILE,
//      CHROME, SHOTS. Synthetic fixture data only; the receipt posts to a disposable site.
import { chromium } from "playwright-core";
import { readFileSync } from "node:fs";

const SITE = process.env.SITE ?? "fixture-ci-a.smartstock.localhost";
const PORT = process.env.PORT;
const USER = process.env.USER ?? "both-receiver@smartstock.example.com";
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

// Real sign-in through the Frappe login form, the same path a user takes.
await page.goto(`${BASE}/login`);
await page.fill("#login_email", USER);
await page.fill("#login_password", PASSWORD);
await page.click('button[type="submit"]');
await page.waitForLoadState("domcontentloaded");
await page.waitForTimeout(3000);

await page.goto(`${BASE}/smartstock`);
await page.waitForSelector("h2", { timeout: 30000 });
check("app boots against the real backend", true);
await shot("real-login");

// Balances only render for a signed-in user; use them as the sign-in proof.
try {
  await page.waitForSelector('[data-test="balance"]', { timeout: 45000 });
} catch (error) {
  console.log("sign-in state dump: url=", page.url());
  console.log((await page.locator("body").innerText()).slice(0, 400));
  await shot("real-signin-failed");
  check("real sign-in through the login form", false);
  throw error;
}
check("real sign-in through the login form", true);
check("balances render from the real backend", true);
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
const movements = await page.locator('[data-test="movement"]').count();
check("reload shows the real posting history", movements >= 1);
await shot("real-balances-after-reload");

async function shot(name) { await page.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: true }); }

await browser.close();
const failed = results.filter(([, ok]) => !ok);
console.log(`${results.length - failed.length}/${results.length} real-backend checks passed`);
if (failed.length) process.exit(1);
