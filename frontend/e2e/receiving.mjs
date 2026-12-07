// Browser acceptance run against the Vite dev server and the mock API. Not an ERPNext test.
// Usage: npm run mock & npm run dev & node e2e/receiving.mjs   (CHROME=/path/to/chrome, SHOTS=dir)
import { chromium } from "playwright-core";
import assert from "node:assert/strict";

const BASE = process.env.BASE ?? "http://127.0.0.1:5173/smartstock/";
const SHOTS = process.env.SHOTS ?? "/downloads";
const scenario = (body) => fetch("http://127.0.0.1:8787/mock/scenario", { method: "POST", body: JSON.stringify(body) }).then((r) => r.json());

const browser = await chromium.launch({ executablePath: process.env.CHROME ?? "/usr/bin/google-chrome", args: ["--no-sandbox"] });
const results = [];
const check = (name, ok) => { results.push([name, ok]); console.log(ok ? "PASS" : "FAIL", name); };

async function open(user, locale = "en", reset = true) {
  if (reset) await scenario({ reset: true });
  await scenario({ user });
  const context = await browser.newContext({ viewport: { width: 900, height: 1100 }, locale });
  const page = await context.newPage();
  await page.goto(BASE);
  await page.waitForSelector("h2");
  return page;
}
const shot = (page, name) => page.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: true });

async function receive(page, shelfSearch, shelfText, qty) {
  await page.fill('[data-test="shelf-search"]', shelfSearch);
  await page.getByRole("radio").nth(shelfText).check();
  await page.fill('[data-test="quantity"]', qty);
  await page.click('[data-test="review"]');
  await page.click('[data-test="confirm"]');
  await page.waitForSelector('[data-test="done"]');
}

// 1. Two receipts, then reload shows both postings and total 15.
{
  const page = await open("single");
  await page.selectOption('[data-test="product"]', { index: 1 });
  await receive(page, "A-01", 0, "10");
  await page.click('[data-test="again"]');
  await page.selectOption('[data-test="product"]', { index: 1 });
  await receive(page, "B-03", 0, "5");
  await shot(page, "erp-receipt-done");
  await page.reload();
  await page.waitForSelector('[data-test="balance"]');
  check("reload shows total 15", (await page.locator('[data-test="total"]').innerText()) === "15");
  check("reload shows two postings", (await page.locator('[data-test="movement"]').count()) === 2);
  await shot(page, "erp-balances-after-reload");
  // Single warehouse user is offered only its own A-01.
  await page.fill('[data-test="shelf-search"]', "A-01");
  check("single-warehouse user sees one A-01", (await page.getByRole("radio").count()) === 1);
  check("no shelf in the restricted warehouse", !(await page.content()).includes("South Receiving"));
}

// 2. Both warehouses: search A-01, pick the second warehouse by name.
{
  const page = await open("both");
  await page.selectOption('[data-test="product"]', { index: 1 });
  await page.fill('[data-test="shelf-search"]', "A-01");
  check("both-warehouse user sees two A-01 with warehouse names",
    (await page.getByRole("radio").count()) === 2 && (await page.content()).includes("South Receiving"));
  await shot(page, "erp-shelf-search");
  await receive(page, "South", 0, "7");
  const body = await page.locator('[data-test="done"]').innerText();
  check("receipt shown with reference", /MOCK-SLE-0001/.test(body));
  await page.reload();
  await page.waitForSelector('[data-test="balance"]');
  const rows = await page.locator('[data-test="balance"] tbody tr').allInnerTexts();
  check("only the chosen shelf was posted", rows.length === 1 && /South Receiving\s+A-01\s+7/.test(rows[0]));
}

// 3. Uncertain submission: response dropped, reload, retry with the same reference.
{
  const page = await open("both");
  await page.selectOption('[data-test="product"]', { index: 1 });
  await page.fill('[data-test="shelf-search"]', "B-03");
  await page.getByRole("radio").first().check();
  await page.fill('[data-test="quantity"]', "4");
  await page.click('[data-test="review"]');
  await scenario({ dropNext: true });
  await page.click('[data-test="confirm"]');
  await page.waitForSelector('[data-test="error"]');
  check("network error says it may have posted", /may or may not/.test(await page.locator('[data-test="error"]').innerText()));
  await page.reload();
  await page.waitForSelector('[data-test="pending"]');
  await shot(page, "erp-pending-retry");
  // Switch company: the pending notice stays with company A.
  await page.selectOption('[data-test="company"]', { label: "Fixture Company B" });
  await page.waitForFunction(() => !document.querySelector('[data-test="pending"]'));
  check("pending form hidden in company B", (await page.locator('[data-test="pending"]').count()) === 0);
  await page.selectOption('[data-test="company"]', { label: "Fixture Company A" });
  await page.waitForSelector('[data-test="pending"]');
  await page.click('[data-test="retry-pending"]');
  await page.waitForSelector('[data-test="done"]');
  check("retry reports it was not posted twice", /already posted/.test(await page.locator('[data-test="done"]').innerText()));
  await page.reload();
  await page.waitForSelector('[data-test="balance"]');
  check("one ledger row and quantity 4 after retry",
    (await page.locator('[data-test="movement"]').count()) === 1 && (await page.locator('[data-test="total"]').innerText()) === "4");
}

// 4. Viewer is denied.
{
  const page = await open("viewer");
  check("viewer sees the denial and no form", (await page.locator('[data-test="denied"]').count()) === 1 && (await page.locator('[data-test="review"]').count()) === 0);
  await shot(page, "erp-viewer-denied");
}

// 5. Validation, locale and direction.
{
  const page = await open("single", "de");
  check("German by default for a German browser", (await page.locator("html").getAttribute("lang")) === "de");
  await page.click('[data-test="review"]');
  check("field errors are shown and associated", (await page.locator('[aria-invalid="true"]').count()) === 2);
  await page.selectOption('[data-test="locale"]', "ar");
  check("Arabic sets rtl", (await page.locator("html").getAttribute("dir")) === "rtl");
  await shot(page, "erp-arabic-rtl");
  await page.selectOption('[data-test="locale"]', "de");
  await shot(page, "erp-german");
  // Keyboard: reach the review button with Tab only.
  await page.focus('[data-test="quantity"]');
  await page.keyboard.press("Tab");
  check("keyboard reaches the review button", await page.evaluate(() => document.activeElement?.getAttribute("data-test") === "review"));
}

await browser.close();
const failed = results.filter(([, ok]) => !ok);
console.log(`${results.length - failed.length}/${results.length} checks passed`);
process.exit(failed.length ? 1 : 0);
