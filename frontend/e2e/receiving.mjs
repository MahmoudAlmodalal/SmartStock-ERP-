// Browser acceptance run against the Vite dev server and the mock API. Not an ERPNext test.
// Usage: npm run mock & npm run dev & node e2e/receiving.mjs   (CHROME=/path/to/chrome, SHOTS=dir)
import { chromium } from "playwright-core";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { countReply, fixturePostReply, isCountPost, isFixturePost, fixtureReceivingSupervisor, checkSupervisorReceiptHandoff } from "./count-recovery.mjs";
import { createLatencySession } from "./pilot-latency-capture.mjs";

const BASE = process.env.BASE ?? "http://127.0.0.1:5173/smartstock/";
const SHOTS = process.env.SHOTS ?? "/downloads";
const mockBase = process.env.SMARTSTOCK_API ?? "http://127.0.0.1:8787";
const scenario = (body) => fetch(`${mockBase}/mock/scenario`, { method: "POST", body: JSON.stringify(body) }).then((r) => r.json());

const browser = await chromium.launch({ executablePath: process.env.CHROME ?? "/usr/bin/google-chrome", args: ["--no-sandbox"] });
const results = [];
const check = (name, ok) => { results.push([name, ok]); console.log(ok ? "PASS" : "FAIL", name); };

async function open(user, locale = "en", reset = true, beforeNavigation) {
  if (reset) {
    // A fixture reset invalidates every previous session. Close old tabs
    // before changing identity so their background reads cannot overlap
    // the new scenario. Multi-user tests explicitly keep reset=false.
    await Promise.all(browser.contexts().map(context => context.close()));
    await scenario({ reset: true });
  }
  await scenario({ user });
  const context = await browser.newContext({ viewport: { width: 900, height: 1100 }, locale });
  const page = await context.newPage();
  page.on("pageerror",e=>console.error(e.message));
  if (beforeNavigation) await beforeNavigation(page);
  await page.goto(BASE);
  await page.waitForSelector('[data-test="dashboard"]');
  if (["single", "both"].includes(user)) await page.click('[data-test="nav-receiving"]');
  return page;
}
async function checkPrintLocales(page, button, titles) {
  for (const locale of ["ar", "de", "en"]) {
    await page.selectOption('[data-test="locale"]', locale);
    const card = button.locator('xpath=ancestor::li[@data-test="order"]');
    if (await card.count()) await card.locator('[data-test="order-documents"]').click();
    const [printout] = await Promise.all([page.context().waitForEvent("page"), button.click()]);
    const title = await printout.locator("h1").innerText();
    check(`${locale} print opens ${titles[locale]} in the correct direction`,
      title === titles[locale] && (await printout.locator("html").getAttribute("lang")) === locale &&
      (await printout.locator("html").getAttribute("dir")) === (locale === "ar" ? "rtl" : "ltr"));
    await printout.close();
  }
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

// A direct Receiving load gets a balance failure but valid products and assigned shelves.
{
  await scenario({ reset: true, user: "single" });
  const ctx = await browser.newContext({ viewport: { width: 900, height: 1100 }, locale: "en" });
  const page = await ctx.newPage();
  const stockRead = url => url.pathname.endsWith(".list_balances");
  let balanceAttempts = 0, receiptWrites = 0;
  await page.route(stockRead, async route => {
    assert.equal(route.request().method(), "GET");
    balanceAttempts++;
    if (balanceAttempts === 1) return route.fulfill({ status: 503, json: {
      error: { code: "server", message: "Temporary fixture balance read interruption" },
    } });
    return route.continue();
  });
  page.on("request", request => { if (isFixturePost(request, "post_receipt")) receiptWrites++; });
  try {
    await page.goto(BASE + "#/a0000000-0000-4000-8000-000000000001/receiving");
    const retry = page.locator('[data-test="stock-read-retry"]');
    await retry.waitFor();
    const product = page.locator('[data-test="product"]');
    const sku = "a0000000-0000-4000-8002-000000000001";
    await product.locator(`option[value="${sku}"]`).waitFor({ state: "attached" });
    await product.selectOption(sku);
    await page.fill('[data-test="shelf-search"]', "A-01");
    await page.getByRole("radio").check();
    await page.fill('[data-test="quantity"]', "2");
    const notice = page.locator('[data-test="receiving-balance-error"]');
    const editable = await page.locator('[data-test="review"]').isEnabled() &&
      await page.locator('[data-test="balance"]').count() === 0;
    check("receipt balance outage labels the missing balances without marking the receipt draft as failed",
      await notice.getAttribute("role") === "alert" && await notice.getByRole("button", { name: "Retry", exact: true }).isVisible() &&
      (await notice.innerText()).includes("Your receipt entries are unchanged.") &&
      await page.getByText("Could not load this section.", { exact: true }).count() === 0);
    const retryReads = [];
    const record = request => {
      const name = new URL(request.url()).pathname.split(".").at(-1);
      if (["list_balances", "list_products", "list_locations", "list_movements"].includes(name)) {
        retryReads.push([request.method(), name]);
      }
    };
    page.on("request", record);
    try {
      await Promise.all([
        page.waitForResponse(response => stockRead(new URL(response.url())) && response.request().method() === "GET" && response.ok()),
        retry.click(),
      ]);
      await retry.waitFor({ state: "detached" });
      await page.locator('[data-test="stock-updating"]').waitFor({ state: "detached" });
    } finally {
      page.off("request", record);
    }
    check("Receiving retries only stock balances, not verified products, shelves or movements",
      JSON.stringify(retryReads) === JSON.stringify([["GET", "list_balances"]]));

    check("a balance read outage keeps verified receiving selectors and the entered draft unchanged",
      editable && balanceAttempts === 2 && receiptWrites === 0 && await notice.count() === 0 &&
      await product.inputValue() === sku && await page.locator('[data-test="quantity"]').inputValue() === "2" &&
      await page.getByRole("radio").isChecked() && await page.locator('[data-test="review"]').isEnabled());
  } finally { await ctx.close(); }
}

// The receiving scanner selects the barcode's exact active product, never posts it.
{
  const page = await open("single");
  const search = page.locator('[data-test="receiving-sku-search"]');
  const product = page.locator('[data-test="product"]');
  const expected = "a0000000-0000-4000-8002-000000000001";
  let writes = 0;
  page.on("request", request => { if (request.method() === "POST" && new URL(request.url()).pathname.endsWith(".post_receipt")) writes++; });
  await product.locator(`option[value="${expected}"]`).waitFor({ state: "attached" });
  await product.selectOption("");
  assert.equal(await product.inputValue(), "");
  await page.fill('[data-test="quantity"]', "7");
  await search.fill("000918273645");
  await search.press("Enter");
  await page.waitForFunction(id => document.querySelector('[data-test="product"]').value === id, expected);
  check("receiving selects an exact scanned barcode without posting or carrying an old quantity",
    await page.locator('[data-test="quantity"]').inputValue() === "" &&
    writes === 0 && await page.locator('[data-test="done"]').count() === 0);
  const unmatched = "009999999999";
  const read = url => url.pathname.endsWith(".list_products") && url.searchParams.get("search") === unmatched;
  let unblock;
  const gate = new Promise(resolve => { unblock = resolve; });
  const hold = async route => { await gate; await route.continue(); };
  await page.route(read, hold);
  try {
    await page.fill('[data-test="quantity"]', "3");
    const requested = page.waitForRequest(request => read(new URL(request.url())));
    await search.fill(unmatched);
    await search.press("Enter");
    await requested;
    const during = await page.locator('[data-test="review"]').isDisabled();
    unblock();
    await page.locator('[data-test="receiving-barcode-unmatched"]').waitFor();
    check("an unknown receiving scan blocks review while checking and clears the previous SKU and quantity",
      during && await product.inputValue() === "" &&
      await page.locator('[data-test="quantity"]').inputValue() === "" && writes === 0);
  } finally {
    unblock();
    await page.unroute(read, hold);
    await page.context().close();
  }
}

// A delayed sole-product refresh must not reselect a SKU the operator cleared.
{
  await scenario({ reset: true });
  await scenario({ user: "single" });
  const context = await browser.newContext({ viewport: { width: 900, height: 1100 }, locale: "en" });
  const page = await context.newPage();
  const sku = "a0000000-0000-4000-8002-000000000001";
  const list = url => url.pathname.endsWith(".list_products") && !url.searchParams.get("search");
  let caught, release, requestDeadline;
  const waiting = new Promise((resolve, reject) => {
    caught = resolve;
    requestDeadline = setTimeout(() => reject(new Error("The receiving refresh did not request products")), 15000);
  });
  const gate = new Promise(resolve => { release = resolve; });
  let intercepted = false, writes = 0;
  page.on("request", request => {
    if (request.method() === "POST" && new URL(request.url()).pathname.endsWith(".post_receipt")) writes++;
  });
  try {
    await page.goto(BASE);
    await page.waitForSelector('[data-test="dashboard"]');
    await page.route(list, async route => {
      if (intercepted) return route.continue();
      intercepted = true;
      const response = await route.fetch();
      const body = await response.json();
      const exact = body.message.products.find(row => row.product_id === sku);
      assert.ok(exact);
      caught();
      await gate;
      await route.fulfill({ response, json: {...body, message: {...body.message,
        products: [{...exact, name: "Refreshed SKU fixture"}], total: 1}} });
    });
    await page.click('[data-test="nav-receiving"]');
    await waiting;
    clearTimeout(requestDeadline);
    const product = page.locator('[data-test="product"]');
    const quantity = page.locator('[data-test="quantity"]');
    const scanner = page.locator('[data-test="receiving-sku-search"]');
    await product.locator('option[value="' + sku + '"]').waitFor({ state: "attached" });
    await product.selectOption("");
    await quantity.fill("7");
    release();
    await product.locator("option").filter({ hasText: "Refreshed SKU fixture" }).waitFor({ state: "attached" });
    const clearAfterRefresh = await product.inputValue() === "" && await quantity.inputValue() === "7";
    await scanner.fill("000918273645");
    await scanner.press("Enter");
    await page.locator('[data-test="receiving-barcode-selected"]').waitFor();
    check("a late sole-SKU refresh leaves the cleared choice alone and scanning resets quantity without posting",
      clearAfterRefresh && await product.inputValue() === sku && await quantity.inputValue() === "" && writes === 0);
  } finally {
    clearTimeout(requestDeadline);
    release();
    await context.close();
  }
}

// A shelf rejected by the server sends the operator back to choose a destination.
{
  const page = await open("single");
  const sku = "a0000000-0000-4000-8002-000000000001";
  await page.locator('[data-test="product"]').selectOption(sku);
  await page.fill('[data-test="shelf-search"]', "A-01");
  await page.getByRole("radio").first().check();
  await page.fill('[data-test="quantity"]', "2");
  await page.click('[data-test="review"]');
  let attempted = 0;
  const staleShelf = url => url.pathname.endsWith(".post_receipt");
  await page.route(staleShelf, route => {
    attempted++;
    return route.fulfill({ status: 404, json: { error: { code: "location_not_found" } } });
  });
  await page.click('[data-test="confirm"]');
  await page.locator('[data-test="review"]').waitFor();
  assert.equal(await page.locator('input[name="shelf"]:checked').count(), 0);
  assert.equal(await page.locator('[data-test="quantity"]').inputValue(), "2");
  await page.click('[data-test="review"]');
  check("a rejected receipt shelf returns to destination selection and never resends automatically",
    attempted === 1 && await page.locator('[data-test="confirm"]').count() === 0 &&
    await page.locator('[data-test="product"]').inputValue() === sku);
  await page.context().close();
}

// An authoritative unit rejection recovers the same off-page SKU without carrying quantity.
{
  await scenario({ reset: true, largeCatalog: true });
  const page = await open("single", "en", false);
  const picker = page.locator('[data-test="product"]');
  await picker.waitFor();
  const exactOption = picker.locator("option").filter({ hasText: /^DEMO-101 ·/ });
  assert.equal(await exactOption.count(), 0);
  await page.fill('[data-test="receiving-sku-search"]', "DEMO-101");
  await exactOption.waitFor({ state: "attached" });
  const id = await exactOption.getAttribute("value");
  assert.ok(id);
  await picker.selectOption(id);
  await page.fill('[data-test="shelf-search"]', "A-01");
  await page.getByRole("radio").first().check();
  await page.fill('[data-test="quantity"]', "2");
  await page.click('[data-test="review"]');
  let posts = 0, lookups = 0;
  const mismatch = url => url.pathname.endsWith(".post_receipt");
  const lookup = url => url.pathname.endsWith(".list_products") && url.searchParams.get("search") === "DEMO-101"
    && url.searchParams.get("exact") === "1";
  await page.route(mismatch, route => {
    posts++;
    return route.fulfill({ status: 409, json: { error: { code: "unit_mismatch" } } });
  });
  await page.route(lookup, async route => {
    lookups++;
    const response = await route.fetch();
    assert.ok(response.ok());
    const payload = await response.json();
    assert.equal(payload.message.products[0]?.product_id, id);
    payload.message.products[0].unit_code = "box";
    await route.fulfill({ response, json: payload });
  });
  await page.click('[data-test="confirm"]');
  await page.locator('[data-test="unit"]').getByText("box", { exact: true }).waitFor();
  assert.equal(await picker.inputValue(), id);
  assert.equal(await page.locator('[data-test="quantity"]').inputValue(), "");
  await page.click('[data-test="review"]');
  check("a changed off-page receiving unit is reloaded exactly once and requires a new quantity before posting",
    posts === 1 && lookups === 1 && await page.locator('[data-test="confirm"]').count() === 0);
  await page.context().close();
}

// Recover the reviewed SKU even when it is outside the receiving picker's first page.
{
  await scenario({ reset: true, largeCatalog: true });
  const page = await open("single", "en", false);
  try {
    const picker = page.locator('[data-test="product"]');
    const sku = "DEMO-101";
    const exactOption = picker.locator("option").filter({ hasText: /^DEMO-101 ·/ });
    await picker.waitFor();
    assert.equal(await exactOption.count(), 0);
    await page.fill('[data-test="receiving-sku-search"]', sku);
    await exactOption.waitFor({ state: "attached" });
    const product = await exactOption.getAttribute("value");
    assert.ok(product);
    await picker.selectOption(product);
    await page.fill('[data-test="shelf-search"]', "A-01");
    await page.getByRole("radio").first().check();
    await page.fill('[data-test="quantity"]', "2");
    await page.click('[data-test="review"]');
    const posts = [];
    page.on("request", request => { if (isFixturePost(request, "post_receipt")) posts.push(request.postDataJSON()); });
    await scenario({ dropNext: true });
    await page.click('[data-test="confirm"]');
    await page.locator('[data-test="error"]').waitFor();
    await page.reload();
    await page.locator('[data-test="pending-receipt-sku"]').waitFor();
    assert.equal(await exactOption.count(), 0);
    assert.equal(await page.locator('[data-test="pending-receipt-sku"]').innerText(), sku);
    await page.locator('[data-test="receipt-check-result"]').click();
    await page.locator('[data-test="view-recorded-receipt"]').click();
    await page.locator('[data-test="done"]').waitFor();
    assert.equal(posts.length, 1);
    check("off-page reviewed SKU survives reload and read-back without appearing in the post payload",
      posts[0].product_id === product && !("reviewed_sku" in posts[0]) &&
      await page.locator('[data-test="receipt-result-sku"]').innerText() === sku &&
      (await scenario({})).receipts === 1);
  } finally {
    await page.context().close();
  }
}

// 1. Two receipts, then reload shows both postings and total 15.
{
  const page = await open("single");
  await page.selectOption('[data-test="product"]', { index: 1 });
  await receive(page, "A-01", 0, "10");
  await page.click('[data-test="again"]');
  await page.selectOption('[data-test="product"]', { index: 1 });
  const [localized] = await Promise.all([
    page.waitForRequest(request => request.method() === "POST" && new URL(request.url()).pathname.endsWith(".post_receipt")),
    receive(page, "B-03", 0, "٥"),
  ]);
  check("normal receiving confirms the same canonical quantity entered with Arabic keypad digits",
    localized.postDataJSON().quantity === "5");
  await shot(page, "erp-receipt-done");
  await page.reload();
  await page.waitForSelector('[data-test="balance"]');
  check("reload shows total 15", (await page.locator('[data-test="total"]').innerText()) === "15");
  check("reload shows two postings", (await page.locator('[data-test="movement"]').count()) === 2);
  await shot(page, "erp-balances-after-reload");
  await page.click('[data-test="nav-stock"]');
  await page.waitForSelector('[data-test="report-download"]');
  await page.fill('[data-test="stock-filter"]', "no-such-shelf");
  await page.getByText("No matching stock").waitFor();
  check("stock filter distinguishes no matches", await page.getByText("No matching stock").isVisible());
  const isStockRead = term => url => url.pathname.endsWith(".list_balances") && url.searchParams.get("search") === term;
  const delayedSearch = isStockRead("RAM");
  const currentSearch = isStockRead("A-01");
  let releaseOld, releaseCurrent;
  const oldReply = new Promise(resolve => { releaseOld = resolve; });
  const currentReply = new Promise(resolve => { releaseCurrent = resolve; });
  const delay = async route => {
    await oldReply;
    await route.fulfill({ status: 503, json: { error: { code: "server", message: "Old mock search failed" } } });
  };
  const holdCurrent = async route => {
    await currentReply;
    await route.continue();
  };
  const searchReads = [];
  const countStockReads = request => {
    const endpoint = new URL(request.url()).pathname.split(".").at(-1);
    if (["list_balances", "list_products", "list_locations", "list_movements"].includes(endpoint)) searchReads.push(endpoint);
  };
  await page.route(delayedSearch, delay);
  await page.route(currentSearch, holdCurrent);
  page.on("request", countStockReads);
  try {
    const started = page.waitForRequest(request => delayedSearch(new URL(request.url())));
    await page.fill('[data-test="stock-filter"]', "RAM");
    await started;
    const obsolete = page.waitForResponse(response => delayedSearch(new URL(response.url())) && response.status() === 503);
    await page.fill('[data-test="stock-filter"]', "A-01");
    releaseOld();
    await obsolete;
    assert.equal(await page.locator('[data-test="balance"]').count(), 0);
    assert.equal(await page.getByText("Could not load this section.", { exact: true }).count(), 0);
    assert.equal(await page.locator('[data-test="stock-updating"]').count(), 1);
    releaseCurrent();
    await page.waitForSelector('[data-test="balance"]');
    check("stock ignores a failed previous search and shows balances only after the current search settles",
      await page.locator('[data-test="stock-updating"]').count() === 0 &&
      await page.locator('[data-test="stock-filter"]').inputValue() === "A-01" &&
      await page.locator('[data-test="balance"]').count() === 1 &&
      await page.getByText("Could not load this section.", { exact: true }).count() === 0);
    check("typing stock searches reads balances without reloads of products, shelves or movements",
      JSON.stringify(searchReads) === JSON.stringify(["list_balances", "list_balances"]));
  } finally {
    page.off("request", countStockReads);
    releaseOld();
    releaseCurrent();
    await page.unroute(delayedSearch, delay);
    await page.unroute(currentSearch, holdCurrent);
  }
  // A failed balance lookup should retry only the same active search, not
  // reload the context or show the previous search's balances.
  const currentBalance = url => url.pathname.endsWith(".list_balances") && url.searchParams.get("search") === "B-03";
  const seen = [];
  const record = request => {
    const url = new URL(request.url());
    const endpoint = url.pathname.split(".").at(-1);
    if (["list_balances", "list_locations", "list_products", "list_movements"].includes(endpoint)) seen.push([request.method(), url.href]);
  };
  let failed = false;
  const interruptOnce = route => {
    if (failed) return route.continue();
    failed = true;
    return route.fulfill({ status: 503, json: { error: { code: "server", message: "Mock balance read interrupted" } } });
  };
  await page.route(currentBalance, interruptOnce);
  page.on("request", record);
  try {
    await page.fill('[data-test="stock-filter"]', "B-03");
    const retry = page.locator('[data-test="stock-read-retry"]');
    await retry.waitFor();
    assert.equal(await page.locator('[data-test="balance"]').count(), 0);
    await Promise.all([page.waitForResponse(response => currentBalance(new URL(response.url())) && response.ok()), retry.click()]);
    await page.locator('[data-test="balance"]').first().waitFor();
    check("retrying a failed warm Stock search rereads the exact balance scope without reloading the workspace",
      seen.length === 2 && seen.every(([method, url]) => method === "GET" && currentBalance(new URL(url))) &&
      seen[0][1] === seen[1][1] && await page.locator('[data-test="stock-filter"]').inputValue() === "B-03");
  } finally {
    page.off("request", record);
    await page.unroute(currentBalance, interruptOnce);
  }
  await page.route(currentBalance, async route => {
    const response = await route.fetch();
    const body = await response.json();
    assert.ok(body.message.balances.length);
    body.message.balances[0].available_quantity = "";
    await route.fulfill({ response, json: body });
  }, { times: 1 });
  await page.locator('[data-test="stock-refresh"]').click();
  const retryBalance = page.locator('[data-test="stock-read-retry"]');
  await retryBalance.waitFor();
  const noFalseZero = await page.locator('[data-test="balance"]').count() === 0;
  await retryBalance.click();
  await page.locator('[data-test="balance"]').first().waitFor();
  check("Stock refuses a blank available quantity instead of showing a false zero",
    noFalseZero && await retryBalance.count() === 0 && await page.locator('[data-test="stock-filter"]').inputValue() === "B-03");
  await page.fill('[data-test="stock-filter"]', "A-01");
  await page.locator('[data-test="balance"]').first().waitFor();
  const [download] = await Promise.all([page.waitForEvent("download"), page.click('[data-test="report-download"]')]);
  const csvPath = await download.path();
  const csvText = (await import("node:fs")).readFileSync(csvPath, "utf8");
  check("the stock report downloads as a CSV with the header and both shelves", download.suggestedFilename() === "stock-report.csv" && csvText.includes("warehouse,shelf,sku,unit,on_hand,reserved,available") && csvText.includes("A-01") && csvText.includes("B-03"));
  const scope = page.locator('[data-test="stock-report-scope"]');
  check("the full Stock CSV is identified as independent of the visible search",
    await scope.isVisible() &&
    await scope.innerText() === "The report includes all shelves you can access, not just the search results." &&
    await page.locator('[data-test="report-download"]').getAttribute("aria-describedby") === await scope.getAttribute("id"));
  await shot(page, "erp-stock-report");
  const stockScan = page.locator('[data-test="stock-filter"]');
  const stockBarcode = "000918273645";
  const scanned = [];
  const recordScan = request => {
    const url = new URL(request.url());
    if (url.pathname.endsWith(".list_balances") && url.searchParams.get("search") === stockBarcode) scanned.push(request.method());
  };
  page.on("request", recordScan);
  try {
    await stockScan.fill(stockBarcode.slice(0, -1));
    await stockScan.press("Enter");
    await page.getByText("No matching stock").waitFor();
    await stockScan.fill(stockBarcode);
    await stockScan.press("Enter");
    await page.locator('[data-test="balance"]').filter({ hasText: "RAM-001" }).waitFor();
    await stockScan.fill("A-01");
    await stockScan.press("Enter");
    await page.locator('[data-test="balance"]').filter({ hasText: "RAM-001" }).waitFor();
    check("Stock accepts the exact scanned barcode with leading zeroes but not its prefix",
      JSON.stringify(scanned) === JSON.stringify(["GET"]));
  } finally {
    page.off("request", recordScan);
  }
  const link = page.locator('a[data-shelf]').filter({ hasText: "A-01" }).first();
  const href = await link.getAttribute("href");
  const linkedShelf = new URLSearchParams(href.split("?")[1]).get("shelf");
  assert.ok(linkedShelf);
  const [exactShelf] = await Promise.all([
    page.waitForResponse(response => {
      const url = new URL(response.url());
      return url.pathname.endsWith(".list_shelf_contents") &&
        url.searchParams.get("location_id") === linkedShelf && response.ok();
    }),
    link.click(),
  ]);
  const exactResult = (await exactShelf.json()).message;
  await page.locator('[data-test="warehouse-shelf-code"]').filter({ hasText: "A-01" }).waitFor();
  check("opening a stock shelf uses its ID and shows only that shelf's quantity",
    exactResult.shelves.length === 1 && exactResult.shelves[0].location_id === linkedShelf &&
    (await page.locator('[data-test="warehouse-total-on-hand"]').innerText()) === "10");
  const warehouseId = new URLSearchParams(href.split("?")[1]).get("warehouse");
  const [expanded] = await Promise.all([
    page.waitForResponse(response => {
      const url = new URL(response.url());
      return url.pathname.endsWith(".list_shelf_contents") && response.ok() &&
        url.searchParams.get("warehouse_id") === warehouseId && !url.searchParams.has("location_id");
    }),
    page.locator('[data-test="warehouse-all-shelves"]').click(),
  ]);
  const expandedShelves = (await expanded.json()).message.shelves;
  assert.equal(expandedShelves.length, 2);
  assert.ok(expandedShelves.every(shelf => shelf.warehouse_id === warehouseId));
  await page.waitForFunction(() => document.querySelectorAll('[data-test="warehouse-shelf"]').length === 2);
  check("the warehouse lists both shelves with the live total",
    (await page.locator('[data-test="warehouse-shelf"]').count()) === 2 &&
    (await page.locator('[data-test="warehouse-total-on-hand"]').innerText()) === "15");
  await page.fill('[data-test="warehouse-search"]', "B-03");
  await page.waitForFunction(() => document.querySelectorAll('[data-test="warehouse-shelf"]').length === 1);
  check("warehouse search narrows to one shelf", (await page.locator('[data-test="warehouse-shelf"]').count()) === 1);
  await shot(page, "erp-warehouse");
  const warehouseScan = page.locator('[data-test="warehouse-search"]');
  const barcode = "000918273645";
  for (const term of [barcode.slice(0, -1), barcode]) {
    const fresh = page.waitForResponse(response => {
      const url = new URL(response.url());
      return url.pathname.endsWith(".list_shelf_contents") && url.searchParams.get("search") === term && response.ok();
    });
    await warehouseScan.fill(term);
    await warehouseScan.press("Enter");
    const stock = (await (await fresh).json()).message;
    if (term !== barcode) {
      await page.locator('[data-test="warehouse-empty"]').waitFor();
      assert.equal(stock.total, 0);
    } else {
      await page.locator('[data-test="warehouse-item"]').first().waitFor();
      check("warehouse scanner matches the full barcode with leading zeroes and not its prefix",
        await warehouseScan.inputValue() === barcode &&
        stock.shelves.flatMap(shelf => shelf.items).every(item => item.sku === "RAM-001") &&
        await page.locator('[data-test="warehouse-total-on-hand"]').innerText() === "15");
    }
  }
  await page.fill('[data-test="warehouse-search"]', "");
  await page.waitForFunction(() => document.querySelectorAll('[data-test="warehouse-shelf"]').length === 2);
  // The previous Stock scope was a filtered search. Receiving must wait for its own unfiltered GET.
  const receivingBalances = url => url.pathname.endsWith(".list_balances") &&
    !url.searchParams.has("search") && url.searchParams.get("page") === "1";
  let releaseReceiving;
  const allowReceiving = new Promise(resolve => { releaseReceiving = resolve; });
  const holdReceiving = async route => { await allowReceiving; await route.continue(); };
  await page.route(receivingBalances, holdReceiving, { times: 1 });
  try {
    const starting = page.waitForRequest(request => receivingBalances(new URL(request.url())));
    await page.click('[data-test="nav-receiving"]');
    assert.equal((await starting).method(), "GET");
    const loading = page.locator('[data-test="stock-updating"]');
    await loading.waitFor();
    const hidden = await page.locator('[data-test="balance"]').count() === 0;
    releaseReceiving();
    await page.locator('[data-test="balance"]').first().waitFor();
    check("Receiving waits for its own stock balances instead of showing the previous Stock search",
      hidden && await loading.count() === 0 && (await page.locator('[data-test="total"]').first().innerText()) === "15");
  } finally {
    releaseReceiving();
    await page.unroute(receivingBalances, holdReceiving);
  }
  // Single warehouse user is offered only its own A-01.
  await page.fill('[data-test="shelf-search"]', "A-01");
  check("single-warehouse user sees one A-01", (await page.getByRole("radio").count()) === 1);
  check("no shelf in the restricted warehouse", !(await page.content()).includes("South Receiving"));

  await page.click('[data-test="nav-warehouse"]');
  await page.locator('[data-test="warehouse-shelf"]').first().waitFor();
  const shelfContents = url => url.pathname.endsWith(".list_shelf_contents");
  const acceptedStock = page.locator('[data-test="warehouse-total-on-hand"]');
  const priorStock = await acceptedStock.innerText();
  await page.route(shelfContents, async route => {
    const response = await route.fetch();
    const { message } = await response.json();
    await route.fulfill({ response, json: { message: { ...message, totals: { ...message.totals, on_hand: "" } } } });
  }, { times: 1 });
  await page.locator('[data-test="warehouse-refresh-stock"]').click();
  const retryStock = page.locator('[data-test="warehouse-retry"]');
  await retryStock.waitFor();
  const hiddenBadStock = await acceptedStock.count() === 0 &&
    await page.locator('[data-test="warehouse-shelf"]').count() === 0;
  await retryStock.click();
  await acceptedStock.waitFor();
  check("warehouse refuses malformed quantities and only displays a fresh verified stock reply",
    hiddenBadStock && await acceptedStock.innerText() === priorStock && await retryStock.count() === 0);
  const modeledPages = [];
  const modelShrinkingPages = async route => {
    const url = new URL(route.request().url());
    assert.equal(route.request().method(), "GET");
    const number = Number(url.searchParams.get("page"));
    modeledPages.push(number);
    if (modeledPages.length !== 1) return route.continue();
    const response = await route.fetch();
    const { message } = await response.json();
    await route.fulfill({ response, json: { message: { ...message, total: message.page_size + 1 } } });
  };
  await page.route(shelfContents, modelShrinkingPages);
  try {
    await page.locator('[data-test="warehouse-refresh-stock"]').click();
    const lower = page.locator('[data-test="warehouse-page-bottom"]');
    const nextPage = lower.getByRole("button", { name: "Next", exact: true });
    await nextPage.waitFor();
    await nextPage.focus();
    await nextPage.press("Enter");
    await page.waitForFunction(() => document.activeElement?.getAttribute("data-test") === "warehouse-results-heading");
    check("warehouse lower pager keeps keyboard focus on refreshed shelf results",
      await lower.count() === 0 && await acceptedStock.innerText() === priorStock &&
      modeledPages.join(",") === "1,2,1");
  } finally {
    await page.unroute(shelfContents, modelShrinkingPages);
  }
  const expiredReply = route => route.fulfill({ status: 401, json: {
    error: { code: "authentication_required", message: "Mock session ended" },
  } });
  await page.route(shelfContents, expiredReply);
  try {
    await page.locator('[data-test="warehouse-refresh-stock"]').click();
    const expired = page.locator('[data-test="expired"]');
    await expired.waitFor();
    check("an expired warehouse refresh offers sign-in without displaying old stock or a retry",
      await expired.locator('a[href="/smartstock"]').isVisible() &&
      await page.locator('[data-test="warehouse-shelf"]').count() === 0 &&
      await page.locator('[data-test="warehouse-retry"]').count() === 0);
  } finally {
    await page.unroute(shelfContents, expiredReply);
  }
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

// An unresolved result is not treated as a cancelled or safe-to-replace receipt.
{
  const page = await open("single");
  await page.selectOption('[data-test="product"]', { index: 1 });
  await page.fill('[data-test="shelf-search"]', "A-01");
  await page.getByRole("radio").first().check();
  await page.fill('[data-test="quantity"]', "2");
  await page.click('[data-test="review"]');
  let posts = 0;
  const isPost = url => url.pathname.endsWith(".post_receipt");
  await page.route(isPost, route => { posts++; return route.abort("failed"); });
  await page.click('[data-test="confirm"]');
  const panel = page.locator('[data-test="pending"]');
  await panel.waitFor();
  const reference = await panel.locator('[data-test="pending-operation-reference"]').innerText();
  assert.match(reference, /^[0-9a-f-]{36}$/);
  await page.locator('[data-test="nav-home"]').click();
  const reminder = page.locator('[data-test="pending-receipt-reminder"]');
  await reminder.getByRole("link", { name: "Open pending receipt" }).click();
  const reopened = panel.locator('[data-test="pending-operation-reference"]');
  await reopened.waitFor();
  check("the workspace reminder opens the same pending receipt without sending a stock write",
    await reopened.innerText() === reference && posts === 1);
  await page.evaluate(() => {
    Object.defineProperty(navigator, "clipboard", {
      configurable: true, value: { writeText: async value => { window.smartstockCopiedFixtureRef = value; } }
    });
  });
  const copy = panel.locator('[data-test="copy-pending-operation-reference"]');
  await copy.click();
  const copyFeedback = panel.locator('[data-test="pending-reference-copy-status"]');
  await copyFeedback.getByText("Operation reference copied.", { exact: true }).waitFor();
  assert.equal(await page.evaluate(() => window.smartstockCopiedFixtureRef), reference);
  await page.evaluate(() => {
    Object.defineProperty(navigator, "clipboard", {
      configurable: true, value: { writeText: async () => { throw new DOMException("Fixture clipboard denied", "NotAllowedError"); } }
    });
  });
  await copy.click();
  await copyFeedback.getByText(/copy it manually/).waitFor();
  check("pending operation reference can be copied or read after clipboard denial without posting",
    await panel.locator('[data-test="pending-operation-reference"]').innerText() === reference && posts === 1);
  const isResult = url => url.pathname.endsWith(".receipt_result");
  let sendResult;
  const resultGate = new Promise(resolve => { sendResult = resolve; });
  const delayResult = async route => { await resultGate; await route.continue(); };
  await page.route(isResult, delayResult);
  const checkStatus = panel.locator('[data-test="receipt-check-result"]');
  try {
    const checkSent = page.waitForRequest(request => isResult(new URL(request.url())));
    await checkStatus.click();
    await checkSent;
    assert.ok(await checkStatus.isDisabled());
    assert.equal(await panel.locator('[data-test="retry-pending"],[data-test="discard-pending-receipt"]').count(), 0);
    assert.equal(posts, 1);
  } finally {
    sendResult();
  }
  await panel.locator('[data-test="receipt-result-status"]').getByText(/No recorded result yet/).waitFor();
  await page.unroute(isResult, delayResult);
  const handoff = panel.locator('[data-test="pending-operations-handoff"]');
  await handoff.getByText(/Give this operation reference to Operations/).waitFor();
  const copyHandoff = handoff.locator('[data-test="copy-operations-handoff"]');
  await page.evaluate(() => {
    Object.defineProperty(navigator, "clipboard", {
      configurable: true, value: { writeText: async value => { window.copyFixtureHandoff = value; } },
    });
  });
  await copyHandoff.click();
  await handoff.locator('[data-test="pending-handoff-copy-status"]').getByText(/Nothing has been sent to Operations/).waitFor();
  const copiedHandoff = await page.evaluate(() => window.copyFixtureHandoff);
  assert.ok(copiedHandoff.includes(reference));
  assert.match(copiedHandoff, /SKU: RAM-001/);
  assert.match(copiedHandoff, /2 pcs/);
  assert.match(copiedHandoff, /A-01/);
  await page.evaluate(() => {
    let calls = 0;
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: () => {
        if (++calls === 1) return new Promise(resolve => { window.releaseFixtureHandoffCopy = resolve; });
        return Promise.reject(new DOMException("Fixture denied copy", "NotAllowedError"));
      } },
    });
  });
  await copyHandoff.click();
  await page.waitForFunction(() => typeof window.releaseFixtureHandoffCopy === "function");
  await copyHandoff.click();
  const fallback = handoff.locator('[data-test="pending-handoff-text"]');
  await fallback.waitFor();
  await page.evaluate(async () => {
    window.releaseFixtureHandoffCopy();
    await new Promise(resolve => requestAnimationFrame(() => resolve()));
  });
  check("copying Operations handoff details stays local, and a late copy cannot hide the latest manual fallback",
    await fallback.isVisible() && await fallback.textContent() === copiedHandoff && posts === 1);
  check("an unconfirmed receipt preserves its reference and directs to Operations without a stock write",
    posts === 1 && (await scenario({})).receipts === 0 && await panel.isVisible() &&
    await panel.locator('[data-test="pending-operation-reference"]').innerText() === reference &&
    await page.locator('[data-test="review"]').isDisabled() &&
    await panel.locator('[data-test="retry-pending"],[data-test="discard-pending-receipt"],[data-test="view-recorded-receipt"]').count() === 0);
  const savedRoute = await page.evaluate(ref => {
    const key = Object.keys(localStorage).find(key => key.startsWith("smartstock:pending-receipt:"));
    const request = key && JSON.parse(localStorage.getItem(key));
    if (request?.operation_ref !== ref) throw new Error("Expected the saved unresolved receipt");
    return { warehouse: request.warehouse_id, shelf: request.location_id };
  }, reference);
  const isLocationList = url => url.pathname.endsWith(".list_locations");
  const withoutSavedShelf = async route => {
    const response = await route.fetch();
    const payload = await response.json();
    const previous = payload.message.locations.length;
    payload.message.locations = payload.message.locations.filter(row => row.location_id !== savedRoute.shelf);
    if (typeof payload.message.total === "number") payload.message.total -= previous - payload.message.locations.length;
    await route.fulfill({ response, json: payload });
  };
  await page.route(isLocationList, withoutSavedShelf);
  try {
    await page.reload();
    await panel.locator('[data-test="pending-operation-reference"]').waitFor();
    check("reload preserves an unresolved reference and cannot submit or discard it",
      await panel.locator('[data-test="pending-operation-reference"]').innerText() === reference &&
      await page.locator('[data-test="review"]').isDisabled() && posts === 1);
    await checkStatus.click();
    await handoff.waitFor();
    await page.evaluate(() => {
      Object.defineProperty(navigator, "clipboard", {
        configurable: true,
        value: { writeText: () => Promise.reject(new DOMException("Fixture denied copy", "NotAllowedError")) },
      });
    });
    await copyHandoff.click();
    await fallback.waitFor();
    const lines = (await fallback.innerText()).split("\n");
    check("unlisted destination uses the saved warehouse and shelf IDs without guessing or posting",
      lines.includes("Pending operation reference: " + reference) &&
      lines.includes("Warehouse ID: " + savedRoute.warehouse) &&
      lines.includes("Shelf ID: " + savedRoute.shelf) &&
      !lines.some(line => line.startsWith("Shelf:")) && posts === 1);
  } finally {
    await page.unroute(isLocationList, withoutSavedShelf);
  }
  const original = await page.evaluate(() => {
    const key = Object.keys(localStorage).find(key => key.startsWith("smartstock:pending-receipt:"));
    const saved = key && localStorage.getItem(key);
    if (!key || !saved) throw new Error("Missing saved receipt fixture");
    localStorage.setItem(key, "{broken receipt fixture");
    return { key, saved };
  });
  await page.reload();
  const blocked = page.locator('[data-test="pending-slot-blocked"]');
  await blocked.waitFor();
  check("an unreadable saved receipt blocks a new intake without sending a stock request",
    await page.locator('[data-test="review"]').isDisabled() && posts === 1 &&
    await page.locator('[data-test="confirm"]').count() === 0);
  await page.evaluate(({ key, saved }) => localStorage.setItem(key, saved), original);
  await blocked.locator('[data-test="pending-slot-recheck"]').click();
  await panel.locator('[data-test="pending-operation-reference"]').waitFor();
  check("reading the recovered storage slot restores the same pending reference without posting",
    await panel.locator('[data-test="pending-operation-reference"]').innerText() === reference &&
    await blocked.count() === 0 && await page.locator('[data-test="review"]').isDisabled() && posts === 1);
  await page.context().close();
}

// A confirmed receipt can be shown and released locally without another POST.
{
  const page = await open("single");
  await page.selectOption('[data-test="product"]', { index: 1 });
  await page.fill('[data-test="shelf-search"]', "A-01");
  await page.getByRole("radio").first().check();
  await page.fill('[data-test="quantity"]', "2");
  await page.click('[data-test="review"]');
  let posts = 0;
  page.on("request", request => {
    if (request.method() === "POST" && new URL(request.url()).pathname.endsWith(".post_receipt")) posts++;
  });
  await page.route(url => url.pathname.endsWith(".post_receipt"), async route => {
    const response = await route.fetch();
    assert.equal(response.status(), 201);
    const body = await response.json();
    // The stored movement remains unchanged; only the browser acknowledgement identifies a different shelf.
    body.message.location_id = "OTHER-FIXTURE-SHELF";
    await route.fulfill({ response, json: body });
  }, { times: 1 });
  await page.click('[data-test="confirm"]');
  const pending = page.locator('[data-test="pending"]');
  await pending.waitFor();
  check("a mismatched stock receipt acknowledgement keeps the original operation pending",
    posts === 1 && await page.locator('[data-test="done"]').count() === 0
    && await page.locator('[data-test="review"]').isDisabled());
  const [readResult] = await Promise.all([
    page.waitForResponse(response => new URL(response.url()).pathname.endsWith(".receipt_result") && response.ok()),
    pending.locator('[data-test="receipt-check-result"]').click(),
  ]);
  const originalTime = (await readResult.json()).message.receipt.posted_at;
  const view = pending.locator('[data-test="view-recorded-receipt"]');
  await view.waitFor();
  const reviewedSku = await pending.locator('[data-test="pending-receipt-sku"]').innerText();
  const referenceText = await pending.locator('[data-test="receipt-result-status"]').innerText();
  const reference = referenceText.match(/MOCK-SLE-\d+/)?.[0];
  assert.ok(reference);
  assert.equal(posts, 1);
  await page.evaluate(() => {
    const original = Storage.prototype.getItem;
    Storage.prototype.getItem = function (key) {
      if (key.startsWith("smartstock:pending-receipt:")) throw new DOMException("Fixture storage blocked", "SecurityError");
      return original.call(this, key);
    };
    addEventListener("smartstock-restore-storage", () => { Storage.prototype.getItem = original; }, { once: true });
  });
  try {
    await view.click();
    await pending.locator('[data-test="receipt-discard-error"]').waitFor();
    check("opening a recorded receipt keeps the pending UI when the browser cannot access its reference",
      await pending.isVisible() && posts === 1);
  } finally {
    await page.evaluate(() => dispatchEvent(new Event("smartstock-restore-storage")));
  }
  await view.click();
  const done = page.locator('[data-test="done"]');
  await done.locator('[data-test="receipt-read-only"]').waitFor();
  assert.ok((await done.innerText()).includes(reference));
  check("read-only receipt details show the reviewed SKU without sending a new submission",
    !!reviewedSku && await done.locator('[data-test="receipt-result-sku"]').innerText() === reviewedSku && posts === 1);
  const postedAt = done.locator('[data-test="receipt-posting-time"]');
  const expectedTime = await page.evaluate(iso =>
    new Intl.DateTimeFormat("en", { dateStyle: "short", timeStyle: "short", timeZone: "UTC" }).format(new Date(iso)),
  originalTime);
  check("receipt recovery displays the original server timestamp in UTC without posting again",
    await postedAt.getAttribute("datetime") === originalTime &&
    await postedAt.innerText() === expectedTime &&
    (await done.innerText()).includes("Posted (UTC)") && posts === 1);
  assert.equal(await pending.count(), 0);
  await page.reload();
  await page.locator('[data-test="review"]').waitFor();
  await page.locator('[data-test="movement"]').waitFor();
  check("opening the recorded receipt clears only the matched pending reference without another stock write",
    posts === 1 && await pending.count() === 0 && await page.locator('[data-test="movement"]').count() === 1);
  await page.context().close();
}


// A second tab can save a pending reference while the first displays an older result.
{
  const page = await open("single");
  await page.selectOption('[data-test="product"]', { index: 1 });
  await page.fill('[data-test="shelf-search"]', "A-01");
  await page.getByRole("radio").first().check();
  await page.fill('[data-test="quantity"]', "2");
  await page.click('[data-test="review"]');
  let posts = 0;
  page.on("request", request => { if (isFixturePost(request, "post_receipt")) posts++; });
  await scenario({ dropNext: true });
  await page.click('[data-test="confirm"]');
  const pending = page.locator('[data-test="pending"]');
  await pending.locator('[data-test="receipt-check-result"]').click();
  const view = pending.locator('[data-test="view-recorded-receipt"]');
  await view.waitFor();
  const oldReference = await pending.locator('[data-test="pending-operation-reference"]').innerText();
  const other = await page.context().newPage();
  try {
    await other.goto(page.url());
    await other.locator('[data-test="pending-operation-reference"]').waitFor();
    const replacement = await other.evaluate(old => {
      const key = Object.keys(localStorage).find(key => key.startsWith("smartstock:pending-receipt:"));
      const previous = key && JSON.parse(localStorage.getItem(key));
      if (previous?.operation_ref !== old) throw new Error("Expected the old receipt reference in both tabs");
      const next = { ...previous, operation_ref: crypto.randomUUID(), quantity: "3" };
      localStorage.setItem(key, JSON.stringify(next));
      return next.operation_ref;
    }, oldReference);
    await view.click();
    const reference = pending.locator('[data-test="pending-operation-reference"]');
    await page.waitForFunction(expected =>
      document.querySelector('[data-test="pending-operation-reference"]')?.textContent === expected, replacement);
    assert.equal(await view.count(), 0);
    assert.equal(await page.locator('[data-test="done"]').count(), 0);
    assert.ok(await page.locator('[data-test="review"]').isDisabled());
    await page.reload();
    await pending.locator('[data-test="pending-operation-reference"]').waitFor();
    check("opening an earlier recorded receipt preserves another tab's newer pending reference without a stock write",
      await reference.innerText() === replacement &&
      await page.locator('[data-test="review"]').isDisabled() && posts === 1);
    const latest = await other.evaluate(old => {
      const key = Object.keys(localStorage).find(key => key.startsWith("smartstock:pending-receipt:"));
      const previous = key && JSON.parse(localStorage.getItem(key));
      if (previous?.operation_ref !== old) throw new Error("Missing the pending receipt fixture");
      const next = { ...previous, operation_ref: crypto.randomUUID(), quantity: "4" };
      localStorage.setItem(key, JSON.stringify(next));
      return next.operation_ref;
    }, replacement);
    await pending.locator('[data-test="receipt-check-result"]').click();
    await pending.locator('[data-test="pending-check-notice"]').getByText(/a newer receipt reference/).waitFor();
    check("checking from a stale tab adopts the newer pending receipt without a stock write",
      await reference.innerText() === latest && posts === 1 &&
      await page.locator('[data-test="review"]').isDisabled());
  } finally {
    await page.context().close();
  }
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
  const review = page.locator('[data-test="review"]');
  check("a pending stock receipt blocks starting another receipt",
    await review.isDisabled() && await page.locator('[data-test="receipt-check-result"]').isEnabled());
  await page.evaluate(() => document.querySelector('[data-test="review"]').form.dispatchEvent(new Event("submit", { cancelable: true })));
  check("submitting the pending receipt form cannot open a fresh review",
    (await page.locator('[data-test="confirm"]').count()) === 0);
  await page.reload();
  await page.waitForSelector('[data-test="pending"]');
  check("reloading keeps the new receipt blocked until the saved reference is resolved", await review.isDisabled());
  const panel = page.locator('[data-test="pending"]');
  let pendingWrites = 0;
  const observe = request => { if (request.method() === "POST" && new URL(request.url()).pathname.endsWith(".post_receipt")) pendingWrites++; };
  page.on("request", observe);
  try {
    await panel.locator('[data-test="receipt-check-result"]').click();
    const outcome = panel.locator('[data-test="receipt-result-status"]');
    await outcome.getByText(/Recorded movement: MOCK-SLE/).waitFor();
    check("pending receiving can read its recorded movement without a second submission or discarding its reference",
      pendingWrites === 0 && await panel.isVisible() &&
      await panel.locator('[data-test="view-recorded-receipt"]').isEnabled() &&
      await panel.locator('[data-test="retry-pending"],[data-test="discard-pending-receipt"],[data-test="receipt-check-result"]').count() === 0);
  } finally {
    page.off("request", observe);
  }
  await shot(page, "erp-pending-retry");
  // Switch company: the pending notice stays with company A.
  await page.selectOption('[data-test="company"]', { label: "Fixture Company B" });
  await page.waitForFunction(() => !document.querySelector('[data-test="pending"]'));
  check("pending form hidden in company B", (await page.locator('[data-test="pending"]').count()) === 0);
  await page.selectOption('[data-test="company"]', { label: "Fixture Company A" });
  await page.click('[data-test="nav-receiving"]');
  await page.waitForSelector('[data-test="pending"]');
  page.on("request", observe);
  try {
    await page.click('[data-test="receipt-check-result"]');
    await page.click('[data-test="view-recorded-receipt"]');
    await page.locator('[data-test="receipt-read-only"]').waitFor();
    check("known receipt recovery after company switching reads back the movement without a stock write",
      pendingWrites === 0 && await page.locator('[data-test="pending"]').count() === 0);
  } finally {
    page.off("request", observe);
  }
  await page.reload();
  await page.waitForSelector('[data-test="balance"]');
  check("one ledger row and quantity 4 after read-only recovery",
    (await page.locator('[data-test="movement"]').count()) === 1 && (await page.locator('[data-test="total"]').innerText()) === "4");
}

// A review opened in another tab cannot overwrite the pending receipt or post a second one.
{
  const first = await open("both");
  const second = await first.context().newPage();
  const isReceipt = url => url.pathname.endsWith(".post_receipt");
  let release;
  const held = new Promise(resolve => { release = resolve; });
  let extraWrites = 0;
  second.on("request", request => { if (isFixturePost(request, "post_receipt")) extraWrites++; });
  try {
    await second.goto(BASE);
    await second.click('[data-test="nav-receiving"]');
    for (const [page, quantity] of [[first, "3"], [second, "5"]]) {
      await page.selectOption('[data-test="product"]', { index: 1 });
      await page.fill('[data-test="shelf-search"]', "B-03");
      await page.getByRole("radio").first().check();
      await page.fill('[data-test="quantity"]', quantity);
      await page.click('[data-test="review"]');
    }
    await first.route(isReceipt, async route => { await held; await route.continue(); });
    const started = first.waitForRequest(request => isReceipt(new URL(request.url())));
    await first.click('[data-test="confirm"]');
    const original = (await started).postDataJSON().operation_ref;
    await second.click('[data-test="confirm"]');
    const pending = second.locator('[data-test="pending"]');
    await pending.locator('[data-test="pending-check-notice"]').waitFor();
    check("a stale receiving review cannot replace another tab's saved receipt or submit a second one",
      await pending.locator('[data-test="pending-operation-reference"]').innerText() === original &&
      await second.locator('[data-test="confirm"]').count() === 0 &&
      await second.locator('[data-test="review"]').isDisabled() && extraWrites === 0);
    release();
    await first.locator('[data-test="done"]').waitFor();
    await second.click('[data-test="receipt-check-result"]');
    await second.click('[data-test="view-recorded-receipt"]');
    await second.waitForSelector('[data-test="receipt-read-only"]');
    await second.waitForFunction(() => document.querySelector('[data-test="total"]')?.textContent === "3" &&
      document.querySelectorAll('[data-test="movement"]').length === 1);
    check("the stale tab can read back the first receipt with one movement and no new stock write",
      extraWrites === 0 && (await scenario({})).receipts === 1);
  } finally {
    release();
    await first.context().close();
  }
}

// The stock receipt remains safe when the browser cannot write or clean up the retry reference.
{
  const page = await open("both");
  const isReceipt = url => url.pathname.endsWith(".post_receipt");
  let postCount = 0;
  page.on("request", request => { if (isReceipt(new URL(request.url()))) postCount++; });
  await page.selectOption('[data-test="product"]', { index: 1 });
  await page.fill('[data-test="shelf-search"]', "B-03");
  await page.getByRole("radio").first().check();
  await page.fill('[data-test="quantity"]', "4");
  await page.click('[data-test="review"]');
  await page.evaluate(() => {
    const set = Storage.prototype.setItem;
    window.restoreReceiptSet = () => { Storage.prototype.setItem = set; };
    Storage.prototype.setItem = function (key, value) {
      if (key.startsWith("smartstock:pending-receipt:")) throw new DOMException("No space", "QuotaExceededError");
      return set.call(this, key, value);
    };
  });
  await page.click('[data-test="confirm"]');
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  check("a failed retry-reference save explains that no stock receipt was sent",
    postCount === 0 && await page.locator('[data-test="receipt-storage-error"]').isVisible());

  await page.evaluate(() => {
    window.restoreReceiptSet();
    const remove = Storage.prototype.removeItem;
    Storage.prototype.removeItem = function (key) {
      if (key.startsWith("smartstock:pending-receipt:")) throw new DOMException("Unavailable", "SecurityError");
      return remove.call(this, key);
    };
  });
  const [response] = await Promise.all([
    page.waitForResponse(reply => isReceipt(new URL(reply.url()))), page.click('[data-test="confirm"]'),
  ]);
  await response.finished();
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  check("a confirmed receipt still shows success when the browser cannot remove the saved reference",
    response.status() === 201 && await page.locator('[data-test="done"]').isVisible());
  await page.reload();
  await page.waitForSelector('[data-test="pending"]');
  await page.click('[data-test="receipt-check-result"]');
  await page.click('[data-test="view-recorded-receipt"]');
  await page.waitForSelector('[data-test="receipt-read-only"]');
  check("opening the retained reference after reload leaves a single posting",
    (await page.locator('[data-test="movement"]').count()) === 1 &&
    (await page.locator('[data-test="total"]').innerText()) === "4");
  await page.context().close();
}

// 4. Viewer is denied.
// 4. Viewer lands on a permitted dashboard.
{
  const page = await open("viewer");
  check("viewer sees Home without a denial or receiving form", (await page.locator('[data-test="denied"]').count()) === 0 && (await page.locator('[data-test="review"]').count()) === 0);
  await shot(page, "erp-viewer-home");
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

// 6. Shell: company in the route, navigation, theme, two tabs, expired session, sign-out.
{
  const page = await open("both");
  await page.waitForSelector('[data-test="nav-stock"]');
  check("route carries the company and view", /#\/[0-9a-f-]{36}\/receiving$/.test(page.url()));
  await page.click('[data-test="nav-stock"]');
  await page.waitForTimeout(300);
  check("stock view hides the receiving form", (await page.locator('[data-test="review"]').count()) === 0 && /\/stock$/.test(page.url()));
  await page.selectOption('[data-test="theme"]', "dark");
  check("dark theme sets the class", await page.evaluate(() => document.documentElement.classList.contains("dark")));
  await page.setViewportSize({ width: 820, height: 1100 });
  await shot(page, "erp-shell-dark-tablet");
  await page.reload();
  check("theme survives reload", await page.evaluate(() => document.documentElement.classList.contains("dark")));
  // Second tab on the other company keeps its own route.
  const url = page.url();
  const other = await page.context().newPage();
  await other.goto(url.replace(/#.*/, ""));
  await other.waitForSelector('[data-test="company"]');
  const ids = await other.locator('[data-test="company"] option').evaluateAll((o) => o.map((x) => x.value));
  await other.selectOption('[data-test="company"]', ids[1]);
  await other.waitForTimeout(300);
  check("second tab switches company on its own", other.url().includes(ids[1]) && page.url().includes(ids[0]));
  await page.keyboard.press("Tab");
  // Expired session blocks submission.
  const p2 = await open("single");
  await p2.selectOption('[data-test="product"]', { index: 1 });
  await p2.fill('[data-test="shelf-search"]', "A-01");
  await p2.getByRole("radio").nth(0).check();
  await p2.fill('[data-test="quantity"]', "3");
  await p2.click('[data-test="review"]');
  await scenario({ expired: true });
  await p2.click('[data-test="confirm"]');
  await p2.waitForSelector('[data-test="expired"]');
  check("expired session shows the banner and blocks confirm", await p2.locator('[data-test="confirm"]').isDisabled());
  check("expired session posted nothing", (await scenario({})).receipts === 0);
  await shot(p2, "erp-session-expired");
  await scenario({ expired: false });
  // Sign-out calls logout and leaves the app.
  const p3 = await open("single");
  const logout = p3.waitForRequest((r) => r.url().endsWith("/api/method/logout"));
  await p3.click('[data-test="sign-out"]');
  check("sign-out posts to logout", (await logout).method() === "POST");
  await scenario({ expired: false });
}

// A late context response must never replace the company selected most recently.
{
  const page = await open("both");
  const select = page.locator('[data-test="company"]');
  const [companyA, companyB] = await select.locator("option").evaluateAll(options => options.map(option => option.value));
  const isCompanyB = url => url.pathname.endsWith(".context") && url.searchParams.get("company_id") === companyB;
  let release;
  const held = new Promise(resolve => { release = resolve; });
  await page.route(isCompanyB, async route => {
    await held;
    await route.continue();
  });
  const requested = page.waitForRequest(request => isCompanyB(new URL(request.url())));
  await select.selectOption(companyB);
  await requested;
  check("switching company hides the old receiving form while context is pending",
    (await page.locator('[data-test="product"]').count()) === 0);
  await select.selectOption(companyA);
  await page.click('[data-test="nav-receiving"]');
  await page.waitForSelector('[data-test="product"]');
  const late = page.waitForResponse(response => isCompanyB(new URL(response.url())));
  release();
  await (await late).finished();
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  check("a late company response cannot replace the current receiving permissions",
    (await select.inputValue()) === companyA && page.url().includes(companyA) &&
    (await page.locator('[data-test="product"]').count()) === 1 && (await page.locator('[data-test="denied"]').count()) === 0);
  await page.unroute(isCompanyB);
}

// A report request made in one company must not download after switching to another.
{
  const page = await open("both");
  await page.click('[data-test="nav-stock"]');
  const select = page.locator('[data-test="company"]');
  const [companyA, companyB] = await select.locator("option").evaluateAll(options => options.map(option => option.value));
  const report = company => url => url.pathname.endsWith(".stock_report_csv") && url.searchParams.get("company_id") === company;
  await page.evaluate(() => {
    window.stockDownloads = [];
    const click = HTMLAnchorElement.prototype.click;
    HTMLAnchorElement.prototype.click = function () {
      if (this.download) window.stockDownloads.push(this.download);
      return click.call(this);
    };
  });
  let release;
  const held = new Promise(resolve => { release = resolve; });
  await page.route(report(companyA), async route => {
    await held;
    await route.continue();
  });
  const requested = page.waitForRequest(request => report(companyA)(new URL(request.url())));
  await page.click('[data-test="report-download"]');
  await requested;
  await select.selectOption(companyB);
  await page.click('[data-test="nav-stock"]');
  await page.waitForSelector('[data-test="report-download"]');
  const [newDownload] = await Promise.all([page.waitForEvent("download"), page.click('[data-test="report-download"]')]);
  check("the selected company can download its report without waiting for the previous company",
    newDownload.suggestedFilename() === "stock-report.csv" && new URL(page.url()).hash.includes(companyB));
  const oldReply = page.waitForResponse(response => report(companyA)(new URL(response.url())));
  release();
  await (await oldReply).finished();
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  check("a late stock report does not download in another company", (await page.evaluate(() => window.stockDownloads)).length === 1);
  const reportB = report(companyB);
  await page.route(reportB, route => route.abort("failed"));
  await page.click('[data-test="report-download"]');
  await page.waitForSelector('[data-test="report-error"]');
  await page.unroute(reportB);
  await Promise.all([page.waitForEvent("download"), page.click('[data-test="report-download"]')]);
  check("a failed stock report shows a retryable error that clears on a successful retry",
    (await page.locator('[data-test="report-error"]').count()) === 0);

  const before = await page.evaluate(() => window.stockDownloads.length);
  const incorrectCompany = route => route.fulfill({ status: 200, json: { message: {
    company_id: companyA, filename: "stock-report.csv", rows: 0,
    csv: "warehouse,shelf,sku,unit,on_hand,reserved,available,unavailable,stock_value,currency\n",
  } } });
  await page.route(reportB, incorrectCompany);
  try {
    await page.click('[data-test="report-download"]');
    await page.locator('[data-test="report-error"]').waitFor();
    check("a CSV reply labelled with another company cannot start a Stock download",
      await page.evaluate(() => window.stockDownloads.length) === before &&
      await page.locator('[data-test="report-download"]').isEnabled());
  } finally {
    await page.unroute(reportB, incorrectCompany);
  }

  let resumeOldView;
  const oldViewGate = new Promise(resolve => { resumeOldView = resolve; });
  let reportRequests = 0;
  const waitForOldView = async route => {
    if (++reportRequests === 1) await oldViewGate;
    await route.continue();
  };
  await page.route(reportB, waitForOldView);
  try {
    const oldRequest = page.waitForRequest(request => reportB(new URL(request.url())));
    await page.click('[data-test="report-download"]');
    await oldRequest;
    await page.click('[data-test="nav-home"]');
    await page.locator('[data-view="home"]').waitFor();
    await page.click('[data-test="nav-stock"]');
    const button = page.locator('[data-test="report-download"]');
    await button.waitFor();
    assert.equal(await button.isEnabled(), true);
    await Promise.all([page.waitForEvent("download"), button.click()]);
    const delayed = page.waitForResponse(response => reportB(new URL(response.url())));
    resumeOldView();
    await (await delayed).finished();
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    check("leaving and reopening Stock discards its old report and allows the new download",
      reportRequests === 2 && await page.evaluate(() => window.stockDownloads.length) === before + 1 &&
      await button.isEnabled() && await page.locator('[data-test="report-error"]').count() === 0);
  } finally {
    resumeOldView();
    await page.unroute(reportB, waitForOldView);
  }
  await page.context().close();
}

// An explicit company link wins over the company remembered before sign-in.
{
  await scenario({ reset: true, user: "both", expired: true });
  const fixtureA = "a0000000-0000-4000-8000-000000000001";
  const fixtureB = "a0000000-0000-4000-8000-000000000002";
  const context = await browser.newContext({ viewport: { width: 900, height: 900 }, locale: "en" });
  await context.addInitScript((id) => localStorage.setItem("smartstock:company", id), fixtureB);
  const linked = await context.newPage();
  const entry = new URL(BASE);
  entry.searchParams.set("company", fixtureA);
  await linked.goto(entry.href);
  await linked.waitForSelector('[data-test="signin"]');
  await linked.fill('[data-test="usr"]', "both-receiver@smartstock.example.com");
  await linked.fill('[data-test="pwd"]', "good");
  const companyReply = linked.waitForResponse((response) => {
    const url = new URL(response.url());
    return url.pathname.endsWith(".context") && url.searchParams.get("company_id") === fixtureA && response.ok();
  });
  await linked.click('[data-test="signin-submit"]');
  await companyReply;
  await linked.waitForURL(`**#/${fixtureA}/home`);
  const selector = linked.locator('[data-test="company"]');
  check("a company link survives login and overrides the remembered company",
    (await selector.inputValue()) === fixtureA && (await selector.locator("option").count()) === 2);
  await context.close();
}

// 7. Sign-in, password reset, contrast, keyboard, tablet and Arabic shell.
const contrast = (page, selectors) => page.evaluate((sels) => {
  const parse = (c) => c.match(/[\d.]+/g).map(Number);
  const lum = ([r, g, b]) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }; return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b); };
  const bg = (el) => { for (; el; el = el.parentElement) { const c = parse(getComputedStyle(el).backgroundColor); if (c.length < 4 || c[3] > 0.99) return c.slice(0, 3); } return [255, 255, 255]; };
  return sels.map((sel) => {
    const el = document.querySelector(sel);
    const fg = parse(getComputedStyle(el).color).slice(0, 3);
    const [a, b] = [lum(fg), lum(bg(el))].sort((x, y) => y - x);
    return [sel, (a + 0.05) / (b + 0.05)];
  });
}, selectors);
{
  await scenario({ reset: true });
  await scenario({ expired: true });
  const context = await browser.newContext({ viewport: { width: 900, height: 900 }, locale: "en" });
  const page = await context.newPage();
  page.on("pageerror",e=>console.error(e.message));
  await page.goto(BASE);
  await page.waitForSelector('[data-test="signin"]');
  check("signed-out visitors get the sign-in form", (await page.locator('[data-test="pwd"]').count()) === 1);
  await page.click('[data-test="signin-submit"]');
  check("empty sign-in shows a message", (await page.locator('[data-test="signin-error"]').count()) === 1);
  await page.fill('[data-test="usr"]', "single-receiver@smartstock.example.com");
  await page.fill('[data-test="pwd"]', "wrong");
  await page.click('[data-test="signin-submit"]');
  await page.waitForSelector('[data-test="signin-error"]:has-text("wrong")');
  check("wrong password says so", true);
  await shot(page, "erp-signin-error");
  await page.click('[data-test="forgot"]');
  await page.fill('[data-test="usr"]', "nobody@example.com");
  await page.click('[data-test="signin-submit"]');
  await page.waitForSelector('[data-test="reset-sent"]');
  check("reset gives the same neutral message and sends the request", (await scenario({})).resets.includes("nobody@example.com"));
  await shot(page, "erp-password-reset");
  await page.click('[data-test="back"]');
  await page.fill('[data-test="usr"]', "single-receiver@smartstock.example.com");
  await page.fill('[data-test="pwd"]', "good");
  await page.click('[data-test="signin-submit"]');
  await page.waitForSelector('[data-test="user"]');
  check("correct sign-in reloads into the app", (await page.locator('[data-test="nav-receiving"]').count()) === 1);

  await page.click('[data-test="nav-receiving"]');
  await page.waitForSelector('[data-test="review"]');
  // Contrast in both themes, text vs effective background, WCAG AA 4.5.
  const sels = ['h1', '[data-test="nav-stock"]', '[data-test="user"]', 'h2', '[data-test="review"]'];
  for (const mode of ["light", "dark"]) {
    await page.selectOption('[data-test="theme"]', mode);
    const rows = await contrast(page, sels);
    const low = rows.filter(([, r]) => r < 4.5);
    check(`contrast AA in ${mode} theme` + (low.length ? " " + JSON.stringify(low) : ""), low.length === 0);
  }
  // Keyboard: skip link is first, then reaches Stock nav with Tab only.
  await page.selectOption('[data-test="theme"]', "light");
  await page.reload();
  await page.waitForSelector('[data-test="user"]');
  await page.keyboard.press("Tab");
  check("first Tab stop is the skip link", await page.evaluate(() => document.activeElement?.getAttribute("data-test") === "skip"));
  await page.keyboard.press("Enter");
  check("skip link moves focus to main", await page.evaluate(() => document.activeElement?.id === "main"));
  // Tablet Arabic shell.
  await page.setViewportSize({ width: 820, height: 1100 });
  await page.selectOption('[data-test="locale"]', "ar");
  await page.click('[data-test="nav-stock"]');
  await page.waitForTimeout(300);
  check("Arabic stock view is rtl", (await page.locator("html").getAttribute("dir")) === "rtl");
  await shot(page, "erp-shell-arabic-tablet");
  await page.selectOption('[data-test="locale"]', "de");
  await page.setViewportSize({ width: 1280, height: 800 });
  await shot(page, "erp-shell-german-desktop");
}

// 8. Members and invitations (mock only; the server rules are proven in CI on ERPNext).
{
  const page = await open("owner");
  const getProfile = url => url.pathname.endsWith(".get_company_profile");
  let openingCompany;
  let profileReadWrites = 0;
  const watchProfileWrite = request => { if (isFixturePost(request, "update_company_profile")) profileReadWrites++; };
  page.on("request", watchProfileWrite);
  await page.route(getProfile, route => {
    openingCompany = new URL(route.request().url()).searchParams.get("company_id");
    return route.fulfill({ status: 503, json: { error: { code: "server", message: "Temporary company profile read error." } } });
  }, { times: 1 });
  await page.click('[data-test="nav-members"]');
  await page.waitForSelector('[data-test="member"]');
  const profileRetry = page.locator('[data-test="profile-read-retry"]');
  await profileRetry.waitFor();
  assert.equal(await page.locator('[data-test="profile-save"]').count(), 0);
  const [restored] = await Promise.all([
    page.waitForResponse(response => response.request().method() === "GET" && response.ok() && getProfile(new URL(response.url()))),
    profileRetry.click(),
  ]);
  const { message: profile } = await restored.json();
  await page.locator('[data-test="profile-save"]').waitFor();
  check("a temporary company profile read error keeps editing closed until exact read-only recovery",
    profileReadWrites === 0 && !!openingCompany && profile.company_id === openingCompany &&
      await page.locator('[data-test="profile-order-limit"]').inputValue() === String(profile.max_line_quantity));
  page.off("request", watchProfileWrite);
  check("owner sees four members", (await page.locator('[data-test="member"]').count()) === 4);
  await page.locator('[data-test="member"][data-user^="owner@"] [data-test="toggle-active"]').click();
  await page.waitForSelector('[data-test="members-error"]');
  check("the last owner cannot be deactivated", (await page.locator('[data-test="members-error"]').innerText()).includes("at least one active owner"));
  await shot(page, "erp-members-last-owner");
  const adminRole = page.locator('[data-test="member"][data-user^="administrator@"] [data-test="role"]');
  await adminRole.selectOption("Owner");
  await page.locator('[data-test="member"][data-user^="administrator@"] [data-test="role"]:enabled').waitFor();
  check("a second owner can be granted", (await adminRole.inputValue()) === "Owner");
  const invitee = "new.person@example.com";
  await page.fill('[data-test="invite-email"]', invitee);
  await page.selectOption('[data-test="invite-role"]', "Viewer");
  const listRoute = (url) => url.pathname.endsWith(".list_invitations");
  let releaseList;
  const listing = new Promise(resolve => { releaseList = resolve; });
  await page.route(listRoute, async route => {
    await listing;
    await route.continue();
  });
  const pending = page.locator('[data-test="invitation"]').filter({ hasText: invitee });
  const link = page.locator('[data-test="invite-link"]');
  try {
    await page.click('[data-test="invite-send"]');
    await link.waitFor();
    check("a slow invitation list does not hide the one-time link", (await pending.count()) === 0);
  } finally {
    releaseList();
  }
  await pending.waitFor();
  await page.unroute(listRoute);
  check("invitation link and its pending entry are shown", (await link.count()) === 1 && (await pending.count()) === 1);
  await shot(page, "erp-members-invite");
  await page.reload();
  await pending.waitFor();
  check("reopening members keeps the pending invitation without showing its token again", (await link.count()) === 0);
  await pending.locator('[data-test="revoke"]').click();
  await pending.waitFor({ state: "hidden" });
  check("revoked invitation disappears", (await pending.count()) === 0);
  await page.fill('[data-test="profile-legal-name"]', "Fixture A GmbH");
  await page.fill('[data-test="profile-email"]', "office@example.com");
  await page.fill('[data-test="profile-address"]', "Hauptstr. 1, 10115 Berlin");
  await page.click('[data-test="profile-save"]');
  await page.waitForSelector('[data-test="profile-saved"]');
  await page.fill('[data-test="profile-email"]', "nope");
  await page.click('[data-test="profile-save"]');
  await page.waitForSelector('[data-test="members-error"]');
  check("profile saves and a bad email is refused", true);
  await page.fill('[data-test="profile-email"]', "office@example.com");
  await page.click('[data-test="profile-notify-dispatch"]');
  await page.fill('[data-test="profile-order-limit"]', "٢٫٥");
  assert(await page.locator('[data-test="profile-save"]').isDisabled());
  await page.fill('[data-test="profile-order-limit"]', "٢٥");
  let profileWrites = 0;
  const track = request => { if (isFixturePost(request, "update_company_profile")) profileWrites++; };
  page.on("request", track);
  try {
    const profileReply = await fixturePostReply(page, "update_company_profile",
      () => page.click('[data-test="profile-save"]'), { replaceReplyStatus: 503 });
    const checkProfileSave = page.locator('[data-test="profile-check-save"]');
    await checkProfileSave.waitFor();
    assert(await page.locator('[data-test="profile-save"]').isDisabled());
    const [observedProfile] = await Promise.all([
      page.waitForResponse(response => {
        const url = new URL(response.url());
        return response.request().method() === "GET" && response.ok() && getProfile(url)
          && url.searchParams.get("company_id") === profileReply.body.company_id;
      }),
      checkProfileSave.click(),
    ]);
    const { message: checked } = await observedProfile.json();
    await page.locator('[data-test="profile-save-readback"]').getByText("The saved settings match your changes.").waitFor();
    check("a temporary company profile error reads the saved settings without a second write",
      profileWrites === 1 && checked.company_id === profileReply.body.company_id
        && checked.profile_revision === profileReply.data.profile_revision
        && checked.max_line_quantity === 25 && checked.notify_dispatch === true);
  } finally { page.off("request", track); }
  await shot(page, "erp-company-profile");
  await page.reload();
  await page.waitForSelector('[data-test="profile-notify-dispatch"]');
  check("the dispatch notification opt-in stays on after a reload", await page.locator('[data-test="profile-notify-dispatch"]').isChecked());
  check("the order line limit entered on an Arabic keypad stays after a reload", (await page.locator('[data-test="profile-order-limit"]').inputValue()) === "25");
  await page.selectOption('[data-test="transfer-target"]', "administrator@smartstock.example.com");
  await page.click('[data-test="transfer-submit"]');
  await page.click('[data-test="transfer-confirm"]');
  await page.waitForSelector('[data-test="transfer-done"]');
  check("ownership moved to the administrator", (await page.locator('[data-test="member"][data-user^="administrator@"] [data-test="role"]').inputValue()) === "Owner");
  await shot(page, "erp-ownership-transferred");
  await page.fill('[data-test="invite-email"]', "bad");
  await page.click('[data-test="invite-send"]');
  await page.waitForSelector('[data-test="members-error"]');
  check("bad invitation email is refused", true);
  await page.setViewportSize({ width: 820, height: 1100 });
  await page.selectOption('[data-test="locale"]', "ar");
  await page.waitForTimeout(200);
  await shot(page, "erp-members-arabic-tablet");

  const admin = await open("admin");
  await admin.click('[data-test="nav-members"]');
  await admin.waitForSelector('[data-test="member"]');
  check("administrator cannot edit owners or invite owners",
    (await admin.locator('[data-test="member"][data-user^="owner@"] [data-test="role"]').isDisabled()) &&
    (await admin.locator('[data-test="invite-role"] option[value="Owner"]').count()) === 0);

  await admin.click('[data-test="nav-catalog"]');
  await admin.waitForSelector('[data-test="product"]');
  await admin.click('[data-test="catalog-tab-add"]');
  await admin.fill('[data-test="product-sku"]', "ram-002");
  await admin.fill('[data-test="product-name"]', "Second module");
  await admin.click('[data-test="product-add"]');
  await admin.click('[data-test="catalog-tab-products"]');
  await admin.waitForFunction(() => document.querySelectorAll('[data-test="product"]').length === 2);
  await admin.click('[data-test="catalog-tab-add"]');
  await admin.fill('[data-test="product-sku"]', "RAM-002");
  await admin.fill('[data-test="product-name"]', "Again");
  await admin.click('[data-test="product-add"]');
  await admin.waitForSelector('[data-test="catalog-error"]');
  check("a duplicate SKU is refused in plain words", (await admin.locator('[data-test="catalog-error"]').innerText()).includes("already used in this company"));
  await admin.click('[data-test="catalog-tab-products"]');
  const secondProduct = admin.locator('[data-test="product"]').filter({ hasText: "RAM-002" });
  const openProduct = secondProduct.locator('[data-test="edit-product"]');
  const productEditor = admin.locator('[data-test="edit-form"]');
  const detailRead = url => url.pathname.endsWith(".get_product");
  let editWrites = 0;
  const trackEditWrites = request => { if (isFixturePost(request, "update_product")) editWrites++; };
  admin.on("request", trackEditWrites);
  try {
    for (const mismatch of [{ product_id: "a0000000-0000-4000-8000-000000000009" }, { sku: "MOCK-OTHER-SKU" }]) {
      await admin.route(detailRead, async route => {
        assert.equal(route.request().method(), "GET");
        const response = await route.fetch();
        const payload = await response.json();
        await route.fulfill({ response, json: { message: { ...payload.message, ...mismatch, name: "Wrong fixture product" } } });
      }, { times: 1 });
      await openProduct.click();
      await admin.locator('[data-test="edit-product-unverified"]').waitFor();
      assert.equal(await productEditor.count(), 0);
    }
    await openProduct.click();
    await productEditor.waitFor();
    check("the catalog rejects mismatched product details and reopens the selected product without a write",
      editWrites === 0 && (await productEditor.locator('[data-test="edit-name"]').inputValue()) === "Second module"
        && await admin.locator('[data-test="edit-product-unverified"]').count() === 0);
  } finally { admin.off("request", trackEditWrites); }
  await productEditor.locator('[data-test="edit-name"]').fill("Second module checked");
  await productEditor.locator('[data-test="edit-rate"]').fill("٥٫٥");
  await productEditor.locator('[data-test="edit-sales-rate"]').fill("١٥٫٥");
  let productSaves = 0;
  const trackProductSave = request => { if (isFixturePost(request, "update_product")) productSaves++; };
  admin.on("request", trackProductSave);
  try {
    const posted = await fixturePostReply(admin, "update_product",
      () => productEditor.locator('[data-test="edit-save"]').click(), { replaceReplyStatus: 503 });
    const checkProductSave = admin.locator('[data-test="edit-product-check-save"]');
    await checkProductSave.waitFor();
    assert(await productEditor.locator('[data-test="edit-save"]').isDisabled());
    const [observed] = await Promise.all([
      admin.waitForResponse(response => {
        const url = new URL(response.url());
        return detailRead(url) && response.ok() && response.request().method() === "GET"
          && url.searchParams.get("company_id") === posted.body.company_id
          && url.searchParams.get("product_id") === posted.body.product_id;
      }),
      checkProductSave.click(),
    ]);
    const { message: saved } = await observed.json();
    await admin.locator('[data-test="edit-product-save-matched"]').waitFor();
    check("a temporary product save error verifies the original rates with one read and no new write",
      productSaves === 1 && saved.revision === posted.data.revision && saved.name === "Second module checked"
        && saved.approved_rate === "5.50" && saved.sales_rate === "15.50" && await productEditor.count() === 0);
  } finally { admin.off("request", trackProductSave); }
  await openProduct.click();
  await productEditor.waitFor();
  let missingAckWrites = 0;
  const watchMissingAck = request => { if (isFixturePost(request, "update_product")) missingAckWrites++; };
  admin.on("request", watchMissingAck);
  try {
    for (const [index, ack] of [
      {},
      { message: { product_id: "a0000000-0000-4000-8000-000000000009" } },
    ].entries()) {
      const name = `Fixture confirmed edit ${index + 1}`;
      await productEditor.locator('[data-test="edit-name"]').fill(name);
      await admin.route(url => url.pathname.endsWith(".update_product"), async route => {
        assert(isFixturePost(route.request(), "update_product"));
        const stored = await route.fetch();
        assert(stored.ok());
        await route.fulfill({ response: stored, json: ack });
      }, { times: 1 });
      const [reply] = await Promise.all([
        admin.waitForResponse(response => isFixturePost(response.request(), "update_product")),
        productEditor.locator('[data-test="edit-save"]').click(),
      ]);
      assert(reply.ok());
      const request = reply.request().postDataJSON();
      const checkSave = admin.locator('[data-test="edit-product-check-save"]');
      await checkSave.waitFor();
      assert(await productEditor.locator('[data-test="edit-save"]').isDisabled());
      const [response] = await Promise.all([
        admin.waitForResponse(response => {
          const url = new URL(response.url());
          return detailRead(url) && response.ok() && response.request().method() === "GET"
            && url.searchParams.get("company_id") === request.company_id
            && url.searchParams.get("product_id") === request.product_id;
        }),
        checkSave.click(),
      ]);
      const { message: recovered } = await response.json();
      await admin.locator('[data-test="edit-product-save-matched"]').waitFor();
      assert.equal(recovered.name, name);
      assert.equal(missingAckWrites, index + 1);
      await openProduct.click();
      await productEditor.waitFor();
    }
    check("missing or unrelated product save confirmations require exact reads without repeated updates",
      missingAckWrites === 2);
  } finally { admin.off("request", watchMissingAck); }
  await admin.fill('[data-test="edit-name"]', "Second module v2");
  await admin.fill('[data-test="edit-rate"]', "١٢٫٣٤٥");
  check("a rate with three decimals is refused before save",
    await admin.locator('[data-test="edit-save"]').isDisabled() &&
    await admin.locator('[data-test="edit-rate"]').getAttribute("aria-invalid") === "true");
  await admin.fill('[data-test="edit-rate"]', "١٢٫٥٠");
  await admin.fill('[data-test="edit-sales-rate"]', "۲۱٫۳۰");
  await admin.click('[data-test="edit-save"]');
  await admin.waitForFunction(() => document.body.innerText.includes("Second module v2"));
  check("a product can be renamed with a rate", true);
  await admin.locator('[data-test="product"]').filter({ hasText: "Second module v2" }).locator('[data-test="edit-product"]').click();
  await admin.waitForFunction(() => document.querySelector('[data-test="edit-sales-rate"]')?.value === "21.30");
  check("the selling price and receipt valuation are maintained separately", (await admin.inputValue('[data-test="edit-rate"]')) === "12.50");
  await admin.click('[data-test="edit-cancel"]');
  const catalogSearch = admin.locator('[data-test="catalog-search"]');
  const productRows = admin.locator('[data-test="product"]');
  // Fixture proof of the recorder, not a representative workload or timing target.
  const searchTiming = createLatencySession();
  const searchConfirmed = await searchTiming.measure("search", "warm", () => catalogSearch.fill(" ram-002 "), async () => {
    await admin.waitForFunction(() => {
      const rows = document.querySelectorAll('[data-test="product"]');
      return rows.length === 1 && rows[0].textContent.includes("RAM-002");
    }, null, { timeout: 10000 });
    return true;
  });
  const capture = searchTiming.snapshot();
  const sample = capture.attempts[0];
  check("catalog search verifies the visible result and records no fixture product value",
    searchConfirmed && await productRows.count() === 1 && capture.attempts.length === 1
      && sample.ok && sample.action === "search" && sample.start === "warm" && Number.isSafeInteger(sample.elapsed_us)
      && sample.elapsed_us > 0 && !JSON.stringify(capture).toUpperCase().includes("RAM-002"));
  await catalogSearch.fill("NO-SUCH-SKU");
  await admin.locator('[data-test="catalog-search-empty"]').waitFor();
  check("catalog search shows a clear empty result with other forms unmounted", await productRows.count() === 0 && !await admin.locator('[data-test="product-add"]').isVisible());
  await catalogSearch.fill("");
  await admin.waitForFunction(() => document.querySelectorAll('[data-test="product"]').length === 2);
  check("clearing catalog search restores the original product list", await productRows.count() === 2);
  await admin.locator('[data-test="product"]').first().locator('[data-test="toggle-product"]').click();
  await admin.waitForTimeout(300);
  await shot(admin, "erp-catalog-products");
  await admin.click('[data-test="catalog-tab-shelves"]');
  await admin.fill('[data-test="shelf-code"]', "40-10-2");
  await admin.click('[data-test="shelf-add"]');
  await admin.waitForFunction(() => document.querySelectorAll('[data-test="shelf"]').length === 3);
  await admin.selectOption('[data-test="warehouse"]', { index: 1 });
  await admin.fill('[data-test="shelf-code"]', "40-10-2");
  await admin.click('[data-test="shelf-add"]');
  await admin.waitForFunction(() => document.querySelectorAll('[data-test="shelf"]').length === 2);
  check("the same shelf code works in a second warehouse", true);
  await admin.fill('[data-test="shelf-code"]', "40-10-2");
  await admin.click('[data-test="shelf-add"]');
  await admin.waitForSelector('[data-test="catalog-error"]');
  check("a repeated shelf code is refused", (await admin.locator('[data-test="catalog-error"]').innerText()).includes("already used in this warehouse"));
  await shot(admin, "erp-catalog-shelves");
  await admin.selectOption('[data-test="warehouse"]', { index: 0 });
  await admin.click('[data-test="catalog-tab-count"]');
  await admin.click('[data-test="count-save"]');
  check("a count without a product, shelf and number is refused in the form", (await admin.locator('[data-test="count-invalid"]').count()) === 1);
  await admin.selectOption('[data-test="count-product"]', { index: 1 });
  await admin.selectOption('[data-test="count-shelf"]', { index: 1 });
  const countPosts = [];
  const recordCount = (request) => { if (isCountPost(request)) countPosts.push(request.postDataJSON()); };
  admin.on("request", recordCount);
  await admin.fill('[data-test="count-qty"]', "٧٫٥");
  await admin.click('[data-test="count-save"]');
  await admin.locator('[data-test="count-invalid"]').waitFor();
  assert.equal(countPosts.length, 0);
  await admin.fill('[data-test="count-qty"]', "۷");
  const firstCount = await countReply(admin, '[data-test="count-save"]', { replaceReplyStatus: 503 });
  await admin.locator('[data-test="count-pending"]').waitFor();
  await admin.reload();
  await admin.click('[data-test="catalog-tab-count"]');
  await admin.locator('[data-test="count-pending"]').waitFor();
  check("an unconfirmed count survives reload and blocks a second count", await admin.locator('[data-test="count-save"]').isDisabled());
  await admin.route(url => url.pathname.endsWith(".count_stock"), async route => {
    const real = await route.fetch();
    const payload = await real.json();
    payload.message.operation_reference = "UNRELATED-FIXTURE-COUNT";
    await route.fulfill({ response: real, json: payload });
  }, { times: 1 });
  const wrongCount = await countReply(admin, '[data-test="count-retry"]');
  assert.equal(wrongCount.count.operation_reference, "UNRELATED-FIXTURE-COUNT");
  assert.equal(await admin.locator('[data-test="count-pending"]').count(), 1);
  assert.equal(await admin.locator('[data-test="count-saved"]').count(), 0);
  const replay = await countReply(admin, '[data-test="count-retry"]');
  await admin.locator('[data-test="count-saved"]').waitFor();
  await admin.waitForFunction(() => document.querySelectorAll('[data-test="count-row"]').length === 1);
  assert.deepEqual(replay.body, firstCount.body);
  assert.equal(replay.count.replayed, true);
  assert.equal(replay.count.count_id, firstCount.count.count_id);
  assert.equal(replay.count.stock_entry, firstCount.count.stock_entry);
  check("Arabic keypad count saves seven units and replay leaves one correction",
    firstCount.body.counted_quantity === 7 && (await admin.locator('[data-test="count-row"]').innerText()).includes("0 → 7 (+7)"));
  check("a temporary count error and mismatched acknowledgement preserve exactly the original correction reference",
    JSON.stringify(wrongCount.body) === JSON.stringify(firstCount.body) &&
    replay.count.operation_reference === firstCount.body.operation_reference && countPosts.length === 3);

  const countHistoryEndpoint = /smartstock\.api\.v1\.list_counts(?:\?|$)/;
  let failHistoryOnce = true;
  await admin.route(countHistoryEndpoint, async (route) => {
    if (failHistoryOnce) {
      failHistoryOnce = false;
      await route.abort("failed");
    } else await route.continue();
  });
  await admin.selectOption('[data-test="count-product"]', { index: 1 });
  await admin.selectOption('[data-test="count-shelf"]', { index: 1 });
  await admin.fill('[data-test="count-qty"]', "5");
  await admin.click('[data-test="count-save"]');
  await admin.locator('[data-test="count-history-error"]').waitFor();
  check("a failed history refresh does not mark an acknowledged count as pending", await admin.locator('[data-test="count-saved"]').isVisible() && await admin.locator('[data-test="count-retry"]').count() === 0);
  await admin.click('[data-test="count-history-refresh"]');
  await admin.waitForFunction(() => document.querySelectorAll('[data-test="count-row"]').length === 2);
  check("refreshing history does not send another count", countPosts.length === 4);
  admin.off("request", recordCount);
  await admin.unroute(countHistoryEndpoint);
  const rows = await admin.locator('[data-test="count-row"]').allInnerTexts();
  check("the counts list shows system, counted and difference, newest first", rows[0].includes("7 → 5 (-2)") && rows[1].includes("0 → 7 (+7)"));
  await shot(admin, "erp-catalog-count");
  await admin.selectOption('[data-test="warehouse"]', { index: 1 });
  await admin.waitForFunction(() => !document.querySelector('[data-test="shelves-loading"]'));
  check("count history still names the counted warehouse and shelf after switching warehouses", (await admin.locator('[data-test="count-row"]').first().innerText()).includes("North Receiving / 40-10-2"));

  await admin.click('[data-test="nav-warehouse"]');
  await admin.waitForSelector('[data-test="warehouse-shelf"]');
  const north = admin.locator('[data-test="warehouse-shelf"]').filter({ hasText: "North Receiving" }).filter({ hasText: "40-10-2" });
  check("a stock correction lowers the shelf and warehouse statistics",
    (await north.locator('[data-test="warehouse-shelf-on-hand"]').innerText()) === "5" &&
    (await admin.locator('[data-test="warehouse-total-on-hand"]').innerText()) === "5");
  await shot(admin, "erp-warehouse-after-correction");
  await admin.click('[data-test="nav-catalog"]');
  await admin.click('[data-test="catalog-tab-suppliers"]');
  await admin.fill('[data-test="supplier-name"]', "Acme Parts");
  await admin.fill('[data-test="supplier-email"]', "sales@acme.example");
  await admin.click('[data-test="supplier-add"]');
  await admin.waitForSelector('[data-test="supplier"]');
  check("a supplier is added and listed", (await admin.locator('[data-test="supplier"]').count()) === 1 && (await admin.locator('[data-test="supplier"]').innerText()).includes("Acme Parts"));
  await shot(admin, "erp-catalog-suppliers");
  await admin.click('[data-test="catalog-tab-orders"]');
  await admin.selectOption('[data-test="order-supplier"]', { label: "Acme Parts" });
  await admin.selectOption('[data-test="order-product"]', { label: "RAM-002 · Second module v2" });
  async function fillPurchaseLine(quantity) {
    await admin.fill('[data-test="order-qty"]', quantity);
    await admin.fill('[data-test="order-unit-cost"]', "10");
  }
  await fillPurchaseLine("40");
  let draftPosts = 0;
  const countDraftPosts = request => { if (isFixturePost(request, "create_supplier_order")) draftPosts++; };
  admin.on("request", countDraftPosts);
  const firstDraft = await fixturePostReply(admin, "create_supplier_order",
    () => admin.click('[data-test="order-add"]'), { replaceReplyStatus: 503 });
  await admin.locator('[data-test="supplier-draft-pending"]').waitFor();
  await admin.reload();
  await admin.click('[data-test="catalog-tab-orders"]');
  await admin.locator('[data-test="supplier-draft-pending"]').waitFor();
  check("a temporary server error holds the original supplier draft across reload and blocks fresh creation",
    await admin.locator('[data-test="order-add"]').isDisabled() && draftPosts === 1);
  const replayedDraft = await fixturePostReply(admin, "create_supplier_order",
    () => admin.click('[data-test="supplier-draft-retry"]'), { failNextRead: "list_supplier_orders" });
  await admin.locator('[data-test="supplier-draft-saved"]').waitFor();
  await admin.locator('[data-test="supplier-order-refresh-error"]').waitFor();
  await admin.click('[data-test="supplier-order-refresh"]');
  await admin.locator('[data-test="supplier-order-refresh-error"]').waitFor({ state: "hidden" });
  check("a recovered supplier draft reuses its reference and list refresh never sends another creation",
    firstDraft.body.operation_reference === replayedDraft.body.operation_reference &&
    firstDraft.data.order_id === replayedDraft.data.order_id && draftPosts === 2);
  admin.off("request", countDraftPosts);
  await admin.waitForSelector('[data-test="supplier-order"]');
  check("a draft supplier order is created and listed", (await admin.locator('[data-test="supplier-order"]').count()) === 1 && (await admin.locator('[data-test="supplier-order"]').innerText()).includes("40"));
  await shot(admin, "erp-catalog-supplier-orders");
  await admin.click('[data-test="nav-stock"]');
  await admin.click('[data-test="nav-catalog"]');
  await admin.click('[data-test="catalog-tab-orders"]');
  await admin.waitForSelector('[data-test="supplier-order"]');
  check("leaving and reopening the Catalog keeps the suppliers and orders", (await admin.locator('[data-test="order-supplier"] option:not([value=""])').count()) === 1 && (await admin.locator('[data-test="supplier-order"]').count()) === 1);
  await admin.selectOption('[data-test="order-shelf"]', { label: "A-01" });
  const acknowledged = await fixturePostReply(admin, "receive_supplier_order",
    () => admin.click('[data-test="order-receive"]'), { failNextRead: "list_supplier_orders" });
  const readError = admin.locator('[data-test="supplier-order-refresh-error"]');
  await readError.waitFor();
  check("a supplier receipt acknowledgement is retained when its next list read fails",
    acknowledged.data.status === "received" && await admin.locator('[data-test="order-receive"]').count() === 0);
  await admin.click('[data-test="supplier-order-refresh"]');
  await readError.waitFor({ state: "hidden" });
  await admin.waitForFunction(() => document.querySelector('[data-test="supplier-order"]')?.textContent?.toLowerCase().includes("received"));
  check("receiving a draft marks it received", (await admin.locator('[data-test="supplier-order"]').innerText()).toLowerCase().includes("received"));
  await shot(admin, "erp-catalog-supplier-received");
  await admin.fill('[data-test="invoice-amount"]', "٤٠٠٫٠٠");
  await admin.fill('[data-test="invoice-ref"]', "INV-100");
  let supplierBillPosts = 0;
  const countSupplierBillPosts = request => { if (isFixturePost(request, "record_supplier_invoice")) supplierBillPosts++; };
  admin.on("request", countSupplierBillPosts);
  try {
    const recordedBill = await fixturePostReply(admin, "record_supplier_invoice",
      () => admin.click('[data-test="invoice-save"]'), { replaceReplyStatus: 503 });
    const supplierBillPending = admin.locator('[data-test="supplier-bill-pending"]');
    await supplierBillPending.getByText(recordedBill.body.order_id, { exact: true }).waitFor();
    assert(await admin.locator('[data-test="invoice-save"]').isDisabled());
    const [supplierBillStatus] = await Promise.all([
      admin.waitForRequest(request => {
        const url = new URL(request.url());
        return request.method() === "GET" && url.pathname.endsWith(".list_supplier_orders")
          && url.searchParams.get("order_id") === recordedBill.body.order_id
          && url.searchParams.get("company_id") === recordedBill.body.company_id;
      }),
      supplierBillPending.locator('[data-test="supplier-bill-check"]').click(),
    ]);
    assert.equal(supplierBillStatus.method(), "GET");
    await admin.locator('[data-test="supplier-bill-confirmed"]').getByText("INV-100", { exact: true }).waitFor();
    await admin.waitForSelector('[data-test="order-invoice"]');
    check("the supplier invoice is recorded and shown", (await admin.locator('[data-test="order-invoice"]').innerText()).includes("INV-100"));
    check("a supplier bill after a temporary server error recovers the exact reference without repeating the write",
      recordedBill.body.amount === "400.00" && supplierBillPosts === 1 && (await admin.locator('[data-test="supplier-bill-confirmed"]').innerText()).includes("no ERPNext purchase invoice"));
  } finally { admin.off("request", countSupplierBillPosts); }
  await shot(admin, "erp-catalog-supplier-invoiced");
  const billList = url => url.pathname.endsWith(".list_supplier_orders");
  const billEvidence = url => url.pathname.endsWith(".supplier_invoice_lot_evidence");
  const billReads = [];
  const billPosts = [];
  const invoiceId = "PINV-SYNTHETIC-100";
  const orderId = firstDraft.data.order_id;
  const captureBillPosts = request => {
    if (request.method() === "POST" && new URL(request.url()).pathname.includes("/api/method/smartstock.api.v1.")) billPosts.push(request.url());
  };
  await admin.route(billList, async route => {
    const reply = await route.fetch();
    const payload = await reply.json();
    for (const row of payload.message.orders) if (row.order_id === orderId) row.purchase_invoice = invoiceId;
    await route.fulfill({ response: reply, json: payload });
  });
  await admin.route(billEvidence, route => {
    const request = route.request();
    billReads.push([request.method(), new URL(request.url()).searchParams.get("order_id")]);
    const base = { order_id: orderId, scope: "linked_invoice_only" };
    return route.fulfill({ json: { message: billReads.length === 1 ? { ...base, status: "unverified" } : {
      ...base, status: "verified", purchase_invoice: invoiceId, currency: "EUR",
      lines: [{ receipt_line_id: "SYNTHETIC-LOT-1", stock_entry: acknowledged.data.stock_entry,
        item_code: "RAM-002", quantity: 40, unit_rate: "10" }],
    } } });
  });
  try {
    await admin.reload();
    await admin.click('[data-test="catalog-tab-orders"]');
    const links = admin.locator('[data-test="supplier-invoice-lot-open"]');
    await links.waitFor();
    admin.on("request", captureBillPosts);
    await links.click();
    await admin.locator('[data-test="supplier-invoice-lots-unverified"]').waitFor();
    await links.click();
    await links.click();
    const verified = await admin.locator('[data-test="supplier-invoice-lot-row"]').innerText();
    check("supplier invoice receipt evidence is scoped, read-only and does not guess an unverified lot",
      verified.includes(acknowledged.data.stock_entry) && verified.includes("40 × 10 EUR") &&
      JSON.stringify(billReads) === JSON.stringify([["GET", orderId], ["GET", orderId]]) && billPosts.length === 0);
  } finally {
    admin.off("request", captureBillPosts);
    await admin.unroute(billList);
    await admin.unroute(billEvidence);
    await admin.reload();
    await admin.click('[data-test="catalog-tab-orders"]');
    await admin.locator('[data-test="order-invoice"]').waitFor();
  }
  check("an invoiced order has a return button but no cancel", (await admin.locator('[data-test="supplier-order"]').first().locator('[data-test="order-return"]').count()) === 1 && (await admin.locator('[data-test="supplier-order"]').first().locator('[data-test="order-cancel"]').count()) === 0);
  const invoicedOrder = admin.locator('[data-test="supplier-order"]').first();
  let supplierReturns = 0;
  const countReturns = request => { if (isFixturePost(request, "reverse_supplier_order")) supplierReturns++; };
  admin.on("request", countReturns);
  await invoicedOrder.locator('[data-test="order-return"]').click();
  const review = invoicedOrder.locator('[data-test="supplier-return-review"]');
  await review.waitFor();
  const previewShelf = review.locator('[data-test="supplier-return-shelf-line"]');
  await previewShelf.waitFor();
  check("return review names the invoice and the original shelf without posting",
    supplierReturns === 0 && (await review.locator('[data-test="supplier-return-invoice-effect"]').innerText()).includes("INV-100") &&
    (await previewShelf.innerText()).includes("A-01"));
  await review.locator('[data-test="supplier-return-dismiss"]').click();
  await review.waitFor({ state: "hidden" });
  check("keeping a reviewed supplier order sends no return", supplierReturns === 0 &&
    await invoicedOrder.locator('[data-test="order-invoice"]').isVisible());
  await admin.route(url => url.pathname.endsWith(".reverse_supplier_order"), route => route.fulfill({
    status: 409, json: { error: { code: "supplier_credit_review_required" } },
  }), { times: 1 });
  await invoicedOrder.locator('[data-test="order-return"]').click();
  const confirmHeld = review.locator('[data-test="supplier-return-confirm"]');
  await confirmHeld.click();
  const holdMessage = review.locator('[data-test="supplier-return-review-error"]');
  await holdMessage.waitFor();
  check("a Finance hold stays beside the original shelf and disables another return attempt",
    supplierReturns === 1 && await confirmHeld.isDisabled() &&
    (await holdMessage.innerText()).includes("Finance must review") &&
    (await previewShelf.innerText()).includes("A-01") &&
    await review.locator('[data-test="supplier-return-invoice-effect"]').count() === 0 &&
    await invoicedOrder.locator('[data-test="order-invoice"]').isVisible() &&
    await invoicedOrder.locator('[data-test="supplier-return-stock-entry"]').count() === 0);
  await review.locator('[data-test="supplier-return-dismiss"]').click();
  await review.waitFor({ state: "hidden" });
  await admin.route(url => url.pathname.endsWith(".reverse_supplier_order"), route => route.fulfill({
    status: 409, json: { error: { code: "stock_in_use", fields: {
      warehouse: "North Receiving", shelf: "A-01", sku: "RAM-001", required: "4", available: "1",
    } } },
  }), { times: 1 });
  await invoicedOrder.locator('[data-test="order-return"]').click();
  await review.locator('[data-test="supplier-return-confirm"]').click();
  const shortage = admin.locator('[data-test="supplier-return-shortage"]');
  await shortage.waitFor();
  const blocked = await shortage.innerText();
  check("a blocked supplier return shows its shelf, SKU and free quantity without voiding the invoice",
    blocked.includes("A-01") && blocked.includes("RAM-001") && blocked.includes("4 required, 1 free") &&
    await invoicedOrder.locator('[data-test="order-invoice"]').isVisible());
  supplierReturns = 0;
  await invoicedOrder.locator('[data-test="order-return"]').click();
  const postedSupplierReturn = await fixturePostReply(admin, "reverse_supplier_order",
    () => review.locator('[data-test="supplier-return-confirm"]').click(), { replaceReplyStatus: 503 });
  const pendingSupplierReturn = admin.locator('[data-test="supplier-return-hold"]');
  await pendingSupplierReturn.getByText(postedSupplierReturn.body.order_id, { exact: true }).waitFor();
  await admin.reload();
  await admin.click('[data-test="catalog-tab-orders"]');
  await pendingSupplierReturn.getByText(postedSupplierReturn.body.order_id, { exact: true }).waitFor();
  await pendingSupplierReturn.locator('[data-test="supplier-return-check"]').click();
  const recoveredSupplierReturn = admin.locator('[data-test="supplier-return-recovered"]');
  await recoveredSupplierReturn.getByText(postedSupplierReturn.data.return_stock_entry, { exact: true }).waitFor();
  await pendingSupplierReturn.waitFor({ state: "detached" });
  await admin.waitForSelector('[data-test="order-invoice-voided"]');
  check("a supplier return with a temporary server error reads the original stock voucher without a second return",
    supplierReturns === 1 && postedSupplierReturn.data.status === "returned");
  admin.off("request", countReturns);
  const returnedInvoice = admin.locator('[data-test="supplier-order"]').first();
  const returnEntry = await returnedInvoice.locator('[data-test="supplier-return-stock-entry"] bdi').textContent();
  await returnedInvoice.locator('[data-test="supplier-receipt-history"]').click();
  const originalReceipt = await returnedInvoice.locator('[data-test="supplier-receipt-row"]').first().innerText();
  check("a supplier return shows a new inventory reference separate from the original receipt",
    !!returnEntry && !originalReceipt.includes(returnEntry));
  check("returning an invoiced order voids the invoice but keeps the receipt history", (await returnedInvoice.innerText()).includes("INV-100") &&
    await returnedInvoice.locator('[data-test="supplier-receipt-history"]').isVisible() &&
    (await returnedInvoice.locator('button:not([data-test="supplier-receipt-history"])').count()) === 0);
  await shot(admin, "erp-catalog-supplier-invoice-voided");
  await admin.selectOption('[data-test="order-supplier"]', { label: "Acme Parts" });
  await admin.selectOption('[data-test="order-product"]', { label: "RAM-002 · Second module v2" });
  await fillPurchaseLine("3");
  await admin.click('[data-test="order-add"]');
  await admin.waitForFunction(() => document.querySelectorAll('[data-test="supplier-order"]').length === 2);
  await admin.locator('[data-test="supplier-order"]').last().locator('[data-test="order-cancel"]').click();
  await admin.waitForFunction(() => document.querySelectorAll('[data-test="supplier-order"]')[1]?.textContent?.includes("cancelled"));
  check("a draft supplier order is cancelled and loses its buttons", (await admin.locator('[data-test="supplier-order"]').last().locator("button").count()) === 0);
  // A two-line order: add the first line, then the second, then create.
  await admin.click('[data-test="catalog-tab-products"]');
  await admin.getByRole("button", { name: "Restore" }).first().click();
  await admin.click('[data-test="catalog-tab-orders"]');
  await admin.waitForFunction(() => document.querySelector('[data-test="order-product"]').options.length >= 3);
  await admin.selectOption('[data-test="order-product"]', { index: 1 });
  await fillPurchaseLine("5");
  await admin.click('[data-test="order-add-line"]');
  await admin.selectOption('[data-test="order-product"]', { index: 1 });
  await fillPurchaseLine("1");
  await admin.click('[data-test="order-add-line"]');
  check("the same product cannot be added twice", (await admin.locator('[data-test="order-invalid"]').count()) === 1 && (await admin.locator('[data-test="order-line"]').count()) === 1);
  check("an added line is listed before the order is created", (await admin.locator('[data-test="order-line"]').count()) === 1);
  await admin.selectOption('[data-test="order-product"]', { index: 2 });
  await fillPurchaseLine("7");
  await admin.click('[data-test="order-add"]');
  await admin.waitForFunction(() => document.querySelectorAll('[data-test="supplier-order"]').length === 3);
  check("a two-line order shows both lines", ((await admin.locator('[data-test="supplier-order"]').last().innerText()).match(/×/g) ?? []).length === 2);
  await shot(admin, "erp-catalog-supplier-multiline");
  await fillPurchaseLine("2");
  await admin.click('[data-test="order-add"]');
  await admin.waitForFunction(() => document.querySelectorAll('[data-test="supplier-order"]').length === 4);
  const third = admin.locator('[data-test="supplier-order"]').last();
  await third.locator('[data-test="order-shelf"]').selectOption({ label: "A-01" });
  await third.locator('[data-test="order-receive"]').click();
  await admin.waitForFunction(() => document.querySelectorAll('[data-test="supplier-order"]')[3]?.textContent?.includes("received"));
  await third.locator('[data-test="order-return"]').click();
  await third.locator('[data-test="supplier-return-confirm"]').click();
  await admin.waitForFunction(() => document.querySelectorAll('[data-test="supplier-order"]')[3]?.textContent?.includes("returned"));
  check("a received supplier order is returned and loses its write controls", (await third.locator('button:not([data-test="supplier-receipt-history"])').count()) === 0);
  await shot(admin, "erp-catalog-supplier-returned");
  // Partial receipt on the two-line draft (third order): 2 of 5 on the first line only.
  const two = admin.locator('[data-test="supplier-order"]').nth(2);
  await two.locator('[data-test="order-shelf"]').selectOption({ label: "A-01" });
  check("a two-line draft offers a quantity box per line", (await two.locator('[data-test="part-qty"]').count()) === 2);
  const receiptRequests = [];
  const recordReceipt = (request) => {
    if (isFixturePost(request, "receive_supplier_order")) receiptRequests.push(request.postDataJSON());
  };
  admin.on("request", recordReceipt);
  await two.locator('[data-test="part-qty"]').first().fill("2");
  await two.locator('[data-test="part-qty"]').last().fill("oops");
  check("typed partial quantities disable the receive-everything button", await two.locator('[data-test="order-receive"]').isDisabled());
  await two.locator('[data-test="order-receive-part"]').click();
  await two.locator('[data-test="part-input-error"]').waitFor();
  check("one invalid quantity prevents posting every line of the receipt", receiptRequests.length === 0 &&
    await two.locator('[data-test="part-qty"]').last().getAttribute("aria-invalid") === "true");
  await two.locator('[data-test="part-qty"]').last().fill("");
  const firstPart = await fixturePostReply(admin, "receive_supplier_order",
    () => two.locator('[data-test="order-receive-part"]').click({ timeout: 30000 }), { replaceReplyStatus: 503 });
  await admin.locator('[data-test="supplier-receipt-pending"]').waitFor();
  await admin.reload();
  await admin.click('[data-test="catalog-tab-orders"]');
  await admin.locator('[data-test="supplier-receipt-pending"]').waitFor();
  await two.locator('[data-test="order-shelf"]').selectOption({ label: "A-01" });
  check("a partial supplier receipt after a temporary server error keeps its reference and blocks a new receipt", await two.locator('[data-test="order-receive"]').isDisabled());
  const partReplay = await fixturePostReply(admin, "receive_supplier_order",
    () => admin.locator('[data-test="supplier-receipt-retry"]').click({ timeout: 30000 }));
  await admin.locator('[data-test="supplier-receipt-pending"]').waitFor({ state: "hidden" });
  assert.deepEqual(partReplay.body, firstPart.body);
  assert.equal(firstPart.data.receipt_reference, firstPart.body.reference);
  assert.equal(partReplay.data.receipt_reference, firstPart.body.reference);
  assert.equal(partReplay.data.receipt_company_id, firstPart.body.company_id);
  assert.equal(partReplay.data.stock_entry, firstPart.data.stock_entry);
  check("a part receipt marks the order partial and shows received/ordered", (await two.innerText()).includes("2/5"));
  check("replaying a committed partial receipt does not receive another two units", !(await two.innerText()).includes("4/5"));
  await shot(admin, "erp-catalog-supplier-partial");

  const orderListEndpoint = /smartstock\.api\.v1\.list_supplier_orders(?:\?|$)/;
  let failOrderList = true;
  await admin.route(orderListEndpoint, async (route) => {
    if (failOrderList) {
      failOrderList = false;
      await route.abort("failed");
    } else await route.continue();
  });
  await two.locator('[data-test="part-qty"]').first().fill("2");
  await two.locator('[data-test="order-receive-part"]').click();
  await admin.locator('[data-test="supplier-order-refresh-error"]').waitFor();
  check("a genuinely new delivery with the same quantity posts with a new reference", receiptRequests[2].reference !== receiptRequests[1].reference && (await two.innerText()).includes("4/5"));
  await admin.click('[data-test="supplier-order-refresh"]');
  await admin.locator('[data-test="supplier-order-refresh-error"]').waitFor({ state: "hidden" });
  check("refreshing the purchase order list does not replay an acknowledged receipt", receiptRequests.length === 3 && await admin.locator('[data-test="supplier-receipt-pending"]').count() === 0);
  admin.off("request", recordReceipt);
  await admin.unroute(orderListEndpoint);
  await two.locator('[data-test="part-qty"]').first().fill("9");
  await two.locator('[data-test="order-receive-part"]').click();
  await admin.waitForSelector('[data-test="error"], [role="alert"]');
  check("more than the open quantity is refused and the order stays partial", (await two.innerText()).includes("partial"));
  await two.locator('[data-test="part-qty"]').first().fill("");
  await two.locator('[data-test="order-receive"]').click();
  await admin.waitForFunction(() => document.querySelectorAll('[data-test="supplier-order"]')[2]?.textContent?.includes("received") && !document.querySelectorAll('[data-test="supplier-order"]')[2]?.textContent?.includes("partial"));
  check("receiving the rest completes the order", true);
  await two.locator('[data-test="supplier-receipt-history"]').click();
  await two.locator('[data-test="supplier-receipt-row"]').first().waitFor();
  const receiptRows = await two.locator('[data-test="supplier-receipt-row"]').allInnerTexts();
  check("supplier receipt history keeps the three separate stock entries, not a fourth after retry", receiptRows.length === 3 &&
    receiptRows[0].includes(firstPart.data.stock_entry) && receiptRows[0].includes("North Receiving / A-01"));
  await admin.fill('[data-test="supplier-order-search"]', firstPart.data.stock_entry);
  await admin.selectOption('[data-test="supplier-order-status"]', "received");
  check("supplier order search finds the oldest receipt after later deliveries",
    (await admin.locator('[data-test="supplier-order"]').count()) === 1 &&
    (await admin.locator('[data-test="supplier-order"]').innerText()).includes(firstPart.data.stock_entry));
  await admin.click('[data-test="supplier-order-clear-filters"]');

  // A single-SKU draft can be received in installments without losing the full action.
  await admin.selectOption('[data-test="order-supplier"]', { label: "Acme Parts" });
  await admin.selectOption('[data-test="order-product"]', { index: 1 });
  await admin.fill('[data-test="order-qty"]', "٥٫٥");
  await admin.click('[data-test="order-add-line"]');
  await admin.locator('[data-test="order-invalid"]').waitFor();
  assert.equal(await admin.locator('[data-test="order-line"]').count(), 0);
  await fillPurchaseLine("٥");
  const singleDraft = await fixturePostReply(admin, "create_supplier_order", () => admin.click('[data-test="order-add"]'));
  const single = admin.locator('[data-test="supplier-order"]').last();
  await single.locator('[data-test="order-shelf"]').selectOption({ label: "A-01" });
  check("a one-product draft offers both full and partial receipts",
    (await single.locator('[data-test="part-qty"]').count()) === 1 &&
    await single.locator('[data-test="order-receive"]').isEnabled());
  await single.locator('[data-test="part-qty"]').fill("۲");
  const singlePart = await fixturePostReply(admin, "receive_supplier_order", () => single.locator('[data-test="order-receive-part"]').click());
  await admin.reload();
  await admin.click('[data-test="catalog-tab-orders"]');
  await single.locator('[data-test="part-qty"]').waitFor();
  check("keypad quantities keep a supplier draft at five units and its partial receipt at two",
    singleDraft.body.lines[0].quantity === 5 && singlePart.body.order_id === singleDraft.data.order_id && singlePart.body.lines.length === 1 &&
    singlePart.body.lines[0].quantity === 2 && (await single.innerText()).includes("2/5"));
  await single.locator('[data-test="order-shelf"]').selectOption({ label: "A-01" });
  const singleRest = await fixturePostReply(admin, "receive_supplier_order", () => single.locator('[data-test="order-receive"]').click());
  await single.locator('[data-test="supplier-receipt-history"]').click();
  const singleHistory = single.locator('[data-test="supplier-receipt-row"]');
  await singleHistory.first().waitFor();
  const singleEntries = await singleHistory.allInnerTexts();
  check("the remaining three complete the one-product order in a separate stock entry",
    singleRest.body.order_id === singleDraft.data.order_id && singleRest.body.lines.length === 1 &&
    singleRest.body.lines[0].quantity === 3 && singleRest.data.status === "received" &&
    singlePart.body.reference !== singleRest.body.reference && singleEntries.length === 2 &&
    [singlePart, singleRest].every(receipt => singleEntries.some(entry => entry.includes(receipt.data.stock_entry))));

  await admin.getByRole("button", { name: "Stock replenishment", exact: true }).click();
  const replenishment = admin.locator("section").filter({ has: admin.getByRole("button", { name: "Stock replenishment", exact: true }) }).last();
  await replenishment.getByRole("combobox").nth(0).selectOption({ index: 1 });
  await replenishment.getByRole("combobox").nth(1).selectOption({ label: "Acme Parts" });
  await replenishment.getByLabel("Minimum stock").fill("٥٠٠");
  await replenishment.getByLabel("Target stock").fill("٥٠٠");
  const saveReorderRule = replenishment.locator('[data-test="reorder-save"]');
  assert(await saveReorderRule.isDisabled());
  await replenishment.getByLabel("Target stock").fill("٦٠٠");
  await replenishment.getByLabel("Supplier lead time in days").fill("۵");
  const savedThresholds = await fixturePostReply(admin, "set_reorder_rule", () => saveReorderRule.click());
  assert.deepEqual([savedThresholds.body.minimum, savedThresholds.body.target, savedThresholds.body.lead_days], [500, 600, 5]);
  const reorderDraft = replenishment.getByRole("button", { name: /^Draft order for / });
  const readSuggestion = async () => Number((await reorderDraft.innerText()).match(/\d+$/)?.[0]);
  const coveredProduct = await replenishment.getByRole("combobox").nth(0).inputValue();
  const priorSuggestion = await readSuggestion();
  await admin.click('[data-test="catalog-tab-count"]');
  await admin.selectOption('[data-test="count-product"]', coveredProduct);
  await admin.selectOption('[data-test="count-shelf"]', { index: 1 });
  await admin.fill('[data-test="count-qty"]', "9");
  const coverageCount = await countReply(admin, '[data-test="count-save"]', { failNextRead: "list_counts" });
  await admin.locator('[data-test="count-history-error"]').waitFor();
  const startSuggestion = priorSuggestion - coverageCount.count.difference;
  check("a saved count updates the open replenishment suggestion even if count history fails",
    coverageCount.count.difference !== 0 && await admin.locator('[data-test="count-saved"]').isVisible());
  await admin.click('[data-test="count-history-refresh"]');
  await admin.locator('[data-test="count-history-error"]').waitFor({ state: "hidden" });
  await admin.click('[data-test="catalog-tab-orders"]');
  await replenishment.getByRole("button", { name: `Draft order for ${startSuggestion}`, exact: true }).waitFor();
  await admin.selectOption('[data-test="order-supplier"]', { label: "Acme Parts" });
  await admin.selectOption('[data-test="order-product"]', coveredProduct);
  await fillPurchaseLine("2");
  await admin.click('[data-test="order-add"]');
  await replenishment.getByRole("button", { name: `Draft order for ${startSuggestion - 2}`, exact: true }).waitFor();
  await admin.locator('[data-test="supplier-order"]').last().locator('[data-test="order-cancel"]').click();
  await replenishment.getByRole("button", { name: `Draft order for ${startSuggestion}`, exact: true }).waitFor();
  check("an open replenishment panel adjusts the suggestion after creating and cancelling a manual draft", true);

  let reorderPosts = 0;
  const countReorderPosts = request => { if (isFixturePost(request, "create_reorder_draft")) reorderPosts++; };
  admin.on("request", countReorderPosts);
  const quotaDraft = await fixturePostReply(admin, "create_reorder_draft", () => reorderDraft.click(), { replaceReplyStatus: 503 });
  await replenishment.locator('[data-test="reorder-draft-pending"]').waitFor();
  await admin.reload();
  await admin.click('[data-test="catalog-tab-orders"]');
  await replenishment.locator('[data-test="reorder-draft-pending"]').waitFor();
  check("a temporary reorder draft error remains recoverable even when its suggestion is gone",
    (await reorderDraft.count()) === 0 && reorderPosts === 1);
  const replayedReorder = await fixturePostReply(admin, "create_reorder_draft",
    () => replenishment.locator('[data-test="reorder-draft-retry"]').click(), { failNextRead: "reorder_rules" });
  await replenishment.locator('[data-test="reorder-draft-saved"]').waitFor();
  await replenishment.locator('[data-test="replenishment-refresh-error"]').waitFor();
  await replenishment.locator('[data-test="replenishment-retry"]').click();
  await replenishment.locator('[data-test="replenishment-coverage"]').waitFor();
  await admin.waitForFunction(() => document.querySelectorAll('[data-test="supplier-order"]').length === 7);
  await reorderDraft.waitFor({ state: "hidden" });
  check("replenishment recovers one draft and retrying a failed coverage read never recreates it",
    quotaDraft.body.operation_reference === replayedReorder.body.operation_reference &&
    quotaDraft.data.order_id === replayedReorder.data.order_id && reorderPosts === 2);
  admin.off("request", countReorderPosts);

  const supplierOrderSearch = admin.locator('[data-test="supplier-order-search"]');
  const supplierOrderStatus = admin.locator('[data-test="supplier-order-status"]');
  await supplierOrderSearch.fill("  acme parts  ");
  await supplierOrderStatus.selectOption("draft");
  await admin.waitForFunction(() => document.querySelectorAll('[data-test="supplier-order"]').length === 1);
  check("supplier name search and draft status apply together", (await admin.locator('[data-test="supplier-order"]').innerText()).includes("Acme Parts"));
  await supplierOrderSearch.fill("inv-100");
  await admin.locator('[data-test="supplier-orders-no-match"]').waitFor();
  await supplierOrderStatus.selectOption("returned");
  await admin.locator('[data-test="order-invoice-voided"]').waitFor();
  check("search finds the returned supplier order by invoice reference, regardless of case",
    (await admin.locator('[data-test="supplier-order"]').count()) === 1);
  await admin.locator('[data-test="supplier-order-clear-filters"]').click();
  check("clearing supplier filters restores the full list without leaving Catalog",
    (await admin.locator('[data-test="supplier-order"]').count()) === 7);

  const fixtureSupplierList = url => url.pathname.endsWith(".list_supplier_orders");
  await admin.route(fixtureSupplierList, async route => {
    const response = await route.fetch();
    const payload = await response.json();
    const orders = payload.message.orders;
    const archived = Array.from({ length: 20 }, (_, index) => ({
      ...orders[0], order_id: "page-fixture-" + index, supplier: "Archive vendor " + (index + 1),
      status: "cancelled", stock_entry: null, receipt_stock_entries: [], return_stock_entry: null, invoice_reference: null,
    }));
    await route.fulfill({ response, json: { ...payload, message: { orders: [...orders, ...archived] } } });
  });
  await admin.reload();
  await admin.click('[data-test="catalog-tab-orders"]');
  const supplierPage = admin.locator('[data-test="supplier-order-pagination"]');
  await supplierPage.waitFor();
  check("supplier order pagination renders only the first 25 rows",
    (await admin.locator('[data-test="supplier-order"]').count()) === 25 && (await supplierPage.innerText()).includes("Page 1 of 2"));
  await admin.locator('[data-test="supplier-order-next"]').click();
  await admin.waitForFunction(() => document.querySelectorAll('[data-test="supplier-order"]').length === 2);
  await supplierOrderSearch.fill("inv-100");
  await admin.locator('[data-test="order-invoice-voided"]').waitFor();
  check("search from page two finds the matching order in the full list and resets pagination",
    (await admin.locator('[data-test="supplier-order"]').count()) === 1 && (await supplierPage.count()) === 0);
  await admin.unroute(fixtureSupplierList);

  const viewer = await open("viewer");
  check("viewer has no catalog navigation", (await viewer.locator('[data-test="nav-catalog"]').count()) === 0);
  check("viewer has no members navigation", (await viewer.locator('[data-test="nav-members"]').count()) === 0);

  await scenario({ reset: true });
  await scenario({ user: "owner" });
  await fetch(`${mockBase}/api/method/smartstock.api.v1.create_invitation`, {
    method: "POST", body: JSON.stringify({ company_id: "a0000000-0000-4000-8000-000000000001", email: "new.hire@example.com", role: "Viewer" }),
  });
  await scenario({ user: "single" });
  const joiner = await (await browser.newContext({ viewport: { width: 900, height: 900 }, locale: "en" })).newPage();
  await joiner.goto(BASE);
  await joiner.waitForSelector("h2");
  await joiner.goto(BASE + "#/invite/" + "t".repeat(43));
  await joiner.waitForSelector('[data-test="join"]');
  await shot(joiner, "erp-join-invitation");
  await joiner.click('[data-test="join-accept"]');
  await joiner.waitForSelector('[data-test="joined"]');
  check("accepting an invitation shows the joined notice", true);
}

{
  const admin = await open("admin");
  await admin.click('[data-test="nav-catalog"]');
  await admin.click('[data-test="catalog-tab-add"]');
  // Workspace draft only: do not create a product or submit a business action.
  const draftSku = admin.locator('[data-test="product-sku"]');
  const fixtureSku = "SMOKE-READBACK-DRAFT";
  const productPref = url => url.pathname.endsWith(".workspace_preference") && url.searchParams.get("category") === "product";
  const productPrefWrite = request => isFixturePost(request, "save_workspace") && request.postDataJSON()?.category === "product";
  const [savedDraftPreference] = await Promise.all([
    admin.waitForResponse(response => response.ok() && productPrefWrite(response.request()), { timeout: 30000 }),
    draftSku.fill(fixtureSku),
  ]);
  await draftSku.locator("xpath=ancestor::form").getByText("Draft saved", { exact: true }).waitFor({ timeout: 30000 });
  await admin.route(productPref, route => route.fulfill({
    status: 503, json: { error: { code: "server", message: "Temporary draft read error." } },
  }), { times: 1 });
  let recoveryWrites = 0;
  const countRecoveryWrites = request => {
    if (productPrefWrite(request) || isFixturePost(request, "create_product")) recoveryWrites++;
  };
  admin.on("request", countRecoveryWrites);
  try {
    await admin.reload();
    await admin.click('[data-test="catalog-tab-add"]');
    const retryDraft = admin.locator('[data-test="productDraft-read-retry"]');
    await retryDraft.waitFor({ timeout: 45000 });
    const [read] = await Promise.all([
      admin.waitForResponse(response => response.ok() && response.request().method() === "GET" && productPref(new URL(response.url())), { timeout: 30000 }),
      retryDraft.click(),
    ]);
    await draftSku.locator("xpath=ancestor::form").getByText("Draft restored", { exact: true }).waitFor({ timeout: 30000 });
    const state = (await read.json()).message;
    check("a temporary product draft read restores only the saved draft with no writes",
      new URL(read.url()).searchParams.get("company_id") === savedDraftPreference.request().postDataJSON().company_id &&
      state.value.fields.sku === fixtureSku && (await draftSku.inputValue()) === fixtureSku && recoveryWrites === 0);
  } finally { admin.off("request", countRecoveryWrites); }
}

{
  const admin = await open("admin");
  const companyShelves = url => url.pathname.endsWith(".list_company_locations");
  let failedScope;
  let shelfWrites = 0;
  const trackShelfWrites = request => {
    if (["create_location", "update_location", "count_stock", "receive_supplier_order"].some(method => isFixturePost(request, method))) shelfWrites++;
  };
  admin.on("request", trackShelfWrites);
  try {
    await admin.route(companyShelves, async route => {
      const requested = new URL(route.request().url());
      failedScope = { company: requested.searchParams.get("company_id"), warehouse: requested.searchParams.get("warehouse_id") };
      assert.equal(route.request().method(), "GET");
      const valid = { location_id: "a0000000-0000-4000-8000-000000000008",
        warehouse_id: failedScope.warehouse, location_code: "FIXTURE-VALID-SHELF", label: "", active: true };
      const foreign = { ...valid, location_id: "a0000000-0000-4000-8000-000000000009",
        warehouse_id: "a0000000-0000-4000-8000-000000000007", location_code: "FIXTURE-OTHER-SHELF" };
      await route.fulfill({ json: { message: { warehouse_id: failedScope.warehouse, locations: [valid, foreign], total: 2 } } });
    }, { times: 1 });
    await admin.click('[data-test="nav-catalog"]');
    await admin.click('[data-test="catalog-tab-shelves"]');
    const retryShelves = admin.locator('[data-test="shelf-read-retry"]');
    await retryShelves.waitFor();
    assert.equal(await admin.locator('[data-test="shelf"]').count(), 0);
    await admin.click('[data-test="catalog-tab-count"]');
    assert.equal(await admin.locator('[data-test="count-shelf"] option').count(), 1);
    await admin.click('[data-test="catalog-tab-shelves"]');
    const [verified] = await Promise.all([
      admin.waitForResponse(response => {
        const url = new URL(response.url());
        return companyShelves(url) && response.ok() && response.request().method() === "GET"
          && url.searchParams.get("company_id") === failedScope.company
          && url.searchParams.get("warehouse_id") === failedScope.warehouse;
      }),
      retryShelves.click(),
    ]);
    const { message: recovered } = await verified.json();
    await admin.locator('[data-test="shelves-loading"]').waitFor({ state: "detached" });
    check("catalog rejects another warehouse's shelves and restores the selected list without a write",
      !!failedScope.company && !!failedScope.warehouse && recovered.warehouse_id === failedScope.warehouse
        && await admin.locator('[data-test="warehouse"]').inputValue() === failedScope.warehouse
        && (await admin.locator('[data-test="shelf"]').count()) === recovered.locations.length
        && recovered.locations.every(row => row.warehouse_id === failedScope.warehouse) && shelfWrites === 0
        && await retryShelves.count() === 0);
  } finally { admin.off("request", trackShelfWrites); }
}

// Orders: import, preview, duplicates, review, reserve, shortage, cancel (mock API).
{
  const admin = await open("admin");
  await admin.click('[data-test="nav-orders"]');
  await admin.click('[data-test="tab-sellerFiles"]');
  await admin.waitForSelector('[data-test="import-file"]');
  const H = "order-id\torder-item-id\tpurchase-date\tsku\tquantity-purchased";
  await admin.fill('[data-test="import-seller"]', "Seller A");
  await admin.fill('[data-test="import-marketplace"]', "DE");
  const picker = admin.locator('[data-test="import-picker"]');
  const readError = admin.locator('[data-test="import-read-error"]');
  let importPosts = 0;
  const importRequest = request => {
    if (request.method() === "POST" && new URL(request.url()).pathname.endsWith(".import_orders")) importPosts++;
  };
  admin.on("request", importRequest);
  const [template] = await Promise.all([
    admin.waitForEvent("download"), admin.click('[data-test="import-template"]'),
  ]);
  const blankCsv = readFileSync(await template.path(), "utf8");
  check("the blank order template contains only the expected headers and sends no import request",
    template.suggestedFilename() === "smartstock-order-template.csv" &&
    blankCsv === "\uFEFF" + H.replaceAll("\t", ",") + "\r\n" && importPosts === 0);
  await admin.fill('[data-test="import-file"]', blankCsv);
  await admin.click('[data-test="import-run"]');
  const emptyError = admin.locator('[data-test="orders-error"]');
  await emptyError.waitFor();
  check("importing the blank template asks for a row and saves no orders",
    /Add at least one order row/.test(await emptyError.innerText()) && importPosts === 1 &&
    await admin.locator('[data-test="order"]').count() === 0);
  await admin.fill('[data-test="import-file"]', "");
  await emptyError.waitFor({ state: "hidden" });
  const sellerField = admin.locator('[data-test="import-seller"]');
  await sellerField.fill("Seller!");
  await admin.fill('[data-test="import-file"]', blankCsv);
  await admin.click('[data-test="import-preview"]');
  const sellerError = admin.locator("#orders-import-seller-error");
  await sellerError.waitFor();
  check("invalid seller details appear beside the seller field",
    await sellerField.getAttribute("aria-invalid") === "true" &&
    await sellerField.getAttribute("aria-describedby") === "orders-import-seller-error" &&
    await emptyError.count() === 0);
  await sellerField.fill("Seller A");
  await sellerError.waitFor({ state: "hidden" });
  await admin.fill('[data-test="import-file"]', "");
  importPosts = 0;
  await picker.setInputFiles({ name: "oversized.tsv", mimeType: "text/tab-separated-values", buffer: Buffer.alloc(1_000_001) });
  await readError.waitFor();
  check("an oversized order file is refused before a request", /1 MB/.test(await readError.innerText()) &&
    await admin.locator('[data-test="import-run"]').isDisabled() && importPosts === 0);
  await picker.setInputFiles({ name: "bad.tsv", mimeType: "text/tab-separated-values", buffer: Buffer.from([0xff, 0xfe, 0xfd]) });
  await readError.filter({ hasText: "UTF-8" }).waitFor();
  check("an unreadable order file is refused before a request", await admin.locator('[data-test="import-run"]').isDisabled() && importPosts === 0);
  const orderTsv = [H, "100-1\ti1\t2026-12-01\tRAM-001\t1", "100-2\ti1\t2026-12-01\tRAM-001\t5", "100-3\ti1\t2026-12-01\tNOPE\t1"].join("\n");
  await picker.setInputFiles({ name: "fixture.tsv", mimeType: "text/tab-separated-values", buffer: Buffer.from("\uFEFF" + orderTsv, "utf8") });
  await admin.waitForFunction(text => document.querySelector('[data-test="import-file"]')?.value === text, orderTsv);
  check("selecting a UTF-8 TSV prepares the text without sending it", importPosts === 0 &&
    await readError.count() === 0 && await admin.locator('[data-test="import-preview"]').isEnabled());
  admin.off("request", importRequest);
  const invalidBatch = Array.from({ length: 102 }, (_, n) => `BAD-BATCH-${n}\ti1\t2026-12-01\tNOPE\t1`);
  await admin.fill('[data-test="import-file"]', [H, ...invalidBatch].join("\n"));
  await admin.click('[data-test="import-preview"]');
  const limit = admin.locator('[data-test="import-problem-limit"]');
  await limit.waitFor();
  check("the import preview states that only 100 of 102 problems are visible",
    /100.*102/.test(await limit.innerText()) && await admin.locator('[data-test="import-problem"]').count() === 100 &&
    await admin.locator('[data-test="review-row"]').count() === 0);
  check("import preview displays the affected order alongside its row number",
    (await admin.locator('[data-test="import-problem-ref"]').first().innerText()) === "BAD-BATCH-0");
  await admin.fill('[data-test="import-file"]', orderTsv);
  await admin.click('[data-test="import-preview"]');
  await admin.waitForSelector('[data-test="import-result"]');
  check("a preview says nothing was saved and lists no orders", (await admin.locator('[data-test="import-result"]').innerText()).includes("Nothing was saved") && (await admin.locator('[data-test="order"]').count()) === 0);
  const importEndpoint = "**/api/method/smartstock.api.v1.import_orders";
  let releasePreview;
  const previewBarrier = new Promise((resolve) => { releasePreview = resolve; });
  await admin.route(importEndpoint, async (route) => {
    await previewBarrier;
    await route.continue();
  });
  const startedPreview = admin.waitForRequest((r) => new URL(r.url()).pathname.endsWith(".import_orders"));
  await admin.click('[data-test="import-preview"]');
  await startedPreview;
  const importFields = ["import-seller", "import-marketplace", "import-file"].map((name) => admin.locator(`[data-test="${name}"]`));
  check("the original preview is hidden and inputs are read-only while a new check is pending",
    (await admin.locator('[data-test="import-result"]').count()) === 0 &&
    (await Promise.all(importFields.map((field) => field.isEditable()))).every((editable) => !editable));
  releasePreview();
  await admin.waitForSelector('[data-test="import-result"]');
  await admin.unroute(importEndpoint);
  const edits = ["Other Seller", "FR", H];
  for (const [i, field] of importFields.entries()) {
    const original = await field.inputValue();
    await field.fill(edits[i]);
    check(`changing import field ${i + 1} hides its stale preview`, (await admin.locator('[data-test="import-result"]').count()) === 0);
    await field.fill(original);
    await admin.click('[data-test="import-preview"]');
    await admin.waitForSelector('[data-test="import-result"]');
  }
  await admin.click('[data-test="import-run"]');
  await admin.waitForSelector('[data-test="order"]', {state:"attached"});
  check("import adds two orders and sends the unknown SKU to review", (await admin.locator('[data-test="order"]').count()) === 2 && (await admin.locator('[data-test="import-review"]').innerText()).includes("1") && (await admin.locator('[data-test="import-problem"]').count()) === 1);
  check("successful import clears the file but keeps the saved result",
    (await importFields[2].inputValue()) === "" && (await admin.locator('[data-test="import-result"]').count()) === 1);
  await admin.locator('[data-test="review-row"]').waitFor();
  check("the import review panel lists the bad line", (await admin.locator('[data-test="review-row"]').count()) === 1 && (await admin.locator('[data-test="review-row"]').innerText()).includes("100-3"));
  await shot(admin, "erp-orders-review");
  await admin.click('[data-test="review-resolve"]');
  await admin.waitForFunction(() => document.querySelectorAll('[data-test="review-row"]').length === 0);
  check("resolving a review row clears the panel", (await admin.locator('[data-test="review-row"]').count()) === 0);
  await admin.fill('[data-test="import-file"]', [H, "100-1\ti1\t2026-12-01\tRAM-001\t1"].join("\n"));
  await admin.click('[data-test="import-run"]');
  await admin.waitForFunction(() => document.querySelector('[data-test="import-dup"]')?.textContent?.includes("1"));
  check("importing the same order again adds nothing", (await admin.locator('[data-test="order"]').count()) === 2);
  const sameImport = [H, "100-1\ti1\t2026-12-01\tRAM-001\t1"].join("\n");
  await admin.fill('[data-test="import-file"]', sameImport);
  let saveRequests = 0;
  const watchSave = request => {
    if (isFixturePost(request, "import_orders") && request.postDataJSON().dry_run === "0") ++saveRequests;
  };
  admin.on("request", watchSave);
  const unconfirmed = await fixturePostReply(admin, "import_orders",
    () => admin.locator('[data-test="import-run"]').click(), { replaceReplyStatus: 503 });
  const importHold = admin.locator('[data-test="import-unconfirmed"]');
  await importHold.waitFor();
  assert(await admin.locator('[data-test="import-run"]').isDisabled());
  assert(await admin.locator('[data-test="import-picker"]').isDisabled());
  assert((await Promise.all(importFields.map(field => field.isEditable()))).every(editable => !editable));
  assert.equal(await importFields[2].inputValue(), sameImport);
  await admin.reload();
  await admin.click('[data-test="tab-sellerFiles"]');
  await importHold.waitFor();
  assert.equal(await importFields[2].inputValue(), "");
  const savedFingerprint = await admin.evaluate(() => {
    const key = Object.keys(sessionStorage).find(key => key.startsWith("smartstock:pending-seller-import:"));
    return key && sessionStorage.getItem(key);
  });
  assert.match(savedFingerprint, /^[a-f0-9]{64}$/);
  await importFields[0].fill(unconfirmed.body.seller_account);
  await importFields[1].fill(unconfirmed.body.marketplace);
  await importFields[2].fill(sameImport + "\nDIFFERENT-ORDER\ti2\t2026-12-01\tRAM-001\t1");
  let previewsOnMismatch = 0;
  const observeMismatch = request => { if (isFixturePost(request, "import_orders")) ++previewsOnMismatch; };
  admin.on("request", observeMismatch);
  await admin.locator('[data-test="import-preview"]').click();
  await admin.locator('[data-test="import-hold-mismatch"]').waitFor();
  assert.equal(previewsOnMismatch, 0);
  assert(await admin.locator('[data-test="import-run"]').isDisabled());
  admin.off("request", observeMismatch);
  await importFields[2].fill(sameImport);
  const importReadback = await fixturePostReply(admin, "import_orders", () => admin.locator('[data-test="import-preview"]').click());
  assert.deepEqual(importReadback.body, { ...unconfirmed.body, dry_run: "1" });
  await importHold.waitFor({ state: "detached" });
  await admin.locator('[data-test="import-already-present"]').waitFor();
  assert(await admin.evaluate(() => !Object.keys(sessionStorage).some(key => key.startsWith("smartstock:pending-seller-import:"))));
  check("a seller import after a temporary server error survives tab refresh and previews only the original without another save", saveRequests === 1
    && await importFields[2].inputValue() === "" && await admin.locator('[data-test="order"]').count() === 2);
  admin.off("request", watchSave);
  const heldImports = await admin.context().newPage();
  try {
    await heldImports.goto(admin.url());
    await heldImports.click('[data-test="tab-sellerFiles"]');
    await heldImports.fill('[data-test="import-seller"]', "Seller A");
    await heldImports.fill('[data-test="import-marketplace"]', "DE");
    const mixedFile = sameImport + "\nIMPORT-NOT-SENT,i1,2026-12-01,RAM-001,1".replaceAll(",", "\t")
      + "\nIMPORT-REVIEW\ti1\t2026-12-01\tNO-ITEM\t1";
    await heldImports.fill('[data-test="import-file"]', mixedFile);
    let writes = 0;
    heldImports.on("request", request => {
      if (isFixturePost(request, "import_orders") && request.postDataJSON().dry_run === "0") ++writes;
    });
    await heldImports.evaluate(() => {
      const fetchNormally = window.fetch.bind(window);
      window.fetch = (url, options) => {
        if (options?.method === "POST" && new URL(url, location.href).pathname.endsWith(".import_orders")
          && JSON.parse(options.body).dry_run === "0") {
          window.fetch = fetchNormally;
          return Promise.reject(new TypeError("Fixture import was not transmitted"));
        }
        return fetchNormally(url, options);
      };
    });
    await heldImports.locator('[data-test="import-run"]').click();
    await heldImports.locator('[data-test="import-unconfirmed"]').waitFor();
    const read = await fixturePostReply(heldImports, "import_orders", () => heldImports.locator('[data-test="import-preview"]').click());
    assert.deepEqual(read.data.preview_missing_order_refs, ["IMPORT-NOT-SENT"]);
    const missing = heldImports.locator('[data-test="import-missing-refs"]');
    await missing.getByText("IMPORT-NOT-SENT", { exact: true }).waitFor();
    check("the held import names only missing eligible orders, and does not repeat the save", writes === 0
      && await heldImports.locator('[data-test="import-run"]').isDisabled()
      && await missing.locator("li").count() === 1
      && await heldImports.locator('[data-test="import-problem-ref"]').getByText("IMPORT-REVIEW", { exact: true }).count() === 1);
  } finally { await heldImports.close(); }
  await admin.click('[data-test="tab-ordersTitle"]');
  await admin.fill('[data-test="orders-search"]', "100-2");
  await admin.click('[data-test="orders-search-submit"]');
  await admin.waitForFunction(() => document.querySelectorAll('[data-test="order-ref"]').length === 1);
  check("order search shows only the exact reference", await admin.locator('[data-test="order-external"]').innerText() === "100-2");
  await admin.selectOption('[data-test="orders-status"]', "confirmed");
  await admin.locator('[data-test="orders-empty"]').waitFor();
  check("status and exact order reference both apply", await admin.locator('[data-test="order-ref"]').count() === 0);
  await admin.selectOption('[data-test="orders-status"]', "");
  await admin.waitForFunction(() => document.querySelectorAll('[data-test="order-ref"]').length === 1);
  await admin.click('[data-test="orders-search-clear"]');
  await admin.waitForFunction(() => document.querySelectorAll('[data-test="order-ref"]').length === 2);
  check("clearing the order search restores all orders", await admin.inputValue('[data-test="orders-search"]') === "");
  const first = admin.locator('[data-test="order"]').filter({ hasText: "100-1" });
  const second = admin.locator('[data-test="order"]').filter({ hasText: "100-2" });
  let confirms = 0;
  const countConfirm = request => { if (isFixturePost(request, "confirm_order")) ++confirms; };
  admin.on("request", countConfirm);
  await fixturePostReply(admin, "confirm_order", () => first.locator('[data-test="order-confirm"]').click(), { replaceReplyStatus: 503 });
  const pendingConfirm = admin.locator('[data-test="order-confirm-pending"]');
  await pendingConfirm.getByText("100-1", { exact: true }).waitFor();
  assert(await first.locator('[data-test="order-confirm"]').isDisabled());
  assert(await second.locator('[data-test="order-confirm"]').isEnabled());
  const storedConfirmation = await admin.evaluate(() => {
    const key = Object.keys(sessionStorage).find(key => key.startsWith("smartstock:pending-order-confirmations:"));
    return key ? JSON.parse(sessionStorage.getItem(key)) : [];
  });
  assert.equal(storedConfirmation.length, 1);
  assert.deepEqual(Object.keys(storedConfirmation[0]).sort(), ["companyId", "orderId", "orderReference"]);
  await admin.reload();
  await pendingConfirm.getByText("100-1", { exact: true }).waitFor();
  await first.locator('[data-test="order-pick"]').waitFor();
  assert(await first.locator('[data-test="order-pick"]').isDisabled());
  assert(await second.locator('[data-test="order-confirm"]').isEnabled());
  await pendingConfirm.locator('[data-test="order-confirm-check"]').click();
  const confirmation = admin.locator('[data-test="order-confirm-readback"]');
  await confirmation.getByText("100-1", { exact: true }).waitFor();
  await admin.waitForSelector('[data-status="confirmed"]');
  assert(await admin.evaluate(() => !Object.keys(sessionStorage).some(key => key.startsWith("smartstock:pending-order-confirmations:"))));
  check("lost order confirmation survives refresh and reads its sales order without a second confirmation", confirms === 1
    && (await confirmation.innerText()).includes("SAL-ORD-MOCK-1"));
  admin.off("request", countConfirm);
  await second.locator('[data-test="order-confirm"]').click();
  await admin.waitForSelector('[data-test="order-shortage"]');
  check("a short order shows the missing quantity and stays unreserved", (await admin.locator('[data-test="order-shortage"]').innerText()).includes("× 1") && (await second.locator('[data-test="order-status"]').innerText()).includes("Not enough stock"));
  await shot(admin, "erp-orders-shortage");
  await first.locator('[data-test="order-more"]').click();
  await first.locator('[data-test="order-cancel"]').click();
  await admin.waitForSelector('[data-status="cancelled"]');
  await second.locator('[data-test="order-confirm"]').click();
  await admin.waitForFunction(() => document.querySelectorAll('[data-status="confirmed"]').length === 1);
  check("cancelling frees the stock so the retry succeeds", (await admin.locator('[data-test="order-shortage"]').count()) === 0);
  await shot(admin, "erp-orders-confirmed");
  // Pick, dispatch and the return path.
  await admin.reload();
  await admin.click('[data-test="nav-orders"]').catch(() => {});
  await admin.click('[data-test="tab-sellerFiles"]');
  await admin.waitForSelector('[data-test="order"]', {state:"attached"});
  // Reloading clears the import draft fields; enter the fixture seller and market again.
  await admin.fill('[data-test="import-seller"]', "Seller A");
  await admin.fill('[data-test="import-marketplace"]', "DE");
  await admin.click('[data-test="tab-ordersTitle"]');
  const open2 = admin.locator('[data-test="order"]').filter({ hasText: "100-2" });
  await open2.locator('[data-test="order-documents"]').click();
  await open2.locator('[data-test="order-picklist"]').click();
  await admin.waitForSelector('[data-test="picklist"]');
  check("the pick list shows the shelf, SKU and quantity", (await admin.locator('[data-test="picklist"]').innerText()).includes("A-01") && (await admin.locator('[data-test="picklist"]').innerText()).includes("× 5"));
  await shot(admin, "erp-orders-picklist");
  let stalePickRequests = 0;
  await admin.route(url => url.pathname.endsWith(".confirm_pick"), async route => {
    stalePickRequests++;
    await route.fulfill({ status: 409, json: { error: { code: "pick_reservation_changed", message: "Fixture reservation changed." } } });
  }, { times: 1 });
  await open2.locator('[data-test="pick-collected"]').click();
  await admin.locator('[data-test="orders-error"]').waitFor();
  await open2.locator('[data-test="picklist"]').waitFor({ state: "detached" });
  await open2.locator('[data-status="confirmed"]').waitFor();
  await open2.locator('[data-test="order-documents"]').click();
  await open2.locator('[data-test="order-picklist"]').click();
  await open2.locator('[data-test="collect-qty"]').waitFor();
  check("a replaced pick reservation closes the old form and reloads quantities without another write",
    stalePickRequests === 1 && await open2.locator('[data-test="collect-qty"]').inputValue() === "5");
  const collectedInput = open2.locator('[data-test="collect-qty"]');
  const confirmCollected = open2.locator('[data-test="pick-collected"]');
  for (const invalid of ["٣٫٥", "٦"]) {
    await collectedInput.fill(invalid);
    assert(await confirmCollected.isDisabled() && await collectedInput.getAttribute("aria-invalid") === "true");
  }
  await collectedInput.fill("٠");
  assert(await confirmCollected.isDisabled() && await collectedInput.getAttribute("aria-invalid") === "false");
  await collectedInput.fill("٣");
  let pickPosts = 0;
  const countPickPost = request => { if (isFixturePost(request, "confirm_pick")) pickPosts++; };
  admin.on("request", countPickPost);
  try {
    const committed = await fixturePostReply(admin, "confirm_pick", () => confirmCollected.click(), { loseReply: true });
    assert.equal(committed.data.status, "picking");
    assert.equal(committed.body.picked[0].quantity, 3);
    await open2.locator('[data-status="picking"]').waitFor();
    const quickPick = open2.locator('[data-test="order-pick"]');
    await open2.locator('[data-test="pick-result-unconfirmed"]').waitFor();
    await confirmCollected.waitFor({ state: "detached" });
    check("a short pick leaves the order partly picked with the rest still to collect",
      (await open2.locator('[data-test="order-dispatch"]').count()) === 0 && await quickPick.isDisabled());
  await open2.locator('[data-test="order-documents"]').click();
    await open2.locator('[data-test="order-picklist"]').click();
    await open2.locator('[data-test="picked-line"]').waitFor();
    check("a lost partial pick reply shows three staged and two remaining without another confirmation",
      pickPosts === 1 && await quickPick.isDisabled() && await collectedInput.inputValue() === "2" &&
      (await open2.locator('[data-test="picked-line"]').innerText()).includes("× 3"));
    check("Arabic keypad picks stage only the entered whole quantity, leaving the balance open",
      (await open2.locator('[data-test="picked-line"]').innerText()).includes("× 3") &&
      (await open2.locator('[data-test="picklist"]').innerText()).includes("× 2"));
  } finally { admin.off("request", countPickPost); }
  await admin.reload();
  await open2.locator('[data-status="picking"]').waitFor();
  pickPosts = 0;
  admin.on("request", countPickPost);
  try {
    await open2.locator('[data-test="order-pick"]').click();
    await open2.locator('[data-test="picked-line"]').waitFor();
    check("after a reload the remaining-pick button reviews staged and shelf quantities without a write",
      pickPosts === 0 && await collectedInput.inputValue() === "2" &&
      (await open2.locator('[data-test="picked-line"]').innerText()).includes("× 3"));
  } finally { admin.off("request", countPickPost); }
  await shot(admin, "erp-orders-short-pick");
  await checkPrintLocales(admin, open2.locator('[data-test="order-print-picklist"]'), { de: "Kommissionierliste", en: "Pick list", ar: "قائمة الجمع" });
  const remainingPick = await fixturePostReply(admin, "confirm_pick", () => confirmCollected.click());
  assert.equal(remainingPick.body.picked[0].quantity, 2);
  await admin.waitForFunction(() => document.querySelector('[data-status="picked"]'));
  check("a picked order offers dispatch, not another pick", (await open2.locator('[data-test="order-dispatch"]').count()) === 1 && (await open2.locator('[data-test="order-pick"]').count()) === 0);
  await admin.click('[data-test="nav-warehouse"]');
  await admin.waitForSelector('[data-test="warehouse-staging"]');
  check("staging shows the picked pieces with their own total",
    (await admin.locator('[data-test="warehouse-staging"]').innerText()).includes("RAM-001") &&
    (await admin.locator('[data-test="warehouse-staging-on-hand"]').innerText()) === "5");
  await shot(admin, "erp-warehouse-staging");
  await admin.click('[data-test="nav-orders"]');
  await admin.waitForSelector('[data-test="order"]');
  await open2.locator('[data-test="order-more"]').click();
  let cancellationPosts = 0;
  const countCancellations = request => { if (isFixturePost(request, "cancel_order")) ++cancellationPosts; };
  admin.on("request", countCancellations);
  await fixturePostReply(admin, "cancel_order", () => open2.locator('[data-test="order-cancel"]').click(), { replaceReplyStatus: 503 });
  const cancellationPending = admin.locator('[data-test="order-cancel-pending"]');
  await cancellationPending.getByText("100-2", { exact: true }).waitFor();
  assert(await open2.locator('[data-test="order-dispatch"]').isDisabled());
  assert(await open2.locator('[data-test="order-cancel"]').isDisabled());
  const marker = await admin.evaluate(() => {
    const key = Object.keys(sessionStorage).find(key => key.startsWith("smartstock:pending-order-cancellations:"));
    return key ? JSON.parse(sessionStorage.getItem(key)) : [];
  });
  assert.equal(marker.length, 1);
  assert.deepEqual(Object.keys(marker[0]).sort(), ["companyId", "orderId", "orderReference"]);
  assert.equal(marker[0].orderReference, "100-2");
  await admin.reload();
  await cancellationPending.getByText("100-2", { exact: true }).waitFor();
  await open2.locator('[data-test="order-return"]').waitFor();
  assert(await open2.locator('[data-test="order-return"]').isDisabled());
  await cancellationPending.locator('[data-test="order-cancel-check"]').click();
  await admin.locator('[data-test="order-cancel-readback"]').getByText("100-2", { exact: true }).waitFor();
  await admin.waitForSelector('[data-status="return_pending"]');
  assert(await admin.evaluate(() => !Object.keys(sessionStorage).some(key => key.startsWith("smartstock:pending-order-cancellations:"))));
  check("lost cancellation survives refresh and reads the exact staged order without cancelling again", cancellationPosts === 1
    && (await admin.locator('[data-test="order-cancel-readback"]').innerText()).includes("Awaiting return from staging"));
  admin.off("request", countCancellations);
  check("cancelling after pick waits for the confirmed return", (await open2.locator('[data-test="order-return"]').count()) === 1 && (await open2.locator('[data-test="order-cancel"]').count()) === 0);
  await shot(admin, "erp-orders-return-pending");
  await open2.locator('[data-test="order-return"]').click();
  await admin.waitForFunction(() => document.querySelectorAll('[data-status="cancelled"]').length === 2);
  check("confirming the return closes the order", true);
  await admin.click('[data-test="nav-warehouse"]');
  await admin.waitForSelector('[data-test="warehouse-shelf"]');
  check("the confirmed return empties staging", (await admin.locator('[data-test="warehouse-staging"]').count()) === 0);
  await admin.click('[data-test="nav-orders"]');
  await admin.click('[data-test="tab-sellerFiles"]');
  await admin.waitForSelector('[data-test="import-file"]');
  await admin.fill('[data-test="import-seller"]', "Seller A");
  await admin.fill('[data-test="import-marketplace"]', "DE");
  await admin.fill('[data-test="import-file"]', [H, "300-1\ti1\t2026-12-01\tRAM-001\t3", "300-2\ti1\t2026-12-01\tRAM-001\t1"].join("\n"));
  const markedImport = admin.waitForResponse(response => response.request().method() === "POST" && new URL(response.url()).pathname.endsWith(".import_orders"));
  await admin.click('[data-test="import-run"]');
  const markedResponse = await markedImport;
  const markedBody = await markedResponse.json();
  assert.equal(markedResponse.status(), 200, JSON.stringify(markedBody.error));
  assert.equal(markedBody.message.orders_new, 2, JSON.stringify(markedBody.message));
  await admin.click('[data-test="tab-ordersTitle"]');
  const short = admin.locator('[data-test="order"]').filter({ hasText: "300-1" });
  await short.locator('[data-test="order-more"]').click();
  await short.locator('[data-test="order-assemble"]').click();
  await admin.waitForSelector('[data-test="build-short"]');
  check("a build with missing parts says so and leaves the order imported", (await short.locator('[data-test="order-status"]').getAttribute("data-status")) === "imported");
  const build = admin.locator('[data-test="order"]').filter({ hasText: "300-2" });
  await build.locator('[data-test="order-more"]').click();
  await build.locator('[data-test="order-assemble"]').click();
  await admin.waitForSelector('[data-status="assembling"]');
  check("an unpicked build offers picking only", (await build.locator('[data-test="build-pick"]').count()) === 1 && (await build.locator('[data-test="order-confirm"], [data-test="build-complete"]').count()) === 0);
  check("the shortage identifies the missing part and count", (await short.locator('[data-test="build-short"]').innerText()).includes("RAM-001 × 1"));
  await checkPrintLocales(admin, build.locator('[data-test="build-print"]'), { de: "Kommissionierliste Montage", en: "Parts list", ar: "قائمة القطع" });
  await shot(admin, "erp-orders-assembling");
  async function pauseBuild(row) {
    const scans = row.locator('[data-test="build-scans"]');
    await scans.fill("GPU-WRONG");
    check("a different serial cannot be picked", await row.locator('[data-test="build-pick"]').isDisabled());
    await scans.fill("GPU-S1");
    await row.locator('[data-test="build-pick"]').click();
    await row.locator('[data-test="build-fault"]').click();
    const selectedPart = row.locator('[data-test="build-part"]');
    const faultReason = row.locator('[data-test="build-reason"]');
    const faultSerial = row.locator('[data-test="build-serial"]');
    const quarantine = row.locator('[data-test="build-quarantine"]');
    await selectedPart.selectOption("GPU-001");
    await faultSerial.selectOption("GPU-S1");
    await faultReason.fill("GPU inspection");
    assert.equal(await quarantine.isEnabled(), true);
    await selectedPart.selectOption("RAM-001");
    assert.equal(await faultReason.inputValue(), "");
    assert.equal(await faultSerial.count(), 0);
    assert.equal(await quarantine.isDisabled(), true);
    await selectedPart.selectOption("GPU-001");
    assert.equal(await faultSerial.inputValue(), "");
    assert.equal(await quarantine.isDisabled(), true);
    check("switching assembly components clears the old serial and reason before quarantine", true);
    await faultSerial.selectOption("GPU-S1");
    await faultReason.fill("Failed inspection");
    await quarantine.click();
    await row.locator('[data-test="build-paused"]').waitFor();
    check("quarantine pauses completion and retains the failed serial", (await row.innerText()).includes("GPU-S1") && !(await row.locator('[data-test="build-complete"]').count()));
  }
  await pauseBuild(build);
  await build.locator('[data-test="build-replacement"]').fill("GPU-S2");
  await build.locator('[data-test="build-resume"]').click();
  const buildPostBodies = [];
  const watchBuildPost = request => { if (isFixturePost(request, "complete_build")) buildPostBodies.push(request.postDataJSON()); };
  admin.on("request", watchBuildPost);
  try {
    await admin.route(url => url.pathname.endsWith(".build_completion_options"),
      route => route.fulfill({ json: { message: { serial_mode: "serial" } } }), { times: 1 });
    const openSerial = build.locator('[data-test="build-complete"]:enabled');
    await openSerial.waitFor();
    const initialListReads = [];
    const watchListRead = request => {
      if (request.method() === "GET" && new URL(request.url()).pathname.endsWith(".list_orders")) initialListReads.push(true);
    };
    admin.on("request", watchListRead);
    const serialForm = build.locator('[data-test="build-serial-form"]');
    const scan = serialForm.locator('[data-test="build-serial-value"]');
    const confirmSerial = serialForm.locator('[data-test="build-serial-confirm"]');
    try {
      await openSerial.click();
      await scan.fill("invalid serial");
      check("opening the serial scan does not reload the order list or post a completion",
        initialListReads.length === 0 && buildPostBodies.length === 0);
    } finally {
      admin.off("request", watchListRead);
    }
    check("serial-tracked assembly asks for a valid label before sending completion",
      await confirmSerial.isDisabled() && buildPostBodies.length === 0);
    await scan.fill("FINISHED-FIXTURE-001");
    await admin.evaluate(() => {
      const set = Storage.prototype.setItem;
      window.restoreTrackedCompletionSet = () => { Storage.prototype.setItem = set; };
      Storage.prototype.setItem = function (key, value) {
        if (this === sessionStorage && key.startsWith("smartstock:pending-tracked-completion:")) {
          throw new DOMException("Fixture storage unavailable", "QuotaExceededError");
        }
        return set.call(this, key, value);
      };
    });
    await confirmSerial.click();
    await serialForm.locator('[data-test="build-serial-storage-error"]').waitFor();
    check("a scanned completion is not sent if the browser cannot preserve its retry reference",
      buildPostBodies.length === 0 && await scan.inputValue() === "FINISHED-FIXTURE-001");
    await admin.evaluate(() => window.restoreTrackedCompletionSet());

    const sellerInput = admin.locator('[data-test="import-seller"]');
    const marketInput = admin.locator('[data-test="import-marketplace"]');
    const [savedSeller, savedMarket] = await Promise.all([sellerInput.inputValue(), marketInput.inputValue()]);
    const lostCompletion = await fixturePostReply(admin, "complete_build", () => confirmSerial.click(), { replaceReplyStatus: 503 });
    const pendingBuild = admin.locator('[data-test="build-serial-pending"]');
    await pendingBuild.waitFor();
    await admin.reload();
    await pendingBuild.getByText("FINISHED-FIXTURE-001", { exact: true }).waitFor();
    check("a temporary tracked completion error survives reload without a second submission", buildPostBodies.length === 1);
    const replay = await fixturePostReply(admin, "complete_build", () => admin.locator('[data-test="build-serial-retry"]').click(), {
      failNextRead: "list_orders",
    });
    const acknowledged = build.locator('[data-test="build-serial-confirmed"]');
    await acknowledged.getByText("FINISHED-FIXTURE-001", { exact: true }).waitFor();
    await admin.locator('[data-test="orders-refresh"]').waitFor();
    check("retrying a tracked completion reuses the scanned serial and original request",
      JSON.stringify(replay.body) === JSON.stringify(lostCompletion.body) && buildPostBodies.length === 2
        && replay.data.device_serial === "FINISHED-FIXTURE-001"
        && replay.data.work_order === lostCompletion.data.work_order && replay.data.work_order === lostCompletion.body.work_order);
    await admin.locator('[data-test="orders-refresh"]').click();
    await acknowledged.waitFor();
    await admin.locator('[data-test="orders-refresh"]').waitFor({ state: "detached" });
    const recoveryCleared = await admin.evaluate(() => !Object.keys(sessionStorage).some(
      key => key.startsWith("smartstock:pending-tracked-completion:")));
    check("after confirming the serial, a plain order refresh sends no further completion",
      buildPostBodies.length === 2 && recoveryCleared);
    await admin.click('[data-test="tab-sellerFiles"]');
    await sellerInput.fill(savedSeller);
    await marketInput.fill(savedMarket);
  await admin.click('[data-test="tab-ordersTitle"]');
  } finally { admin.off("request", watchBuildPost); }
  await build.locator('[data-status="picked"]').waitFor();
  check("a completed build leaves a picked order that can be dispatched", (await build.locator('[data-test="order-status"]').getAttribute("data-status")) === "picked");
  const inspectionButton = build.locator('[data-test="assembly-inspection-open"]');
  const inspectionPanel = build.locator('[data-test="assembly-inspection-status"]');
  const dispatchRoute = url => url.pathname.endsWith(".dispatch_order");
  const denyDispatch = code => admin.route(dispatchRoute, route => route.fulfill({
    status: 409, json: { error: { code, message: "Fixture dispatch blocked" } },
  }), { times: 1 });
  await denyDispatch("assembly_dispatch_inspection");
  await build.locator('[data-test="order-dispatch"]').click();
  const hold = build.locator('[data-test="assembly-dispatch-block"]');
  await hold.waitFor();
  assert.equal(await hold.innerText(), "Save a complete passing inspection before shipping this build.");
  check("the shipping refusal marks only the affected build without changing its status",
    (await build.locator('[data-test="order-status"]').getAttribute("data-status")) === "picked"
      && (await admin.locator('[data-test="assembly-dispatch-block"]').count()) === 1
      && (await admin.locator('[data-test="orders-error"]').count()) === 0);
  await build.locator('[data-test="assembly-dispatch-review"]').click();
  await inspectionPanel.getByText("No device inspection is recorded yet.", { exact: true }).waitFor();
  check("a completed build shows a missing inspection without claiming clearance",
    await inspectionButton.getAttribute("aria-expanded") === "true"
      && await inspectionPanel.locator('[data-test="assembly-inspection-heading"]').evaluate(heading => document.activeElement === heading)
      && (await short.locator('[data-test="assembly-inspection-open"]').count()) === 0);
  const inspectionRoute = url => url.pathname.endsWith(".latest_assembly_inspection");
  await admin.route(inspectionRoute, async route => {
    const response = await route.fetch();
    const payload = await response.json();
    const latest = { inspection_id: "FIXTURE-INSPECTION", device_serial: "DEVICE-FIXTURE-9", passed: false,
      recorded_at: "2026-12-13 21:10:00", checks: [{ check: "memory", result: "fail", evidence_reference: "MEM-FAIL-9" }] };
    await route.fulfill({ response, json: { ...payload, message: { ...payload.message, latest } } });
  }, { times: 1 });
  await inspectionPanel.locator('[data-test="assembly-inspection-refresh"]').click();
  await inspectionPanel.getByText("The latest inspection failed.", { exact: true }).waitFor();
  check("refreshing inspection shows the failed check and label on the selected device",
    (await inspectionPanel.innerText()).includes("DEVICE-FIXTURE-9")
      && /Memory\s*·\s*Fail/.test(await inspectionPanel.locator('[data-test="assembly-inspection-checks"]').innerText()));
  await inspectionPanel.locator('[data-test="assembly-inspection-refresh"]').click();
  await inspectionPanel.getByText("No device inspection is recorded yet.", { exact: true }).waitFor();
  await inspectionPanel.locator('[data-test="assembly-inspection-record"]').click();
  const inspectionForm = inspectionPanel.locator('[data-test="assembly-inspection-form"]');
  const saveInspection = inspectionForm.locator('[data-test="assembly-inspection-save"]');
  await inspectionForm.locator('[data-test="assembly-inspection-serial"]').fill("DEVICE-FIXTURE-9");
  const fillChecks = async failedCheck => {
    const rows = await inspectionForm.locator("[data-check]").all();
    assert.equal(rows.length, 7);
    for (const row of rows) {
      const checkName = await row.getAttribute("data-check");
      await row.locator('[data-test="assembly-inspection-result"]').selectOption(checkName === failedCheck ? "fail" : "pass");
      await row.locator('[data-test="assembly-inspection-evidence"]').fill(`FIXTURE-${failedCheck ?? "RETEST"}-${checkName}`);
    }
  };
  check("the inspection form will not send partial results", await saveInspection.isDisabled());
  await fillChecks("memory");
  const failedInspection = await fixturePostReply(admin, "record_assembly_inspection", () => saveInspection.click(), { replaceReplyStatus: 503 });
  const retry = inspectionPanel.locator('[data-test="assembly-inspection-retry"]');
  await retry.waitFor();
  const replayed = await fixturePostReply(admin, "record_assembly_inspection", () => retry.click(), { failNextRead: "latest_assembly_inspection" });
  await inspectionPanel.getByText("Could not load the inspection. Try again.", { exact: true }).waitFor();
  check("a temporary assembly inspection error recovers the original failing result despite a history read error",
    failedInspection.data.passed === false && replayed.data.passed === false
      && replayed.data.inspection_id === failedInspection.data.inspection_id
      && JSON.stringify(replayed.body) === JSON.stringify(failedInspection.body)
      && (await inspectionPanel.locator('[data-test="assembly-inspection-confirmed"]').innerText()).includes(failedInspection.data.inspection_id));
  await inspectionPanel.locator('[data-test="assembly-inspection-refresh"]').click();
  await inspectionPanel.getByText("The latest inspection failed.", { exact: true }).waitFor();
  await inspectionPanel.locator('[data-test="assembly-inspection-record"]').click();
  const serialInput = inspectionForm.locator('[data-test="assembly-inspection-serial"]');
  assert.equal(await serialInput.inputValue(), "DEVICE-FIXTURE-9");
  assert(await serialInput.getAttribute("readonly") !== null);
  await fillChecks(null);
  const passedInspection = await fixturePostReply(admin, "record_assembly_inspection", () => saveInspection.click());
  await inspectionPanel.getByText("Latest checks passed. This is not shipment clearance.", { exact: true }).waitFor();
  check("a complete retest preserves the device label and creates a separate inspection", passedInspection.data.passed
    && passedInspection.data.inspection_id !== failedInspection.data.inspection_id && passedInspection.body.device_serial === "DEVICE-FIXTURE-9");
  await build.locator('[data-test="order-more"]').click();
  await inspectionButton.click();
  await inspectionPanel.waitFor({ state: "detached" });
  await build.locator('[data-test="order-more"]').click();
  const shipmentPicker = build.locator('[data-test="shipment-select"]');
  const refreshOrders = admin.locator('[data-test="orders-refresh"]');
  const readyForShipment = await Promise.race([
    build.locator('[data-test="shipment-select"]:enabled').waitFor().then(() => true),
    refreshOrders.waitFor().then(() => false),
  ]);
  // Earlier checks deliberately interrupt list reads. If that read is still
  // pending recovery, take the read-only retry before attempting shipment.
  if (!readyForShipment) {
    const listReply = admin.waitForResponse(r => r.request().method() === "GET" && new URL(r.url()).pathname.endsWith(".list_orders"));
    await refreshOrders.click();
    assert.equal((await listReply).status(), 200);
  }
  await shipmentPicker.click();
  const buildShipment = build.locator('[data-test="shipment-quantities"]');
  await buildShipment.locator("input").fill("1");
  await denyDispatch("assembly_dispatch_serial");
  await buildShipment.locator('button[type="submit"], button:not([type])').click();
  await hold.waitFor();
  assert.equal(await hold.innerText(), "The serial selected for delivery must match the inspected and manufactured unit.");
  check("a definitive serial refusal preserves the split draft without queuing another shipment",
    await buildShipment.locator("input").inputValue() === "1"
      && (await admin.locator('[data-test="shipment-pending"]').count()) === 0
      && (await build.locator('[data-test="order-shipment"]').count()) === 0);
  check("the replacement serial follows the completed build", (await build.innerText()).includes("GPU-S2"));
  await admin.click('[data-test="tab-sellerFiles"]');
  await admin.fill('[data-test="import-file"]', [H, "300-3\ti1\t2026-12-01\tRAM-001\t1"].join("\n"));
  await admin.click('[data-test="import-run"]');
  await admin.click('[data-test="tab-ordersTitle"]');
  const stopped = admin.locator('[data-test="order"]').filter({ hasText: "300-3" });
  await stopped.locator('[data-test="order-more"]').click();
  await stopped.locator('[data-test="order-assemble"]').click();
  await pauseBuild(stopped);
  await stopped.locator('[data-test="build-cancel"]').click();
  await stopped.locator('[data-test="build-cancel-confirm"]').click();
  const returnParts = stopped.locator('[data-test="build-return"]');
  await returnParts.waitFor();
  check("supervisor must inspect parts before returning them", await returnParts.isDisabled());
  const inspectedParts = stopped.locator('[data-test="build-inspect"]');
  await inspectedParts.check();
  assert.equal(await returnParts.isEnabled(), true);
  await stopped.locator('[data-test="build-fault"]').click();
  await stopped.locator('[data-test="build-part"]').selectOption("RAM-001");
  await stopped.locator('[data-test="build-reason"]').fill("Damage during removal");
  await stopped.locator('[data-test="build-quarantine"]').click();
  await stopped.getByText("Damage during removal", { exact: true }).waitFor();
  check("a changed return manifest requires a fresh inspection after damaged parts are quarantined",
    !(await inspectedParts.isChecked()) && (await returnParts.isDisabled()));
  await inspectedParts.check();
  await returnParts.click();
  await stopped.locator('[data-status="cancelled"]').waitFor();
  await admin.click('[data-test="tab-sellerFiles"]');
  await admin.fill('[data-test="import-file"]', [H, "400-1\ti1\t2026-12-01\tRAM-001\t2", "400-2\ti1\t2026-12-01\tRAM-001\t1", "400-3\ti1\t2026-12-01\tRAM-001\t1"].join("\n"));
  await admin.click('[data-test="import-run"]');
  await admin.click('[data-test="tab-ordersTitle"]');
  for (const ref of ["400-1", "400-2", "400-3"]) {
    const row = admin.locator('[data-test="order"]').filter({ hasText: ref });
    await row.locator('[data-test="order-confirm"]').click();
    await admin.waitForFunction((r) => [...document.querySelectorAll('[data-test="order"]')].some((e) => e.textContent.includes(r) && e.querySelector('[data-status="confirmed"]')), ref);
    await row.locator('[data-test="order-pick"]').click();
    await admin.waitForFunction((r) => [...document.querySelectorAll('[data-test="order"]')].some((e) => e.textContent.includes(r) && e.querySelector('[data-status="picked"]')), ref);
    await row.locator('[data-test="order-dispatch"]').click();
    await admin.waitForFunction((r) => [...document.querySelectorAll('[data-test="order"]')].some((e) => e.textContent.includes(r) && e.querySelector('[data-status="dispatched"]')), ref);
  }
  const sold = admin.locator('[data-test="order"]').filter({ hasText: "400-1" });
  check("a dispatched order offers an invoice and a return but no print yet", (await sold.locator('[data-test="invoice-issue"]').count()) === 1 && (await sold.locator('[data-test="invoice-print"]').count()) === 0);
  let accidentalReturnRequests = 0;
  const watchAccidentalReturn = request => { if (isFixturePost(request, "return_shipment")) accidentalReturnRequests++; };
  admin.on("request", watchAccidentalReturn);
  const originalLanguage = await admin.locator('[data-test="locale"]').inputValue();
  try {
    const warned = [];
    const inlineNotes = [];
    for (const [language, scope, finance, direction] of [
      ["en", "whole uninvoiced shipment", "Finance", "ltr"],
      ["ar", "كامل الشحنة غير المفوترة", "القسم المالي", "rtl"],
      ["de", "gesamte noch nicht fakturierte Lieferung", "Buchhaltung", "ltr"],
    ]) {
      await admin.selectOption('[data-test="locale"]', language);
      inlineNotes.push((await sold.locator('[data-test="prebilling-return-guidance"]').innerText()).includes(finance));
      const warning = admin.waitForEvent("dialog");
      await sold.locator('[data-test="order-more"]').click();
      const clickReturn = sold.locator('[data-test="shipment-return"]').click();
      const dialog = await warning;
      const message = dialog.message();
      await dialog.dismiss();
      await clickReturn;
      warned.push(message.includes("400-1") && message.includes(scope) && message.includes(finance) &&
        await admin.locator("html").getAttribute("dir") === direction);
    }
    check("an uninvoiced multi-unit return warns in three languages and cancellation posts nothing",
      warned.every(Boolean) && accidentalReturnRequests === 0 && await sold.locator('[data-status="dispatched"]').count() === 1);
    check("a prebilling partial-return note appears only on the affected multi-unit shipment and sends no return",
      inlineNotes.every(Boolean) && accidentalReturnRequests === 0 &&
      await admin.locator('[data-test="order"]').filter({ hasText: "400-2" }).locator('[data-test="prebilling-return-guidance"]').count() === 0);
  } finally {
    await admin.selectOption('[data-test="locale"]', originalLanguage);
    admin.off("request", watchAccidentalReturn);
  }
  await sold.locator('[data-test="invoice-issue"]').click();
  await admin.waitForSelector('[data-test="invoice-panel"]');
  await sold.locator('[data-test="invoice-print"]').waitFor({ state: "attached" });
  assert.equal(await sold.locator('[data-test="prebilling-return-guidance"]').count(), 0);
  check("the invoice shows its number, total and that it waits for accounting", (await sold.locator('[data-test="invoice-panel"]').innerText()).includes("20.00") && (await sold.locator('[data-test="invoice-sync"]').innerText()).includes("Waiting"));
  await shot(admin, "erp-orders-invoice");
  await checkPrintLocales(admin, sold.locator('[data-test="invoice-print"]'), { de: "Rechnung", en: "Invoice", ar: "فاتورة" });
  await checkPrintLocales(admin, sold.locator('[data-test="order-print-delivery"]'), { de: "Lieferschein", en: "Delivery note", ar: "إشعار التسليم" });
  let retryPosts = 0;
  const observeRetry = request => { if (isFixturePost(request, "retry_transfer")) retryPosts++; };
  admin.on("request", observeRetry);
  try {
    const lostTransfer = await fixturePostReply(admin, "retry_transfer",
      () => sold.locator('[data-test="transfer-retry"]').click(), { replaceReplyStatus: 503 });
    await sold.locator('[data-test="transfer-unverified"]').waitFor();
    assert(await sold.locator('[data-test="transfer-retry"]').isDisabled());
    assert.equal(await sold.locator('[data-test="invoice-external"]').count(), 0);
    const savedTransfer = admin.waitForRequest(request => request.method() === "GET"
      && new URL(request.url()).pathname.endsWith(".get_invoice"));
    await sold.locator('[data-test="transfer-refresh"]').click();
    const read = await savedTransfer;
    await sold.locator('[data-test="invoice-external"]').filter({ hasText: lostTransfer.data.external_reference }).waitFor();
    check("a temporary accounting retry error requires reading the saved invoice before any resend",
      retryPosts === 1 && new URL(read.url()).searchParams.has("order_id")
      && (await sold.locator('[data-test="invoice-number"]').innerText()) === lostTransfer.body.invoice
      && await sold.locator('[data-test="transfer-unverified"]').count() === 0);
  } finally { admin.off("request", observeRetry); }
  await admin.waitForFunction(() => document.querySelector('[data-test="invoice-sync"]')?.textContent.includes("Sent to accounting"));
  check("reading the recorded transfer shows it as sent with the accounting reference", (await sold.locator('[data-test="invoice-external"]').innerText()).includes("MOCK-EXT-1") && (await sold.locator('[data-test="transfer-retry"]').count()) === 0);
  const unclear = admin.locator('[data-test="order"]').filter({ hasText: "400-3" });
  await unclear.locator('[data-test="invoice-issue"]').click();
  await admin.waitForFunction(() => [...document.querySelectorAll('[data-test="invoice-sync"]')].some((e) => e.textContent.includes("Finance")));
  check("an unclear transfer asks what happened to the earlier attempt before sending again", (await unclear.locator('[data-test="transfer-earlier"]').count()) === 1);
  const earlierAttempt = unclear.locator('[data-test="transfer-earlier"]');
  const externalReference = unclear.locator('[data-test="transfer-reference"]');
  const reconcile = unclear.locator('[data-test="transfer-retry"]');
  check("a reconciliation never assumes that the earlier attempt failed", await earlierAttempt.inputValue() === "" && await reconcile.isDisabled());
  await shot(admin, "erp-orders-reconcile");
  await earlierAttempt.selectOption("posted");
  await externalReference.fill("   ");
  check("confirming an earlier posting requires a nonblank reference", await reconcile.isDisabled());
  await externalReference.fill("DRAFT-REFERENCE");
  await sold.locator('[data-test="order-documents"]').click();
  await sold.locator('[data-test="invoice-show"]').click();
  await unclear.locator('[data-test="order-documents"]').click();
  await unclear.locator('[data-test="invoice-show"]').click();
  check("reopening an invoice clears its unsent reconciliation decision", await earlierAttempt.inputValue() === "" && await reconcile.isDisabled());
  await earlierAttempt.selectOption("posted");
  check("reopening an invoice clears its unsent reference", await externalReference.inputValue() === "" && await reconcile.isDisabled());
  await externalReference.fill("  EXT-OLD  ");
  await reconcile.click();
  await admin.waitForFunction(() => [...document.querySelectorAll('[data-test="invoice-external"]')].some((e) => e.textContent.includes("EXT-OLD")));
  check("a posted earlier attempt is confirmed with its own reference", true);
  await unclear.locator('[data-test="order-more"]').click();
  const selectReturn = unclear.locator('[data-test="return-select-lines"]');
  await unclear.locator('[data-test="return-select-lines"]:enabled').waitFor();
  const returnReads = [];
  const observeReturnReads = request => {
    const method = new URL(request.url()).pathname.split(".").at(-1);
    if (["returnable_items", "list_orders", "return_shipment"].includes(method)) {
      returnReads.push([request.method(), method]);
    }
  };
  admin.on("request", observeReturnReads);
  try {
    const returnItems = url => url.pathname.endsWith(".returnable_items");
    await admin.route(returnItems, route => route.fulfill({
      status: 503, json: { error: { code: "server", message: "Temporary fixture return lookup interruption." } },
    }), { times: 1 });
    const failure = admin.waitForResponse(response => returnItems(new URL(response.url())) && response.status() === 503);
    await selectReturn.click();
    await failure;
    await admin.locator('[data-test="orders-error"]').waitFor();
    assert.equal(await unclear.locator('[data-test="return-quantities"]').count(), 0);
    await unclear.locator('[data-test="order-more"]').click();
    await selectReturn.click();
    await unclear.locator('[data-test="return-quantities"]').waitFor();
    check("a failed return item read retries only that lookup without reloading orders or posting a return",
      JSON.stringify(returnReads) === JSON.stringify([["GET", "returnable_items"], ["GET", "returnable_items"]]) &&
      await admin.locator('[data-test="orders-refresh-error"]').count() === 0);
  } finally { admin.off("request", observeReturnReads); }
  const keypadReturn = unclear.locator('[data-test="return-line-quantity"]');
  const submitKeypadReturn = unclear.locator('[data-test="return-selected-submit"]');
  await keypadReturn.fill("١٫٥");
  assert(await submitKeypadReturn.isDisabled());
  await keypadReturn.fill("۱");
  const keypadReceipt = await fixturePostReply(admin, "return_shipment", () => submitKeypadReturn.click());
  check("a keypad quantity posts exactly one selected return unit to quarantine",
    keypadReceipt.body.lines.length === 1 && keypadReceipt.body.lines[0].quantity === 1 && !!keypadReceipt.data.delivery_return);
  await sold.locator('[data-test="order-more"]').click();
  await sold.locator('[data-test="return-select-lines"]').click();
  await sold.getByRole("checkbox", { name: "RETURN-MOCK-2" }).check();
  const importSeller = await admin.locator('[data-test="import-seller"]').inputValue();
  const importMarket = await admin.locator('[data-test="import-marketplace"]').inputValue();
  const firstReturn = await fixturePostReply(admin, "return_shipment",
    () => sold.getByRole("button", { name: "Receive return into quarantine", exact: true }).last().click(), { replaceReplyStatus: 503 });
  const pendingReturn = admin.locator('[data-test="return-receipt-pending"]');
  await pendingReturn.getByText("400-1", { exact: true }).waitFor();
  await admin.reload();
  await pendingReturn.getByText("400-1", { exact: true }).waitFor();
  await sold.locator('[data-status="return_inspection"]').waitFor();
  assert(await sold.locator('[data-test="return-restock"]').isDisabled());
  const replayedReturn = await fixturePostReply(admin, "return_shipment",
    () => pendingReturn.locator('[data-test="return-receipt-retry"]').click());
  await pendingReturn.waitFor({ state: "detached" });
  assert.deepEqual(replayedReturn.body, firstReturn.body);
  assert.deepEqual(firstReturn.body.lines[0].serial_numbers, ["RETURN-MOCK-2"]);
  await admin.locator('[data-test="return-receipt-confirmed"]').getByText(firstReturn.data.delivery_return, { exact: true }).waitFor();
  check("a temporary server error after a serialized return keeps its original quarantine voucher and serial after reload",
    replayedReturn.data.delivery_return === firstReturn.data.delivery_return);
  await sold.locator('[data-status="return_inspection"]').waitFor();
  check("an invoiced return waits in quarantine without a credit note", (await sold.locator('[data-test="credit-note"]').count()) === 0);
  await sold.locator('[data-test="return-shelf"]').selectOption({ index: 1 });
  let inspectionWrites = 0;
  const watchInspectionWrites = request => { if (isFixturePost(request, "inspect_return")) ++inspectionWrites; };
  admin.on("request", watchInspectionWrites);
  const inspectionStoragePrefix = "smartstock:return-inspection-status:";
  await admin.evaluate(prefix => {
    const save = Storage.prototype.setItem;
    Storage.prototype.setItem = function (key, value) {
      if (this === sessionStorage && key.startsWith(prefix)) throw new Error("Fixture inspection storage unavailable");
      return save.call(this, key, value);
    };
    window.restoreInspectionStorage = () => { Storage.prototype.setItem = save; };
  }, inspectionStoragePrefix);
  await sold.locator('[data-test="return-restock"]').click();
  const storageAlert = admin.locator('[data-test="return-inspection-storage"]');
  await storageAlert.waitFor();
  check("an unreadable or unsavable inspection reference prevents sending an approval",
    inspectionWrites === 0 && await sold.locator('[data-test="return-restock"]').isDisabled());
  await admin.evaluate(() => window.restoreInspectionStorage());
  await storageAlert.locator('[data-test="return-inspection-storage-recheck"]').click();
  await storageAlert.waitFor({ state: "detached" });
  let savedBeforeSend;
  const trackReference = url => url.pathname.endsWith(".inspect_return");
  await admin.route(trackReference, async route => {
    savedBeforeSend = await admin.evaluate(prefix => Object.entries(sessionStorage)
      .find(([key]) => key.startsWith(prefix))?.[1], inspectionStoragePrefix);
    await route.continue();
  }, { times: 1 });
  const writtenInspection = await fixturePostReply(admin, "inspect_return",
    () => sold.locator('[data-test="return-restock"]').click(), { loseReply: true });
  const storedTarget = JSON.parse(savedBeforeSend);
  check("the original quarantine receipt is saved before sending inspection and stores no write decision",
    storedTarget.delivery_return === firstReturn.data.delivery_return &&
    storedTarget.order_id === firstReturn.body.order_id &&
    !Object.hasOwn(storedTarget, "disposition") && !Object.hasOwn(storedTarget, "operation_reference"));
  const waitingInspection = admin.locator('[data-test="return-inspection-pending"]');
  await waitingInspection.getByText(firstReturn.data.delivery_return, { exact: true }).waitFor();
  assert(await sold.locator('[data-test="return-restock"]').isDisabled());
  await admin.reload();
  await waitingInspection.getByText(firstReturn.data.delivery_return, { exact: true }).waitFor();
  const returnHistoryEndpoint = url => url.pathname.endsWith(".return_history");
  await admin.route(returnHistoryEndpoint, route => route.fulfill({ json: { message: { returns: [] } } }), { times: 1 });
  const historyRead = admin.waitForResponse(response => returnHistoryEndpoint(new URL(response.url())));
  await waitingInspection.locator('[data-test="return-inspection-recheck"]').click();
  await historyRead;
  await waitingInspection.locator('[data-test="return-inspection-recheck"]').click();
  const recordedInspection = admin.locator('[data-test="return-inspection-recorded"]');
  await recordedInspection.getByText(writtenInspection.data.credit_note, { exact: true }).waitFor();
  await recordedInspection.getByText(firstReturn.data.delivery_return, { exact: true }).waitFor();
  await waitingInspection.waitFor({ state: "detached" });
  const savedInspectionKey = "smartstock:return-inspection-status:";
  assert(await admin.evaluate(prefix => !Object.keys(sessionStorage).some(key => key.startsWith(prefix)), savedInspectionKey));
  check("an uncertain return inspection survives reload and reads the original quarantine voucher without a second approval", inspectionWrites === 1);
  admin.off("request", watchInspectionWrites);
  await sold.locator('[data-status="partially_returned"]').waitFor();
  await sold.locator('[data-test="order-more"]').click();
  await sold.getByRole("button", { name: "Return history" }).click();
  const history = sold.locator('[data-test="return-history"]');
  await history.getByText("ACC-SINV-MOCK-CR-1", { exact: true }).waitFor();
  await history.getByText("RETURN-MOCK-2", { exact: true }).waitFor();
  check("a partial return records the serial selected by the operator", true);
  await sold.locator('[data-test="order-more"]').click();
  await sold.locator('[data-test="shipment-return"]').click();
  await sold.locator('[data-test="return-scrap"]').click();
  await admin.waitForFunction(() => [...document.querySelectorAll('[data-test="order"]')].some((e) => e.textContent.includes("400-1") && e.querySelector('[data-status="returned"]')));
  check("returning an invoiced shipment shows the credit note", (await sold.locator('[data-test="credit-note"]').count()) === 1);
  await history.getByText("ACC-SINV-MOCK-CR-2", { exact: true }).waitFor();
  check("return history preserves both installment credit notes", (await history.locator("li").count()) === 2);
  await shot(admin, "erp-orders-returned");
  const plain = admin.locator('[data-test="order"]').filter({ hasText: "400-2" });
  await plain.locator('[data-test="order-more"]').click();
  const plainReceipt = await fixturePostReply(admin, "return_shipment", () =>
    plain.locator('[data-test="shipment-return"]').click());
  const scrapPlain = plain.locator('[data-test="return-scrap"]');
  await scrapPlain.waitFor();
  let plainInspectionPosts = 0;
  const watchPlainInspection = request => { if (isFixturePost(request, "inspect_return")) plainInspectionPosts++; };
  const plainInspection = url => url.pathname.endsWith(".inspect_return");
  await admin.route(plainInspection, async route => {
    const real = await route.fetch();
    const payload = await real.json();
    assert.equal(real.ok(), true);
    payload.message.delivery_return = "OTHER-QUARANTINE-VOUCHER";
    await route.fulfill({ response: real, json: payload });
  }, { times: 1 });
  admin.on("request", watchPlainInspection);
  try {
    await scrapPlain.click();
    const pending = admin.locator('[data-test="return-inspection-pending"]');
    await pending.waitFor();
    assert(await scrapPlain.isDisabled());
    const readInspection = pending.locator('[data-test="return-inspection-recheck"]');
    await readInspection.click();
    await pending.waitFor({ state: "detached" });
    const recorded = admin.locator('[data-test="return-inspection-recorded"]');
    await recorded.waitFor();
    check("a successful inspection reply for a different quarantine voucher requires read-back without a second approval",
      plainInspectionPosts === 1 && (await recorded.innerText()).includes(plainReceipt.data.delivery_return)
        && !(await recorded.innerText()).includes("OTHER-QUARANTINE-VOUCHER"));
  } finally { admin.off("request", watchPlainInspection); }
  await admin.waitForFunction(() => [...document.querySelectorAll('[data-test="order"]')].some((e) => e.textContent.includes("400-2") && e.querySelector('[data-status="returned"]')));
  check("an uninvoiced shipment returns without a credit note", (await plain.locator('[data-test="credit-note"]').count()) === 0);
  await admin.click('[data-test="tab-sellerFiles"]');
  await admin.fill('[data-test="import-seller"]', importSeller);
  await admin.fill('[data-test="import-marketplace"]', importMarket);
  await admin.fill('[data-test="import-file"]', [H, "400-4\ti1\t2026-12-01\tRAM-001\t3"].join("\n"));
  await admin.click('[data-test="import-run"]');
  await admin.click('[data-test="tab-ordersTitle"]');
  const split = admin.locator('[data-test="order"]').filter({ hasText: "400-4" });
  await split.locator('[data-test="order-confirm"]').click();
  await split.locator('[data-test="order-pick"]').click();
  await split.locator('[data-test="pick-scan-serials"]').fill("SCAN-001\nSCAN-002\nSCAN-003");
  const scanRequest = admin.waitForRequest((req) => req.method() === "POST" && req.url().endsWith("confirm_pick"));
  await split.locator('[data-test="pick-collected"]').click();
  const submittedSerials = (await scanRequest).postDataJSON().picked[0].serial_numbers;
  check("scanning the pick list submits the selected serials", submittedSerials.join(",") === "SCAN-001,SCAN-002,SCAN-003");
  await split.locator('[data-test="order-more"]').click();
  await split.locator('[data-test="shipment-select"]').click();
  const shipmentForm = split.locator('[data-test="shipment-quantities"]');
  const shipmentQuantity = shipmentForm.locator('[data-test="shipment-line-quantity"]');
  const submitShipment = shipmentForm.locator('button:not([type])');
  await shipmentQuantity.fill("١٫٥");
  assert(await submitShipment.isDisabled());
  await shipmentQuantity.fill("۱");
  const splitShipment = await fixturePostReply(admin, "dispatch_order", () => submitShipment.click(), { replaceReplyStatus: 503 });
  assert.deepEqual(splitShipment.body.lines.map(line => line.quantity), [1]);
  await split.locator('[data-test="order-status"][data-status="partially_dispatched"]').waitFor();
  const pendingFirstShipment = admin.locator('[data-test="shipment-pending"]');
  await pendingFirstShipment.waitFor();
  const firstShipmentMarker = await admin.evaluate(() => Object.entries(sessionStorage)
    .find(([key]) => key.startsWith("smartstock:pending-shipment:"))?.[1]);
  await admin.addInitScript(() => {
    const flag = "smartstock:test-hide-dispatch-marker-once";
    if (sessionStorage.getItem(flag) !== "yes") return;
    sessionStorage.removeItem(flag);
    const original = Storage.prototype.getItem;
    Storage.prototype.getItem = function (key) {
      if (this === sessionStorage && key.startsWith("smartstock:pending-shipment:")) {
        Storage.prototype.getItem = original;
        throw new Error("Temporary marker read failure");
      }
      return original.call(this, key);
    };
  });
  await admin.evaluate(() => sessionStorage.setItem("smartstock:test-hide-dispatch-marker-once", "yes"));
  await admin.reload();
  const prematurePosts = [];
  const watchPrematurePost = req => { if (isFixturePost(req, "dispatch_order")) prematurePosts.push(req); };
  admin.on("request", watchPrematurePost);
  try {
    const remainder = split.locator('[data-test="shipment-dispatch-remaining"]');
    await remainder.waitFor();
    assert.equal(await pendingFirstShipment.count(), 0);
    await remainder.click();
    await pendingFirstShipment.waitFor();
    const currentMarker = await admin.evaluate(() => Object.entries(sessionStorage)
      .find(([key]) => key.startsWith("smartstock:pending-shipment:"))?.[1]);
    check("shipment start restores an existing reference after a transient storage read failure without a dispatch",
      firstShipmentMarker && firstShipmentMarker === currentMarker && prematurePosts.length === 0 &&
      await split.locator('[data-test="shipment-quantities"]').count() === 0);
  } finally { admin.off("request", watchPrematurePost); }
  const dispatchResultRoute = url => url.pathname.endsWith(".dispatch_result");
  const verifyFirstShipment = admin.locator('[data-test="shipment-check"]');
  const dispatchReadScope = {
    company_id: splitShipment.body.company_id, order_id: splitShipment.body.order_id,
    operation_reference: splitShipment.body.operation_reference,
  };
  const readOps = [];
  const observeShipmentReadback = req => {
    if (req.method() === "POST" || dispatchResultRoute(new URL(req.url()))) readOps.push(req);
  };
  admin.on("request", observeShipmentReadback);
  try {
    await admin.route(dispatchResultRoute, route => route.fulfill({
      status: 200, json: { message: { ...dispatchReadScope, status: "unconfirmed" } },
    }), { times: 1 });
    await verifyFirstShipment.click();
    await admin.locator('[data-test="shipment-unconfirmed"]').waitFor();
    assert.equal(await pendingFirstShipment.count(), 1);
    await admin.route(dispatchResultRoute, async route => {
      const real = await route.fetch();
      const data = await real.json();
      await route.fulfill({ response: real, json: { message: { ...data.message, order_id: "WRONG-ORDER" } } });
    }, { times: 1 });
    await verifyFirstShipment.click();
    await admin.locator('[data-test="orders-error"]').waitFor();
    assert.equal(await pendingFirstShipment.count(), 1);
    await admin.evaluate(() => {
      const original = Storage.prototype.getItem;
      Storage.prototype.getItem = function (key) {
        if (this === sessionStorage && key.startsWith("smartstock:pending-shipment:")) throw new Error("Marker unavailable");
        return original.call(this, key);
      };
      window.restoreShipmentKeyRead = () => { Storage.prototype.getItem = original; };
    });
    try {
      await verifyFirstShipment.click();
      await admin.locator('[data-test="shipment-recorded"]').getByText(new RegExp(splitShipment.data.delivery_note)).waitFor();
      await admin.locator('[data-test="shipment-storage-error"]').waitFor();
      check("the recorded shipment remains visible and retry stays disabled when its reference cannot be cleared",
        await pendingFirstShipment.count() === 1 && await admin.locator('[data-test="shipment-retry"]').isDisabled());
    } finally { await admin.evaluate(() => window.restoreShipmentKeyRead?.()); }
    const listRoute = url => url.pathname.endsWith(".list_orders");
    await admin.route(listRoute, route => route.fulfill({
      status: 403, json: { error: { code: "permission_denied", message: "Orders are not allowed." } },
    }), { times: 1 });
    await admin.reload();
    await admin.locator('[data-test="orders-refresh-error"]').waitFor();
    assert.equal(await verifyFirstShipment.count(), 0);
    await admin.route(listRoute, route => route.fulfill({
      status: 503, json: { error: { code: "server", message: "Temporary order list outage." } },
    }), { times: 1 });
    await admin.reload();
    await admin.locator('[data-test="orders-refresh-error"]').waitFor();
    assert(await admin.locator('[data-test="shipment-retry"]').isDisabled());
    assert.equal(await split.count(), 0);
    let listReads = 0;
    const observeListReads = req => { if (listRoute(new URL(req.url()))) listReads++; };
    admin.on("request", observeListReads);
    try {
      await verifyFirstShipment.click();
      await pendingFirstShipment.waitFor({ state: "detached" });
      check("a temporary order list failure still allows exact shipment readback without refreshing the list or shipping",
        listReads === 0 && await admin.locator('[data-test="orders-refresh-error"]').count() === 1 &&
        (await admin.locator('[data-test="shipment-recorded"]').innerText()).includes(splitShipment.data.delivery_note) &&
        await split.count() === 0);
    } finally { admin.off("request", observeListReads); }
    await admin.locator('[data-test="orders-refresh"]').click();
    await split.waitFor();
    check("checking a pending split shipment retains its reference until the exact recorded delivery is read without a POST",
      readOps.length === 4 && readOps.every(req => req.method() === "GET" &&
        JSON.stringify(Object.fromEntries(new URL(req.url()).searchParams)) === JSON.stringify(dispatchReadScope)) &&
      (await split.locator('[data-test="order-shipment"]').count()) === 1);
  } finally { admin.off("request", observeShipmentReadback); }
  const firstShipment = split.locator('[data-test="order-shipment"]').first();
  await split.locator('[data-test="order-more"]').click();
  const issueSplitInvoice = () => split.locator('[data-test="shipment-actions"]').filter({ has: admin.locator(':visible') }).first().getByRole("button", { name: "Issue invoice", exact: true }).click();
  let blockedIssueRequests = 0;
  const observeBlockedInvoice = request => {
    if (isFixturePost(request, "issue_invoice")) blockedIssueRequests++;
  };
  admin.on("request", observeBlockedInvoice);
  try {
    await admin.evaluate(() => {
      const before = Storage.prototype.setItem;
      Storage.prototype.setItem = function (key, value) {
        if (this === sessionStorage && key.startsWith("smartstock:pending-sales-invoice:")) throw new Error("Fixture storage blocked");
        return before.call(this, key, value);
      };
      window.restoreInvoiceMarkerStorage = () => { Storage.prototype.setItem = before; };
    });
    await issueSplitInvoice();
    await admin.locator('[data-test="invoice-issue-storage"]').waitFor();
    check("blocked browser storage prevents sending an untracked invoice issue", blockedIssueRequests === 0);
  } finally {
    admin.off("request", observeBlockedInvoice);
    await admin.evaluate(() => window.restoreInvoiceMarkerStorage?.());
  }
  await split.locator('[data-test="order-more"]').click();
  const recordedSplitInvoice = await fixturePostReply(admin, "issue_invoice",
    () => issueSplitInvoice(), { replaceReplyStatus: 503 });
  const checkSplitInvoice = admin.locator('[data-test="invoice-issue-check"]');
  await checkSplitInvoice.waitFor();
  await split.locator('[data-test="order-more"]').click();
  assert(await split.locator('[data-test="shipment-actions"]:visible').first().getByRole("button", { name: "Issue invoice", exact: true }).isDisabled());
  const splitInvoiceMarker = await admin.evaluate(() => Object.entries(sessionStorage)
    .find(([key]) => key.startsWith("smartstock:pending-sales-invoice:"))?.[1]);
  assert.deepEqual(JSON.parse(splitInvoiceMarker), {
    orderId: recordedSplitInvoice.body.order_id, shipmentId: recordedSplitInvoice.body.shipment_id,
  });
  await admin.reload();
  await split.locator('[data-test="order-more"]').click();
  await checkSplitInvoice.waitFor();
  await admin.route(url => url.pathname.endsWith(".get_invoice"), async route => {
    const response = await route.fetch();
    const body = await response.json();
    body.message.shipment_id = "MOCK-DIFFERENT-SHIPMENT";
    await route.fulfill({ response, json: body });
  }, { times: 1 });
  await checkSplitInvoice.click();
  await admin.locator('[data-test="orders-error"]').waitFor();
  assert.equal(await split.locator('[data-test="invoice-panel"]').count(), 0);
  assert.equal(await checkSplitInvoice.count(), 1);
  const splitInvoiceRead = admin.waitForRequest(request => request.method() === "GET"
    && new URL(request.url()).pathname.endsWith(".get_invoice"));
  await checkSplitInvoice.click();
  const splitReadQuery = new URL((await splitInvoiceRead).url()).searchParams;
  const invoicePanel = split.locator('[data-test="invoice-panel"]');
  await invoicePanel.getByText(recordedSplitInvoice.data.invoice, { exact: true }).waitFor();
  check("after a temporary server error an invoice for a split shipment is recovered by exact read-back",
    splitReadQuery.get("order_id") === recordedSplitInvoice.body.order_id
    && splitReadQuery.get("shipment_id") === recordedSplitInvoice.body.shipment_id
    && (await invoicePanel.innerText()).includes(recordedSplitInvoice.data.delivery_note)
    && await checkSplitInvoice.count() === 0);
  await invoicePanel.locator('p:has([data-test="invoice-number"])').getByText(/10\.00 EUR/).waitFor();
  const firstInvoice = await invoicePanel.locator('[data-test="invoice-number"]').innerText();
  const remainingButton = split.locator('[data-test="shipment-dispatch-remaining"]');
  let rejectedDispatchWrites = 0;
  const recordRejectedDispatch = request => { if (isFixturePost(request, "dispatch_order")) rejectedDispatchWrites++; };
  admin.on("request", recordRejectedDispatch);
  try {
    const options = url => url.pathname.endsWith(".shipment_options");
    await admin.route(options, async route => {
      const real = await route.fetch();
      const response = await real.json();
      assert(real.ok());
      response.message.order_id = "UNRELATED-FIXTURE-ORDER";
      await route.fulfill({ response: real, json: response });
    }, { times: 1 });
    const wrongOptions = admin.waitForResponse(response => options(new URL(response.url())) && response.ok());
    await remainingButton.click();
    await wrongOptions;
    await admin.locator('[data-test="orders-error"]').waitFor();
    check("remaining shipment rejects a different order's quantities without sending a dispatch",
      rejectedDispatchWrites === 0 && await split.locator('[data-test="order-shipment"]').count() === 1 &&
      await admin.locator('[data-test="shipment-pending"]').count() === 0);
    const form = split.locator('[data-test="shipment-quantities"]');
    assert.equal(await form.count(), 0);
    await remainingButton.click();
    await form.waitFor();
    check("reviewing the remainder shows staged quantities without dispatching them",
      rejectedDispatchWrites === 0 && (await form.locator('[data-test="shipment-line-quantity"]').inputValue()) === "2" &&
      await split.locator('[data-test="order-shipment"]').count() === 1 &&
      await admin.locator('[data-test="shipment-pending"]').count() === 0);
  } finally { admin.off("request", recordRejectedDispatch); }
  let postedRemainder;
  await admin.route(url => url.pathname.endsWith(".dispatch_order"), async route => {
    const real = await route.fetch();
    const response = await real.json();
    assert(real.ok());
    postedRemainder = response.message;
    response.message = { ...postedRemainder, operation_reference: splitShipment.data.operation_reference };
    await route.fulfill({ response: real, json: response });
  }, { times: 1 });
  const confirmRemainder = split.locator('[data-test="shipment-quantities"]').locator('button:not([type])');
  const wrongAck = await fixturePostReply(admin, "dispatch_order", () => confirmRemainder.click());
  await split.locator('[data-test="order-status"][data-status="dispatched"]').waitFor();
  const pendingDispatch = admin.locator('[data-test="shipment-pending"]');
  await pendingDispatch.waitFor();
  await admin.reload();
  await pendingDispatch.waitFor();
  const recoveredRemainder = await fixturePostReply(admin, "dispatch_order",
    () => admin.locator('[data-test="shipment-retry"]').click());
  await pendingDispatch.waitFor({ state: "detached" });
  check("an acknowledgement for a different dispatch reference keeps the exact shipment retry after reload",
    wrongAck.data.operation_reference !== wrongAck.body.operation_reference &&
    JSON.stringify(recoveredRemainder.body) === JSON.stringify(wrongAck.body) &&
    recoveredRemainder.data.shipment_id === postedRemainder.shipment_id &&
    recoveredRemainder.data.delivery_note === postedRemainder.delivery_note &&
    await split.locator('[data-test="order-shipment"]').count() === 2);
  await split.locator('[data-test="shipment-invoice"]').click();
  await invoicePanel.locator('p:has([data-test="invoice-number"])').getByText(/20\.00 EUR/).waitFor();
  const secondInvoice = await invoicePanel.locator('[data-test="invoice-number"]').innerText();
  check("two shipments list separate invoices for their shipped quantities", secondInvoice !== firstInvoice);
  const returnPickerA = split.locator('[data-test="shipment-actions"]:visible').first().getByRole("button", { name: "Select items to return", exact: true });
  const secondShipment = split.locator('[data-test="order-shipment"]').last();
  const returnPickerB = split.locator('[data-test="shipment-actions"]:visible').last().getByRole("button", { name: "Select items to return", exact: true });
  const secondNote = await secondShipment.locator("p .code").first().innerText();
  const splitReturn = split.locator('[data-test="return-quantities"]');
  let splitReturnWrites = 0;
  const watchSplitReturns = request => { if (isFixturePost(request, "return_shipment")) splitReturnWrites++; };
  admin.on("request", watchSplitReturns);
  try {
    await split.locator('[data-test="order-more"]').click();
    await returnPickerA.click();
    await splitReturn.getByText(recordedSplitInvoice.data.delivery_note, { exact: true }).waitFor();
    await splitReturn.locator('[data-test="return-line-quantity"]').fill("1");
    await splitReturn.locator('[data-test="return-selected-submit"]:enabled').waitFor();
    await admin.route(url => url.pathname.endsWith(".returnable_items"), route => route.fulfill({
      status: 503, json: { error: { code: "server", message: "Temporary second shipment lookup interruption." } },
    }), { times: 1 });
    await split.locator('[data-test="order-more"]').click();
    await returnPickerB.click();
    await admin.locator('[data-test="orders-error"]').waitFor();
    assert.equal(await splitReturn.count(), 0);
    const wrongShipment = recordedSplitInvoice.body.shipment_id;
    await admin.route(url => url.pathname.endsWith(".returnable_items"), async route => {
      const result = await route.fetch();
      const body = await result.json();
      body.message.shipment_id = wrongShipment;
      await route.fulfill({ response: result, json: body });
    }, { times: 1 });
    const mismatched = admin.waitForResponse(response =>
      new URL(response.url()).pathname.endsWith(".returnable_items") && response.ok());
    await split.locator('[data-test="order-more"]').click();
    await returnPickerB.click();
    await mismatched;
    await admin.locator('[data-test="orders-error"]').waitFor();
    check("a successful return response naming a different shipment cannot open an editable form",
      await splitReturn.count() === 0 && splitReturnWrites === 0);
    const readSecondReturn = admin.waitForResponse(response =>
      new URL(response.url()).pathname.endsWith(".returnable_items") && response.ok());
    await split.locator('[data-test="order-more"]').click();
    await returnPickerB.click();
    const returnQuery = new URL((await readSecondReturn).url()).searchParams;
    await splitReturn.getByText(secondNote, { exact: true }).waitFor();
    check("a failed return shipment switch hides the old quantity and a retry reads only the new shipment",
      returnQuery.get("order_id") === recordedSplitInvoice.body.order_id &&
      returnQuery.has("shipment_id") && returnQuery.get("shipment_id") !== recordedSplitInvoice.body.shipment_id &&
      await splitReturn.locator('[data-test="return-selected-submit"]').isDisabled() && splitReturnWrites === 0);
    await splitReturn.getByRole("button", { name: "Cancel", exact: true }).click();
  } finally { admin.off("request", watchSplitReturns); }
  const refreshInvoice = "**/api/method/smartstock.api.v1.get_invoice?*";
  await admin.route(refreshInvoice, async route => {
    const response = await route.fetch();
    const body = await response.json();
    body.message.invoice = firstInvoice;
    body.message.synchronization = { status: "confirmed", destination: "default", external_reference: "WRONG-INVOICE-REF" };
    await route.fulfill({ response, json: body });
  }, { times: 1 });
  await invoicePanel.locator('[data-test="transfer-refresh"]').click();
  await invoicePanel.locator('[data-test="transfer-unverified"]').waitFor();
  check("an accounting refresh from a different invoice is not applied to the open shipment",
    (await invoicePanel.locator('[data-test="invoice-number"]').innerText()) === secondInvoice &&
    (await invoicePanel.locator('[data-test="invoice-external"]').count()) === 0 &&
    await invoicePanel.locator('[data-test="transfer-retry"]').isDisabled());
  await admin.route(refreshInvoice, async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    if (body.message?.invoice === secondInvoice) {
      body.message.synchronization = { status: "confirmed", destination: "default", external_reference: "EXT-SPLIT-2" };
    }
    await route.fulfill({ response, json: body });
  }, { times: 1 });
  const refreshRequest = admin.waitForRequest((request) => new URL(request.url()).pathname.endsWith(".get_invoice"));
  await invoicePanel.locator('[data-test="transfer-refresh"]').click();
  await invoicePanel.locator('[data-test="invoice-external"]').filter({ hasText: "EXT-SPLIT-2" }).waitFor();
  const refreshed = await refreshRequest;
  check("refresh reads the open shipment invoice and shows its new status in place",
    refreshed.method() === "GET" && new URL(refreshed.url()).searchParams.has("shipment_id") &&
    (await invoicePanel.locator('[data-test="invoice-number"]').innerText()) === secondInvoice &&
    (await invoicePanel.locator('[data-test="invoice-sync"]').innerText()) === "Sent to accounting" &&
    (await invoicePanel.locator('[data-test="transfer-retry"]').count()) === 0);
  await split.locator('[data-test="order-documents"]').click();
  await split.locator('[data-test="shipment-actions"]:visible').first().getByRole("button", { name: "Shipping label", exact: true }).click();
  const carrier = firstShipment.locator('[data-test="carrier-label"]');
  await carrier.getByLabel("Shipping carrier").selectOption("DPD");
  for (const [label, value] of Object.entries({
    "Recipient name": "Test customer", "Street and house number": "Teststr. 1", "Postal code": "10115",
    "City": "Berlin", "Country code": "DE", "Weight (kg)": "١٬٥",
    "Length (cm)": "٣٠", "Width (cm)": "۲۰", "Height (cm)": "١٠",
  })) await carrier.getByLabel(label, { exact: true }).fill(value);
  const quoteButton = carrier.getByRole("button", { name: "Get shipping quote" });
  assert(await quoteButton.isDisabled());
  await carrier.getByLabel("Weight (kg)", { exact: true }).fill("١٫٥");
  const parcelQuote = await fixturePostReply(admin, "quote_carrier_label", () => quoteButton.click(), { replaceReplyStatus: 503 });
  const quoteCheck = carrier.locator('[data-test="carrier-quote-check"]');
  await quoteCheck.waitFor();
  assert.equal(await quoteButton.count(), 0);
  assert.equal(await carrier.locator('[data-test="carrier-purchase"]').count(), 0);
  const readSavedQuote = admin.waitForRequest(request => new URL(request.url()).pathname.endsWith(".carrier_label"));
  await carrier.locator('[data-test="carrier-status-refresh"]').click();
  const savedQuoteRequest = await readSavedQuote;
  await carrier.locator('[data-test="carrier-quote-readback"]').waitFor();
  await carrier.getByText(/5\.19 EUR/).waitFor();
  check("Arabic keypad measurements request a quote with exact decimal values and no purchase",
    parcelQuote.body.parcel.weight === "1.5" && parcelQuote.body.parcel.length === "30" &&
    parcelQuote.body.parcel.width === "20" && parcelQuote.body.parcel.height === "10" &&
    parcelQuote.data.status === "quoted");
  check("a temporary shipping quote error requires reading the scoped saved quote before buying or quoting again",
    savedQuoteRequest.method() === "GET" && new URL(savedQuoteRequest.url()).searchParams.get("shipment_id") === parcelQuote.body.shipment_id
    && (await carrier.locator('[data-test="carrier-quote-readback"]').innerText()).includes("currently saved quote")
    && (await carrier.locator('[data-test="carrier-purchase"]').count()) === 1);
  const labelPurchase = url => url.pathname.endsWith(".purchase_carrier_label");
  const labelStatus = url => url.pathname.endsWith(".carrier_label");
  await admin.route(labelPurchase, route => route.fulfill({
    status: 409, json: { error: { code: "carrier_quote_expired" } },
  }), { times: 1 });
  await carrier.locator('[data-test="carrier-purchase"]').click();
  await carrier.locator('[data-test="carrier-quote-expired"]').waitFor();
  check("a shipping quote that expired since viewing can only be replaced, not purchased again",
    await carrier.locator('[data-test="carrier-purchase"]').count() === 0
    && await carrier.locator('[data-test="carrier-purchase-unclear"]').count() === 0
    && await carrier.locator('[data-test="carrier-new-quote"]').isEnabled());
  await carrier.locator('[data-test="carrier-new-quote"]').click();
  assert.equal(await carrier.getByLabel("Weight (kg)", { exact: true }).inputValue(), "١٫٥");
  const freshParcelQuote = await fixturePostReply(admin, "quote_carrier_label", () => quoteButton.click());
  assert.equal(freshParcelQuote.data.status, "quoted");
  let carrierPurchases = 0;
  const countLabelPurchase = request => {
    if (labelPurchase(new URL(request.url())) && request.method() === "POST") carrierPurchases++;
  };
  admin.on("request", countLabelPurchase);
  try {
    await admin.route(labelPurchase, async route => {
      const response = await route.fetch();
      assert(response.ok(), "The mock provider has one recorded successful purchase");
      await route.fulfill({ status: 503, json: { error: { code: "server", message: "Fixture upstream response unavailable." } } });
    }, { times: 1 });
    await carrier.getByRole("button", { name: "Buy label at this price" }).click();
    await carrier.locator('[data-test="carrier-purchase-unclear"]').waitFor();
    const readLabelStatus = carrier.locator('[data-test="carrier-status-refresh"]');
    await admin.route(labelStatus, route => route.fulfill({ status: 503, json: {} }), { times: 1 });
    await readLabelStatus.click();
    await readLabelStatus.waitFor();
    await carrier.locator('[role="alert"]').waitFor();
    check("failed shipping label status read never reopens buying or quoting",
      carrierPurchases === 1 && (await carrier.getByRole("button", { name: "Buy label at this price" }).count()) === 0
      && (await carrier.getByRole("button", { name: "Request a new quote" }).count()) === 0);
    const checkLabel = admin.waitForRequest(request => labelStatus(new URL(request.url())));
    await readLabelStatus.click();
    const statusRead = await checkLabel;
    await carrier.getByText("TEST-TRACK-1", { exact: true }).waitFor();
    check("a split delivery reads tracking after a temporary purchase error without buying again",
      carrierPurchases === 1 && statusRead.method() === "GET" && new URL(statusRead.url()).searchParams.has("shipment_id")
      && (await carrier.getByText("Shippo test mode").count()) === 1);
  } finally {
    admin.off("request", countLabelPurchase);
  }
  const orderPrintEndpoint = url => url.pathname.endsWith(".print_invoice");
  let releaseOrderPrint;
  const heldOrderPrint = new Promise(resolve => { releaseOrderPrint = resolve; });
  await admin.evaluate(() => {
    const retained = window.open;
    window.lateOrderPrints = 0;
    window.restoreOrderOpen = () => { window.open = retained; };
    window.open = (...args) => {
      if (String(args[0]).startsWith("blob:")) { window.lateOrderPrints++; return null; }
      return retained.apply(window, args);
    };
  });
  await admin.route(orderPrintEndpoint, async route => {
    await heldOrderPrint;
    await route.continue();
  }, { times: 1 });
  try {
    const started = admin.waitForRequest(request => orderPrintEndpoint(new URL(request.url())));
    await sold.locator('[data-test="order-documents"]').click();
    await sold.locator('[data-test="invoice-print"]').click();
    await started;
    await admin.click('[data-test="nav-finance"]');
    await admin.selectOption('[data-test="provider"]', "datev");
    await admin.locator('form:has([data-test="provider"]) button[type="submit"]').click();
    await admin.locator('[data-test="datev-start"]').waitFor();
    const reply = admin.waitForResponse(response => orderPrintEndpoint(new URL(response.url())));
    releaseOrderPrint();
    const result = await reply;
    assert.ok(result.ok(), "the held invoice must return a usable response");
    await result.finished();
    await admin.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    check("leaving Orders prevents a delayed invoice from opening a print tab",
      await admin.evaluate(() => window.lateOrderPrints) === 0);
  } finally {
    releaseOrderPrint();
    await admin.unroute(orderPrintEndpoint);
    await admin.evaluate(() => window.restoreOrderOpen());
  }
  await admin.fill('[data-test="datev-start"]', "2026-12-01");
  await admin.fill('[data-test="datev-end"]', "2026-12-31");
  await Promise.all([
    admin.waitForResponse(response => response.ok() && isFixturePost(response.request(), "preview_accounting_batch")),
    admin.click('[data-test="datev-create"]'),
  ]);
  let datevCreates = 0;
  const countDatevCreate = request => { if (isFixturePost(request, "create_accounting_batch")) datevCreates++; };
  admin.on("request", countDatevCreate);
  try {
    const created = await fixturePostReply(admin, "create_accounting_batch",
      () => admin.click('[data-test="datev-create"]'), { replaceReplyStatus: 503 });
    await admin.locator('[data-test="datev-outcome-unclear"]').waitFor();
    assert(await admin.locator('[data-test="datev-create"]').isDisabled());
    await Promise.all([
      admin.waitForResponse(response => {
        const url = new URL(response.url());
        return response.ok() && response.request().method() === "GET" && url.pathname.endsWith(".list_accounting_batches")
          && url.searchParams.get("company_id") === created.body.company_id;
      }),
      admin.click('[data-test="datev-reload"]'),
    ]);
    await admin.locator('[data-test="datev-batch"]').getByText(created.data.batch_id, { exact: true }).waitFor();
    check("a temporary DATEV error recovers one created batch without another POST",
      datevCreates === 1 && (await admin.locator('[data-test="datev-batch"]').count()) === 1);
  } finally { admin.off("request", countDatevCreate); }
  const datevDownload = admin.waitForEvent("download");
  await admin.click('[data-test="datev-download"]');
  check("Finance can download a DATEV batch", (await datevDownload).suggestedFilename() === "EXTF_SmartStock_mock.csv");
  const isDatev = url => url.pathname.endsWith(".download_accounting_batch");
  await admin.evaluate(() => {
    window.lateDatevDownloads = 0;
    const click = HTMLAnchorElement.prototype.click;
    window.restoreDatevClick = () => { HTMLAnchorElement.prototype.click = click; };
    HTMLAnchorElement.prototype.click = function () {
      if (this.download === "EXTF_SmartStock_mock.csv") window.lateDatevDownloads++;
      return click.call(this);
    };
  });
  let releaseDatev;
  const heldDatev = new Promise(resolve => { releaseDatev = resolve; });
  await admin.route(isDatev, async route => {
    await heldDatev;
    await route.continue();
  }, { times: 1 });
  const datevStarted = admin.waitForRequest(request => isDatev(new URL(request.url())));
  await admin.click('[data-test="datev-download"]');
  await datevStarted;
  await admin.click('[data-test="nav-catalog"]');
  await admin.click('[data-test="catalog-tab-shelves"]');
  await admin.waitForSelector('[data-test="warehouse-name"]');
  const lateDatev = admin.waitForResponse(response => isDatev(new URL(response.url())));
  releaseDatev();
  await (await lateDatev).finished();
  await admin.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  check("a late DATEV download is suppressed after leaving Finance", (await admin.evaluate(() => window.lateDatevDownloads)) === 0);
  await admin.evaluate(() => window.restoreDatevClick());
  await admin.click('[data-test="nav-finance"]');
  await admin.fill('[data-test="datev-reference"]', "DATEV-IMPORT-01");
  let datevDecisions = 0;
  const countDatevDecision = request => { if (isFixturePost(request, "decide_accounting_batch")) datevDecisions++; };
  admin.on("request", countDatevDecision);
  try {
    const saved = await fixturePostReply(admin, "decide_accounting_batch",
      () => admin.click('[data-test="datev-accept"]'), { replaceReplyStatus: 503 });
    await admin.locator('[data-test="datev-outcome-unclear"]').waitFor();
    assert(await admin.locator('[data-test="datev-accept"]').isDisabled());
    assert(await admin.locator('[data-test="datev-download"]').isDisabled());
    await admin.route(url => url.pathname.endsWith(".list_accounting_batches") && !url.searchParams.has("batch_id"),
      route => route.fulfill({ json: { message: { batches: [] } } }), { times: 1 });
    await Promise.all([
      admin.waitForResponse(response => {
        const url = new URL(response.url());
        return response.ok() && response.request().method() === "GET" && url.pathname.endsWith(".list_accounting_batches")
          && url.searchParams.get("company_id") === saved.body.company_id && url.searchParams.get("batch_id") === saved.body.batch_id;
      }),
      admin.click('[data-test="datev-reload"]'),
    ]);
    await admin.locator('[data-test="datev-batch"]').getByText("DATEV-IMPORT-01").waitFor();
    check("a temporary DATEV decision error reads the exact off-page acceptance without accepting twice",
      datevDecisions === 1 && (await admin.locator('[data-test="datev-batch-id"]').innerText()) === saved.body.batch_id
        && (await admin.locator('[data-test="datev-batch"]').innerText()).includes("Import accepted"));
  } finally { admin.off("request", countDatevDecision); }
  const exactDatev = await admin.locator('[data-test="datev-batch-id"]').innerText();
  const datevRead = url => url.pathname.endsWith(".list_accounting_batches");
  await admin.route(datevRead, async route => {
    const url = new URL(route.request().url());
    if (url.searchParams.has("batch_id")) { await route.continue(); return; }
    const response = await route.fetch();
    const body = await response.json();
    await route.fulfill({ response, json: { ...body, message: { batches: [] } } });
  });
  try {
    await admin.reload();
    await admin.getByText("No export batches", { exact: true }).waitFor();
    await admin.fill('[data-test="datev-batch-search"]', exactDatev);
    const [found] = await Promise.all([
      admin.waitForResponse(response => response.ok() && datevRead(new URL(response.url()))),
      admin.click('[data-test="datev-batch-find"]'),
    ]);
    await admin.locator('[data-test="datev-batch"]').getByText("DATEV-IMPORT-01").waitFor();
    check("Finance opens one exact DATEV batch omitted from recent records",
      new URL(found.url()).searchParams.get("batch_id") === exactDatev
      && await admin.locator('[data-test="datev-batch-id"]').innerText() === exactDatev
      && await admin.locator('[data-test="datev-create"]').isDisabled());
  } finally { await admin.unroute(datevRead); }
  await admin.click('[data-test="nav-catalog"]');
  await admin.click('[data-test="catalog-tab-shelves"]');
  await admin.fill('[data-test="warehouse-name"]', "Service Warehouse");
  await admin.click('[data-test="warehouse-add"]');
  await admin.locator('[data-test="warehouse"] option').filter({ hasText: "Service Warehouse" }).waitFor({ state: "attached" });
  check("a new warehouse can be selected immediately", (await admin.locator('[data-test="warehouse"] option:checked').innerText()).includes("Service Warehouse"));
  const operationsSummary = url => url.pathname.endsWith(".operations_summary");
  const operationsAudit = url => url.pathname.endsWith(".operations_audit");
  const reports = admin.locator('[data-test="reports"]');
  const reportSummaryButton = reports.locator('[data-test="reports-summary-period"]').getByRole("button", { name: "Apply period", exact: true });
  await admin.route(operationsAudit, route => route.fulfill({ status: 503, json: {} }), { times: 1 });
  const reportBacklog = url => url.pathname.endsWith(".backlog_history");
  let backlogReads = 0;
  await admin.route(reportBacklog, route => {
    backlogReads++;
    if (backlogReads === 1) return route.fulfill({ status: 503, json: {} });
    const company_id = new URL(route.request().url()).searchParams.get("company_id");
    return route.fulfill({ json: { message: { company_id, days: [
      { day: "2026-12-14", orders: 12, purchases: 4, captured: "2026-12-14 10:15:00" },
    ] } } });
  }, { times: 2 });
  await admin.click('[data-test="nav-reports"]');
  const retryAudit = reports.getByRole("button", { name: "Reload audit history", exact: true });
  await retryAudit.waitFor();
  await reportSummaryButton.waitFor();
  check("the stock ageing and summary controls work when audit history fails to load",
    await reportSummaryButton.isEnabled() &&
    await reports.getByRole("button", { name: "Download stock ageing at period end", exact: true }).isEnabled());
  const backlogPanel = reports.locator('[data-test="reports-backlog-history"]');
  const retryBacklog = backlogPanel.getByRole("button", { name: "Reload daily backlog", exact: true });
  await backlogPanel.locator("summary").click();
  await retryBacklog.waitFor();
  check("simultaneous report failures have distinct and unambiguous reload controls",
    await retryBacklog.isVisible() && await retryAudit.isVisible() &&
    await reports.getByRole("button", { name: "Retry", exact: true }).count() === 0);
  const [backlogReply] = await Promise.all([
    admin.waitForResponse(r => reportBacklog(new URL(r.url())) && r.ok()), retryBacklog.click(),
  ]);
  const backlogLine = backlogPanel.getByRole("row").filter({ hasText: "2026-12-14" });
  await backlogLine.waitFor();
  check("the daily backlog reloads independently and preserves the working summary and audit error",
    backlogReads === 2 && backlogReply.request().method() === "GET" &&
    await retryBacklog.count() === 0 && await retryAudit.isVisible() &&
    await reportSummaryButton.isEnabled() && (await backlogLine.innerText()).includes("12"));
  let releaseAuditRetry;
  const auditRetryGate = new Promise(resolve => { releaseAuditRetry = resolve; });
  await admin.route(operationsAudit, async route => {
    await auditRetryGate;
    await route.continue();
  }, { times: 1 });
  const auditLoading = reports.locator('[data-test="reports-audit-loading"]');
  try {
    await Promise.all([admin.waitForRequest(r => operationsAudit(new URL(r.url()))), retryAudit.click()]);
    await auditLoading.waitFor();
    check("a slow audit retry keeps its panel open without blocking other reports",
      await reports.getByText("Audit history", { exact: true }).isVisible() &&
      (await auditLoading.getAttribute("role")) === "status" && await reportSummaryButton.isEnabled());
    const loadedAudit = admin.waitForResponse(r => operationsAudit(new URL(r.url())) && r.ok());
    releaseAuditRetry();
    await loadedAudit;
    await auditLoading.waitFor({ state: "detached" });
    await retryAudit.waitFor({ state: "detached" });
  } finally {
    releaseAuditRetry();
  }
  await admin.click('[data-test="nav-stock"]');
  await reports.waitFor({ state: "detached" });
  await admin.route(operationsSummary, route => route.fulfill({ status: 503, json: {} }), { times: 1 });
  await admin.click('[data-test="nav-reports"]');
  const retrySummary = reports.getByRole("button", { name: "Reload operations summary", exact: true });
  await retrySummary.waitFor();
  await reports.getByText("Audit history", { exact: true }).waitFor();
  check("audit history stays visible when the reports summary fails to load", await reportSummaryButton.count() === 0);
  await Promise.all([admin.waitForResponse(r => operationsSummary(new URL(r.url())) && r.ok()), retrySummary.click()]);
  await reportSummaryButton.waitFor();
  check("retrying the summary restores its controls and retains audit history",
    await reports.getByText("Audit history", { exact: true }).isVisible() && await retrySummary.count() === 0);
  await admin.click('[data-test="nav-quotes"]');
  await admin.fill('[data-test="quote-customer-name"]', "Quote buyer");
  await admin.fill('[data-test="quote-customer-address"]', "Markt 1, Berlin");
  await admin.fill('[data-test="quote-customer-country"]', "DE");
  await admin.click('[data-test="quote-customer-save"]');
  await admin.locator('[data-test="quote-select-customer"]').getByText("Quote buyer · DE").waitFor({ state: "attached" });
  const quoteCatalog = url => url.pathname.endsWith(".list_products");
  const quotePicker = admin.locator('[data-test="quote-product"]');
  const pricePicker = admin.locator('[data-test="quote-price-product"]');
  const priceRows = admin.locator('[data-test="quote-price-lines"]');
  const quotedProduct = await pricePicker.locator("option").filter({ hasText: "RAM-001" }).getAttribute("value");
  const findQuoteSku = async (testId) => {
    const response = admin.waitForResponse(reply => {
      const query = new URL(reply.url());
      return quoteCatalog(query) && query.searchParams.get("search") === "RAM-001" && query.searchParams.get("active") === "1";
    });
    await admin.locator(`[data-test="${testId}"]`).fill("RAM-001");
    await response;
  };
  const lacksQuotedProduct = picker => picker.locator("option").evaluateAll(
    (options, id) => options.every(option => option.value !== id), quotedProduct);
  const saveTradePrices = async () => {
    const saved = admin.waitForResponse(reply => new URL(reply.url()).pathname.endsWith(".save_sales_price_list") && reply.ok());
    await admin.click('[data-test="quote-price-list-save"]');
    await saved;
  };
  const quotation = admin.locator('[data-test="quote-result"]');
  await admin.route(quoteCatalog, async route => {
    const search = new URL(route.request().url()).searchParams.get("search");
    if (search) return route.continue();
    const response = await route.fetch();
    const payload = await response.json();
    const rows = payload.message.products.filter(product => product.product_id !== quotedProduct);
    await route.fulfill({ response, json: { ...payload, message: { ...payload.message, products: rows } } });
  });
  try {
    await admin.reload();
    await pricePicker.waitFor();
    check("the SKU is absent from both initial sales pickers",
      await lacksQuotedProduct(pricePicker) && await lacksQuotedProduct(quotePicker));
    await admin.fill('[data-test="quote-price-list-name"]', "Trade prices");
    await findQuoteSku("quote-price-sku-search");
    await pricePicker.selectOption(quotedProduct);
    await admin.fill('[data-test="quote-price-value"]', "15.50");
    await admin.click('[data-test="quote-price-add"]');
    await admin.locator('[data-test="quote-price-sku-search"]').fill("NO-MATCH-SMARTSTOCK");
    await admin.locator('[data-test="quote-price-search-empty"]').waitFor();
    check("a searched price-list draft keeps the SKU after changing the search",
      (await priceRows.innerText()).includes("RAM-001 · 15.50"));
    await saveTradePrices();
    const tradePrices = admin.getByRole("button", { name: "Trade prices", exact: true });
    await tradePrices.waitFor();
    await admin.reload();
    await tradePrices.click();
    check("reopening a saved price list shows the SKU outside the initial page",
      (await priceRows.innerText()).includes("RAM-001 · 15.50") && await lacksQuotedProduct(pricePicker));
    await admin.selectOption('[data-test="quote-select-customer"]', { label: "Quote buyer · DE" });
    await admin.selectOption('[data-test="quote-select-price-list"]', { label: "Trade prices" });
    await admin.getByRole("combobox", { name: "Currency", exact: true }).selectOption("EUR");
    await findQuoteSku("quote-sku-search");
    await quotePicker.selectOption(quotedProduct);
    await admin.fill('[data-test="quote-quantity"]', "٢٫٥");
    assert(await admin.locator('[data-test="quote-line-add"]').isDisabled());
    await admin.fill('[data-test="quote-quantity"]', "٢");
    await admin.click('[data-test="quote-line-add"]');
    check("quote lookup excludes a line once staged", await lacksQuotedProduct(quotePicker));
    await admin.locator('[data-test="quote-sku-search"]').fill("NO-MATCH-SMARTSTOCK");
    await admin.locator('[data-test="quote-search-empty"]').waitFor();
    check("an off-page quote line keeps its SKU after another search",
      (await admin.locator('[data-test="quote-draft-lines"]').innerText()).includes("RAM-001 × 2"));
    let quotePosts = 0;
    const countQuotePosts = request => {
      if (request.method() === "POST" && new URL(request.url()).pathname.endsWith(".create_sales_quote")) quotePosts++;
    };
    const blockQuoteStorage = options => admin.evaluate(({ clear }) => {
      const set = Storage.prototype.setItem;
      const remove = Storage.prototype.removeItem;
      window.restoreQuoteStorage = () => { Storage.prototype.setItem = set; Storage.prototype.removeItem = remove; };
      Storage.prototype.setItem = function (key, value) {
        if (this === sessionStorage && key.startsWith("smartstock:pending-quote:")) throw new Error("Fixture: quote persistence blocked");
        return set.call(this, key, value);
      };
      if (clear) Storage.prototype.removeItem = function (key) {
        if (this === sessionStorage && key.startsWith("smartstock:pending-quote:")) throw new Error("Fixture: quote cleanup blocked");
        return remove.call(this, key);
      };
    }, options);
    const restoreQuoteStorage = () => admin.evaluate(() => window.restoreQuoteStorage());
    admin.on("request", countQuotePosts);
    await blockQuoteStorage({ clear: false });
    try {
      await admin.click('[data-test="quote-create"]');
      await admin.locator('[data-test="quote-storage-error"]').waitFor();
      check("quote save sends nothing when its retry reference cannot be persisted", quotePosts === 0);
    } finally { await restoreQuoteStorage(); }

    const lostQuote = await fixturePostReply(admin, "create_sales_quote",
      () => admin.click('[data-test="quote-create"]'), { replaceReplyStatus: 503 });
    const submitted = lostQuote.body;
    check("the off-page quote submits only product identity and quantity for each line",
      submitted.lines.length === 1 && submitted.lines[0].product_id === quotedProduct
        && submitted.lines[0].quantity === 2 && Object.keys(submitted.lines[0]).length === 2);
    const pending = admin.locator('[data-test="quote-pending"]');
    await pending.waitFor();
    const salesRead = url => url.pathname.endsWith(".list_sales");
    await admin.route(salesRead, route => route.fulfill({ status: 503, json: {} }), { times: 1 });
    await admin.reload();
    const waitingForLists = admin.locator('[data-test="quote-recovery-waiting"]');
    const reloadLists = admin.locator('[data-test="quote-lists-retry"]');
    await reloadLists.waitFor();
    const keptLine = (await waitingForLists.innerText()).includes("RAM-001 × 2");
    const noWriteControl = await admin.locator('[data-test="quote-create"],[data-test="quote-retry"]').count() === 0;
    const [listRead] = await Promise.all([
      admin.waitForResponse(response => salesRead(new URL(response.url())) && response.ok()),
      reloadLists.click(),
    ]);
    await pending.waitFor();
    check("quote recovery reloads the unavailable lists before enabling the original submission",
      keptLine && noWriteControl && quotePosts === 1 && listRead.request().method() === "GET");
    check("a temporary quote error survives reload and blocks a new submission",
      (await pending.innerText()).includes("RAM-001 × 2") && (await admin.locator('[data-test="quote-create"]').count()) === 0);
    let retry;
    const resolved = admin.locator('[data-test="quote-resolved"]');
    await blockQuoteStorage({ clear: true });
    try {
      retry = await fixturePostReply(admin, "create_sales_quote", () => admin.click('[data-test="quote-retry"]'));
      await resolved.waitFor();
      check("a saved quote still shows confirmation when the browser cannot clear its reference",
        (await resolved.innerText()).includes("The quote was saved") && (await admin.locator('[data-test="quote-retry"]').count()) === 0);
      await admin.click('[data-test="quote-retry-cleanup"]');
      check("retrying blocked browser cleanup does not resend the quote", quotePosts === 2 && (await resolved.count()) === 1);
    } finally { await restoreQuoteStorage(); }
    await admin.click('[data-test="quote-retry-cleanup"]');
    await resolved.waitFor({ state: "detached" });
    check("successful browser cleanup restores the form without resending the quote", quotePosts === 2);
    admin.off("request", countQuotePosts);
    await quotation.waitFor();
    check("retrying a quote reuses the exact request and shows one original quote",
      JSON.stringify(retry.body) === JSON.stringify(submitted) && retry.data.quote_id === lostQuote.data.quote_id
        && (await quotation.count()) === 1);
    await admin.getByRole("button", { name: "Trade prices", exact: true }).click();
    check("a two-unit quote converts the negotiated ILS price at 4 ILS per EUR",
      (await quotation.innerText()).includes("RAM-001 × 2 · 3.88 EUR") && (await quotation.innerText()).includes("7.76 EUR"));
    await findQuoteSku("quote-price-sku-search");
    await pricePicker.selectOption(quotedProduct);
    await admin.fill('[data-test="quote-price-value"]', "28.00");
    await admin.click('[data-test="quote-price-add"]');
    await saveTradePrices();
    await admin.reload();
    check("changing the negotiated price leaves the saved quote unchanged",
      (await quotation.innerText()).includes("7.76 EUR"));
  } finally {
    await admin.unroute(quoteCatalog);
  }
  let convertedCode;
  const quoteReference = await quotation.locator('[data-test="quote-reference"]').innerText();
  const recentSales = url => url.pathname.endsWith(".list_sales");
  await admin.route(recentSales, async route => {
    const response = await route.fetch();
    const payload = await response.json();
    const quotes = payload.message.quotes.filter(row => row.quote_id !== quoteReference);
    await route.fulfill({ response, json: { ...payload, message: { ...payload.message, quotes } } });
  });
  try {
    await admin.reload();
    const lookup = admin.locator('[data-test="quote-lookup-reference"]');
    await lookup.waitFor();
    check("a saved quote can be absent from the recent rows", (await quotation.count()) === 0);
    await lookup.fill("00000000-0000-4000-8000-000000000000");
    await admin.click('[data-test="quote-lookup-submit"]');
    await admin.locator('[data-test="quote-lookup-empty"]').waitFor();
    check("an unmatched quote reference is reported without displaying another record", (await quotation.count()) === 0);
    await admin.click('[data-test="quote-lookup-clear"]');
    await lookup.fill(" " + quoteReference.toUpperCase() + " ");
    await lookup.press("Enter");
    await quotation.waitFor();
    check("exact reference lookup returns the original quote and its saved price",
      (await quotation.locator('[data-test="quote-reference"]').innerText()) === quoteReference
        && (await quotation.innerText()).includes("7.76 EUR"));
    await quotation.locator('[data-test="quote-convert"]').click();
    convertedCode = await quotation.locator('[data-test="quote-converted"] bdi').innerText();
    assert.match(convertedCode, /^SO-\d{4}-\d{4,}$/);
    await quotation.locator('[data-test="quote-converted"]').click();
  } finally {
    await admin.unroute(recentSales);
  }
  const quoteOrder = admin.locator('[data-test="order"]').filter({ hasText: convertedCode });
  await quoteOrder.waitFor();
  const onlyQuoteOrder = async () => (await admin.locator('[data-test="order-ref"]').allTextContents()).join() === convertedCode
    && (await admin.locator('[data-test="orders-search"]').inputValue()) === convertedCode;
  check("the converted quote link opens warehouse orders filtered by its exact reference", await onlyQuoteOrder());
  await admin.reload();
  await quoteOrder.waitFor();
  check("reloading a linked warehouse order keeps its exact reference filter", await onlyQuoteOrder());
  const linkedOrderLookup = url => url.pathname.endsWith(".list_orders")
    && url.searchParams.get("search") === convertedCode;
  await admin.route(linkedOrderLookup, route => route.fulfill({
    status: 503, json: { error: { code: "network" } },
  }), { times: 1 });
  await admin.reload();
  const failedOrderLoad = admin.locator('[data-test="orders-refresh-error"]');
  await failedOrderLoad.waitFor();
  const noResultsDuringFailure = await admin.locator('[data-test="order"]').count() === 0;
  const [retryRequest] = await Promise.all([
    admin.waitForRequest(request => linkedOrderLookup(new URL(request.url()))),
    admin.click('[data-test="orders-refresh"]'),
  ]);
  await quoteOrder.waitFor();
  check("retrying an unavailable quote-linked order keeps its exact reference and does not load unrelated orders",
    noResultsDuringFailure && retryRequest.method() === "GET" && await onlyQuoteOrder());
  await admin.click('[data-test="nav-orders"]');
  await admin.waitForFunction(() => document.querySelector('[data-test="orders-search"]')?.value === ""
    && document.querySelectorAll('[data-test="order"]').length > 1);
  check("orders navigation clears the quote link filter", true);
  await admin.click('[data-test="nav-quotes"]');
  const printQuote = admin.locator('[data-test="quote-result"]').filter({ hasText: quoteReference }).locator('[data-test="quote-pdf"]');
  const expectedQuotePdf = `quote-${quoteReference}.pdf`;
  const quotePdfEndpoint = url => url.pathname.endsWith(".print_sales_quote");
  let wrongPdfDownloads = 0;
  const countWrongPdf = () => wrongPdfDownloads++;
  admin.on("download", countWrongPdf);
  try {
    await admin.route(quotePdfEndpoint, async route => {
      const response = await route.fetch();
      const envelope = await response.json();
      await route.fulfill({ response, json: { ...envelope, message: { ...envelope.message, quote_id: "wrong-quote-fixture" } } });
    }, { times: 1 });
    await printQuote.click();
    await admin.locator('[data-test="sales-quotes"]').getByRole("alert").waitFor();
    check("quote PDF refuses another quote before starting a download", wrongPdfDownloads === 0);
  } finally {
    admin.off("download", countWrongPdf);
  }
  for (const language of ["ar", "de", "en"]) {
    await admin.locator('[data-test="locale"]').selectOption(language);
    await admin.locator(`html[lang="${language}"]`).waitFor({ state: "attached" });
    const [pdfFile, request] = await Promise.all([
      admin.waitForEvent("download"), admin.waitForRequest(r => quotePdfEndpoint(new URL(r.url()))), printQuote.click(),
    ]);
    const args = new URL(request.url()).searchParams;
    check(`the ${language} quote PDF uses the selected language and original reference`,
      pdfFile.suggestedFilename() === expectedQuotePdf && args.get("locale") === language
        && args.get("quote_id") === quoteReference && args.get("format") === "pdf");
  }
  let releaseQuotePdf;
  const heldQuotePdf = new Promise(resolve => { releaseQuotePdf = resolve; });
  await admin.evaluate(filename => {
    window.lateQuoteDownloads = 0;
    const click = HTMLAnchorElement.prototype.click;
    window.restoreQuoteClick = () => { HTMLAnchorElement.prototype.click = click; };
    HTMLAnchorElement.prototype.click = function () {
      if (this.download === filename) window.lateQuoteDownloads++;
      return click.call(this);
    };
  }, expectedQuotePdf);
  await admin.route(quotePdfEndpoint, async route => {
    await heldQuotePdf;
    await route.continue();
  }, { times: 1 });
  try {
    const requested = admin.waitForRequest(request => quotePdfEndpoint(new URL(request.url())));
    await printQuote.click();
    await requested;
    await admin.click('[data-test="nav-orders"]');
    await admin.locator('[data-test="orders-search"]').waitFor();
    const lateReply = admin.waitForResponse(response => quotePdfEndpoint(new URL(response.url())));
    releaseQuotePdf();
    await (await lateReply).finished();
    await admin.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    check("leaving Quotes prevents a late PDF download", (await admin.evaluate(() => window.lateQuoteDownloads)) === 0);
  } finally {
    releaseQuotePdf();
    await admin.unroute(quotePdfEndpoint);
    await admin.evaluate(() => window.restoreQuoteClick());
  }
  await admin.click('[data-test="nav-quotes"]');
  const contacts = admin.locator('[data-test="portal-contacts"]');
  await contacts.getByRole("combobox").selectOption({ label: "Quote buyer" });
  await contacts.getByRole("textbox").fill("viewer@smartstock.example.com");
  await contacts.getByRole("button", { name: "Grant portal access", exact: true }).click();
  await contacts.getByText("viewer@smartstock.example.com", { exact: true }).waitFor();
  await scenario({ user: "viewer" });
  const portalContext = await browser.newContext({ locale: "en" });
  const portalPage = await portalContext.newPage();
  const syntheticPortalInvoice = "FIXTURE-PORTAL-INV";
  await portalPage.route(url => url.pathname.endsWith(".portal_orders"), async route => {
    const response = await route.fetch();
    const payload = await response.json();
    for (const order of payload.message.orders) {
      order.lines.push({ sku: "09-GPU/2", quantity: 12 });
      order.shipments = [{ shipment_id: null, delivery_note: "FIXTURE-PORTAL-DN",
        invoice: syntheticPortalInvoice, status: "dispatched" }];
    }
    await route.fulfill({ response, json: payload });
  });
  await portalPage.goto(BASE + "#/customer-portal");
  const portalOrder = portalPage.locator('[data-test="portal-order"]');
  await portalOrder.getByText(/RAM-001 × 2/).waitFor();
  await portalOrder.getByText(/^SO-\d{4}-\d{4}$/).waitFor();
  check("a granted customer sees their direct order in the portal", (await portalOrder.count()) === 1);
  await portalPage.setViewportSize({ width: 320, height: 740 });
  check("customer portal fits a small phone", await portalPage.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  const portalSearch = portalPage.getByRole("searchbox");
  const portalSearchButton = portalPage.getByRole("button", { name: "Search", exact: true });
  const searchedRepairs = url => url.pathname.endsWith(".portal_repairs") && url.searchParams.get("search") === "portal-fixture";
  const searchedOrders = url => url.pathname.endsWith(".portal_orders") && url.searchParams.get("search") === "portal-fixture";
  let releasePortalRepairs;
  const heldPortalRepairs = new Promise(resolve => { releasePortalRepairs = resolve; });
  await portalPage.route(searchedRepairs, async route => {
    await heldPortalRepairs;
    await route.fulfill({ json: { message: { repairs: [{ repair_id: "fixture-portal-repair",
      device: "Portal fixture device", serial_number: "PORTAL-FIXTURE-001", status: "ready", invoice: null }],
      page: 1, has_more: false } } });
  }, { times: 1 });
  await portalPage.route(searchedOrders, route => route.fulfill({ status: 503, json: {} }), { times: 1 });
  const incompleteDevice = portalPage.getByText(/Portal fixture device/);
  try {
    await portalSearch.fill("portal-fixture");
    const bothRequested = portalPage.waitForRequest(req => searchedRepairs(new URL(req.url())));
    await portalSearchButton.click();
    const incompleteRead = await bothRequested;
    await portalPage.getByRole("alert").waitFor();
    const delayedRepairs = portalPage.waitForResponse(response => searchedRepairs(new URL(response.url())));
    releasePortalRepairs();
    await (await delayedRepairs).finished();
    await portalPage.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    const readError = portalPage.locator('[data-test="portal-records-error"]');
    check("a failed portal search does not display just the late repairs from that search",
      await incompleteDevice.count() === 0 && await portalOrder.count() === 0);
    assert.match(await readError.innerText(), /Could not load orders and repairs/);
    const retry = readError.locator('[data-test="portal-records-retry"]');
    await portalSearch.fill("new unsubmitted search");
    assert.equal(await retry.count(), 0);
    await portalSearch.fill("portal-fixture");
    const retryReads = [], writes = [];
    const collectRetry = request => {
      const url = new URL(request.url());
      if (searchedOrders(url) || searchedRepairs(url)) retryReads.push([request.method(), url.pathname, url.search]);
      if (request.method() === "POST" && url.pathname.startsWith("/api/method/")) writes.push(request.method());
    };
    portalPage.on("request", collectRetry);
    try {
      await Promise.all([
        portalPage.waitForResponse(response => response.ok() && searchedRepairs(new URL(response.url()))),
        portalPage.waitForResponse(response => response.ok() && searchedOrders(new URL(response.url()))),
        retry.click(),
      ]);
      await readError.waitFor({ state: "detached" });
      const account = new URL(incompleteRead.url()).searchParams.get("account_id");
      check("retrying the failed portal search reads orders and repairs for the same account and term without writes",
        !!account && retryReads.length === 2 && new Set(retryReads.map(([, path]) => path)).size === 2 &&
        retryReads.every(([method, , search]) => method === "GET" && new URLSearchParams(search).get("account_id") === account)
        && writes.length === 0 && await incompleteDevice.count() === 0);
    } finally {
      portalPage.off("request", collectRetry);
    }
    await portalSearch.fill("");
    await portalSearchButton.click();
    await portalOrder.getByText(/RAM-001 × 2/).waitFor();
    check("a fresh portal search clears the error and renders the original order", await portalPage.getByRole("alert").count() === 0);
  } finally {
    releasePortalRepairs();
  }

  const portalPdf = url => url.pathname.endsWith(".portal_document");
  let releasePortalPdf;
  const heldPortalPdf = new Promise(resolve => { releasePortalPdf = resolve; });
  await portalPage.route(portalPdf, async route => {
    if (new URL(route.request().url()).searchParams.get("locale") === "en") await heldPortalPdf;
    await route.fulfill({ json: { message: { pdf_base64: Buffer.from("%PDF-1.4\n%%EOF\n").toString("base64") } } });
  });
  await portalPage.evaluate(() => {
    window.fixturePortalPdfClicks = 0;
    const click = HTMLAnchorElement.prototype.click;
    HTMLAnchorElement.prototype.click = function () {
      if (this.download.endsWith(".pdf")) window.fixturePortalPdfClicks++;
      return click.call(this);
    };
  });
  try {
    const requested = portalPage.waitForRequest(req => portalPdf(new URL(req.url())));
    await portalOrder.getByRole("button", { name: "Download invoice", exact: true }).click();
    const oldPdf = await requested;
    assert.equal(new URL(oldPdf.url()).searchParams.get("locale"), "en");
    await portalPage.getByLabel("Language", { exact: true }).selectOption("ar");
    const mixedLine = portalOrder.locator("bdi").getByText("09-GPU/2 × 12", { exact: true });
    await mixedLine.waitFor();
    check("Arabic portal keeps each mixed SKU and its quantity together without widening the phone layout",
      await mixedLine.evaluate(node => {
        const style = getComputedStyle(node);
        return document.documentElement.dir === "rtl" && style.direction === "ltr" && style.unicodeBidi === "isolate"
          && [...node.parentElement.querySelectorAll("bdi")].map(line => line.textContent).join(",") === "RAM-001 × 2,09-GPU/2 × 12"
          && document.documentElement.scrollWidth <= innerWidth;
      }));
    const oldReply = portalPage.waitForResponse(res => portalPdf(new URL(res.url())));
    releasePortalPdf();
    await (await oldReply).finished();
    await portalPage.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    check("the portal discards a delayed invoice when the customer changes its language",
      await portalPage.evaluate(() => window.fixturePortalPdfClicks) === 0);
    const [fresh, request] = await Promise.all([
      portalPage.waitForEvent("download"), portalPage.waitForRequest(req => portalPdf(new URL(req.url()))),
      portalOrder.getByRole("button", { name: "تحميل الفاتورة", exact: true }).click(),
    ]);
    check("a fresh portal invoice uses the new language and same reference",
      new URL(request.url()).searchParams.get("locale") === "ar" &&
      fresh.suggestedFilename() === syntheticPortalInvoice + ".pdf");
  } finally {
    releasePortalPdf();
  }
  const repairInvoiceId = "FIXTURE-REPAIR-INVOICE";
  const repairPrint = url => url.pathname.endsWith(".portal_repair_invoice");
  const repairPages = [];
  await portalPage.route(url => url.pathname.endsWith(".portal_repairs"), route => {
    const url = new URL(route.request().url());
    const page = Number(url.searchParams.get("page"));
    repairPages.push([route.request().method(), url.searchParams.get("account_id"), page]);
    return route.fulfill({ json: { message: { repairs: page === 1 ? [
      { repair_id: "fixture-repair-invoice", device: "Synthetic workshop terminal",
        serial_number: "FIXTURE-TERMINAL", invoice: repairInvoiceId, status: "returned" },
    ] : [], page, has_more: page === 1 } } });
  });
  await portalPage.route(repairPrint, route => route.fulfill({ json: {
    message: { pdf_base64: Buffer.from("%PDF-1.4\n%%EOF\n").toString("base64") },
  } }));
  await portalPage.reload();
  const portalRepairList = portalPage.locator('section').filter({ has: portalPage.getByText("FIXTURE-TERMINAL", { exact: true }) });
  const [serviceCopy, serviceRequest] = await Promise.all([
    portalPage.waitForEvent("download"), portalPage.waitForRequest(req => repairPrint(new URL(req.url()))),
    portalRepairList.getByRole("button", { name: "تحميل الفاتورة", exact: true }).click(),
  ]);
  check("the Arabic customer portal requests the repair invoice in Arabic under the original filename",
    serviceCopy.suggestedFilename() === repairInvoiceId + ".pdf" &&
    new URL(serviceRequest.url()).searchParams.get("locale") === "ar");
  const repairSection = portalPage.locator("#navRepairs").locator("..");
  const transientRequests = [];
  const collectPagination = request => {
    const url = new URL(request.url());
    if (url.pathname.startsWith("/api/method/smartstock.api.v1.")) transientRequests.push([request.method(), url.pathname]);
  };
  portalPage.on("request", collectPagination);
  try {
    await repairSection.getByRole("button", { name: "التالي", exact: true }).click();
    await repairSection.locator('[data-test="portal-repair-page-empty"]').getByText("لا توجد إصلاحات في هذه الصفحة.", { exact: true }).waitFor();
    assert.equal(await repairSection.getByText("FIXTURE-TERMINAL", { exact: true }).count(), 0);
    await repairSection.getByRole("button", { name: "السابق", exact: true }).click();
    await repairSection.getByText("FIXTURE-TERMINAL", { exact: true }).waitFor();
    const lastThree = repairPages.slice(-3);
    check("the Arabic customer portal can return from an empty repair page using scoped reads only",
      JSON.stringify(lastThree.map(entry => entry[2])) === JSON.stringify([1, 2, 1]) &&
      !!lastThree[0]?.[1] && lastThree.every(([method, account]) => method === "GET" && account === lastThree[0][1]) &&
      transientRequests.length === 2 && transientRequests.every(([method, path]) => method === "GET" && path.endsWith(".portal_repairs")));
  } finally {
    portalPage.off("request", collectPagination);
  }
  await portalContext.close();

  // Exercise the normal account selector and sign-out with two synthetic access grants.
  const switchingPortal = await browser.newContext({ locale: "en" });
  const switchPage = await switchingPortal.newPage();
  const grants = ["fixture-account-one", "fixture-account-two"];
  const invoiceName = id => id === grants[0] ? "FIXTURE-ACCOUNT-ONE-INVOICE" : "FIXTURE-ACCOUNT-TWO-INVOICE";
  const orderRef = id => id === grants[0] ? "FIXTURE-ACCOUNT-ONE-ORDER" : "FIXTURE-ACCOUNT-TWO-ORDER";
  let signedOut = false;
  let releaseSwitchPdf, releaseLogoutPdf, releaseLogout;
  const switchPdfGate = new Promise(resolve => { releaseSwitchPdf = resolve; });
  const logoutPdfGate = new Promise(resolve => { releaseLogoutPdf = resolve; });
  const logoutGate = new Promise(resolve => { releaseLogout = resolve; });
  const isLogout = url => url.pathname === "/api/method/logout";
  const isAccounts = url => url.pathname.endsWith(".portal_accounts");
  await switchPage.route(isAccounts, route => signedOut ? route.fulfill({ status: 401, json: {} })
    : route.fulfill({ json: { message: { accounts: grants.map((account_id, index) => ({
      account_id, company: "Synthetic branch " + index, customer: "Fixture customer " + index,
    })) } } }));
  await switchPage.route(url => url.pathname.endsWith(".portal_orders"), route => {
    const id = new URL(route.request().url()).searchParams.get("account_id");
    assert(grants.includes(id));
    return route.fulfill({ json: { message: { orders: [{
      order_id: id + "-order", reference: orderRef(id), status: "dispatched", lines: [{ sku: "RAM-001", quantity: 1 }],
      shipments: [{ shipment_id: id + "-shipment", delivery_note: id + "-delivery", invoice: invoiceName(id), status: "dispatched" }],
      return_requests: [],
    }], page: 1, has_more: id === grants[1] } } });
  });
  await switchPage.route(url => url.pathname.endsWith(".portal_repairs"), route => route.fulfill({
    json: { message: { repairs: [], page: 1, has_more: false } },
  }));
  let secondReads = 0;
  await switchPage.route(portalPdf, async route => {
    const id = new URL(route.request().url()).searchParams.get("account_id");
    if (id === grants[0]) await switchPdfGate;
    if (id === grants[1] && ++secondReads === 2) await logoutPdfGate;
    await route.fulfill({ json: { message: { pdf_base64: Buffer.from("%PDF-1.4\n%%EOF\n").toString("base64") } } });
  });
  await switchPage.route(isLogout, async route => {
    assert.equal(route.request().method(), "POST");
    await logoutGate;
    signedOut = true;
    await route.fulfill({ json: { message: "Logged out" } });
  });
  await switchPage.addInitScript(() => {
    window.fixtureAccountPdfClicks = 0;
    const click = HTMLAnchorElement.prototype.click;
    HTMLAnchorElement.prototype.click = function () {
      if (this.download.endsWith(".pdf")) window.fixtureAccountPdfClicks++;
      return click.call(this);
    };
  });
  const readCount = () => switchPage.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(
    () => resolve(window.fixtureAccountPdfClicks)))));
  const waitForPdfRequest = id => switchPage.waitForRequest(request => {
    const url = new URL(request.url());
    return portalPdf(url) && url.searchParams.get("account_id") === id;
  });
  const waitForPdfResponse = id => switchPage.waitForResponse(response => {
    const url = new URL(response.url());
    return portalPdf(url) && url.searchParams.get("account_id") === id;
  });
  const invoiceButton = switchPage.getByRole("button", { name: "Download invoice", exact: true });
  try {
    await switchPage.goto(BASE + "#/customer-portal");
    await switchPage.getByText(orderRef(grants[0]), { exact: true }).waitFor();
    await Promise.all([waitForPdfRequest(grants[0]), invoiceButton.click()]);
    await switchPage.getByRole("combobox", { name: /Customer account/ }).selectOption(grants[1]);
    await switchPage.getByText(orderRef(grants[1]), { exact: true }).waitFor();
    const firstResponse = waitForPdfResponse(grants[0]);
    releaseSwitchPdf();
    await (await firstResponse).finished();
    check("changing customer accounts discards a late invoice from the previous account",
      await readCount() === 0 && await switchPage.getByText(orderRef(grants[0]), { exact: true }).count() === 0);
    const [currentDownload, currentRequest] = await Promise.all([
      switchPage.waitForEvent("download"), waitForPdfRequest(grants[1]), invoiceButton.click(),
    ]);
    check("the invoice for the newly selected account downloads with its own document reference",
      currentDownload.suggestedFilename() === invoiceName(grants[1]) + ".pdf" &&
      new URL(currentRequest.url()).searchParams.get("order_id") === grants[1] + "-order");
    let returnPosts = 0;
    let refreshedReturns = 0;
    const returnEndpoint = url => url.pathname.endsWith(".request_portal_return");
    await switchPage.route(returnEndpoint, route => {
      returnPosts++;
      assert.equal(route.request().postDataJSON()?.account_id, grants[1]);
      return route.fulfill({ json: { message: { request_id: "fixture-return-request", status: "requested" } } });
    });
    await switchPage.route(url => url.pathname.endsWith(".portal_orders"), async route => {
      const page = new URL(route.request().url()).searchParams.get("page");
      if (page === "2") return route.fulfill({ json: { message: { orders: [], page: 2, has_more: false } } });
      assert.equal(page, "1");
      refreshedReturns++;
      if (refreshedReturns === 1) return route.fulfill({ status: 503, json: {} });
      return route.fulfill({ json: { message: { orders: [{
        order_id: grants[1] + "-order", reference: orderRef(grants[1]), status: "dispatched", lines: [{ sku: "RAM-001", quantity: 1 }],
        shipments: [{ shipment_id: grants[1] + "-shipment", delivery_note: grants[1] + "-delivery",
          invoice: invoiceName(grants[1]), status: "dispatched" }],
        return_requests: [{ request_id: "fixture-return-request", delivery_note: grants[1] + "-delivery", status: "authorized" }],
      }], page: 1, has_more: false } } });
    });
    const returnButton = switchPage.getByRole("button", { name: "Request a return", exact: true });
    await returnButton.click();
    await switchPage.getByLabel("Reason for return", { exact: true }).fill("Synthetic return request");
    await switchPage.locator('[data-test="portal-order"] form').getByRole("button", { name: "Request a return", exact: true }).click();
    const receipt = switchPage.locator('[data-test="portal-return-confirmed"]');
    await receipt.getByText("Return request received.", { exact: true }).waitFor();
    check("an acknowledged customer return is recorded immediately and cannot be sent twice",
      returnPosts === 1 && refreshedReturns === 0 && await returnButton.count() === 0);
    await switchPage.getByRole("button", { name: "Next", exact: true }).click();
    await switchPage.getByText(orderRef(grants[1]), { exact: true }).waitFor({ state: "detached" });
    const refreshReturn = receipt.getByRole("button", { name: "Refresh return status", exact: true });
    await refreshReturn.click();
    await switchPage.getByRole("alert").waitFor();
    check("a return status read failure keeps the acknowledgement without another write",
      returnPosts === 1 && refreshedReturns === 1 && await receipt.isVisible() && await returnButton.count() === 0);
    await refreshReturn.click();
    await switchPage.getByText("Request a return · Authorized", { exact: true }).waitFor();
    check("refreshing an acknowledged return returns to its page and uses only reads",
      returnPosts === 1 && refreshedReturns === 2);
    const secondShipment = { shipment_id: "fixture-lost-reply-shipment", delivery_note: "fixture-lost-reply-delivery",
      invoice: null, status: "dispatched" };
    const draftShipment = { shipment_id: "fixture-unsaved-return-shipment", delivery_note: "fixture-unsaved-return-delivery",
      invoice: null, status: "dispatched" };
    let recoveredReturnReads = 0;
    const recoveredSearches = [];
    await switchPage.route(url => url.pathname.endsWith(".portal_orders"), route => {
      const criteria = new URL(route.request().url()).searchParams;
      recoveredSearches.push([criteria.get("account_id"), criteria.get("search")]);
      const read = recoveredReturnReads++;
      if (read === 1) return route.fulfill({ json: { message: { orders: [], page: 1, has_more: false } } });
      const recovered = read > 0;
      return route.fulfill({ json: { message: { orders: [{
        order_id: grants[1] + "-order", reference: orderRef(grants[1]), status: "dispatched", lines: [{ sku: "RAM-001", quantity: 1 }],
        shipments: [{ shipment_id: grants[1] + "-shipment", delivery_note: grants[1] + "-delivery",
          invoice: invoiceName(grants[1]), status: "dispatched" }, secondShipment, ...(recovered ? [draftShipment] : [])],
        return_requests: [{ request_id: "fixture-return-request", delivery_note: grants[1] + "-delivery", status: "authorized" },
          ...(recovered ? [{ request_id: "fixture-lost-reply-return", delivery_note: secondShipment.delivery_note, status: "requested" }] : [])],
      }], page: 1, has_more: false } } });
    });
    await switchPage.route(returnEndpoint, route => {
      returnPosts++;
      assert.equal(route.request().postDataJSON()?.shipment_id, secondShipment.shipment_id);
      return route.abort("failed");
    }, { times: 1 });
    await refreshReturn.click();
    await returnButton.click();
    await switchPage.getByLabel("Reason for return", { exact: true }).fill("Synthetic lost acknowledgement");
    await switchPage.locator('[data-test="portal-order"] form').getByRole("button", { name: "Request a return", exact: true }).click();
    const uncertain = switchPage.locator('[data-test="portal-return-uncertain"]');
    await uncertain.waitFor();
    check("an ambiguous return response blocks another write until the status is checked",
      returnPosts === 2 && await returnButton.isDisabled());
    await uncertain.getByRole("button", { name: "Refresh return status", exact: true }).click();
    await switchPage.getByText("Request a return · Requested", { exact: true }).waitFor();
    check("a lost return reply is recovered by reading the same order after it moves off the current page",
      returnPosts === 2 && recoveredReturnReads === 3 && await uncertain.count() === 0 &&
      recoveredSearches[2][0] === grants[1] && recoveredSearches[2][1] === grants[1] + "-order" &&
      await receipt.getByRole("status").locator("bdi").textContent() === secondShipment.delivery_note);
    await switchPage.route(returnEndpoint, route => {
      returnPosts++;
      assert.equal(route.request().postDataJSON()?.shipment_id, draftShipment.shipment_id);
      return route.abort("failed");
    }, { times: 1 });
    await returnButton.click();
    const preservedReason = "Synthetic reason still in the return form";
    const reason = switchPage.getByLabel("Reason for return", { exact: true });
    await reason.fill(preservedReason);
    await switchPage.locator('[data-test="portal-order"] form').getByRole("button", { name: "Request a return", exact: true }).click();
    await uncertain.waitFor();
    check("the uncertain return notice identifies the exact shipment, not the previously confirmed one",
      await uncertain.getByRole("status").locator("bdi").textContent() === draftShipment.delivery_note && await receipt.count() === 0);
    await uncertain.getByRole("button", { name: "Refresh return status", exact: true }).click();
    await reason.waitFor();
    check("keyboard focus returns to the saved reason after the status check",
      await reason.evaluate(node => node === document.activeElement));
    const restored = switchPage.locator('[data-test="portal-return-draft-restored"]');
    check("when the status check finds no saved return it restores the draft and explains why without posting",
      await reason.inputValue() === preservedReason && returnPosts === 3 && recoveredReturnReads === 4 &&
      await receipt.count() === 0 && await uncertain.count() === 0 &&
      (await restored.textContent())?.includes("did not find a saved request") && await restored.getAttribute("role") === "status");

    await Promise.all([waitForPdfRequest(grants[1]), invoiceButton.click()]);
    await Promise.all([
      switchPage.waitForRequest(request => isLogout(new URL(request.url()))),
      switchPage.getByRole("button", { name: "Sign out", exact: true }).click(),
    ]);
    const signingOutResponse = waitForPdfResponse(grants[1]);
    releaseLogoutPdf();
    await (await signingOutResponse).finished();
    check("signing out suppresses a late invoice even before the logout response returns", await readCount() === 1);
    const loggedOut = switchPage.waitForResponse(response => isAccounts(new URL(response.url())) && response.status() === 401);
    releaseLogout();
    await loggedOut;
    await switchPage.locator('[data-test="signin-submit"]').waitFor();
    check("signing out clears the customer account and its orders", await switchPage.locator('[data-test="portal-order"]').count() === 0);
  } finally {
    releaseSwitchPdf();
    releaseLogoutPdf();
    releaseLogout();
    await switchingPortal.close();
  }
  await scenario({ user: "admin" });
  const repairProducts = url => url.pathname.endsWith(".list_products") && !url.searchParams.get("search");
  await admin.route(repairProducts, async route => {
    const response = await route.fetch();
    const payload = await response.json();
    const products = payload.message.products.filter(row => row.sku !== "RAM-001");
    await route.fulfill({ response, json: { ...payload, message: { ...payload.message, products } } });
  });
  await admin.click('[data-test="nav-repairs"]');
  const repairsPanel = admin.locator('[data-test="repairs"]');
  await repairsPanel.getByRole("combobox").first().selectOption({ label: "Quote buyer" });
  await repairsPanel.getByLabel("Device and model", { exact: true }).fill("Workshop terminal");
  await repairsPanel.getByLabel("Serial number", { exact: true }).fill("TERMINAL-001");
  await repairsPanel.getByLabel("Condition on arrival", { exact: true }).fill("No power");
  const receiveDevice = repairsPanel.getByRole("button", { name: "Receive device", exact: true });
  const repair = repairsPanel.locator('[data-test="repair-detail"]');
  let intakeWrites = 0;
  const observeRepairIntakes = request => { if (isFixturePost(request, "receive_repair")) intakeWrites++; };
  admin.on("request", observeRepairIntakes);
  try {
    const received = await fixturePostReply(admin, "receive_repair", () => receiveDevice.click(), { failNextRead: "repair_detail" });
    const stale = repairsPanel.locator('[data-test="repair-history-stale"]');
    await stale.waitFor();
    const confirmation = await repairsPanel.locator('[data-test="repair-intake-confirmed"]').innerText();
    check("the received device keeps its serial and exact repair ID when repair detail fails",
      confirmation.includes("TERMINAL-001") && confirmation.includes(received.data.display_code)
        && (await repair.count()) === 0 && await receiveDevice.isDisabled()
        && (await repairsPanel.getByLabel("Serial number", { exact: true }).inputValue()) === "");
    await repairsPanel.locator('[data-test="repair-history-retry"]').click();
    await repair.getByRole("heading", { name: /Workshop terminal.*TERMINAL-001/ }).waitFor();
    check("refreshing the acknowledged repair opens its record without repeating intake",
      intakeWrites === 1 && (await stale.count()) === 0 && await receiveDevice.isEnabled());
  } finally { admin.off("request", observeRepairIntakes); }
  await repair.getByRole("button", { name: "Start repair", exact: true }).click();
  try {
    const picker = repair.locator('[data-test="repair-part-product"]');
    await picker.waitFor();
    check("the repair part is absent from the initial catalog page",
      !(await picker.locator("option").allTextContents()).some(label => label.includes("RAM-001")));
    const search = admin.waitForResponse(response => {
      const url = new URL(response.url());
      return url.pathname.endsWith(".list_products") && url.searchParams.get("search") === "RAM-001" && url.searchParams.get("active") === "1";
    });
    await repair.locator('[data-test="repair-part-sku-search"]').fill("RAM-001");
    await search;
    const part = await picker.locator("option").filter({ hasText: /^RAM-001 ·/ }).getAttribute("value");
    await picker.selectOption(part);
    await repair.locator('[data-test="repair-part-shelf"]').selectOption({ index: 1 });
    const selectedShelf = await repair.locator('[data-test="repair-part-shelf"]').inputValue();
    const issueQuantity = repair.locator('[data-test="repair-part-quantity"]');
    await issueQuantity.fill("١٫٥");
    assert(await repair.getByRole("button", { name: "Use part", exact: true }).isDisabled());
    await issueQuantity.fill("١");
    const posted = await fixturePostReply(admin, "issue_repair_part",
      () => repair.getByRole("button", { name: "Use part", exact: true }).click(), { replaceReplyStatus: 503 });
    check("an Arabic keypad quantity issues one searched part on the selected repair and shelf",
      posted.body.product_id === part && posted.body.location_id === selectedShelf && posted.body.quantity === 1
        && !!posted.data.stock_entry);
    const pending = repairsPanel.locator('[data-test="repair-part-pending"]');
    await pending.waitFor();
    await admin.reload();
    await pending.waitFor();
    check("a temporary repair part error retains its pending SKU and quantity after reload",
      (await pending.innerText()).includes("RAM-001 × 1"));
    let issuePosts = 0;
    const observeParts = request => {
      if (request.method() === "POST" && new URL(request.url()).pathname.endsWith(".issue_repair_part")) issuePosts++;
    };
    admin.on("request", observeParts);
    try {
      const retried = await fixturePostReply(admin, "issue_repair_part",
        () => repairsPanel.locator('[data-test="repair-part-retry"]').click(), { failNextRead: "repair_detail" });
      const stale = repairsPanel.locator('[data-test="repair-history-stale"]');
      await stale.waitFor();
      await pending.waitFor({ state: "detached" });
      check("retry returns the original repair stock entry and keeps confirmation on a failed history read",
        JSON.stringify(retried.body) === JSON.stringify(posted.body) && retried.data.stock_entry === posted.data.stock_entry
          && (await repairsPanel.locator('[data-test="repair-part-confirmed"]').innerText()).includes(posted.data.stock_entry));
      await repairsPanel.locator('[data-test="repair-history-retry"]').click();
      await stale.waitFor({ state: "detached" });
      const history = repair.getByText(/RAM-001 × 1 · REPAIR-ISSUE-MOCK/);
      await history.waitFor();
      await repair.getByText("Issued from stock. Installation not confirmed.", { exact: true }).waitFor();
      check("the repair history says stock was issued without claiming installation", true);
      check("repair history refreshed read-only and still shows one issue with its SKU",
        issuePosts === 1 && (await history.count()) === 1 && (await picker.inputValue()) === "");
      await repair.locator('[data-test="repair-part-sku-search"]').fill("RAM-001");
      await picker.selectOption(part);
      await repair.locator('[data-test="repair-part-shelf"]').selectOption(selectedShelf);
      const another = await fixturePostReply(admin, "issue_repair_part",
        () => repair.getByRole("button", { name: "Use part", exact: true }).click());
      await history.nth(1).waitFor();
      check("a deliberate second repair issue of the same part gets its own stock entry",
        another.body.operation_reference !== posted.body.operation_reference
          && another.data.stock_entry !== posted.data.stock_entry && (await history.count()) === 2);
    } finally { admin.off("request", observeParts); }
  } finally { await admin.unroute(repairProducts); }
  const laborRate = repair.locator('[data-test="repair-labor-rate"]');
  await laborRate.fill("۶۲٫۵۰");
  const laborMinutes = repair.locator('[data-test="repair-labor-minutes"]');
  await laborMinutes.fill("٣٠٫٥");
  assert(await repair.getByRole("button", { name: "Record labor", exact: true }).isDisabled());
  await laborMinutes.fill("۳۰");
  let laborWrites = 0;
  const observeLabor = request => {
    if (request.method() === "POST" && new URL(request.url()).pathname.endsWith(".record_repair_labor")) laborWrites++;
  };
  admin.on("request", observeLabor);
  try {
    const saveLabor = repair.getByRole("button", { name: "Record labor", exact: true });
    for (const invalid of ["٦٢٫٥٠٥", "٦٢٬٥٠", "٠", "١٠٠٠٠٠٠٠٠٠"]) {
      await laborRate.fill(invalid);
      assert(await saveLabor.isDisabled());
    }
    assert.equal(laborWrites, 0);
    await laborRate.fill("۶۲٫۵۰");
    const laborReply = await fixturePostReply(admin, "record_repair_labor",
      () => repair.getByRole("button", { name: "Record labor", exact: true }).click(), { loseReply: true });
    const pending = repairsPanel.locator('[data-test="repair-labor-pending"]');
    await pending.waitFor();
    await admin.reload();
    await pending.waitFor();
    check("Arabic keypad labor minutes retain their exact value after lost reply and reload",
      laborReply.body.minutes === 30 && laborReply.body.hourly_cost === "62.50" && (await pending.innerText()).includes("30"));
    const replay = await fixturePostReply(admin, "record_repair_labor",
      () => repairsPanel.locator('[data-test="repair-labor-retry"]').click(), { failNextRead: "repair_detail" });
    const stale = repairsPanel.locator('[data-test="repair-history-stale"]');
    await stale.waitFor();
    await pending.waitFor({ state: "detached" });
    const confirmation = repairsPanel.locator('[data-test="repair-labor-confirmed"]');
    check("labor retry reuses the same request and preserves confirmation when history cannot refresh",
      JSON.stringify(replay.body) === JSON.stringify(laborReply.body) && replay.data.activity_id === laborReply.data.activity_id
        && (await confirmation.innerText()).includes(laborReply.data.activity_id));
    await repairsPanel.locator('[data-test="repair-history-retry"]').click();
    await repair.getByText(/Labor cost 31\.25 ILS/).waitFor();
    check("refreshing labor history does not record or charge labor twice",
      laborWrites === 2 && (await repair.getByLabel("Cost per hour", { exact: true }).inputValue()) === "");
  } finally { admin.off("request", observeLabor); }
  await repair.getByLabel("Diagnosis and work performed", { exact: true }).fill("Replaced failed power supply.");
  await repair.getByRole("button", { name: "Mark ready for pickup", exact: true }).click();
  const serviceFee = repair.locator('[data-test="repair-service-fee"]');
  let invoiceWrites = 0;
  const observeRepairInvoices = request => {
    if (request.method() === "POST" && new URL(request.url()).pathname.endsWith(".issue_repair_invoice")) invoiceWrites++;
  };
  admin.on("request", observeRepairInvoices);
  try {
    const issueInvoice = repair.getByRole("button", { name: "Issue invoice", exact: true });
    for (const invalid of ["", "٠", "٨٠٫٢٥١", "٨٠٬٢٥", "80,250", "١٠٠٠٠٠٠٠٠٠"]) {
      await serviceFee.fill(invalid);
      assert(await issueInvoice.isDisabled());
    }
    assert.equal(invoiceWrites, 0);
    await serviceFee.fill("۸۰٫۲۵");
    const issued = await fixturePostReply(admin, "issue_repair_invoice",
      () => issueInvoice.click(), { failNextRead: "repair_detail" });
    check("Arabic keypad repair service fee sends exact cents in one invoice request", issued.body.fee === "80.25");
    const stale = repairsPanel.locator('[data-test="repair-history-stale"]');
    await stale.waitFor();
    const invoiceConfirmation = repairsPanel.locator('[data-test="repair-invoice-confirmed"]');
    check("the acknowledged repair invoice remains visible and printable when its history refresh fails",
      (await invoiceConfirmation.innerText()).includes(issued.data.invoice)
        && await repair.getByRole("button", { name: /REPAIR-INV-MOCK-1/ }).isEnabled()
        && (await repair.getByRole("button", { name: "Issue invoice", exact: true }).count()) === 0);
    await Promise.all([
      admin.waitForResponse(response => new URL(response.url()).pathname.endsWith(".repair_detail") && response.ok()),
      repairsPanel.locator('[data-test="repair-history-retry"]').click(),
    ]);
    await admin.waitForFunction(() => document.querySelector('[data-test="repair-invoice-print"]')?.disabled === false);
    check("refreshing repair invoice history does not issue the invoice again",
      invoiceWrites === 1 && (await stale.count()) === 0);
  } finally { admin.off("request", observeRepairInvoices); }
  const repairPrintButton = repair.locator('[data-test="repair-invoice-print"]');
  const staffRepairPrint = url => url.pathname.endsWith(".print_repair_invoice");
  async function assertAbandonedRepairPrint(label, leave, expectedTabs = 0) {
    let releaseStaffRepairPrint;
    const heldStaffRepairPrint = new Promise(resolve => { releaseStaffRepairPrint = resolve; });
    await admin.route(staffRepairPrint, async route => {
      await heldStaffRepairPrint;
      await route.continue();
    }, { times: 1 });
    await admin.evaluate(() => {
      window.fixtureLateRepairPrint = 0;
      const open = window.open;
      window.restoreRepairPrint = () => { window.open = open; };
      window.open = (...args) => {
        if (String(args[0]).startsWith("blob:")) window.fixtureLateRepairPrint++;
        return open.apply(window, args);
      };
    });
    try {
      const requested = admin.waitForRequest(req => staffRepairPrint(new URL(req.url())));
      await repairPrintButton.click();
      await requested;
      await leave();
      const late = admin.waitForResponse(res => staffRepairPrint(new URL(res.url())));
      releaseStaffRepairPrint();
      await (await late).finished();
      await admin.waitForFunction(() => !document.querySelector('[data-test="repair-invoice-print"]')?.disabled);
      await admin.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
      check(label, await admin.evaluate(() => window.fixtureLateRepairPrint) === expectedTabs);
    } finally {
      releaseStaffRepairPrint();
      await admin.evaluate(() => window.restoreRepairPrint());
    }
  }
  await assertAbandonedRepairPrint("after a language change only the fresh service invoice opens", async () => {
    await admin.selectOption('[data-test="locale"]', "ar");
    const [fresh, request] = await Promise.all([
      admin.context().waitForEvent("page"),
      admin.waitForRequest(req => staffRepairPrint(new URL(req.url()))),
      repairPrintButton.click(),
    ]);
    await fresh.getByRole("heading", { name: "فاتورة", exact: true }).waitFor();
    check("a fresh Arabic service invoice opens before the old response and without blocking the repair form",
      new URL(request.url()).searchParams.get("locale") === "ar" &&
      await fresh.locator("html").getAttribute("dir") === "rtl" &&
      await repairsPanel.locator('[data-test="repair-intake-submit"]').isEnabled());
    await fresh.close();
  }, 1);
  await assertAbandonedRepairPrint("leaving Repairs discards a delayed service invoice without opening a tab", async () => {
    await admin.click('[data-test="nav-stock"]');
    await repairsPanel.waitFor({ state: "detached" });
  });
  await admin.click('[data-test="nav-repairs"]');
  await repairsPanel.locator('[data-test="repair-row"]').getByRole("button", { name: /TERMINAL-001/ }).click();
  await checkPrintLocales(admin, repairPrintButton, { ar: "فاتورة", de: "Rechnung", en: "Invoice" });
  await repair.getByRole("button", { name: "Hand device back", exact: true }).click();
  await repair.getByText(/Returned · No power/).waitFor();
  check("repair tracks customer custody, labor and the service invoice through handover", true);
  const recentRepairs = url => url.pathname.endsWith(".list_repairs") && !url.searchParams.has("serial_number");
  await admin.route(recentRepairs, async route => {
    const response = await route.fetch();
    const payload = await response.json();
    const repairs = payload.message.repairs.filter(row => row.serial_number !== "TERMINAL-001");
    await route.fulfill({ response, json: { ...payload, message: { ...payload.message, repairs } } });
  });
  try {
    const initialList = admin.waitForResponse(response => recentRepairs(new URL(response.url())) && response.ok());
    await admin.reload();
    await initialList;
    const serial = repairsPanel.locator('[data-test="repair-serial-search"]');
    check("the returned device may be absent from the recent repair page",
      (await repairsPanel.locator('[data-test="repair-row"]').count()) === 0);
    await serial.fill("TERMINAL");
    await repairsPanel.locator('[data-test="repair-search-submit"]').click();
    await repairsPanel.locator('[data-test="repair-search-empty"]').waitFor();
    check("a partial device serial does not return another repair", (await repairsPanel.locator('[data-test="repair-row"]').count()) === 0);
    const recordSearch = repairsPanel.getByRole("searchbox");
    const recordButton = repairsPanel.locator('[data-test="repair-record-search-submit"]');
    await recordSearch.fill("Workshop");
    const submittedSearch = admin.waitForResponse(response => {
      const url = new URL(response.url());
      return url.pathname.endsWith(".list_repairs") && url.searchParams.get("search") === "Workshop";
    });
    await recordButton.click();
    await submittedSearch;
    await recordSearch.fill("not yet applied");
    const combinedRequest = admin.waitForRequest(request => {
      const url = new URL(request.url());
      return url.pathname.endsWith(".list_repairs") && url.searchParams.get("serial_number") === "TERMINAL-001";
    });
    await serial.fill(" TERMINAL-001 ");
    await serial.press("Enter");
    check("exact serial is combined with the applied record search, not its unsubmitted draft",
      new URL((await combinedRequest).url()).searchParams.get("search") === "Workshop");
    const recovered = repairsPanel.locator('[data-test="repair-row"]').getByRole("button", { name: /TERMINAL-001/ });
    await recovered.click();
    await repair.getByText(/Returned · No power/).waitFor();
    check("the full device serial retrieves a returned repair beyond the initial list",
      (await repair.innerText()).includes("REPAIR-INV-MOCK-1"));
    const onlyRecord = admin.waitForRequest(request => recentRepairs(new URL(request.url())));
    await repairsPanel.locator('[data-test="repair-search-clear"]').click();
    await repair.waitFor({ state: "detached" });
    check("clearing the serial keeps the applied record search and closes the hidden result",
      new URL((await onlyRecord).url()).searchParams.get("search") === "Workshop" &&
      (await recordSearch.inputValue()) === "not yet applied" &&
      (await serial.inputValue()) === "" && (await repairsPanel.locator('[data-test="repair-row"]').count()) === 0);
    await recordSearch.fill("");
    const recentWithoutFilter = admin.waitForResponse(response => {
      const url = new URL(response.url());
      return recentRepairs(url) && !url.searchParams.has("search");
    });
    await recordButton.click();
    await recentWithoutFilter;
  } finally { await admin.unroute(recentRepairs); }

  const intakeSubmit = repairsPanel.locator('[data-test="repair-intake-submit"]');
  const intakePending = repairsPanel.locator('[data-test="repair-intake-pending"]');
  const intakeCheck = repairsPanel.locator('[data-test="repair-intake-check"]');
  const intakeSaved = repairsPanel.locator('[data-test="repair-intake-confirmed"]');
  const intakePrefix = "smartstock:pending-repair-intake:";
  const readIntakeSlot = () => admin.evaluate(prefix =>
    Object.keys(sessionStorage).filter(key => key.startsWith(prefix)).map(key => sessionStorage.getItem(key)), intakePrefix);
  async function fillIntake(serial) {
    await repairsPanel.getByRole("combobox").first().selectOption({ label: "Quote buyer" });
    await repairsPanel.getByLabel("Device and model", { exact: true }).fill("Fixture recovery device");
    await repairsPanel.getByLabel("Serial number", { exact: true }).fill(serial);
    await repairsPanel.getByLabel("Condition on arrival", { exact: true }).fill("Fixture condition notes");
  }
  const intakePosts = [];
  const trackIntake = request => { if (isFixturePost(request, "receive_repair")) intakePosts.push(request.postDataJSON()); };
  admin.on("request", trackIntake);
  try {
    await fillIntake("INTAKE-ACK-LOST");
    await admin.evaluate(prefix => {
      const set = Storage.prototype.setItem;
      window.restoreIntakeSet = () => { Storage.prototype.setItem = set; };
      Storage.prototype.setItem = function (key, value) {
        if (this === sessionStorage && key.startsWith(prefix)) throw new Error("Fixture: intake reference storage blocked");
        return set.call(this, key, value);
      };
    }, intakePrefix);
    await intakeSubmit.click();
    await repairsPanel.locator('[data-test="repair-intake-storage-error"]').waitFor();
    check("intake sends nothing if its recovery reference cannot be saved", intakePosts.length === 0);
    await admin.evaluate(() => window.restoreIntakeSet());
    const lost = await fixturePostReply(admin, "receive_repair", () => intakeSubmit.click(), { replaceReplyStatus: 503 });
    await intakePending.waitFor();
    check("the intake slot stores only the reference, not customer or condition details",
      JSON.stringify(await readIntakeSlot()) === JSON.stringify([lost.body.operation_reference]));
    await admin.reload();
    await intakePending.waitFor();
    check("a temporary repair intake error survives reload and blocks a new submission", await intakeSubmit.isDisabled());
    await admin.evaluate(prefix => {
      const remove = Storage.prototype.removeItem;
      window.restoreIntakeRemove = () => { Storage.prototype.removeItem = remove; };
      Storage.prototype.removeItem = function (key) {
        if (this === sessionStorage && key.startsWith(prefix)) throw new Error("Fixture: intake cleanup blocked");
        return remove.call(this, key);
      };
    }, intakePrefix);
    await intakeCheck.click();
    await repair.getByRole("heading", { name: /INTAKE-ACK-LOST/ }).waitFor();
    await repairsPanel.locator('[data-test="repair-intake-storage-error"]').waitFor();
    check("reloading and checking the original intake restores its exact ID with no second write",
      intakePosts.length === 1 && (await intakeSaved.innerText()).includes(lost.data.display_code)
        && (await intakeSaved.innerText()).includes("INTAKE-ACK-LOST") && await intakeSubmit.isDisabled());
    await admin.evaluate(() => window.restoreIntakeRemove());
    await intakeCheck.click();
    await intakePending.waitFor({ state: "detached" });
    check("retrying intake cleanup does not write and removes its tab reference",
      intakePosts.length === 1 && (await readIntakeSlot()).length === 0);

    await fillIntake("INTAKE-REQUEST-LOST");
    await admin.route(url => url.pathname.endsWith(".receive_repair"), route => route.abort(), { times: 1 });
    await intakeSubmit.click();
    await intakePending.waitFor();
    await intakeCheck.click();
    await intakePending.getByText(/No record is visible yet/).waitFor();
    check("no intake result is not shown as success and the check does not send a write",
      intakePosts.length === 2 && (await intakeSaved.count()) === 0);
    const sent = await fixturePostReply(admin, "receive_repair", () => intakeSubmit.click());
    await repair.getByRole("heading", { name: /INTAKE-REQUEST-LOST/ }).waitFor();
    check("explicit intake retry after a missing result reuses the exact original request",
      intakePosts.length === 3 && JSON.stringify(intakePosts[1]) === JSON.stringify(sent.body)
        && (await intakeSaved.innerText()).includes(sent.data.display_code));
  } finally { admin.off("request", trackIntake); }

  const uncertainInvoice = repairsPanel.locator('[data-test="repair-invoice-pending"]');
  const checkInvoice = uncertainInvoice.locator('[data-test="repair-invoice-check"]');
  const retryInvoice = uncertainInvoice.locator('[data-test="repair-invoice-exact-retry"]');
  const issueCurrentInvoice = repair.getByRole("button", { name: "Issue invoice", exact: true });
  const invoiceRequests = [];
  const trackInvoice = request => { if (isFixturePost(request, "issue_repair_invoice")) invoiceRequests.push(request.postDataJSON()); };
  async function readyForInvoice(serial, amount) {
    await fillIntake(serial);
    const intake = await fixturePostReply(admin, "receive_repair", () => intakeSubmit.click());
    await repair.getByRole("heading", { name: new RegExp(serial) }).waitFor();
    await repair.getByRole("button", { name: "Start repair", exact: true }).click();
    await repair.getByLabel("Diagnosis and work performed", { exact: true }).fill("Inspected synthetic device.");
    await repair.getByRole("button", { name: "Mark ready for pickup", exact: true }).click();
    await repair.locator('[data-test="repair-service-fee"]').fill(amount);
    return intake.data.repair_id;
  }
  admin.on("request", trackInvoice);
  try {
    const repairId = await readyForInvoice("INVOICE-ACK-LOST", "٧٢٫٥٠");
    const invoicePrefix = "smartstock:pending-repair-invoice:";
    const readInvoiceSlots = () => admin.evaluate(prefix =>
      Object.keys(sessionStorage).filter(key => key.startsWith(prefix)).map(key => sessionStorage.getItem(key)), invoicePrefix);
    await admin.evaluate(prefix => {
      const set = Storage.prototype.setItem;
      window.restoreInvoiceSet = () => { Storage.prototype.setItem = set; };
      Storage.prototype.setItem = function (key, value) {
        if (this === sessionStorage && key.startsWith(prefix)) throw new Error("Fixture: invoice reference blocked");
        return set.call(this, key, value);
      };
    }, invoicePrefix);
    await issueCurrentInvoice.click();
    await repairsPanel.locator('[data-test="repair-invoice-storage-error"]').waitFor();
    check("repair invoice sends no request when the opaque visit reference cannot be stored", invoiceRequests.length === 0);
    await admin.evaluate(() => window.restoreInvoiceSet());
    const lostInvoice = await fixturePostReply(admin, "issue_repair_invoice", () => issueCurrentInvoice.click(), { replaceReplyStatus: 503 });
    await uncertainInvoice.getByText(repairId, { exact: true }).waitFor();
    assert(await issueCurrentInvoice.isDisabled());
    assert.equal(await retryInvoice.count(), 0);
    assert.deepEqual(await readInvoiceSlots(), [repairId]);
    await admin.reload();
    await uncertainInvoice.getByText(repairId, { exact: true }).waitFor();
    assert.equal(await retryInvoice.count(), 0);
    const readPostedInvoice = admin.waitForRequest(request => {
      const url = new URL(request.url());
      return request.method() === "GET" && url.pathname.endsWith(".repair_detail") && url.searchParams.get("repair_id") === repairId;
    });
    await checkInvoice.click();
    await readPostedInvoice;
    await repairsPanel.locator('[data-test="repair-invoice-confirmed"]').getByText(lostInvoice.data.invoice, { exact: true }).waitFor();
    check("a temporary repair invoice error recovers the original invoice after reload with one exact read and no billing data in storage",
      invoiceRequests.length === 1 && await uncertainInvoice.count() === 0
        && await repair.locator('[data-test="repair-invoice-print"]').isVisible() && (await readInvoiceSlots()).length === 0);

    const unsentRepairId = await readyForInvoice("INVOICE-REQUEST-LOST", "٧٣٫١٥");
    await admin.route(url => url.pathname.endsWith(".issue_repair_invoice"), route => route.abort(), { times: 1 });
    await issueCurrentInvoice.click();
    await uncertainInvoice.getByText(unsentRepairId, { exact: true }).waitFor();
    await checkInvoice.click();
    await retryInvoice.waitFor();
    assert.equal(invoiceRequests.length, 2);
    assert(await issueCurrentInvoice.isDisabled());
    const originalRetry = await fixturePostReply(admin, "issue_repair_invoice", () => retryInvoice.click());
    await repair.locator('[data-test="repair-invoice-print"]').waitFor();
    check("a missing repair invoice does not resend automatically and retry preserves the exact original request",
      invoiceRequests.length === 3 && JSON.stringify(originalRetry.body) === JSON.stringify(invoiceRequests[1])
        && originalRetry.body.repair_id === unsentRepairId && originalRetry.body.fee === "73.15");

    const missingAfterReload = await readyForInvoice("INVOICE-NOT-SENT-RELOAD", "٧٤٫٢٠");
    await admin.route(url => url.pathname.endsWith(".issue_repair_invoice"), route => route.abort(), { times: 1 });
    await issueCurrentInvoice.click();
    await uncertainInvoice.getByText(missingAfterReload, { exact: true }).waitFor();
    await admin.reload();
    await uncertainInvoice.getByText(missingAfterReload, { exact: true }).waitFor();
    await checkInvoice.click();
    const reviewDraft = uncertainInvoice.locator('[data-test="repair-invoice-review-draft"]');
    await reviewDraft.waitFor();
    assert.equal(await retryInvoice.count(), 0);
    await reviewDraft.click();
    await uncertainInvoice.waitFor({ state: "detached" });
    check("reloading an unsent repair invoice requires reviewing a blank fee without sending another request",
      invoiceRequests.length === 4 && (await readInvoiceSlots()).length === 0
        && (await repair.locator('[data-test="repair-service-fee"]').inputValue()) === ""
        && await issueCurrentInvoice.isDisabled());
  } finally { admin.off("request", trackInvoice); }

  const repairList = url => url.pathname.endsWith(".list_repairs");
  await admin.route(repairList, async route => {
    const response = await route.fetch();
    const payload = await response.json();
    await route.fulfill({ response, json: { ...payload, message: { ...payload.message, diagnosis_only: true } } });
  });
  try {
    await admin.reload();
    await repairsPanel.locator('[data-test="repair-diagnosis-only"]').waitFor();
    await repairsPanel.locator('[data-test="repair-row"]').getByRole("button", { name: /TERMINAL-001/ }).click();
    await repair.locator('[data-test="repair-invoice-print"]').waitFor();
    check("diagnosis-only mode names the restriction and keeps an existing invoice available",
      (await repair.locator('[data-test="repair-invoice-print"]').innerText()).includes("REPAIR-INV-MOCK-1"));
    await repairsPanel.locator('[data-test="repair-row"]').getByRole("button", { name: /INTAKE-REQUEST-LOST/ }).click();
    await repair.getByRole("button", { name: "Start repair", exact: true }).click();
    await repair.getByLabel("Diagnosis and work performed", { exact: true }).fill("Checked power safely; did not replace parts.");
    check("diagnosis-only mode leaves diagnosis and internal labor visible, without a part issue form",
      (await repair.locator('[data-test="repair-part-product"]').count()) === 0
        && await repair.getByLabel("Labor minutes", { exact: true }).isVisible());
    await repair.getByRole("button", { name: "Mark ready for pickup", exact: true }).click();
    await repair.getByRole("button", { name: "Hand device back", exact: true }).click();
    await repair.getByText(/Returned · Fixture condition notes/).waitFor();
    check("diagnosis-only mode allows handover and does not offer a new invoice",
      (await repair.getByRole("button", { name: "Issue invoice", exact: true }).count()) === 0);
  } finally { await admin.unroute(repairList); }

  const repairDetailRoute = url => url.pathname.endsWith(".repair_detail");
  const serialRepairProducts = url => url.pathname.endsWith(".list_products");
  const componentHostId = "a0000000-0000-4000-8f00-000000000019";
  const componentHostTrace = url => url.pathname.endsWith(".trace_inventory");
  let matchingHostReads = 0;
  await admin.route(componentHostTrace, route => {
    const url = new URL(route.request().url());
    const identifier = url.searchParams.get("identifier");
    const matches = url.searchParams.get("product_id") === componentHostId && identifier === "INTAKE-ACK-LOST";
    if (matches) matchingHostReads++;
    return route.fulfill({ json: { message: {
      product_id: matches && matchingHostReads === 1 ? "FIXTURE-WRONG-HOST-PRODUCT" : url.searchParams.get("product_id"),
      kind: "serial", sku: "FIXTURE-CHECK-HOST", identifier, movements: [], warranty_expiry: null, page: 1, has_more: false,
      original_assembly: matches ? { work_order: "FIXTURE-HOST-WORK", stock_entry: "FIXTURE-HOST-VOUCHER", components: [] } : null,
    } } });
  });
  await admin.route(serialRepairProducts, async route => {
    const response = await route.fetch();
    const { message } = await response.json();
    await route.fulfill({ response, json: { message: {
      ...message, products: [...message.products.map(product => product.sku === "RAM-001" ? { ...product, tracking: "serial" } : product),
        { product_id: componentHostId, sku: "FIXTURE-CHECK-HOST", name: "Fixture host", active: true, tracking: "serial", unit_code: "pcs" }],
    } } });
  });
  await admin.route(repairDetailRoute, async route => {
    const response = await route.fetch();
    const payload = await response.json();
    const installation = payload.message.installations?.[0];
    const replacements = installation && payload.message.serial_number === "INTAKE-ACK-LOST" ? [{
      replacement_id: "FIXTURE-REPLACEMENT", slot: "MEMORY-2",
      removed_serial: "FIXTURE-OLD-MEMORY", installed_serial: installation.part_serial,
      before_check_id: "FIXTURE-BEFORE", after_check_id: "FIXTURE-AFTER",
      evidence_reference: "FIXTURE-SWAP-CHECK", recorded_by: "administrator@smartstock.example.com",
      recorded_at: "2026-12-14 08:00:00", stock_issue_state: "cancelled",
    }] : [];
    await route.fulfill({ response, json: { ...payload, message: { ...payload.message, requires_approval: true, replacements } } });
  });
  try {
    await admin.reload();
    const savedDevice = repairsPanel.locator('[data-test="repair-row"]').getByRole("button", { name: /INTAKE-ACK-LOST/ });
    await savedDevice.click();
    const summary = repair.locator('[data-test="repair-approval-summary"]');
    await summary.getByText(/No current approval/).waitFor();
    await repair.getByRole("button", { name: "Start repair", exact: true }).click();
    const partPicker = repair.locator('[data-test="repair-part-product"]');
    await partPicker.waitFor();
    const ramId = await partPicker.locator("option").filter({ hasText: "RAM-001" }).first().getAttribute("value");
    assert(ramId);
    const usePart = repair.getByRole("button", { name: "Use part", exact: true });
    await partPicker.selectOption(ramId);
    check("an unapproved repair keeps diagnosis available but cannot issue the selected part",
      await usePart.isDisabled() && await repair.getByLabel("Diagnosis and work performed", { exact: true }).isVisible());
    const form = repair.locator('[data-test="repair-approval-form"]');
    const save = form.locator('[data-test="repair-approval-submit"]');
    const pending = repairsPanel.locator('[data-test="repair-approval-pending"]');
    const writes = [];
    const watchApproval = request => {
      for (const method of ["record_repair_approval", "issue_repair_part", "record_repair_installation", "record_repair_component_check", "issue_repair_invoice"]) {
        if (isFixturePost(request, method)) writes.push({ method, body: request.postDataJSON() });
      }
    };
    admin.on("request", watchApproval);
    try {
      await form.locator('[data-test="repair-approval-time"]').fill("2025-01-01T10:30:00+01:00");
      await form.locator('[data-test="repair-approval-channel"]').selectOption({ label: "Written" });
      await form.locator('[data-test="repair-approval-evidence"]').fill("FIXTURE-CONSENT-42");
      const approvedAmount = form.locator('[data-test="repair-approval-amount"]');
      await approvedAmount.fill("۹۶٫۰۰");
      await form.locator('[data-test="repair-approval-product"]').selectOption(ramId);
      const approvalQuantity = form.locator('[data-test="repair-approval-quantity"]');
      const addApprovedPart = form.locator('[data-test="repair-approval-add-part"]');
      await approvalQuantity.fill("١٫٥");
      assert(await addApprovedPart.isDisabled());
      await approvalQuantity.fill("۱");
      await addApprovedPart.click();
      check("recording approval requires the operator to attest the customer already approved", await save.isDisabled());
      await form.locator('[data-test="repair-approval-attest"]').check();
      for (const invalid of ["٩٦٬٠٠", "96,000", "٩٦٫٠٠٠٠٠٠١"]) {
        await approvedAmount.fill(invalid);
        assert(await save.isDisabled());
      }
      assert.equal(writes.length, 0);
      await approvedAmount.fill("۹۶٫۰۰");
      const lost = await fixturePostReply(admin, "record_repair_approval", () => save.click(), { replaceReplyStatus: 503 });
      await pending.waitFor();
      check("a temporary approval error blocks editing until the same approval is retried",
        await save.isDisabled() && await usePart.isDisabled());
      const retried = await fixturePostReply(admin, "record_repair_approval",
        () => repairsPanel.locator('[data-test="repair-approval-retry"]').click(), { failNextRead: "repair_detail" });
      const stale = repairsPanel.locator('[data-test="repair-history-stale"]');
      await stale.waitFor();
      const confirmed = repairsPanel.locator('[data-test="repair-approval-saved"]');
      check("approval confirmation survives a failed history read and exact replay returns its original ID",
        retried.data.approval_id === lost.data.approval_id && JSON.stringify(retried.body) === JSON.stringify(lost.body)
          && (await confirmed.innerText()).includes(lost.data.approval_id));
      await repairsPanel.locator('[data-test="repair-history-retry"]').click();
      await summary.getByText(lost.data.approval_id, { exact: true }).waitFor();
      await partPicker.selectOption(ramId);
      check("the repair shows the approved SKU, quantity and gross limit for the selected record without posting stock or an invoice",
        lost.body.max_gross === "96.00" && (await summary.innerText()).includes("96.00 ILS") && (await summary.innerText()).includes("RAM-001 × 1")
          && writes.length === 2 && writes.every(row => row.method === "record_repair_approval"));
      const remaining = summary.locator('[data-test="repair-approval-remaining"]');
      const qty = repair.locator('[data-test="repair-part-quantity"]');
      const scan = repair.locator('[data-test="repair-part-serial"]');
      const shelf = repair.locator('[data-test="repair-part-shelf"]');
      check("a serial-only issue is one unit and needs a shelf before scanning",
        (await remaining.innerText()).includes("Remaining approved quantity: 1")
          && await qty.inputValue() === "1" && !await qty.isEditable() && await scan.isDisabled());
      await shelf.selectOption({ index: 1 });
      await scan.fill("serial with spaces");
      assert(await usePart.isDisabled());
      await scan.fill("FIXTURE-OLD-SHELF");
      await shelf.selectOption({ index: 2 });
      check("switching shelves clears the previous part scan and prevents sending",
        await scan.inputValue() === "" && await usePart.isDisabled());
      await scan.fill("FIXTURE-REPAIR-SCAN");
      const issue = await fixturePostReply(admin, "issue_repair_part", () => usePart.click(), { loseReply: true });
      const pendingPart = repairsPanel.locator('[data-test="repair-part-pending"]');
      await pendingPart.getByText("FIXTURE-REPAIR-SCAN", { exact: true }).waitFor();
      await admin.reload();
      await pendingPart.getByText("FIXTURE-REPAIR-SCAN", { exact: true }).waitFor();
      check("a lost scanned repair issue preserves its exact label after reload without resending",
        writes.filter(row => row.method === "issue_repair_part").length === 1);
      const replayed = await fixturePostReply(admin, "issue_repair_part",
        () => repairsPanel.locator('[data-test="repair-part-retry"]').click());
      const recorded = repairsPanel.locator('[data-test="repair-part-confirmed"]');
      await recorded.getByText("FIXTURE-REPAIR-SCAN", { exact: true }).waitFor();
      check("replaying the scanned part returns the same native reference and serial",
        JSON.stringify(issue.body) === JSON.stringify(replayed.body) && replayed.data.stock_entry === issue.data.stock_entry
          && replayed.data.part_serial === "FIXTURE-REPAIR-SCAN");
      await summary.getByText("Remaining approved quantity: 0", { exact: true }).waitFor();
      await partPicker.selectOption(ramId);
      check("the issued quantity exhausts approval for that SKU until the customer renews it",
        await usePart.isDisabled() && writes.filter(row => row.method === "issue_repair_part").length === 2);
      await repair.locator('[data-test="repair-installation-open"]').click();
      const install = repair.locator('[data-test="repair-installation-form"]');
      const saveInstall = install.locator('[data-test="repair-installation-submit"]');
      await install.locator('[data-test="repair-installation-evidence"]').fill("FIXTURE-PHYSICAL-CHECK");
      await install.locator('[data-test="repair-installation-serial"]').fill("WRONG-PART");
      await install.locator('[data-test="repair-installation-attest"]').check();
      assert(await saveInstall.isDisabled());
      await install.locator('[data-test="repair-installation-serial"]').fill("FIXTURE-REPAIR-SCAN");
      const lostInstall = await fixturePostReply(admin, "record_repair_installation", () => saveInstall.click(), { replaceReplyStatus: 503 });
      const waiting = repairsPanel.locator('[data-test="repair-installation-pending"]');
      await waiting.waitFor();
      await admin.reload();
      await waiting.getByText("FIXTURE-REPAIR-SCAN", { exact: true }).waitFor();
      assert.equal(writes.filter(row => row.method === "record_repair_installation").length, 1);
      const savedInstall = await fixturePostReply(admin, "record_repair_installation",
        () => waiting.locator('[data-test="repair-installation-retry"]').click());
      assert.deepEqual(savedInstall, lostInstall);
      const installed = repair.locator('[data-test="repair-installations"]');
      await installed.getByText("FIXTURE-PHYSICAL-CHECK", { exact: true }).waitFor();
      check("a temporary installation error survives reload and replays to one record without another part issue",
        (await installed.locator("li").count()) === 1 && (await repair.locator('[data-test="repair-installation-open"]').count()) === 0
          && writes.filter(row => row.method === "record_repair_installation").length === 2
          && writes.filter(row => row.method === "issue_repair_part").length === 2);
      const replacement = repair.locator('[data-test="repair-replacement-row"]');
      await replacement.getByText("FIXTURE-OLD-MEMORY", { exact: true }).waitFor();
      const replacementText = await replacement.innerText();
      check("repair history distinguishes removed and installed serials and flags a cancelled stock issue",
        ["MEMORY-2", "Removed serial", "Installed serial", "FIXTURE-REPAIR-SCAN",
          "FIXTURE-BEFORE", "FIXTURE-AFTER", "Stock issue cancelled."].every(value => replacementText.includes(value)));
      const previewRoute = url => url.pathname.endsWith(".repair_replacement_candidates");
      let previewCalls = 0;
      await admin.route(previewRoute, route => {
        const url = new URL(route.request().url());
        assert.equal(route.request().method(), "GET");
        assert.equal(url.searchParams.get("repair_id"), savedInstall.body.repair_id);
        assert.equal(url.searchParams.get("company_id"), savedInstall.body.company_id);
        assert.equal(url.searchParams.get("installation_id"), savedInstall.data.installation_id);
        return route.fulfill({ json: { message: { repair_id: savedInstall.body.repair_id, installation_id: savedInstall.data.installation_id,
          candidates: ++previewCalls === 1 ? [] : [{
          slot: "MEMORY-1", observed_before_serial: "FIXTURE-OBSERVED-ONLY", installed_serial: "FIXTURE-REPAIR-SCAN",
          before_check_id: "PREVIEW-BEFORE", after_check_id: "PREVIEW-AFTER",
        }] } } });
      });
      try {
        const preview = installed.locator('[data-test="repair-replacement-preview"]');
        const openPreview = preview.locator('[data-test="repair-replacement-preview-open"]');
        const result = preview.locator('[data-test="repair-replacement-preview-result"]');
        assert.equal(previewCalls, 0);
        await openPreview.click();
        await result.getByText(/No matching before and after checks/).waitFor();
        await preview.locator('[data-test="repair-replacement-preview-close"]').click();
        await openPreview.click();
        await result.getByText("FIXTURE-OBSERVED-ONLY", { exact: true }).waitFor();
        const previewText = await result.innerText();
        check("installation preview reads exact evidence on demand without claiming the old serial was removed",
          previewCalls === 2 && ["MEMORY-1", "Observed serial before installation", "PREVIEW-BEFORE",
            "PREVIEW-AFTER", "does not confirm"].every(value => previewText.includes(value))
            && !previewText.includes("Removed serial") && (await replacement.count()) === 1);
      } finally { await admin.unroute(previewRoute); }
      const physical = repairsPanel.locator('[data-test="repair-component-check"]');
      const host = physical.locator('[data-test="repair-component-host-product"]');
      await host.selectOption(ramId);
      await physical.locator('[data-test="repair-component-verify"]').click();
      await physical.locator('[data-test="repair-component-host-rejected"]').waitFor();
      assert.equal(await physical.locator('[data-test="repair-component-slot"]').count(), 0);
      await host.selectOption(componentHostId);
      await physical.locator('[data-test="repair-component-verify"]').click();
      await physical.locator('[data-test="repair-component-host-rejected"]').waitFor();
      check("a serial trace for a different product cannot open physical component entry",
        matchingHostReads === 1 && await physical.locator('[data-test="repair-component-slot"]').count() === 0);
      await physical.locator('[data-test="repair-component-verify"]').click();
      const slot = physical.locator('[data-test="repair-component-slot"]');
      const p = physical.locator('[data-test="repair-component-part-product"]');
      const label = physical.locator('[data-test="repair-component-serial"]');
      const add = physical.locator('[data-test="repair-component-add"]');
      await slot.fill("memory-2");
      await p.selectOption(ramId);
      await label.fill("FIXTURE-REPAIR-SCAN");
      await add.click();
      await slot.fill("MEMORY-2");
      await p.selectOption(ramId);
      await label.fill("FIXTURE-OTHER-SLOT-PART");
      assert(await add.isDisabled());
      await slot.fill("");
      await label.fill("");
      await p.selectOption("");
      await physical.locator('[data-test="repair-component-evidence"]').fill("FIXTURE-CHECKED-SLOTS");
      const saveSlots = physical.locator('[data-test="repair-component-save"]');
      assert(await saveSlots.isDisabled());
      await physical.locator('[data-test="repair-component-attest"]').check();
      const savedSlots = await fixturePostReply(admin, "record_repair_component_check", () => saveSlots.click(), { replaceReplyStatus: 503 });
      assert.deepEqual(savedSlots.body.components, [{ slot: "MEMORY-2", product_id: ramId, part_serial: "FIXTURE-REPAIR-SCAN" }]);
      await physical.locator('[data-test="repair-component-check-pending"]').waitFor();
      await admin.reload();
      await physical.locator('[data-test="repair-component-check-pending"]').waitFor();
      assert.equal(writes.filter(row => row.method === "record_repair_component_check").length, 1);
      const slotRetry = physical.locator('[data-test="repair-component-check-retry"]');
      await admin.route(url => url.pathname.endsWith(".record_repair_component_check"), async route => {
        const response = await route.fetch();
        const payload = await response.json();
        payload.message.operation_reference = "a0000000-0000-4000-8000-000000000009";
        await route.fulfill({ response, json: payload });
      }, { times: 1 });
      const mismatchedSlots = await fixturePostReply(admin, "record_repair_component_check", () => slotRetry.click());
      await physical.getByRole("alert").waitFor();
      await physical.locator('[data-test="repair-component-check-pending"]').waitFor();
      await slotRetry.waitFor();
      check("component check acknowledgement for a different operation leaves the same check pending",
        mismatchedSlots.body.operation_reference === savedSlots.body.operation_reference &&
        await physical.locator('[data-test="repair-component-check-confirmed"]').count() === 0);
      const replaySlots = await fixturePostReply(admin, "record_repair_component_check", () => slotRetry.click());
      assert.deepEqual(replaySlots, savedSlots);
      await physical.locator('[data-test="repair-component-check-confirmed"]').getByText(savedSlots.data.component_check_id, { exact: true }).waitFor();
      check("a temporary repair component check error recovers only the scanned slot after reload",
        writes.filter(row => row.method === "issue_repair_part").length === 2
        && writes.filter(row => row.method === "record_repair_component_check").length === 3);
    } finally { admin.off("request", watchApproval); }
  } finally {
    await admin.unroute(repairDetailRoute);
    await admin.unroute(serialRepairProducts);
    await admin.unroute(componentHostTrace);
  }

  const viewer = await open("viewer");
  check("viewer has no orders navigation", (await viewer.locator('[data-test="nav-orders"]').count()) === 0);
  check("viewer has no finance navigation", (await viewer.locator('[data-test="nav-finance"]').count()) === 0);
  check("viewer has no reports navigation", (await viewer.locator('[data-test="nav-reports"]').count()) === 0);
  check("viewer has no sales quote navigation", (await viewer.locator('[data-test="nav-quotes"]').count()) === 0);
}

{
  const admin = await open("admin");
  await admin.click('[data-test="nav-catalog"]');
  await admin.click('[data-test="catalog-tab-add"]');
  await admin.fill('[data-test="product-sku"]', "TRACE-001");
  await admin.fill('[data-test="product-name"]', "Tracked device");
  await admin.locator('[data-test="product-tracking"]').selectOption("serial_batch");
  await admin.click('[data-test="product-add"]');
  await admin.click('[data-test="catalog-tab-trace"]');
  await admin.locator('[data-test="trace-product"] option').filter({ hasText: "TRACE-001" }).waitFor({ state: "attached" });

  const receiver = await open("both", "en", false);
  const receivingProducts = url => url.pathname.endsWith(".list_products");
  await receiver.route(receivingProducts, async route => {
    if (new URL(route.request().url()).searchParams.get("search")) return route.continue();
    const response = await route.fetch();
    const payload = await response.json();
    const products = payload.message.products.filter(product => product.sku !== "TRACE-001");
    await route.fulfill({ response, json: { ...payload, message: { ...payload.message, products } } });
  });
  await receiver.reload();
  const receivingPicker = receiver.locator('[data-test="product"]');
  await receivingPicker.waitFor();
  check("the tracked SKU is missing from the first receiving page",
    !(await receivingPicker.locator("option").allTextContents()).some(label => label.includes("TRACE-001")));
  const receivingSearch = receiver.locator('[data-test="receiving-sku-search"]');
  const matchingSku = receiver.waitForResponse(response => {
    const url = new URL(response.url());
    return receivingProducts(url) && url.searchParams.get("search") === "TRACE-001" && url.searchParams.get("active") === "1";
  });
  await receivingSearch.fill("TRACE-001");
  await matchingSku;
  const chosen = await receivingPicker.selectOption({ label: "TRACE-001 · Tracked device" });
  await receivingSearch.fill("");
  check("a searched receipt SKU keeps its selection, unit and tracking after clearing the search",
    (await receivingPicker.inputValue()) === chosen[0] && (await receiver.locator('[data-test="unit"]').innerText()) === "pcs"
      && await receiver.locator('[data-test="receipt-serials"]').isVisible() && await receiver.locator('[data-test="receipt-batch"]').isVisible());
  await receiver.unroute(receivingProducts);
  await receiver.fill('[data-test="shelf-search"]', "A-01");
  await receiver.getByRole("radio").first().check();
  await receiver.fill('[data-test="quantity"]', "2");
  await receiver.locator('[data-test="receipt-serials"]').fill("TEST-A\nTEST-B");
  await receiver.locator('[data-test="receipt-batch"]').fill("TEST-LOT");
  await receiver.getByRole("radio").nth(1).check();
  await receiver.click('[data-test="review"]');
  check("a direct receipt requires fresh serial and batch after switching to a different warehouse's same-code shelf",
    await receiver.locator('[data-test="receipt-serials"]').inputValue() === "" &&
    await receiver.locator('[data-test="receipt-batch"]').inputValue() === "" &&
    await receiver.locator('[data-test="confirm"]').count() === 0);
  await receiver.getByRole("radio").first().check();
  await receiver.locator('[data-test="receipt-serials"]').fill("TEST-A\nTEST-B");
  await receiver.locator('[data-test="receipt-batch"]').fill("TEST-LOT");
  await receiver.click('[data-test="review"]');
  await receiver.getByText("TEST-A, TEST-B", { exact: true }).waitFor();
  let trackedReceiptPosts = 0;
  let trackedMovement;
  const observeTrackedReceipt = request => { if (isFixturePost(request, "post_receipt")) trackedReceiptPosts++; };
  receiver.on("request", observeTrackedReceipt);
  try {
    await receiver.route(url => url.pathname.endsWith(".post_receipt"), async route => {
      const response = await route.fetch();
      assert.equal(response.status(), 201);
      const { message } = await response.json();
      trackedMovement = message.movement_id;
      assert.equal(message.batch_number, "TEST-LOT");
      await route.fulfill({ response, json: { message: { ...message, serial_numbers: ["TEST-A", "WRONG-FIXTURE-SERIAL"] } } });
    }, { times: 1 });
    await receiver.click('[data-test="confirm"]');
    const pending = receiver.locator('[data-test="pending"]');
    await pending.waitFor();
    await receiver.locator('[data-test="receipt-check-result"]').click();
    await pending.locator('[data-test="view-recorded-receipt"]').click();
    const readback = receiver.locator('[data-test="done"]');
    await readback.locator('[data-test="receipt-read-only"]').waitFor();
    check("a wrong tracked acknowledgement keeps the original movement for readback without another receipt",
      trackedReceiptPosts === 1 && !!trackedMovement &&
      (await readback.textContent()).includes(trackedMovement) &&
      !(await readback.textContent()).includes("WRONG-FIXTURE-SERIAL"));
  } finally { receiver.off("request", observeTrackedReceipt); }

  await scenario({ user: "admin" });
  const trace = admin.locator('[data-test="inventory-trace"]');
  await trace.getByRole("combobox").first().selectOption({ label: "TRACE-001" });
  await admin.route(url => url.pathname.endsWith(".trace_inventory") && url.searchParams.get("identifier") === "TEST-B", async route => {
    const response = await route.fetch();
    const { message } = await response.json();
    await route.fulfill({ response, json: { message: {
      ...message,
      movements: message.movements.map(row => ({ ...row, posting_date: "2026-12-14", posting_datetime: "2026-12-14T00:05:07" })),
      repair_history: { has_more: true, visits: [{ display_code: "MNT-0042", repair_id: "FIXTURE-REPAIR-001", received_date: "2026-12-14", status: "received" }] },
      latest_component_check: { component_check_id: "FIXTURE-SLOT-CHECK", repair_id: "FIXTURE-REPAIR-001",
        checked_at: "2026-12-14 08:12:00", observed_slots: [{ slot: "MEMORY-2", product_id: "FIXTURE-MEMORY",
          sku: "FIXTURE-MEMORY", part_serial: "FIXTURE-OBSERVED-PART-2" }] },
      installation_history: { has_more: false, checks: [
        { installation_id: "FIXTURE-CHECK-001", repair_id: "FIXTURE-REPAIR-001", part_serial: "FIXTURE-REPLACEMENT-001",
          stock_entry: "FIXTURE-ISSUE-001", recorded_date: "2026-12-14", stock_issue_state: "cancelled" },
      ] },
      original_assembly: { work_order: "FIXTURE-BUILD", stock_entry: "FIXTURE-MANUFACTURE",
        components: [{ item_code: "FIXTURE-CASE", warehouse: "Assembly", quantity: "1", serial_numbers: [], batch_numbers: [] },
          { item_code: "FIXTURE-BOARD", warehouse: "Assembly", quantity: "1", serial_numbers: ["FIXTURE-BOARD-201"], batch_numbers: [] }] },
    } } });
  }, { times: 1 });
  await trace.locator('[data-test="trace-identifier"]').fill("TEST-B");
  await trace.getByRole("button", { name: "Find movements" }).click();
  await trace.getByText(/MOCK-SLE-/).waitFor();
  const postingTime = trace.locator('time[datetime="2026-12-14T00:05:07"]');
  check("serial and batch trace shows the receipt with its exact ERPNext posting time",
    (await postingTime.textContent()).trim() === "2026-12-14 00:05:07"
      && (await trace.getByText("Movement posting times use the ERPNext site time zone.", { exact: true }).count()) === 1);
  const originalPanel = trace.locator('[data-test="trace-original-assembly"]');
  await originalPanel.getByRole("heading", { name: "Original assembly", exact: true }).waitFor();
  const projected = await originalPanel.innerText();
  check("a serial trace separates the original native parts and preserves the absence of unrecorded identities",
    ["FIXTURE-BUILD", "FIXTURE-MANUFACTURE", "FIXTURE-BOARD-201", "No serial or batch recorded.",
      "These may differ from the parts currently installed."].every(value => projected.includes(value)));

  const visitPanel = trace.locator('[data-test="trace-device-repairs"]');
  await visitPanel.getByText("MNT-0042", { exact: true }).waitFor();
  check("the original serial has a capped custody history which does not claim a part was installed",
    (await visitPanel.innerText()).includes("They do not confirm which parts were installed.")
      && (await visitPanel.innerText()).includes("Older visits are available in Repairs."));
  const installPanel = trace.locator('[data-test="trace-device-installations"]');
  await installPanel.getByText("Stock issue cancelled.", { exact: true }).waitFor();
  check("a historical installation keeps a cancelled issue visible and does not replace the original build record",
    (await installPanel.innerText()).includes("FIXTURE-REPLACEMENT-001")
      && (await installPanel.innerText()).includes("They do not list all parts currently installed.")
      && !(await originalPanel.innerText()).includes("FIXTURE-REPLACEMENT-001"));
  const componentPanel = trace.locator('[data-test="trace-component-check"]');
  await componentPanel.getByText("FIXTURE-OBSERVED-PART-2", { exact: true }).waitFor();
  check("the latest physical check lists only observed slots and does not infer parts from older evidence",
    (await componentPanel.locator('[data-test="trace-observed-slot"]').count()) === 1
      && (await componentPanel.innerText()).includes("Other slots are unknown, not empty.")
      && !(await componentPanel.innerText()).includes("FIXTURE-BOARD-201"));
  await trace.locator('[data-test="trace-identifier"]').fill("TEST-A");
  check("editing a serial lookup clears original parts, service visits and movements",
    (await originalPanel.count()) === 0 && (await visitPanel.count()) === 0 && (await installPanel.count()) === 0
      && (await componentPanel.count()) === 0 && (await trace.locator('[data-test="trace-result"]').count()) === 0
      && (await trace.getByText(/MOCK-SLE-/).count()) === 0);
  await trace.getByRole("button", { name: "Find movements" }).click();
  await trace.locator('[data-test="trace-result"]').filter({ hasText: "TEST-A" }).waitFor();
  check("a second serial lookup shows only the new identifier",
    !(await trace.locator('[data-test="trace-result"]').innerText()).includes("TEST-B"));

  const traceRequest = url => url.pathname.endsWith(".trace_inventory") && url.searchParams.get("identifier") === "TEST-A";
  const tracePages = [];
  let traceFirstPage;
  await admin.route(traceRequest, async intercepted => {
    const params = new URL(intercepted.request().url()).searchParams;
    tracePages.push([params.get("page"), params.get("product_id"), params.get("kind"), params.get("after_movement")]);
    if (params.get("page") === "1") {
      const reply = await intercepted.fetch();
      const { message } = await reply.json();
      traceFirstPage = message;
      await intercepted.fulfill({ response: reply, json: { message: { ...message, has_more: true,
        next_after_movement: message.movements.at(-1).movement_id,
      } } });
    } else if (tracePages.length === 2) {
      await intercepted.abort("failed");
    } else {
      await intercepted.fulfill({ status: 200, json: { message: {
        ...traceFirstPage, page: 2, has_more: false, next_after_movement: null, movements: traceFirstPage.movements.map(row => ({
          ...row, movement_id: "FIXTURE-OLDER-SLE", voucher_no: "FIXTURE-OLDER-TRACE-001",
        })),
      } } });
    }
  });
  try {
    await trace.getByRole("button", { name: "Find movements" }).click();
    await trace.getByRole("button", { name: "Next", exact: true }).click();
    const retryPage = trace.locator('[data-test="trace-retry-page"]');
    await retryPage.waitFor();
    check("a failed inventory history page preserves the last confirmed movement",
      (await trace.getByText(/MOCK-SLE-/).count()) === 1
        && (await trace.locator('[data-test="trace-confirmed-page"]').textContent()).trim() === "Movement page 1");
    await retryPage.click();
    await trace.getByText("FIXTURE-OLDER-TRACE-001", { exact: true }).waitFor();
    check("inventory history retry reads the same page and same identity",
      tracePages.length === 3 && tracePages.map(row => row[0]).join(",") === "1,2,2"
        && tracePages.every(row => row[1] === tracePages[0][1] && row[2] === "serial") && (await retryPage.count()) === 0
        && tracePages[0][3] === null && tracePages.slice(1).every(row => row[3] === traceFirstPage.movements.at(-1).movement_id)
        && (await trace.locator('[data-test="trace-confirmed-page"]').textContent()).trim() === "Movement page 2");
    await trace.locator('[data-test="trace-kind"]').selectOption("batch");
    check("switching to batch lookup clears the serial and loaded movement page",
      (await trace.locator('[data-test="trace-identifier"]').inputValue()) === ""
        && (await trace.locator('[data-test="trace-result"]').count()) === 0 && tracePages.length === 3);
  } finally {
    await admin.unroute(traceRequest);
  }

  const traceProductList = url => url.pathname.endsWith(".list_products");
  await admin.route(traceProductList, async route => {
    const search = new URL(route.request().url()).searchParams.get("search");
    const response = await route.fetch();
    const payload = await response.json();
    const rows = payload.message.products;
    const products = search ? rows.map(product => product.sku === "TRACE-001" ? { ...product, active: false } : product)
      : rows.filter(product => product.sku !== "TRACE-001");
    await route.fulfill({ response, json: { ...payload, message: { ...payload.message, products } } });
  });
  try {
    await admin.reload();
    await admin.click('[data-test="catalog-tab-trace"]');
    const picker = trace.locator('[data-test="trace-product"]');
    await picker.waitFor();
    check("the tracked SKU is absent from the initial picker",
      (await picker.locator("option").allTextContents()).every(label => !label.includes("TRACE-001")));
    const catalogSearch = admin.waitForResponse(response => {
      const query = new URL(response.url());
      return traceProductList(query) && query.searchParams.get("search") === "TRACE-001" && !query.searchParams.has("active");
    });
    await trace.locator('[data-test="trace-sku-search"]').fill("TRACE-001");
    await catalogSearch;
    await picker.selectOption({ label: "TRACE-001" });
    await trace.locator('[data-test="trace-identifier"]').fill("TEST-A");
    await trace.getByRole("button", { name: "Find movements" }).click();
    await trace.getByText(/MOCK-SLE-/).waitFor();
    check("trace search finds an archived SKU omitted from the first Catalog page",
      (await trace.locator('[data-test="trace-result"]').innerText()).includes("TRACE-001 · TEST-A"));
  } finally {
    await admin.unroute(traceProductList);
  }

  const siteSummary = url => url.pathname.endsWith(".operations_summary");
  const siteJanuary = async route => {
    const response = await route.fetch();
    const payload = await response.json();
    await route.fulfill({ response, json: { ...payload, message: {
      ...payload.message, business_date: "2027-01-01", period_start: "2027-01-01", period_end: "2027-01-01",
    } } });
  };

  await admin.clock.setFixedTime(new Date("2026-12-31T22:30:00Z"));
  await admin.route(siteSummary, siteJanuary, { times: 1 });
  const [dashboardSummary] = await Promise.all([
    admin.waitForResponse(response => siteSummary(new URL(response.url())) && response.ok()),
    admin.click('[data-test="nav-home"]'),
  ]);
  const requestPeriod = new URL(dashboardSummary.url()).searchParams;
  const dashboardPeriod = admin.locator('[data-test="dashboard-report-period"]');
  await dashboardPeriod.waitFor();
  check("dashboard totals use the ERPNext month when the browser is still in December",
    !requestPeriod.has("period_start") && !requestPeriod.has("period_end") &&
    (await dashboardPeriod.innerText()) === "2027-01-01 – 2027-01-01");
  await admin.clock.setFixedTime(new Date());

  await admin.route(siteSummary, siteJanuary, { times: 1 });
  await admin.click('[data-test="nav-reports"]');
  const planning = admin.locator('[data-test="manufacturing-plan"]');
  await admin.waitForFunction(() => document.querySelector('[data-test="planning-period-start"]')?.value === "2027-01-01");
  check("manufacturing defaults to the ERPNext site's day and month",
    (await planning.locator('[data-test="planning-period-end"]').inputValue()) === "2027-01-01");
  await planning.getByRole("button", { name: "Schedule a build" }).click();
  await planning.locator('[data-test="planning-bom"]').selectOption("BOM-MOCK-001");
  await planning.locator('[data-test="planning-time"]').fill("2027-01-02T09:00");
  const buildQuantity = planning.locator('[data-test="planning-quantity"]');
  const releaseBuild = planning.locator('[data-test="planning-release"]');
  await buildQuantity.fill("١٫٥");
  assert(await releaseBuild.isDisabled());
  await buildQuantity.fill("١");
  const lostBuild = await fixturePostReply(admin, "schedule_build", () => releaseBuild.click(), { replaceReplyStatus: 503 });
  assert.equal(lostBuild.body.quantity, 1);
  const pendingBuild = planning.locator('[data-test="planning-pending"]');
  await pendingBuild.waitFor();
  await admin.reload();
  await pendingBuild.waitFor();
  check("a temporary build release error survives reload and blocks another release",
    (await pendingBuild.innerText()).includes("2027-01-02T09:00")
      && await planning.getByRole("button", { name: "Schedule a build" }).isDisabled());
  let releasePosts = 0;
  const countBuildPost = request => { if (isFixturePost(request, "schedule_build")) releasePosts++; };
  admin.on("request", countBuildPost);
  const retriedBuild = await fixturePostReply(admin, "schedule_build",
    () => planning.locator('[data-test="planning-retry"]').click(), { failNextRead: "manufacturing_overview" });
  await pendingBuild.waitFor({ state: "detached" });
  check("retrying a build uses the original reference and returns the same work order",
    JSON.stringify(retriedBuild.body) === JSON.stringify(lostBuild.body)
      && retriedBuild.data.work_order === lostBuild.data.work_order);
  const retryPlan = planning.locator('[data-test="planning-reload-released"]');
  await retryPlan.waitFor();
  await planning.getByText(retriedBuild.data.work_order, { exact: true }).waitFor();
  assert(await planning.getByRole("button", { name: "Schedule a build" }).isDisabled());
  const [planRead] = await Promise.all([
    admin.waitForRequest(request => request.method() === "GET" && new URL(request.url()).pathname.endsWith(".manufacturing_overview")),
    retryPlan.click(),
  ]);
  await retryPlan.waitFor({ state: "detached" });
  const recoveredPeriod = new URL(planRead.url()).searchParams;
  check("reloading a plan after confirmed release reads the same dates without releasing again",
    releasePosts === 1 && recoveredPeriod.get("period_start") === "2027-01-02"
    && recoveredPeriod.get("period_end") === "2027-01-02");
  await planning.getByText(/30 of 480 minutes scheduled/).waitFor();
  await planning.getByText("JOB-MOCK-1", { exact: true }).waitFor();
  check("a scheduled build shows its work order, operating costs and workstation load", (await planning.getByRole("table").count()) === 1);

  const planningOverview = url => url.pathname.endsWith(".manufacturing_overview");
  await admin.route(planningOverview, async route => {
    const original = await route.fetch();
    const payload = await original.json();
    const slots = [
      { workstation: "Overloaded test bench", scheduled_minutes: "481", capacity_minutes: "480" },
      { workstation: "No-capacity test bench", scheduled_minutes: "30", capacity_minutes: "0" },
      { workstation: "Exactly full test bench", scheduled_minutes: "480", capacity_minutes: "480" },
    ].map(slot => ({ ...slot, date: "2027-01-02" }));
    await route.fulfill({ response: original, json: { ...payload, message: {
      ...payload.message, capacity: [...payload.message.capacity, ...slots],
    } } });
  }, { times: 1 });
  await planning.getByRole("button", { name: "Apply period", exact: true }).click();
  const capacity = planning.locator('[data-test="planning-capacity-row"]');
  const warn = name => capacity.filter({ hasText: name }).locator('[data-test="planning-capacity-warning"]');
  await warn("Overloaded test bench").waitFor();
  await warn("No-capacity test bench").waitFor();
  check("manufacturing shows actionable capacity warnings without releasing another work order",
    (await warn("Overloaded test bench").innerText()) === "Scheduled work exceeds daily capacity." &&
    (await warn("No-capacity test bench").innerText()) === "Work is scheduled with no daily capacity recorded." &&
    await warn("Exactly full test bench").count() === 0 && releasePosts === 1);

  let filterReads = 0;
  const countFilterRead = request => { if (planningOverview(new URL(request.url()))) filterReads++; };
  admin.on("request", countFilterRead);
  try {
    const filter = planning.locator('[data-test="planning-work-filter"]');
    const emptyFilter = planning.locator('[data-test="planning-work-filter-empty"]');
    const workRow = planning.getByRole("button").filter({ hasText: retriedBuild.data.work_order });
    const capacityBefore = await capacity.allTextContents();
    await filter.fill("not a displayed order");
    await emptyFilter.waitFor();
    await workRow.waitFor({ state: "detached" });
    await filter.fill(" dev-mock ");
    await workRow.waitFor();
    await filter.fill(retriedBuild.data.work_order.toLowerCase());
    await workRow.waitFor();
    await emptyFilter.waitFor({ state: "detached" });
    assert.deepEqual(await capacity.allTextContents(), capacityBefore);
    check("manufacturing filters displayed work orders without changing the period or workstation load",
      filterReads === 0 && releasePosts === 1 &&
      (await planning.locator('[data-test="planning-applied-period"] bdi').innerText()) === "2027-01-02 – 2027-01-02");
  } finally {
    admin.off("request", countFilterRead);
  }

  try {
    await planning.locator('[data-test="planning-work-filter"]').fill("");
    const station = capacity.filter({ hasText: "Overloaded test bench" });
    const applyPeriod = planning.getByRole("button", { name: "Apply period", exact: true });
    await station.waitFor();
    await admin.route(planningOverview, route => route.fulfill({
      status: 403, json: { error: { code: "permission_denied", message: "Mock manufacturing access refused" } },
    }), { times: 1 });
    await applyPeriod.click();
    await planning.getByRole("alert").waitFor();
    await station.waitFor({ state: "detached" });
    assert(await planning.locator('[data-test="planning-schedule-open"]').isDisabled());
    assert.equal(await planning.locator('[data-test="planning-applied-period"]').count(), 0);
    assert.equal(await planning.getByRole("button").filter({ hasText: retriedBuild.data.work_order }).count(), 0);
    await applyPeriod.click();
    await planning.getByRole("button").filter({ hasText: retriedBuild.data.work_order }).waitFor();
    check("a refused manufacturing refresh removes cached work orders and capacity until an explicit authorized read",
      await planning.locator('[data-test="planning-schedule-open"]').isEnabled() && releasePosts === 1);
  } finally {
    admin.off("request", countBuildPost);
  }
}

// The Dashboard should not claim no movements before the movement read settles.
{
  const movementPage = await open("admin");
  const movementUrl = url => url.pathname.endsWith(".list_movements") && !url.searchParams.has("product_id");
  const movementSection = movementPage.locator('[data-test="dashboard-movements"]');
  await movementPage.click('[data-test="nav-warehouse"]');
  await movementSection.waitFor({ state: "detached" });
  let release;
  const held = new Promise(resolve => { release = resolve; });
  await movementPage.route(movementUrl, async route => {
    await held;
    await route.fulfill({ status: 200, json: { message: { movements: [], total: 0, page: 1, page_size: 10 } } });
  }, { times: 1 });
  try {
    const request = movementPage.waitForRequest(r => movementUrl(new URL(r.url())), { timeout: 15000 });
    await movementPage.click('[data-test="nav-home"]');
    await request;
    const busy = movementSection.getByRole("status");
    const empty = movementSection.getByText("No stock movements yet.", { exact: true });
    await busy.waitFor();
    assert.equal(await empty.count(), 0);
    assert.equal(await movementSection.locator('[data-test="dashboard-movement"]').count(), 0);
    release();
    await empty.waitFor();
    check("Dashboard movements distinguish a delayed read from a verified empty result", await busy.count() === 0);
  } finally {
    release();
    await movementPage.close();
  }
}

// Recent movement cards must stay scoped to the selected company.
{
  const movementPage = await open("both");
  const companies = movementPage.locator('[data-test="company"]');
  const [companyA, companyB] = await companies.locator("option").evaluateAll(options => options.map(option => option.value));
  assert.ok(companyA && companyB && companyA !== companyB);
  const movementUrl = company => url => url.pathname.endsWith(".list_movements") &&
    url.searchParams.get("company_id") === company && !url.searchParams.has("product_id");
  const movementSection = movementPage.locator('[data-test="dashboard-movements"]');
  const fixture = (sku, warehouse) => ({ message: {
    total: 1, page: 1, page_size: 10, movements: [
      { movement_id: sku, product_id: sku, sku, warehouse_id: warehouse, warehouse_name: warehouse,
        location_id: sku, location_code: "A-01", posted_at: "2027-01-01T02:00:00Z", type: "receipt",
        operation_ref: null, actor: null, unit: "pcs", quantity: "3" },
    ],
  } });
  let stockWrites = 0;
  const trackWrites = request => { if (isFixturePost(request, "post_receipt")) stockWrites++; };
  movementPage.on("request", trackWrites);
  try {
    // Start outside Receiving, which has its own unrelated movement read.
    await movementPage.click('[data-test="nav-warehouse"]');
    await movementPage.locator('[data-test="warehouse-shelf"]').first().waitFor({ timeout: 15000 });
    await movementPage.route(movementUrl(companyA), route => route.fulfill({
      status: 200, json: fixture("OLD-SYNTHETIC-SKU", "Old company fixture warehouse"),
    }), { times: 1 });
    // Let Chromium finish the request normally. Delay only delivery of its
    // completed A response to the page, so the switch cannot cancel a route.
    await movementPage.evaluate(company => {
      const original = window.fetch;
      let release;
      const hold = new Promise(resolve => { release = resolve; });
      const state = window.__dashboardMovementFixture = { waiting: false, delivered: false, release };
      window.fetch = async function (input, init) {
        const target = new URL(input instanceof Request ? input.url : input, location.href);
        const response = await original.call(window, input, init);
        if (!state.waiting && target.pathname.endsWith(".list_movements") && target.searchParams.get("company_id") === company) {
          if (!response.ok) throw new Error("Expected a successful fixture movement response.");
          const data = await response.clone().json();
          state.hasOldMovement = data.message?.movements.some(row => row.sku === "OLD-SYNTHETIC-SKU");
          state.waiting = true;
          await hold;
          state.delivered = true;
        }
        return response;
      };
    }, companyA);
    await movementPage.route(movementUrl(companyB), route => route.fulfill({
      status: 200, json: fixture("CURRENT-SYNTHETIC-SKU", "Current company fixture warehouse"),
    }), { times: 1 });
    await movementPage.click('[data-test="nav-home"]');
    await movementPage.waitForFunction(() => window.__dashboardMovementFixture?.waiting, null, { timeout: 15000 });
    assert(await movementPage.evaluate(() => window.__dashboardMovementFixture.hasOldMovement),
      "The deferred response must contain the previous company's fixture movement.");
    await movementSection.waitFor({ timeout: 15000 });
    await companies.selectOption(companyB);
    const current = movementSection.getByText("CURRENT-SYNTHETIC-SKU", { exact: true });
    await current.waitFor();
    await movementPage.evaluate(() => window.__dashboardMovementFixture.release());
    await movementPage.waitForFunction(() => window.__dashboardMovementFixture?.delivered, null, { timeout: 15000 });
    await movementPage.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    check("Dashboard recent movements ignore late results from the previous company",
      (await companies.inputValue()) === companyB && await current.isVisible() &&
      await movementSection.getByText("OLD-SYNTHETIC-SKU", { exact: true }).count() === 0 && stockWrites === 0);
  } finally {
    await movementPage.evaluate(() => window.__dashboardMovementFixture?.release()).catch(() => {});
    movementPage.off("request", trackWrites);
    await movementPage.close();
  }
}

// Retry the Dashboard card without touching other reports or stock data.
{
  const dashboardPage = await open("admin");
  const movementUrl = url => url.pathname.endsWith(".list_movements") && !url.searchParams.has("product_id");
  const section = dashboardPage.locator('[data-test="dashboard-movements"]');
  await dashboardPage.click('[data-test="nav-warehouse"]');
  await section.waitFor({ state: "detached" });
  await dashboardPage.locator('[data-test="warehouse-shelf"]').first().waitFor();
  await dashboardPage.route(movementUrl, held => held.fulfill({ status: 503, json: {} }), { times: 1 });
  await dashboardPage.click('[data-test="nav-home"]');
  const retry = section.locator('[data-test="dashboard-movement-retry"]');
  await retry.waitFor();
  await dashboardPage.locator('[data-test="dashboard-report-period"]').waitFor();
  const requests = [];
  const count = request => {
    const url = new URL(request.url());
    if (url.pathname.startsWith("/api/method/smartstock.api.")) requests.push([request.method(), url]);
  };
  await dashboardPage.route(movementUrl, success => success.fulfill({ status: 200, json: { message: {
    page: 1, page_size: 10, total: 1, movements: [{
      movement_id: "SYNTHETIC-DASHBOARD-RECOVERY", product_id: "SYNTHETIC-ITEM", sku: "RECOVERED-DASHBOARD-SKU",
      warehouse_id: "SYNTHETIC-WAREHOUSE", warehouse_name: "Fixture receiving warehouse", location_id: "SYNTHETIC-SHELF",
      location_code: "A-01", posted_at: "2027-01-01T06:00:00Z", type: "receipt",
      operation_ref: null, actor: null, unit: "pcs", quantity: "3",
    }],
  } } }), { times: 1 });
  dashboardPage.on("request", count);
  try {
    await retry.click();
    await section.getByText("RECOVERED-DASHBOARD-SKU", { exact: true }).waitFor();
    check("Dashboard movement recovery reads only the movement list without reloading other figures",
      requests.length === 1 && requests[0][0] === "GET" && movementUrl(requests[0][1]) &&
      await retry.count() === 0);
    requests.length = 0;
    const [latest] = await Promise.all([
      dashboardPage.waitForResponse(response => response.ok() && movementUrl(new URL(response.url()))),
      section.locator('[data-test="dashboard-movement-refresh"]').click(),
    ]);
    await section.getByRole("status").waitFor({ state: "detached" });
    check("Dashboard manual refresh loads only the latest stock movements",
      latest.request().method() === "GET" && requests.length === 1 && movementUrl(requests[0][1]));

    requests.length = 0;
    const refreshButton = section.locator('[data-test="dashboard-movement-refresh"]');
    await dashboardPage.route(movementUrl, broken => broken.fulfill({ status: 503, json: {} }), { times: 1 });
    await refreshButton.focus();
    await dashboardPage.keyboard.press("Enter");
    await section.getByRole("alert").waitFor();
    const focused = section.locator("button:focus");
    assert.equal(await focused.getAttribute("data-test"), "dashboard-movement-retry");
    const [reopened] = await Promise.all([
      dashboardPage.waitForResponse(response => response.ok() && movementUrl(new URL(response.url()))),
      dashboardPage.keyboard.press("Enter"),
    ]);
    await section.getByRole("status").waitFor({ state: "detached" });
    check("Dashboard keyboard focus stays on the movement action from failure through recovery",
      reopened.request().method() === "GET" && requests.length === 2 && requests.every(([method,url]) => method === "GET" && movementUrl(url)) &&
      await focused.getAttribute("data-test") === "dashboard-movement-refresh" && await section.getByRole("alert").count() === 0);
  } finally {
    dashboardPage.off("request", count);
    await dashboardPage.close();
  }
}

// The fixture-only receivables panel keeps RTL invoice data readable on a narrow screen.
{
  const finance = await open("admin", "ar");
  const customer = "a0000000-0000-4000-9000-000000000001";
  const company = "a0000000-0000-4000-8000-000000000001";
  const cutoff = "2026-12-17";
  let reads = 0, writes = 0;
  const title = "Finance rehearsal fits Arabic mobile and reads one scoped invoice without posting";
  try {
    await finance.setViewportSize({ width: 375, height: 860 });
    await finance.route(url => url.pathname.endsWith(".context"), async route => {
      const response = await route.fetch();
      const data = await response.json();
      if (data.message?.company_id === company) data.message.receivables_rehearsal = true;
      await route.fulfill({ response, json: data });
    });
    await finance.route(url => url.pathname.endsWith(".customer_receivables_rehearsal_options"), route => {
      const search = new URL(route.request().url()).searchParams.get("search") ?? "";
      return route.fulfill({ json: { message: {
        company_id: company, search, business_date: cutoff, has_more: false,
        customers: "عميل تجريبي".includes(search) ? [{ customer_id: customer, display_name: "عميل تجريبي" }] : [],
      } } });
    });
    await finance.route(url => url.pathname.endsWith(".customer_receivables_rehearsal"), async route => {
      const request = route.request();
      const params = new URL(request.url()).searchParams;
      assert.deepEqual([request.method(), params.get("company_id"), params.get("customer_id"), params.get("as_of")],
        ["GET", company, customer, cutoff]);
      reads++;
      await route.fulfill({ json: { message: { company_id: company, as_of: cutoff, customer_id: customer,
        invoices: [{ voucher: "SYNTH-RECEIVABLE-A", currency: "EUR", due_date: cutoff, billed: "231.00",
          allocated_payments: "150.00", allocated_credits: "0.00", outstanding: "81.00" }],
        unallocated_receipts: [{ voucher: "SYNTH-ADVANCE", currency: "EUR", unused: "25.00" }],
        unallocated_credit_notes: [{ voucher: "SYNTH-CREDIT", invoice: "SYNTH-RECEIVABLE-A", currency: "EUR", unused: "110.00" }],
      } } });
    });
    finance.on("request", request => {
      if (request.method() !== "GET" && /invoice|payment|credit|refund|receivables/.test(new URL(request.url()).pathname)) writes++;
    });
    await finance.reload();
    await finance.locator('[data-test="dashboard"]').waitFor();
    await finance.locator('[data-test="nav-more"]').click();
    await finance.locator('[data-test="nav-finance"]').click();
    const panel = finance.locator('[data-test="finance-rehearsal"]');
    await panel.locator('[data-test="receivables-rehearsal-customer"]').selectOption(customer);
    assert.equal(await panel.locator('[data-test="receivables-rehearsal-date"]').inputValue(), cutoff);
    await panel.locator('[data-test="receivables-rehearsal-read"]').click();
    const invoice = panel.locator('[data-test="receivables-rehearsal-invoice"]');
    await invoice.waitFor();
    assert.deepEqual(await invoice.locator("dd").allTextContents(), ["231.00 EUR", "150.00 EUR", "0.00 EUR", "81.00 EUR"]);
    assert.match(await panel.locator('[data-test="receivables-rehearsal-receipt"]').innerText(), /25[.]00 EUR/);
    assert.match(await panel.locator('[data-test="receivables-rehearsal-credit"]').innerText(), /110[.]00 EUR/);
    const fits = await panel.evaluate(node => node.scrollWidth <= node.clientWidth + 1 &&
      document.documentElement.scrollWidth <= window.innerWidth + 1);
    const current = panel.locator('[data-test="receivables-rehearsal-band"][data-band="current"]');
    assert.equal(await current.locator('[data-test="receivables-rehearsal-invoice"]').count(), 1);
    assert.match(await current.locator('[data-test="receivables-rehearsal-days-overdue"]').innerText(), /[0٠]/);
    check(title, fits && reads === 1 && writes === 0 && await finance.locator("html").getAttribute("dir") === "rtl");
    const chooser = panel.locator('[data-test="receivables-rehearsal-customer"]');
    const readButton = panel.locator('[data-test="receivables-rehearsal-read"]');
    const searchInput = panel.locator('[data-test="receivables-rehearsal-search"]');
    const searchButton = panel.locator('[data-test="receivables-rehearsal-search-submit"]');
    const searchFor = async value => {
      await searchInput.fill(value);
      await Promise.all([
        finance.waitForResponse(response => {
          const url = new URL(response.url());
          return response.ok() && url.pathname.endsWith(".customer_receivables_rehearsal_options")
            && url.searchParams.get("search") === value;
        }),
        searchButton.click(),
      ]);
    };
    await searchFor("تجريبي");
    await invoice.waitFor({ state: "hidden" });
    await finance.waitForFunction(() => document.querySelector('[data-test="receivables-rehearsal-read"]')?.disabled === false);
    const selectionKept = await chooser.inputValue() === customer && reads === 1;
    await readButton.click();
    await invoice.waitFor();
    await searchFor("غير موجود");
    await panel.locator('[data-test="receivables-rehearsal-no-customers"]').waitFor();
    check("Finance name refinement retains only a matching selection and does not reuse displayed amounts",
      selectionKept && await chooser.inputValue() === "" && await readButton.isDisabled() &&
      reads === 2 && writes === 0 && !(await invoice.isVisible()));

  } finally {
    await finance.context().close();
  }
}

// The disposable supplier read stays isolated from any payment action, including on a narrow RTL screen.
{
  const finance = await open("admin", "ar");
  const company = "a0000000-0000-4000-8000-000000000001";
  const supplier = "a0000000-0000-4000-9000-000000000008";
  const today = "2026-12-19", cutoff = "2026-12-18";
  let reads = 0, posts = 0;
  try {
    await finance.setViewportSize({ width: 375, height: 860 });
    await finance.route(url => url.pathname.endsWith(".context"), async route => {
      const response = await route.fetch();
      const data = await response.json();
      if (data.message?.company_id === company) data.message.payables_cutoff_rehearsal = true;
      await route.fulfill({ response, json: data });
    });
    await finance.route(url => url.pathname.endsWith(".supplier_payables_rehearsal_options"), route => {
      const request = route.request();
      const query = new URL(request.url()).searchParams;
      assert.deepEqual([request.method(), query.get("company_id"), query.get("search") ?? ""], ["GET", company, ""]);
      return route.fulfill({ json: { message: {
        company_id: company, search: "", business_date: today, has_more: false,
        suppliers: [{ supplier_id: supplier, display_name: "مورّد تجريبي" }],
      } } });
    });
    await finance.route(url => url.pathname.endsWith(".supplier_payables_rehearsal"), route => {
      const request = route.request();
      const query = new URL(request.url()).searchParams;
      assert.deepEqual([request.method(), query.get("company_id"), query.get("supplier_id"), query.get("as_of"), query.get("credit_view")],
        ["GET", company, supplier, cutoff, "1"]);
      reads++;
      return route.fulfill({ json: { message: {
        company_id: company, supplier_id: supplier, as_of: cutoff,
        invoices: [{ voucher: "SYNTH-SUPPLIER-INV", currency: "EUR", due_date: cutoff, billed: "90.00",
          allocated_payments: "30.00", allocated_credits: "0.00", outstanding: "60.00" }],
        unallocated_advances: [{ voucher: "SYNTH-SUPPLIER-ADV", currency: "EUR", unused: "15.00" }],
        unallocated_credit_notes: [{ voucher: "SYNTH-SUPPLIER-DEBIT", invoice: "SYNTH-SUPPLIER-INV",
          currency: "EUR", unused: "20.00" }],
      } } });
    });
    finance.on("request", request => {
      if (request.method() !== "GET" && /supplier_payables|supplier_payment/.test(new URL(request.url()).pathname)) posts++;
    });
    await finance.reload();
    await finance.locator('[data-test="dashboard"]').waitFor();
    await finance.locator('[data-test="nav-more"]').click();
    await finance.locator('[data-test="nav-finance"]').click();
    const panel = finance.locator('[data-test="supplier-payables-rehearsal"]');
    await panel.locator('[data-test="payables-supplier"]').selectOption(supplier);
    const day = panel.locator('[data-test="payables-cutoff"]');
    assert.equal(await day.inputValue(), today);
    await day.fill(cutoff);
    assert.equal(reads, 0);
    await panel.locator('[data-test="payables-read"]').click();
    const invoice = panel.locator('[data-test="payables-invoice"]');
    await invoice.waitFor();
    assert.deepEqual(await invoice.locator("dd").allTextContents(), ["90.00 EUR", "30.00 EUR", "0.00 EUR", "60.00 EUR"]);
    assert.match(await panel.locator('[data-test="payables-advance"]').innerText(), /15[.]00 EUR/);
    const credit = panel.locator('[data-test="payables-credit"]');
    assert.match(await credit.innerText(), /SYNTH-SUPPLIER-INV/);
    assert.match(await credit.innerText(), /20[.]00 EUR/);
    assert.match(await panel.locator('[data-test="payables-unused-credits"] h4').innerText(), /الدائنة/);
    assert.equal(await invoice.getByText("20.00 EUR", { exact: true }).count(), 0);
    const fits = await panel.evaluate(node => node.scrollWidth <= node.clientWidth + 1 &&
      document.documentElement.scrollWidth <= window.innerWidth + 1);
    check("Supplier payable fixture is read-only on Arabic mobile and separates the advance and unused credit",
      fits && reads === 1 && posts === 0 && await finance.locator("html").getAttribute("dir") === "rtl");
  } finally {
    await finance.context().close();
  }
}

// Test-site finance reviewer sees only the approved synthetic order and verified values on Arabic mobile.
{
  const finance = await open("admin", "ar");
  const company = "a0000000-0000-4000-8000-000000000001";
  const order = "a0000000-0000-4000-8000-000000000091";
  let reads = 0, mutations = 0;
  try {
    await finance.setViewportSize({ width: 375, height: 860 });
    await finance.locator('[data-test="nav-more"]').click();
    await finance.locator('[data-test="nav-finance"]').click();
    await finance.locator('[data-test="finance"]').waitFor();
    const panel = finance.locator('[data-test="finance-profitability"]');
    assert.equal(await panel.count(), 0);
    await finance.route(url => url.pathname.endsWith(".context"), async route => {
      const response = await route.fetch();
      const data = await response.json();
      if (data.message?.company_id === company) data.message.profitability_rehearsal_order_id = order;
      await route.fulfill({ response, json: data });
    });
    await finance.route(url => url.pathname.endsWith(".order_profitability_rehearsal"), route => {
      const request = route.request();
      const query = new URL(request.url()).searchParams;
      assert.equal(request.method(), "GET");
      assert.deepEqual([...query], [["company_id", company], ["order_id", order]]);
      reads++;
      const carrierVerified = reads >= 2, negativeContribution = reads === 4;
      return route.fulfill({ json: { message: {
        company_id: company, order_id: order, currency: "EUR", net_revenue: reads === 3 ? "" : "40.00",
        net_cogs: negativeContribution ? "40.00" : "20.00", gross_profit: negativeContribution ? "0.00" : "20.00",
        gross_profit_pct: negativeContribution ? "0.00" : "50.00", net_carrier_cost: carrierVerified ? "14.00" : null,
        contribution_after_freight: negativeContribution ? "-14.00" : carrierVerified ? "6.00" : null,
        contribution_pct: negativeContribution ? "-35.00" : carrierVerified ? "15.00" : null,
        missing_sources: carrierVerified ? [] : ["carrier"], rehearsal_only: true,
      } } });
    });
    finance.on("request", request => {
      if (request.method() !== "GET" && new URL(request.url()).pathname.includes(".order_profitability_rehearsal")) mutations++;
    });
    await finance.reload();
    await panel.waitFor();
    assert.equal(reads, 0);
    const button = panel.locator('[data-test="profitability-read"]');
    const contribution = panel.locator('[data-test="profitability-contribution_after_freight"]');
    await button.click();
    await contribution.getByText("غير مثبت", { exact: true }).waitFor();
    assert.match(await panel.locator('[data-test="profitability-missing"]').innerText(), /مصروف الناقل/);
    assert.match(await panel.locator('[data-test="profitability-gross_profit"]').innerText(), /20[.]00/);
    await button.click();
    await contribution.locator("bdi").waitFor();
    assert.match(await contribution.innerText(), /6[.]00 EUR/);
    assert.match(await panel.locator('[data-test="profitability-contribution_pct"]').innerText(), /15[.]00 %/);
    const fits = await panel.evaluate(node => node.scrollWidth <= node.clientWidth + 1 &&
      document.documentElement.scrollWidth <= window.innerWidth + 1);
    check("Arabic mobile profitability preview reads only on request and distinguishes unknown expenses from verified contribution",
      fits && reads === 2 && mutations === 0 && await finance.locator("html").getAttribute("dir") === "rtl");
    await finance.evaluate(() => window.dispatchEvent(new PageTransitionEvent("pagehide", { persisted: true })));
    await panel.locator('[data-test="profitability-cleared"]').waitFor();
    check("profitability clears figures on page lifecycle change without reading again",
      await contribution.count() === 0 && reads === 2 && mutations === 0 && await button.isEnabled());
    await button.click();
    const malformed = panel.locator('[data-test="profitability-error"]');
    await malformed.waitFor();
    const rejected = await contribution.count() === 0 && await panel.locator('[data-test="profitability-net_revenue"]').count() === 0;
    await button.click();
    await contribution.locator("bdi").waitFor();
    check("profitability refuses malformed figures and accepts a verified zero and loss on retry",
      rejected && await malformed.count() === 0 && await contribution.locator("bdi").innerText() === "-14.00 EUR" &&
      /(^|\s)0\.00 EUR/.test(await panel.locator('[data-test="profitability-gross_profit"] bdi').innerText()) &&
      reads === 4 && mutations === 0);
  } finally {
    await finance.context().close();
  }
}

// A large set of stored review rows is independently pageable.
{
  const admin = await open("admin");
  await admin.click('[data-test="nav-orders"]');
  await admin.click('[data-test="tab-sellerFiles"]');
  await admin.fill('[data-test="import-seller"]', "Review fixture");
  await admin.fill('[data-test="import-marketplace"]', "DE");
  const header = "order-id\torder-item-id\tpurchase-date\tsku\tquantity-purchased";
  const rows = Array.from({ length: 102 }, (_, i) => `MOCK-REVIEW-${i}\ti1\t2026-12-01\tNOPE\t1`);
  await admin.fill('[data-test="import-file"]', [header, ...rows].join("\n"));
  await admin.click('[data-test="import-run"]');
  const next = admin.locator('[data-test="review-next"]');
  await next.waitFor();
  const before = await admin.locator('[data-test="review-ref"]').allTextContents();
  await next.click();
  await admin.waitForFunction(() => document.querySelectorAll('[data-test="review-ref"]').length === 2);
  const after = await admin.locator('[data-test="review-ref"]').allTextContents();
  check("stored import reviews can be reached beyond the first 100 without changing the orders",
    before.length === 100 && new Set([...before, ...after]).size === 102 && await next.isDisabled() &&
    await admin.locator('[data-test="order"]').count() === 0);
}

// Dashboard preferences belong to one membership and must survive a fresh browser.
{
  const admin = await open("admin");
  await admin.click('[data-test="dashboard-sales"]');
  await admin.waitForSelector('[data-test="dashboard-sales"]:enabled');
  const phone = await open("admin", "ar", false);
  await phone.setViewportSize({ width: 390, height: 844 });
  check("sales view resumes on a second device", await phone.locator('[data-test="dashboard-sales"]').getAttribute("aria-pressed") === "true");
  await phone.click('[data-test="nav-more"]');
  await phone.waitForSelector('[data-test="nav-catalog"]');
  await phone.keyboard.press("Escape");
  await phone.click('[data-test="nav-orders"]');
  await phone.waitForSelector('[data-test="orders"]');
  check("mobile orders fit the Arabic viewport", await phone.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await phone.click('[data-test="nav-home"]');
  await phone.waitForSelector('[data-test="dashboard-sales"][aria-pressed=true]');
  await phone.route("**/smartstock.api.v1.set_dashboard_view", route => route.abort());
  await phone.click('[data-test="dashboard-inventory"]');
  await phone.waitForSelector('[data-test="dashboard"] [role=alert]');
  check("a failed preference save leaves Inventory usable", await phone.locator('[data-test="dashboard-inventory"]').getAttribute("aria-pressed") === "true");
  const employee = await open("both", "en", false);
  await employee.click('[data-test="nav-home"]');
  await employee.waitForSelector('[data-test="dashboard-overview"][aria-pressed=true]');
  await employee.click('[data-test="dashboard-inventory"]');
  await employee.waitForSelector('[data-test="dashboard-inventory"]:enabled');
  await employee.selectOption('[data-test="company"]', { label: "Fixture Company B" });
  await employee.waitForSelector('[data-test="dashboard-overview"][aria-pressed=true]');
  check("company B does not inherit receiving or company A preferences", !await employee.locator('[data-test="nav-receiving"]').count());
  await employee.selectOption('[data-test="company"]', { label: "Fixture Company A" });
  await employee.waitForSelector('[data-test="dashboard-inventory"][aria-pressed=true]');
  check("switching back restores company A inventory", true);
}

{
  const page = await open("single");
  const panel = page.locator(".delivery");
  await panel.locator("summary").click();
  await panel.locator("select").first().selectOption({index:1});
  await panel.locator("button").first().click();
  const input = panel.locator("[data-test=scan]");
  for (let i=0;i<2;i++) { await input.fill("RAM-001"); await input.press("Enter"); }
  const quantityEntry = panel.locator('[data-test="delivery-quantity"]');
  await quantityEntry.evaluate(el=>el.blur());
  await page.waitForFunction(()=>document.querySelector('.delivery [data-test="delivery-quantity"]')?.value==="2");
  const submitDraft = panel.locator('[data-test="delivery-save"]');
  await quantityEntry.fill("١٫٥");
  assert(await submitDraft.isDisabled());
  await quantityEntry.fill("٢");
  assert(await submitDraft.isEnabled());
  await submitDraft.click();
  await panel.locator("article").waitFor();
  check("two scans save one shared quantity", (await panel.locator("article").innerText()).includes("× 2"));
  const scope={company_id:"a0000000-0000-4000-8000-000000000001",warehouse:"a0000000-0000-4000-8001-000000000001",delivery:await panel.locator("input.code").inputValue()};
  await page.close();
  const endpoint=mockBase+"/api/method/smartstock.api.v1.";
  const read=async()=> (await (await fetch(endpoint+"delivery_lines?"+new URLSearchParams(scope))).json()).message.lines;
  const change=(payload)=>fetch(endpoint+"change_delivery_line",{method:"POST",body:JSON.stringify({...scope,...payload})});
  const [{id,revision,request}]=await read();
  check("Arabic keypad digits produce the same whole quantity in the shared draft", request.quantity === "2");
  const post={id,revision,action:"confirm"};
  await scenario({user:"both"});
  check("another employee cannot confirm", (await change(post)).status===403);
  await scenario({user:"single"});
  check("handover", (await change({...post,action:"transfer",target:"both-receiver@smartstock.example.com"})).ok);
  await scenario({user:"both"});
  check("stale revision blocked", (await change(post)).status===409);
  post.revision++;
  await scenario({dropNext:true});
  await change(post).catch(()=>null);
  check("lost response replay posts once", (await change(post)).ok && (await scenario({})).receipts===1);
  const invalid=await (await change({action:"add",reference:crypto.randomUUID(),request:{...request,expected_unit_code:"kg"}})).json();
  check("unit conflict leaves draft", (await change({action:"confirm",id:invalid.message.id,revision:1})).status===409 && !(await read())[1].result);
}
{
  await scenario({ reset: true });
  const page = await open("single", "en", false);
  const panel = page.locator(".delivery");
  let savedLines = 0;
  const reads = [];
  const readRoute = url => url.pathname.endsWith(".delivery_lines");
  page.on("request", req => {
    const url = new URL(req.url());
    if (req.method() === "POST" && url.pathname.endsWith(".change_delivery_line")) savedLines++;
    if (req.method() === "GET" && readRoute(url)) reads.push(url.search);
  });
  let readAttempts = 0;
  await page.route(readRoute, route => {
    if (++readAttempts === 1) return route.fulfill({ status: 503, json: { message: {} } });
    if (readAttempts === 2) return route.fulfill({ status: 200, json: { message: { supervisor: false, lines: null } } });
    return route.continue();
  });
  await panel.locator("summary").click();
  await panel.locator('[data-test="delivery-shelf"]').selectOption({ label: "North Receiving · A-01" });
  await panel.locator("button").first().click();
  const retry = panel.locator('[data-test="delivery-read-retry"]');
  const product = panel.locator('[data-test="delivery-product"]');
  await retry.waitFor();
  assert.equal(await product.count(), 0);
  assert.equal(await panel.locator('[data-test="delivery-confirm-mine"]').count(), 0);
  await Promise.all([
    page.waitForResponse(response => readRoute(new URL(response.url())) && response.ok()),
    retry.click(),
  ]);
  await retry.waitFor();
  check("shared receiving refuses an incomplete delivery list without enabling edits or confirmation",
    await product.count() === 0 && await panel.locator('[data-test="delivery-confirm-mine"]').count() === 0 &&
    savedLines === 0);
  await retry.click();
  await product.waitFor();
  assert.equal(await retry.count(), 0);
  check("shared receiving retries the exact delivery read before enabling editing and sends no write",
    reads.length === 3 && reads.every(value => value === reads[0]) && savedLines === 0);
  await page.close();
}
{
  await scenario({ reset: true });
  const page = await open("single", "en", false);
  const panel = page.locator(".delivery");
  const readRoute = url => url.pathname.endsWith(".delivery_lines");
  const reads = [];
  let writes = 0, dropped = false;
  page.on("request", req => {
    const url = new URL(req.url());
    if (req.method() === "POST" && url.pathname.endsWith(".change_delivery_line")) writes++;
    if (req.method() === "GET" && readRoute(url)) reads.push(url.search);
  });
  await page.route(readRoute, route => {
    if (writes === 1 && !dropped) {
      dropped = true;
      return route.fulfill({ status: 503, json: {} });
    }
    return route.continue();
  });
  await panel.locator("summary").click();
  await panel.locator('[data-test="delivery-shelf"]').selectOption({ label: "North Receiving · A-01" });
  await panel.locator("button").first().click();
  const product = panel.locator('[data-test="delivery-product"]');
  await product.selectOption({ label: "RAM-001 · Fixture memory module" });
  await panel.locator('[data-test="delivery-save"]').click();
  const saved = panel.locator('[data-test="delivery-saved-readback"]');
  await saved.getByText("The line change was saved.", { exact: false }).waitFor();
  assert(await product.isDisabled());
  assert(await panel.locator('[data-test="delivery-confirm-mine"]').isDisabled());
  await page.route(readRoute, async route => {
    const reply = await route.fetch();
    const payload = await reply.json();
    assert.equal(payload.message.lines.length, 1);
    payload.message.lines[0].request.quantity = "";
    await route.fulfill({ response: reply, json: payload });
  }, { times: 1 });
  await Promise.all([
    page.waitForResponse(reply => readRoute(new URL(reply.url())) && reply.ok()),
    saved.locator('[data-test="delivery-saved-read-retry"]').click(),
  ]);
  await saved.waitFor();
  check("an incomplete shared receipt readback cannot reopen a saved draft or resend it",
    await product.count() === 0 && await panel.locator('[data-test="delivery-confirm-mine"]').count() === 0 &&
    await panel.locator("article").count() === 0 && writes === 1);
  await page.route(readRoute, async route => {
    const reply = await route.fetch();
    const payload = await reply.json();
    assert.equal(payload.message.lines.length, 1);
    payload.message.lines = [];
    await route.fulfill({ response: reply, json: payload });
  }, { times: 1 });
  await Promise.all([
    page.waitForResponse(reply => readRoute(new URL(reply.url())) && reply.ok()),
    saved.locator('[data-test="delivery-saved-read-retry"]').click(),
  ]);
  await saved.waitFor();
  check("shared receiving retains the saved state when a valid reply still omits the acknowledged line",
    await panel.locator('[data-test="delivery-confirm-mine"]').count() === 0 &&
    await panel.locator("article").count() === 0 && writes === 1);
  await saved.locator('[data-test="delivery-saved-read-retry"]').click();
  const row = panel.locator("article");
  await row.getByText(/RAM-001/).waitFor();
  check("shared receiving shows a saved draft after a failed refresh and retries reading without repeating the write",
    dropped && reads.length === 5 && reads.every(value => value === reads[0]) && writes === 1 &&
    (await saved.count()) === 0 && (await row.count()) === 1 && await product.isEnabled());
  await row.getByRole("button", { name: "Edit", exact: true }).click();
  const quantity = panel.locator('[data-test="delivery-quantity"]');
  await quantity.fill("4");
  const save = panel.locator('[data-test="delivery-save"]');
  assert.equal(await save.isEnabled(), true);
  await page.route(readRoute, async route => {
    const reply = await route.fetch();
    const payload = await reply.json();
    assert.equal(payload.message.lines.length, 1);
    const current = payload.message.lines[0];
    current.revision++;
    current.request.quantity = "3";
    await route.fulfill({ response: reply, json: payload });
  });
  const stale = panel.locator('[data-test="delivery-stale-edit"]');
  await stale.waitFor();
  const held = await quantity.inputValue() === "4" && await save.isDisabled() && writes === 1 &&
    await row.getByRole("button", { name: "Edit", exact: true }).isDisabled();
  await panel.locator('[data-test="delivery-cancel-edit"]').click();
  await row.getByRole("button", { name: "Edit", exact: true }).click();
  check("shared Receiving does not overwrite a newer line while an older edit is open",
    held && await quantity.inputValue() === "3" && await stale.count() === 0 && writes === 1);
  await page.close();
}
// A line list can look current but refer to the wrong stock movement.
{
  const page = await open("single");
  const panel = page.locator(".delivery");
  const read = url => url.pathname.endsWith(".delivery_lines");
  const confirm = panel.locator('[data-test="delivery-confirm-mine"]');
  let writes = 0, wrongMovementDelivered = false, acknowledgedMovement;
  await panel.locator("summary").click();
  await panel.locator('[data-test="delivery-shelf"]').selectOption({ label: "North Receiving · A-01" });
  await panel.locator("button").first().click();
  await panel.locator('[data-test="delivery-product"]').selectOption({ label: "RAM-001 · Fixture memory module" });
  await panel.locator('[data-test="delivery-save"]').click();
  await panel.locator("article").getByText(/RAM-001/).waitFor();
  await page.route(read, async route => {
    if (writes !== 1 || wrongMovementDelivered) return route.continue();
    const response = await route.fetch();
    const body = await response.json();
    assert.ok(body.message.lines[0].result);
    wrongMovementDelivered = true;
    acknowledgedMovement = body.message.lines[0].result.movement_id;
    body.message.lines[0].result.movement_id = "fixture-unrelated-movement";
    await route.fulfill({ response, json: body });
  });
  page.on("request", request => {
    if (isFixturePost(request, "change_delivery_line") && request.postDataJSON().action === "confirm") writes++;
  });
  page.once("dialog", dialog => dialog.accept());
  await confirm.click();
  const pendingRead = panel.locator('[data-test="delivery-saved-readback"]');
  await pendingRead.waitFor();
  assert.match(await pendingRead.innerText(), /Stock confirmation was acknowledged/);
  const reference = panel.locator('[data-test="delivery-receipt-reference"]');
  const blocked = await confirm.isDisabled() && writes === 1 && await reference.count() === 0;
  await pendingRead.locator('[data-test="delivery-saved-read-retry"]').click();
  await pendingRead.waitFor({ state: "detached" });
  check("shared Receiving stays locked when the readback names the wrong stock movement",
    blocked && wrongMovementDelivered && writes === 1 && await confirm.isDisabled() && (await scenario({})).receipts === 1);
  await page.selectOption('[data-test="locale"]', "ar");
  check("shared Receiving shows the exact readback receipt reference in Arabic without another posting",
    !!acknowledgedMovement && await reference.getAttribute("dir") === "ltr" &&
    await reference.textContent() === acknowledgedMovement && (await reference.locator("..").innerText()).includes("مرجع الاستلام") &&
    writes === 1 && (await scenario({})).receipts === 1);
  await page.context().close();
}

// A lost confirmation reply does not authorize retrying the stock POST or the other lines.
{
  const page = await open("single");
  const panel = page.locator(".delivery");
  await panel.locator("summary").click();
  await panel.locator('[data-test="delivery-shelf"]').selectOption({ label: "North Receiving · A-01" });
  await panel.locator("button").first().click();
  const product = panel.locator('[data-test="delivery-product"]');
  const save = panel.locator('[data-test="delivery-save"]');
  const add = async () => {
    await product.selectOption({ label: "RAM-001 · Fixture memory module" });
    return fixturePostReply(page, "change_delivery_line", () => save.click());
  };
  const draft = await add();
  const next = await add();
  assert.notEqual(draft.data.id, next.data.id);
  const confirm = panel.locator('[data-test="delivery-confirm-mine"]');
  await confirm.getByText(/\(2\)/).waitFor();
  const listRead = url => url.pathname.endsWith(".delivery_lines") &&
    url.searchParams.get("company_id") === draft.body.company_id &&
    url.searchParams.get("warehouse") === draft.body.warehouse && url.searchParams.get("delivery") === draft.body.delivery;
  let sent = 0, stale = false;
  const counter = request => {
    if (isFixturePost(request, "change_delivery_line") && request.postDataJSON().action === "confirm") sent++;
  };
  const returnStale = async route => {
    if (sent !== 1 || stale) return route.continue();
    const response = await route.fetch();
    const body = await response.json();
    const line = body.message.lines.find(row => row.id === draft.data.id);
    assert.ok(line?.result?.movement_id);
    line.result = null;
    line.revision = draft.data.revision;
    stale = true;
    await route.fulfill({ response, json: body });
  };
  page.on("request", counter);
  await page.route(listRead, returnStale);
  try {
    page.once("dialog", dialog => dialog.accept());
    const [committed] = await Promise.all([
      fixturePostReply(page, "change_delivery_line", () => confirm.click(), { replaceReplyStatus: 503 }),
      page.waitForResponse(response => response.ok() && listRead(new URL(response.url())) && stale),
    ]);
    const notice = panel.locator('[data-test="delivery-saved-readback"]');
    const reference = panel.locator('[data-test="delivery-receipt-reference"]');
    await notice.waitFor();
    assert.match(await notice.innerText(), /couldn't verify the stock confirmation/);
    const locked = await confirm.isDisabled() && await save.isDisabled() && await reference.count() === 0 && sent === 1;
    const pendingRef = notice.locator('[data-test="delivery-uncertain-reference"]');
    await page.selectOption('[data-test="locale"]', "ar");
    const handoff = await pendingRef.textContent() === committed.data.request.operation_ref &&
      await pendingRef.getAttribute("dir") === "ltr" && (await pendingRef.locator("..").innerText()).includes("مرجع العملية المعلّقة");
    await page.selectOption('[data-test="locale"]', "en");
    const [refreshed] = await Promise.all([
      page.waitForResponse(response => response.ok() && listRead(new URL(response.url()))),
      notice.locator('[data-test="delivery-saved-read-retry"]').click(),
    ]);
    const rows = (await refreshed.json()).message.lines;
    assert.equal(rows.find(row => row.id === next.data.id)?.result, null);
    await reference.waitFor();
    await notice.waitFor({ state: "detached" });
    check("shared Receiving checks a temporary stock confirmation error using only reads and leaves the next line unsent",
      locked && await reference.count() === 1 && await reference.textContent() === committed.data.result.movement_id &&
      await confirm.isEnabled() && (await confirm.textContent()).includes("(1)") &&
      sent === 1 && (await scenario({})).receipts === 1);
    check("shared Receiving shows the original pending operation reference in Arabic and clears it after recovery",
      handoff && await pendingRef.count() === 0 && sent === 1);

    const owner = await open("owner", "en", false);
    let supervisorPage;
    let revoke;
    try {
      const company = committed.data.request.company_id;
      revoke = await fixtureReceivingSupervisor(owner, company, "both-receiver@smartstock.example.com", draft.body.warehouse);
      supervisorPage = await open("both", "ar", false);
      await supervisorPage.setViewportSize({ width: 390, height: 844 });
      check("an assigned supervisor matches the exact reported operation without posting the identical twin",
        await checkSupervisorReceiptHandoff(supervisorPage, {
          base: new URL(BASE).origin, company, warehouse: draft.body.warehouse,
          shelf: committed.data.request.location_id, delivery: draft.body.delivery,
          operation: committed.data.request.operation_ref, movement: committed.data.result.movement_id,
          twin: next.data.request.operation_ref,
        }) && (await scenario({})).receipts === 1);
    } finally {
      if (supervisorPage) await supervisorPage.context().close();
      await scenario({ user: "owner" });
      try { await revoke?.(); }
      finally { await owner.context().close(); }
    }
  } finally {
    page.off("request", counter);
    await page.unroute(listRead, returnStale);
    await page.context().close();
  }
}

{
  await scenario({ reset: true, largeCatalog: true });
  const page = await open("single", "en", false);
  const panel = page.locator(".delivery");
  let writes = 0;
  page.on("request", request => {
    if (request.method() === "POST" && new URL(request.url()).pathname.endsWith(".change_delivery_line")) writes++;
  });
  await panel.locator("summary").click();
  await panel.locator('[data-test="delivery-shelf"]').selectOption({ label: "North Receiving · A-01" });
  await panel.locator("button").first().click();
  const product = panel.locator('[data-test="delivery-product"]');
  await product.waitFor();
  assert.equal(await product.locator("option").filter({ hasText: /^DEMO-101 ·/ }).count(), 0);
  const search = panel.locator('[data-test="shared-delivery-sku-search"]');
  await search.fill("DEMO-101");
  const match = product.locator("option").filter({ hasText: /^DEMO-101 ·/ });
  await match.waitFor({ state: "attached" });
  const selected = await match.getAttribute("value");
  assert.ok(selected);
  await product.selectOption(selected);
  await search.fill("");
  check("shared receiving finds a product beyond the initial page and retains it without saving",
    await product.inputValue() === selected && await panel.locator('[data-test="delivery-quantity"]').inputValue() === "1" &&
    await panel.locator('[data-test="delivery-save"]').isEnabled() && writes === 0);
  await page.context().close();
}
{
  await scenario({ reset: true, user: "admin" });
  const items = [];
  for (const sku of ["TRACK-SHARED-A", "TRACK-SHARED-B"]) {
    const response = await fetch(mockBase + "/api/method/smartstock.api.v1.create_product", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ company_id: "a0000000-0000-4000-8000-000000000001", sku, name: sku, tracking: "serial_batch" }),
    });
    assert(response.ok);
    items.push((await response.json()).message);
  }
  const page = await open("single", "en", false);
  const panel = page.locator(".delivery");
  await panel.locator("summary").click();
  const shelf = panel.locator('[data-test="delivery-shelf"]');
  await shelf.selectOption({ label: "North Receiving · A-01" });
  await panel.locator("button").first().click();
  const product = panel.locator('[data-test="delivery-product"]');
  const batch = panel.locator('[data-test="delivery-batch"]');
  const serials = panel.locator('[data-test="delivery-serials"]');
  const save = panel.locator('[data-test="delivery-save"]');
  await product.selectOption(items[0].product_id);
  await batch.fill("ORIGINAL-BATCH");
  await serials.fill("ORIGINAL-SERIAL");
  assert(await save.isEnabled());
  await product.selectOption(items[1].product_id);
  assert.equal(await batch.inputValue(), "");
  assert.equal(await serials.inputValue(), "");
  assert(await save.isDisabled());
  await batch.fill("SECOND-BATCH");
  await serials.fill("SECOND-SERIAL");
  await shelf.selectOption({ label: "North Receiving · B-03" });
  assert.equal(await batch.inputValue(), "");
  assert.equal(await serials.inputValue(), "");
  assert(await save.isDisabled());
  await batch.fill("B03-BATCH");
  await serials.fill("B03-SERIAL");
  const [sent] = await Promise.all([
    page.waitForRequest(request => request.method() === "POST" && new URL(request.url()).pathname.endsWith(".change_delivery_line")),
    save.click(),
  ]);
  const draft = sent.postDataJSON();
  assert.equal(draft.action, "add");
  assert.equal(draft.request.product_id, items[1].product_id);
  assert.equal(draft.request.location_id, await shelf.inputValue());
  assert.equal(draft.request.batch_number, "B03-BATCH");
  assert.deepEqual(draft.request.serial_numbers, ["B03-SERIAL"]);
  await panel.locator("article").getByText(/TRACK-SHARED-B/).waitFor();
  check("shared receiving requires fresh batch and serial on the final product and shelf",
    (await scenario({})).receipts === 0);
  await page.close();
}
{
  const page = await open("single");
  const panel = page.locator(".delivery");
  await panel.locator("summary").click();
  const shelf = panel.locator('[data-test="delivery-shelf"]');
  await shelf.selectOption({ label: "North Receiving · A-01" });
  await panel.locator("button").first().click();
  const product = panel.locator('[data-test="delivery-product"]');
  const save = panel.locator('[data-test="delivery-save"]');
  for (let i = 0; i < 2; i++) {
    await product.selectOption({ label: "RAM-001 · Fixture memory module" });
    await save.click();
    await panel.locator("article").nth(i).waitFor();
  }
  const delivery = await panel.locator("input.code").inputValue();
  const confirm = panel.locator('[data-test="delivery-confirm-mine"]');
  const routeMatch = url => url.pathname.endsWith(".change_delivery_line");
  let posting = 0;
  let release;
  const held = new Promise(resolve => { release = resolve; });
  let observed;
  const committed = new Promise(resolve => { observed = resolve; });
  await page.route(routeMatch, async route => {
    if (route.request().postDataJSON().action !== "confirm") { await route.continue(); return; }
    posting++;
    const response = await route.fetch();
    observed(response.ok());
    await held;
    await route.fulfill({ response });
  });
  try {
    page.once("dialog", dialog => dialog.accept());
    await confirm.click();
    assert(await committed);
    await panel.locator("summary").click();
    await confirm.waitFor({ state: "detached" });
    release();
    const openAgain = panel.locator("button").first();
    await panel.locator("summary").click();
    await openAgain.waitFor();
    await page.waitForFunction(() => !document.querySelector(".delivery button")?.disabled);
    await panel.locator("input.code").fill(delivery);
    const [status] = await Promise.all([
      page.waitForResponse(response => response.ok() && new URL(response.url()).pathname.endsWith(".delivery_lines")),
      panel.locator("button").nth(1).click(),
    ]);
    const { message } = await status.json();
    check("closing shared receiving mid-confirmation leaves the unsent line unposted",
      posting === 1 && message.lines.length === 2 && message.lines.filter(line => line.result).length === 1);
  } finally {
    release();
    await page.unroute(routeMatch);
    await page.close();
  }
}
{
  const page=await open("admin");
  page.setDefaultTimeout(6500);
  const layout=page.locator(".dashboard details").first();
  await layout.locator("summary").click();
  const initial=await page.locator(".metrics dd").count();
  await layout.locator("input[type=checkbox]").first().check();
  await layout.locator(".primary").click();
  await layout.getByRole("status").waitFor();
  await page.reload();
  await page.locator(".dashboard details").first().waitFor();
  await page.waitForTimeout(300);
  check("dashboard customization persists",await page.locator(".metrics dd").count()===initial-1);
  await page.keyboard.press("Control+k");
  await page.locator("dialog[open] input[type=search]").fill("RAM-001");
  await page.locator("dialog[open] input[type=search]").press("Enter");
  await page.locator("[data-test=catalog]").waitFor();
  check("exact SKU opens filtered catalog", (await page.locator(".record-filter input").inputValue())==="RAM-001");
  await page.locator("[data-test=nav-quotes]").click();
  const qty=page.locator("[data-test=quote-quantity]");
  await qty.fill("٧٫٥");
  await page.getByText("Draft saved",{exact:true}).waitFor();
  await page.reload();
  await page.getByText("Draft restored",{exact:true}).waitFor();
  assert.equal(await qty.inputValue(), "");
  assert.equal(await qty.getAttribute("aria-invalid"), "true");
  await qty.fill("۷");
  await page.getByText("Draft saved",{exact:true}).waitFor();
  await page.reload();
  await page.getByText("Draft restored",{exact:true}).waitFor();
  check("a quote draft restores the exact keypad quantity and never guesses an invalid one", await qty.inputValue()==="7");
  await page.evaluate(()=>navigator.serviceWorker.ready.then(()=>true));
  await page.context().setOffline(true);
  await page.reload();
  check("offline startup contains no workspace records", (await page.locator("body").innerText()).includes("offline") && !await page.locator("[data-test=user]").count());
  await page.close();
}
{
  await scenario({reset:true,user:"single",largeCatalog:true});
  const page=await open("single","ar",false);
  page.setDefaultTimeout(6000);
  await page.setViewportSize({width:390,height:844});
  await page.click("[data-test=nav-stock]");
  const filter=page.locator("[data-test=stock-filter]");
  const row=page.locator("[data-test=balance]").filter({hasText:"DEMO-101"});
  // Complete the initial Stock navigation before opening a separate saved URL.
  await page.locator("[data-test=balance]").first().waitFor();
  const company = new URL(page.url()).hash.split("/")[1];
  const read = (response, requestedPage) => {
    const url = new URL(response.url());
    return response.ok() && url.pathname.endsWith(".list_balances") &&
      url.searchParams.get("company_id") === company && url.searchParams.get("search") === "DEMO" &&
      url.searchParams.get("page") === requestedPage;
  };
  const missing = page.waitForResponse(response => read(response, "3"));
  const corrected = page.waitForResponse(response => read(response, "2"));
  await page.evaluate(() => { location.hash = location.hash.split("?")[0] + "?q=DEMO&page=3"; });
  const before = (await (await missing).json()).message;
  assert.deepEqual(before.balances, [], "page 3 is outside the saved search results");
  const available = (await (await corrected).json()).message;
  assert.equal(available.page, 2);
  assert.equal(available.total, 101);
  assert.deepEqual(available.balances.map(balance => balance.sku), ["DEMO-101"]);
  await row.waitFor();
  await page.waitForFunction(() => {
    const params = new URLSearchParams(location.hash.split("?")[1]);
    return params.get("q") === "DEMO" && params.get("page") === "2";
  });
  check("stock recovers the last available page of a saved search on an Arabic phone",
    await filter.inputValue() === "DEMO" && await page.locator("[data-test=balance]").count() === 1);

  const pageAttempts = [];
  let cutPage = true;
  const scopedPage = url => url.pathname.endsWith(".list_balances") && url.searchParams.get("company_id") === company &&
    url.searchParams.get("search") === "DEMO";
  const interruptCorrection = route => {
    const pageNumber = new URL(route.request().url()).searchParams.get("page");
    pageAttempts.push(pageNumber);
    if (pageNumber === "2" && cutPage) {
      cutPage = false;
      return route.fulfill({ status: 503, json: { error: { code: "server", message: "Mock fallback read interrupted" } } });
    }
    return route.continue();
  };
  await page.route(scopedPage, interruptCorrection);
  try {
    await page.evaluate(() => { location.hash = location.hash.split("?")[0] + "?q=DEMO&page=3"; });
    const retry = page.locator('[data-test="stock-read-retry"]');
    await retry.waitFor();
    assert.equal(await page.locator('[data-test="balance"]').count(), 0);
    assert.equal(new URLSearchParams(new URL(page.url()).hash.split("?")[1]).get("page"), "2");
    await retry.click();
    await row.waitFor();
    check("Stock retries the corrected page directly after its read fails",
      JSON.stringify(pageAttempts) === JSON.stringify(["3", "2", "2"]) && await filter.inputValue() === "DEMO");
  } finally {
    await page.unroute(scopedPage, interruptCorrection);
  }
  const refreshedPages = [];
  const readPage = request => {
    const url = new URL(request.url());
    if (url.pathname.endsWith(".list_balances") && url.searchParams.get("search") === "DEMO") {
      refreshedPages.push([request.method(), url.searchParams.get("page")]);
    }
  };
  page.on("request", readPage);
  try {
    const refreshed = page.waitForResponse(response => {
      const url = new URL(response.url());
      return url.pathname.endsWith(".list_balances") && response.ok() &&
        url.searchParams.get("search") === "DEMO" && url.searchParams.get("page") === "2";
    });
    await page.locator('[data-test="stock-refresh"]').evaluate(button => { button.click(); button.click(); });
    await refreshed;
    await row.waitFor();
    check("refreshing Stock reads the current filtered page once without returning to the beginning",
      JSON.stringify(refreshedPages) === JSON.stringify([["GET", "2"]]) &&
      await filter.inputValue() === "DEMO" && await page.locator('[data-test="balance"]').count() === 1);
  } finally {
    page.off("request", readPage);
  }
  await filter.fill("DEMO-101");
  await row.waitFor();
  check("Arabic phone finds product 101",await row.count()===1);
  await row.locator("a").first().click();
  await page.locator("[data-test=warehouse]").waitFor();
  await page.goBack();
  await row.waitFor();
  check("Back restores query and shelf focus",await filter.inputValue()==="DEMO-101" && await row.locator("a").first().evaluate(el=>el===document.activeElement));
  await page.close();
}
{
  const page=await open("single");
  page.setDefaultTimeout(6000);
  const panel=page.locator(".delivery");
  await panel.locator("summary").click();
  const keyResponse=page.waitForResponse(r=>r.url().includes("receiving_draft_key"));
  await panel.locator("select").first().selectOption({index:1});
  await keyResponse;
  await panel.locator("button").first().click();
  const input=panel.locator("[data-test=scan]");
  await input.waitFor();
  await page.context().setOffline(true);
  await input.fill("RAM-001");
  await input.press("Enter");
  await panel.locator("form .primary").click();
  await panel.locator("[data-test=queued-scans]").waitFor();
  check("offline scans are queued without posting",(await scenario({})).receipts===0);
  await input.fill("RAM-001");
  await input.press("Enter");
  await panel.locator("form .primary").click();
  await panel.locator("[data-test=queued-scans]").getByText(/\(2\)/).waitFor();
  let saves = 0, stale = false, wrongReference = false, substituteReference = false;
  const sameDelivery = url => url.pathname.endsWith(".delivery_lines");
  page.on("request", request => { if (isFixturePost(request, "change_delivery_line")) saves++; });
  await page.route(sameDelivery, async route => {
    if (saves !== 2 || (stale && !substituteReference)) return route.continue();
    const actual = await route.fetch();
    const payload = await actual.json();
    assert.equal(payload.message.lines.length, 2);
    if (substituteReference) {
      substituteReference = false;
      wrongReference = true;
      payload.message.lines[1].request.operation_ref = "fixture-unrelated-draft-reference";
    } else {
      payload.message.lines = payload.message.lines.slice(0, 1);
      stale = true;
    }
    await route.fulfill({ response: actual, json: payload });
  });
  await page.context().setOffline(false);
  await panel.locator("[data-test=queued-scans]").waitFor({state:"hidden"});
  const notice = panel.locator('[data-test="delivery-saved-readback"]');
  const confirm = panel.locator('[data-test="delivery-confirm-mine"]');
  await notice.waitFor();
  const locked = await confirm.isDisabled() &&
    await panel.locator('[data-test="delivery-product"]').isDisabled() && saves === 2;
  substituteReference = true;
  await Promise.all([
    page.waitForResponse(response => response.ok() && sameDelivery(new URL(response.url())) && wrongReference),
    notice.locator('[data-test="delivery-saved-read-retry"]').click(),
  ]);
  await notice.waitFor();
  check("reconnected scans reject an unrelated reference even when all acknowledged line IDs are present",
    wrongReference && saves === 2 && await confirm.isDisabled());
  const [readback] = await Promise.all([
    page.waitForResponse(response => response.ok() && sameDelivery(new URL(response.url()))),
    notice.locator('[data-test="delivery-saved-read-retry"]').click(),
  ]);
  const rows = (await readback.json()).message.lines;
  await panel.locator("article").nth(1).waitFor();
  await notice.waitFor({state:"detached"});
  check("reconnect saves drafts without posting",(await scenario({})).receipts===0);
  check("reconnected scans stay read-only until all acknowledged drafts appear",
    locked && stale && rows.length === 2 && rows.every(row => row.result === null) &&
    saves === 2 && await confirm.isEnabled());
  await page.context().close();
}
for (const interruptedBy of ["pagehide", "camera-ended"]) {
  await scenario({ reset: true, user: "single" });
  const page = await browser.newPage({ locale: "en" });
  page.setDefaultTimeout(6500);
  await page.addInitScript(() => {
    window.fixtureCameraStarts = 0;
    window.fixtureCameraTrack = null;
    Object.defineProperty(navigator, "mediaDevices", { configurable: true, value: {
      getUserMedia: async () => {
        window.fixtureCameraStarts++;
        const canvas = document.createElement("canvas");
        const stream = canvas.captureStream(1);
        window.fixtureCameraTrack = stream.getVideoTracks()[0];
        return stream;
      },
    } });
    HTMLMediaElement.prototype.play = async () => {};
    window.BarcodeDetector = class {
      async detect() { return [{ rawValue: "RAM-001" }]; }
    };
  });
  await page.goto(BASE);
  await page.locator('[data-test="nav-receiving"]').click();
  const panel = page.locator(".delivery");
  await panel.locator("summary").click();
  const key = page.waitForResponse(r => r.url().includes("receiving_draft_key"));
  await panel.locator("select").first().selectOption({ index: 1 });
  await key;
  await panel.locator("button").first().click();

  const isExactProductLookup = url => url.pathname.endsWith(".list_products") &&
    url.searchParams.get("search") === "RAM-001" && url.searchParams.get("exact") === "1";
  let openLookup;
  const gate = new Promise(resolve => { openLookup = resolve; });
  await page.route(isExactProductLookup, async route => {
    await gate;
    await route.continue();
  }, { times: 1 });
  const started = page.waitForRequest(r => isExactProductLookup(new URL(r.url())));
  await panel.locator('[data-test="scanner-camera"]').click();
  await started;
  const reply = page.waitForResponse(r => isExactProductLookup(new URL(r.url())));
  await page.evaluate(reason => {
    if (reason === "camera-ended") {
      // Stopping CanvasCaptureMediaStreamTrack directly does not dispatch
      // "ended", so the fixture also delivers the device-disconnect event.
      window.fixtureCameraTrack.stop();
      window.fixtureCameraTrack.dispatchEvent(new Event("ended"));
    } else {
      window.dispatchEvent(new Event("pagehide"));
      window.dispatchEvent(new Event("pageshow"));
    }
  }, interruptedBy);
  if (interruptedBy === "camera-ended") {
    await panel.getByText("Scan again or enter manually", { exact: true }).waitFor();
  }
  openLookup();
  await reply;
  const input = panel.locator('[data-test="scan"]');
  const manual = page.waitForResponse(r => isExactProductLookup(new URL(r.url())));
  await input.fill("RAM-001");
  await input.press("Enter");
  await manual;
  const result = panel.locator('[data-test="delivery-quantity"]');
  await panel.locator("form .primary:enabled").waitFor();
  check(interruptedBy === "pagehide"
    ? "leaving receiving releases the camera and a late lookup does not join a later keyboard scan"
    : "an ended receiving camera discards its late barcode lookup and leaves the later keyboard scan usable",
    (await result.inputValue()) === "1" && await page.evaluate(() =>
      window.fixtureCameraStarts === 1 && window.fixtureCameraTrack?.readyState === "ended") &&
      (await scenario({})).receipts === 0);
  await page.close();
}
{
  await scenario({ reset: true, user: "single" });
  const page = await browser.newPage({ locale: "en" });
  page.setDefaultTimeout(6500);
  await page.goto(BASE);
  await page.locator('[data-test="nav-receiving"]').click();
  const panel = page.locator(".delivery");
  await panel.locator("summary").click();
  const key = page.waitForResponse(r => r.url().includes("receiving_draft_key"));
  await panel.locator("select").first().selectOption({ index: 1 });
  await key;
  await panel.locator("button").first().click();

  const product = panel.locator('[data-test="delivery-product"]');
  await product.selectOption({ label: "RAM-001 · Fixture memory module" });
  const input = panel.locator('[data-test="scan"]');
  const quantity = panel.locator('[data-test="delivery-quantity"]');
  const exact = url => url.pathname.endsWith(".list_products") &&
    url.searchParams.get("search") === "RAM-001" && url.searchParams.get("exact") === "1";
  let release;
  const delayed = new Promise(resolve => { release = resolve; });
  await page.route(exact, async route => {
    await delayed;
    // The browser deliberately aborts the first intercepted GET.
    await route.continue().catch(() => {});
  }, { times: 1 });
  let writes = 0;
  page.on("request", request => { if (isFixturePost(request, "change_delivery_line")) writes++; });
  const enterCode = async () => { await input.fill("RAM-001"); await input.press("Enter"); };
  const first = page.waitForRequest(request => exact(new URL(request.url())));
  await enterCode();
  const firstRequest = await first;
  const aborted = page.waitForEvent("requestfailed", { predicate: request => request === firstRequest });
  await quantity.fill("4");
  const canceled = await aborted;
  const second = page.waitForResponse(response => exact(new URL(response.url())) && response.ok() &&
    response.request() !== firstRequest);
  await enterCode();
  // The second lookup must finish while the obsolete first route is still held.
  await second;
  await page.waitForFunction(() => document.querySelector('[data-test="delivery-quantity"]').value === "5");
  assert.equal(await panel.getByRole("alert").count(), 0);
  release();
  // The explicit miss enters the same serialized scan queue, so its warning
  // means both RAM reads have finished applying (or been discarded).
  await input.fill("FIXTURE-CODE-NOT-IN-CATALOG");
  await input.press("Enter");
  await panel.getByText("Scan again or enter manually", { exact: true }).waitFor();
  check("manual receiving edits cancel an obsolete barcode read and a fresh scan can finish without waiting",
    canceled.failure()?.errorText === "net::ERR_ABORTED" && await quantity.inputValue() === "5" &&
    writes === 0 && (await scenario({})).receipts === 0);
  await page.close();
}
{
  await scenario({reset:true,user:"admin",largeCatalog:true});
  const page=await open("admin","en",false);
  page.setDefaultTimeout(6500);
  await page.click("[data-test=nav-catalog]");
  const tools=page.locator(".batch-tools");
  await tools.locator("summary").click();
  const choices=tools.locator("input[type=checkbox]");
  await choices.nth(0).check();
  await choices.nth(1).check();
  const download=page.waitForEvent("download");
  await tools.getByText("Excel",{exact:true}).click();
  check("selection downloads as Excel",(await download).suggestedFilename()==="catalog.xlsx");
  await tools.getByText("Review changes · Archive").click();
  const first=await (await fetch(mockBase+"/api/method/smartstock.api.v1.list_products?company_id=a0000000-0000-4000-8000-000000000001")).json();
  await fetch(mockBase+"/api/method/smartstock.api.v1.update_product",{method:"POST",body:JSON.stringify({company_id:"a0000000-0000-4000-8000-000000000001",product_id:first.message.products[0].product_id,name:"Changed elsewhere"})});
  await tools.getByText("Apply changes",{exact:false}).click();
  await tools.getByText("Download errors").waitFor();
  check("mixed batch retains only the stale product",await tools.locator("label").count()===1 && (await tools.locator("label").innerText()).includes("DEMO-001"));
  await page.close();
}
{
  await scenario({reset:true,user:"single",expired:true});
  const page=await browser.newPage({locale:"en"});
  page.setDefaultTimeout(6500);
  await page.goto(BASE);
  await page.locator("[data-test=usr]").fill("single-receiver@smartstock.example.com");
  await page.locator("[data-test=pwd]").fill("good");
  await page.locator("[data-test=shared-mode]").check();
  await page.locator("[data-test=signin-submit]").click();
  await page.locator("[data-test=dashboard]").waitFor();
  await page.context().setOffline(true);
  await page.evaluate(()=>{
    localStorage.setItem("smartstock:lastAction",String(Date.now()-310000));
    window.dispatchEvent(new Event("focus"));
  });
  await page.getByText("Device locked.",{exact:false}).waitFor();
  check("offline idle lock removes shared workspace",await page.locator("[data-test=user]").count()===0 && await page.locator("[data-test=dashboard]").count()===0);
  await page.context().setOffline(false);
  await page.locator("[data-test=signin]").waitFor();
  check("reconnect requires sign-in and retains shared mode",await page.locator("[data-test=shared-mode]").isChecked());
  await page.close();
}
// Older movements remain available after the ten most recent rows.
{
  const prefix = "a0000000-0000-4000-";
  const company = prefix + "8000-000000000001";
  const oldLayout = url => url.pathname.endsWith(".workspace_preference") && url.searchParams.get("category") === "movements-table";
  let layoutReads = 0;
  // Receiving and Stock can reuse RecordTable. Install the old preference before
  // either route is visited, so a fast Receiving mount cannot miss the fixture.
  const page = await open("single", "en", true, async fixturePage => {
    await fixturePage.route(oldLayout, route => {
      layoutReads++;
      return route.fulfill({ json: { message: {
        revision: 1, value: {
          settings: ["time", "shelf", "quantity", "actor"].map(id => ({ id, hidden: id === "actor", width: 0 })),
          keys: [], pinned: "shelf",
        },
      } } });
    });
    for (let quantity = 1; quantity <= 12; quantity++) {
      const response = await fetch(`${mockBase}/api/method/smartstock.api.v1.post_receipt`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          company_id: company, warehouse_id: prefix + "8001-000000000001",
          location_id: prefix + "8003-000000000001", product_id: prefix + "8002-000000000001",
          operation_ref: `00000000-0000-4000-8000-${String(quantity).padStart(12, "0")}`,
          quantity: String(quantity), expected_unit_code: "pcs",
        }),
      });
      assert.equal(response.ok, true, `could not seed fixture movement ${quantity}: HTTP ${response.status}`);
    }
  });
  const isLocations = url => url.pathname.endsWith(".list_locations") && url.searchParams.get("company_id") === company;
  const staleLocations = async route => {
    const response = await route.fetch();
    assert.ok(response.ok());
    const payload = await response.json();
    assert.ok(payload.message.locations.length);
    for (const location of payload.message.locations) {
      location.warehouse_name = "Old fixture warehouse label";
      location.location_code = "OLD-SHELF";
    }
    await route.fulfill({ response, json: payload });
  };
  await page.route(isLocations, staleLocations);
  await Promise.all([
    page.waitForResponse(response => isLocations(new URL(response.url())) && response.ok()),
    page.click('[data-test="nav-stock"]'),
  ]);
  const history = page.locator('[data-test="movement-history"]');
  const next = history.getByRole("button", { name: "Next", exact: true });
  await next.waitFor();
  assert.equal(await history.locator('[data-test="movement"]:visible').count(), 10);
  await history.locator("thead th.pinned").waitFor();
  check("movement SKU is visible without losing the existing pinned shelf or hidden column",
    layoutReads >= 1 && await history.locator('[data-test="movement"]').first().getByText("RAM-001", { exact: true }).isVisible() &&
    await history.locator("thead th.pinned").getByRole("button", { name: "Shelf", exact: true }).isVisible() &&
    await history.locator("thead th").count() === 4);
  check("movement history shows the authorized warehouse and shelf despite stale location labels",
    await history.locator('[data-test="movement"]').first().getByText("North Receiving · A-01", { exact: true }).isVisible() &&
    !(await history.locator('[data-test="movement"]').first().innerText()).includes("Old fixture warehouse label"));
  const isHistoryPage = (url, number) => url.pathname.endsWith(".list_movements") &&
    url.searchParams.get("page") === number && url.searchParams.get("company_id") === company;
  const attempts = [];
  const watch = request => {
    const url = new URL(request.url());
    if (isHistoryPage(url, "2") || isHistoryPage(url, "1")) attempts.push(url.searchParams.get("page"));
  };
  page.on("request", watch);
  try {
    const [older] = await Promise.all([
      page.waitForResponse(response => isHistoryPage(new URL(response.url()), "2") && response.ok()),
      next.click(),
    ]);
    assert.deepEqual((await older.json()).message.movements.map(row => row.quantity), ["2", "1"]);
    await page.waitForFunction(() => document.querySelectorAll('[data-test="movement-history"] [data-test="movement"]').length === 2);
    const previous = history.getByRole("button", { name: "Previous", exact: true });
    await Promise.all([
      page.waitForResponse(response => isHistoryPage(new URL(response.url()), "1") && response.ok()),
      previous.click(),
    ]);
    await page.waitForFunction(() => document.querySelectorAll('[data-test="movement-history"] [data-test="movement"]').length === 10);
    check("Stock movement history pages beyond the first ten and returns to the latest movements",
      JSON.stringify(attempts) === JSON.stringify(["2", "1"]));

    const secondPage = url => isHistoryPage(url, "2");
    const mixedDirectionFixture = async route => {
      const response = await route.fetch();
      assert.ok(response.ok());
      const payload = await response.json();
      assert.equal(payload.message.movements.length, 2);
      payload.message.movements[0].quantity = "-2.5";
      payload.message.movements[1].quantity = "0";
      await route.fulfill({ response, json: payload });
    };
    await page.route(secondPage, mixedDirectionFixture);
    try {
      await next.click();
      const rows = history.locator('[data-test="movement"]');
      await rows.first().getByText("-2.5", { exact: true }).waitFor();
      check("Stock movement rows distinguish outgoing from zero and identify their warehouse and shelf",
        await rows.nth(1).getByText("0", { exact: true }).isVisible() &&
        (await rows.first().getByText("North Receiving · A-01", { exact: true }).count()) === 1 &&
        !(await rows.first().innerText()).includes("+-"));
      const movementReads = [];
      const record = request => {
        const url = new URL(request.url());
        const endpoint = url.pathname.split(".").at(-1);
        if (["list_movements", "list_balances", "list_locations", "list_products"].includes(endpoint)) {
          movementReads.push([request.method(), endpoint, url.searchParams.get("page")]);
        }
      };
      const hash = new URL(page.url()).hash;
      page.on("request", record);
      try {
        const latest = history.getByRole("button", { name: "Refresh latest movements", exact: true });
        await Promise.all([
          page.waitForResponse(response => isHistoryPage(new URL(response.url()), "1") && response.ok()),
          latest.evaluate(button => { button.click(); button.click(); }),
        ]);
        await rows.first().getByText("+12", { exact: true }).waitFor();
        check("reloading the latest movement page from older history makes one read and leaves Stock filters unchanged",
          JSON.stringify(movementReads) === JSON.stringify([["GET", "list_movements", "1"]]) &&
          new URL(page.url()).hash === hash &&
          await history.getByRole("heading", { name: "Stock movement history" }).isVisible());
      } finally {
        page.off("request", record);
      }
    } finally {
      await page.unroute(secondPage, mixedDirectionFixture);
    }
  } finally {
    page.off("request", watch);
    await page.context().close();
  }
}

// Drill down from a balance to just that SKU's ledger without changing the balances.
{
  await scenario({ reset: true, user: "admin" });
  const prefix = "a0000000-0000-4000-";
  const company = prefix + "8000-000000000001";
  const api = mockBase + "/api/method/smartstock.api.v1.";
  const post = async (endpoint, body) => {
    const response = await fetch(api + endpoint, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ company_id: company, ...body }),
    });
    assert.equal(response.ok, true, `could not seed ${endpoint}: HTTP ${response.status}`);
    return (await response.json()).message;
  };
  const other = await post("create_product", { sku: "DISK-LEDGER", name: "Synthetic ledger disk", unit_code: "pcs" });
  const ram = prefix + "8002-000000000001";
  await scenario({ user: "single" });
  for (const [i, product_id] of [ram, other.product_id].entries()) {
    await post("post_receipt", {
      product_id, warehouse_id: prefix + "8001-000000000001", location_id: prefix + "8003-000000000001",
      quantity: "1", expected_unit_code: "pcs", operation_ref: `00000000-0000-4000-8000-${String(i + 1).padStart(12, "0")}`,
    });
  }
  // Open Stock directly so tests observe only its scoped reads, not Receiving startup.
  const ctx = await browser.newContext({ viewport: { width: 900, height: 1100 }, locale: "en" });
  const page = await ctx.newPage();
  await page.goto(`${BASE}#/${company}/stock`);
  await page.locator('main[data-view="stock"] [data-test="stock-filter"]').waitFor();
  await page.locator('[data-test="stock-updating"]').waitFor({ state: "hidden" });
  await page.locator('[data-test="balance"]').getByText("RAM-001", { exact: true }).waitFor();
  await page.locator('[data-test="balance"]').getByText("DISK-LEDGER", { exact: true }).waitFor();
  const history = page.locator('[data-test="movement-history"]');
  const rows = history.locator('[data-test="movement"]');
  await rows.getByText("DISK-LEDGER", { exact: true }).waitFor();
  await rows.getByText("RAM-001", { exact: true }).waitFor();
  const query = (url, id) => url.pathname.endsWith(".list_movements") && url.searchParams.get("company_id") === company
    && url.searchParams.get("page") === "1" && url.searchParams.get("product_id") === id;
  const currentRoute = new URL(page.url()).hash;
  const reads = [];
  const capture = request => {
    const endpoint = new URL(request.url()).pathname.split(".").at(-1);
    if (["list_movements", "list_balances", "list_locations", "list_products"].includes(endpoint)) reads.push(endpoint);
  };
  page.on("request", capture);
  try {
    const [selected] = await Promise.all([
      page.waitForResponse(response => response.ok() && query(new URL(response.url()), ram)),
      page.getByRole("button", { name: "View movements for RAM-001", exact: true }).click(),
    ]);
    assert.deepEqual((await selected.json()).message.movements.map(row => row.product_id), [ram]);
    await rows.getByText("RAM-001", { exact: true }).waitFor();
    assert.equal(await rows.getByText("DISK-LEDGER", { exact: true }).count(), 0);
    assert.equal(await history.locator('[data-test="movement-product-filter"]').getByText("RAM-001", { exact: true }).count(), 1);
    await Promise.all([
      page.waitForResponse(response => response.ok() && query(new URL(response.url()), null)),
      history.getByRole("button", { name: "All products", exact: true }).click(),
    ]);
    await rows.getByText("DISK-LEDGER", { exact: true }).waitFor();
    assert.deepEqual(reads, ["list_movements", "list_movements"], "Unexpected Stock reads during drill-down and clear");
    assert.equal(new URL(page.url()).hash, currentRoute, "Drilling down changed the Stock route");
    assert.equal(await page.locator('[data-test="balance"]').count(), 2, "Drilling down changed the balance list");
    check("stock balance drills down to a SKU, then clears back to all movements without reading balances", true);

    let unblock;
    const gate = new Promise(resolve => { unblock = resolve; });
    const previous = url => query(url, ram);
    const hold = async route => { await gate; await route.continue(); };
    await page.route(previous, hold);
    try {
      const pending = page.waitForRequest(request => previous(new URL(request.url())));
      await page.getByRole("button", { name: "View movements for RAM-001", exact: true }).click();
      await pending;
      await Promise.all([
        page.waitForResponse(response => response.ok() && query(new URL(response.url()), other.product_id)),
        page.getByRole("button", { name: "View movements for DISK-LEDGER", exact: true }).click(),
      ]);
      await rows.getByText("DISK-LEDGER", { exact: true }).waitFor();
      const oldReply = page.waitForResponse(response => response.ok() && previous(new URL(response.url())));
      unblock();
      await (await oldReply).finished();
      await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
      const sku = history.locator('[data-test="movement-product-filter"]');
      check("a slower old SKU history cannot replace the product selected more recently",
        await sku.getByText("DISK-LEDGER", { exact: true }).isVisible() &&
        await rows.getByText("DISK-LEDGER", { exact: true }).isVisible() &&
        await rows.getByText("RAM-001", { exact: true }).count() === 0);
    } finally {
      unblock();
      await page.unroute(previous, hold);
    }

    // A malformed upstream response cannot be shown as this product's history.
    await page.route(previous, async route => {
      const response = await route.fetch();
      assert.ok(response.ok());
      const payload = await response.json();
      assert.equal(payload.message.movements.length, 1);
      payload.message.movements[0].product_id = other.product_id;
      payload.message.movements[0].sku = "DISK-LEDGER";
      await route.fulfill({ response, json: payload });
    }, { times: 1 });
    await page.getByRole("button", { name: "View movements for RAM-001", exact: true }).click();
    const retry = history.locator('[data-test="movement-retry"]');
    await retry.waitFor();
    assert.equal(await history.locator('[data-test="movement"]:visible').count(), 0);
    await Promise.all([
      page.waitForResponse(response => response.ok() && previous(new URL(response.url()))),
      retry.click(),
    ]);
    await rows.getByText("RAM-001", { exact: true }).waitFor();
    check("a mismatched SKU response is hidden and Retry requests the same selected product",
      !(await rows.getByText("DISK-LEDGER", { exact: true }).count()) &&
      await history.locator('[data-test="movement-product-filter"]').getByText("RAM-001", { exact: true }).isVisible());
  } finally {
    page.off("request", capture);
    await page.context().close();
  }
}

await browser.close();
const failed = results.filter(([, ok]) => !ok);
console.log(`${results.length - failed.length}/${results.length} checks passed`);
process.exit(failed.length ? 1 : 0);
