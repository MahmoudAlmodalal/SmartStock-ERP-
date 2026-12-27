// Browser smoke against the REAL backend: a live fixture site behind the HTTPS gateway.
// Not a mock. Run inside the erpnext-smoke CI job after runtime/verify-receiving.
// Env: SITE (fixture-ci-a.smartstock.localhost), PORT (gateway port), SMOKE_USER, PASSWORD_FILE,
//      CHROME, SHOTS (SMOKE_USER optional). Synthetic fixture data only; the receipt posts to a disposable site.
import { chromium } from "playwright-core";
import { promises as dns } from "node:dns";
import { readFileSync } from "node:fs";
import { randomUUID } from "node:crypto";
import { execSync as runCommand, execFileSync } from "node:child_process";
import assert from "node:assert/strict";
import { runBlindCountSmoke, runBlindRecountHandoff, runBlindReviewSmoke } from "./blind-count-real.mjs";
import { countReply, fixturePostReply, isFixturePost, fixtureReceivingSupervisor, checkSupervisorReceiptHandoff } from "./count-recovery.mjs";

import { verifySupplierApprovalReadback } from "./supplier-approval-readback.mjs";

const SITE = process.env.SITE ?? "fixture-ci-a.smartstock.localhost";
const PORT = process.env.PORT;
assert.match(SITE, /^fixture-[a-z0-9][a-z0-9-]{0,39}-a\.smartstock\.localhost$/);
assert.match(PORT ?? "", /^\d{1,5}$/);
// route.fetch runs in Node, outside Chromium's host resolver. Pin just the
// disposable tenant to the same loopback gateway without changing /etc/hosts.
const lookup = dns.lookup;
dns.lookup = (host, ...args) => lookup(host === SITE ? "127.0.0.1" : host, ...args);
const USER = process.env.SMOKE_USER ?? "both-receiver@smartstock.example.com";
const PASSWORD = readFileSync(process.env.PASSWORD_FILE, "utf8").trim();
const SHOTS = process.env.SHOTS ?? "/tmp";
const BASE = `https://${SITE}:${PORT}`;

const browser = await chromium.launch({
  executablePath: process.env.CHROME ?? "/usr/bin/google-chrome",
  args: ["--no-sandbox", "--ignore-certificate-errors", `--host-resolver-rules=MAP ${SITE} 127.0.0.1`],
});
const execSync = (command, options = {}) => runCommand(command, { timeout: 90000, killSignal: "SIGKILL", ...options });
function setAccountingMode(mode) {
  execSync(`../runtime/compose exec -T backend bench --site ${SITE} execute smartstock.test_invoice.set_fixture_accounting_mode --kwargs '${JSON.stringify({ mode })}'`, { stdio: "pipe", timeout: 60000 });
}
async function smokeContext(options) {
  const context = await browser.newContext(options);
  context.setDefaultTimeout(30000);
  context.setDefaultNavigationTimeout(45000);
  return context;
}
const results = [];
const check = (name, ok) => { results.push([name, ok]); console.log(ok ? "PASS" : "FAIL", name); };

async function receivablesRehearsalHttp(page, companyId) {
  const search = new URLSearchParams({
    company_id: companyId, customer_id: randomUUID(), as_of: "2026-12-01",
  });
  return page.evaluate(async query => {
    const response = await fetch(`/api/method/smartstock.api.v1.customer_receivables_rehearsal?${query}`, {
      headers: { Accept: "application/json" }, cache: "no-store",
    });
    const data = await response.json();
    return { status: response.status, cache: response.headers.get("cache-control") ?? "",
      code: data.error?.code, hasProjection: Boolean(data.message) };
  }, search.toString());
}


const context = await smokeContext({ ignoreHTTPSErrors: true, viewport: { width: 900, height: 1100 } });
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
await page.click('[data-test="nav-receiving"]');
await page.waitForFunction(() => document.querySelectorAll('[data-test="product"] option').length >= 2, null, { timeout: 15000 }).catch(() => {});
const optionCount = await page.locator('[data-test="product"] option').count();
check("real products are listed", optionCount >= 2);

{
  const product = page.locator('[data-test="product"]');
  const fixtureRam = "a0000000-0000-4000-8002-000000000001";
  const barcode = "000918273645";
  const search = page.locator('[data-test="receiving-sku-search"]');
  await product.locator(`option[value="${fixtureRam}"]`).waitFor({ state: "attached" });
  await product.selectOption("");
  assert.equal(await product.inputValue(), "");
  await page.fill('[data-test="quantity"]', "7");
  let posts = 0;
  const record = request => {
    const url = new URL(request.url());
    if (url.origin === BASE && url.pathname.endsWith(".post_receipt") && request.method() === "POST") posts++;
  };
  page.on("request", record);
  try {
    const searched = page.waitForResponse(response => {
      const url = new URL(response.url());
      return url.origin === BASE && url.pathname.endsWith(".list_products") &&
        url.searchParams.get("search") === barcode && url.searchParams.get("active") === "1" && response.ok();
    });
    await search.fill(barcode);
    await search.press("Enter");
    const { message } = await (await searched).json();
    assert.ok(message.products.some(row => row.product_id === fixtureRam && row.barcode === barcode));
    await page.waitForFunction(expected => document.querySelector('[data-test="product"]')?.value === expected, fixtureRam);
    check("real: scanning with leading zeroes selects the received SKU without carrying quantity or posting",
      await page.locator('[data-test="quantity"]').inputValue() === "" && posts === 0);
    await page.fill('[data-test="quantity"]', "3");
    await search.fill("009999999999");
    await search.press("Enter");
    await page.locator('[data-test="receiving-barcode-unmatched"]').waitFor();
    check("real: an unmatched scan clears the previous receiving SKU and quantity without posting",
      await product.inputValue() === "" && await page.locator('[data-test="quantity"]').inputValue() === "" && posts === 0);
  } finally {
    page.off("request", record);
    await search.fill("");
  }
}

// A temporary balance failure must not discard authorized receiving options from the real catalog.
{
  const receiver = await context.newPage();
  const company = "a0000000-0000-4000-8000-000000000001";
  const sku = "a0000000-0000-4000-8002-000000000001";
  const balancesRead = url => url.origin === BASE && url.pathname.endsWith(".list_balances") &&
    url.searchParams.get("company_id") === company && url.searchParams.get("page") === "1" &&
    !url.searchParams.has("search");
  let reads = 0, writes = 0;
  await receiver.route(balancesRead, route => {
    assert.equal(route.request().method(), "GET");
    if (++reads !== 1) return route.continue();
    return route.fulfill({ status: 503, json: { error: { code: "server", message: "Temporary fixture balance read failure" } } });
  });
  receiver.on("request", req => { if (isFixturePost(req, "post_receipt")) writes++; });
  try {
    await receiver.goto(`${BASE}/smartstock/#/${company}/receiving`);
    const retry = receiver.locator('[data-test="stock-read-retry"]');
    await retry.waitFor();
    const product = receiver.locator('[data-test="product"]');
    await product.locator(`option[value="${sku}"]`).waitFor({ state: "attached" });
    await product.selectOption(sku);
    await receiver.fill('[data-test="shelf-search"]', "A-01");
    const shelf = receiver.locator('input[name="shelf"][value="a0000000-0000-4000-8003-000000000001"]');
    await shelf.check();
    await receiver.fill('[data-test="quantity"]', "2");
    const review = receiver.locator('[data-test="review"]');
    assert.equal(await review.isEnabled(), true);
    assert.equal(await receiver.locator('[data-test="balance"]').count(), 0);
    const notice = receiver.locator('[data-test="receiving-balance-error"]');
    check("real: a receiving balance outage is shown by the balances rather than the receipt form",
      await notice.getAttribute("role") === "alert" && await notice.locator('[data-test="stock-read-retry"]').isVisible() &&
      (await notice.innerText()).includes("Your receipt entries are unchanged."));
    const retryReads = [];
    const record = request => {
      const name = new URL(request.url()).pathname.split(".").at(-1);
      if (["list_balances", "list_products", "list_locations", "list_movements"].includes(name)) {
        retryReads.push([request.method(), name]);
      }
    };
    receiver.on("request", record);
    try {
      await Promise.all([
        receiver.waitForResponse(reply => balancesRead(new URL(reply.url())) && reply.ok()),
        retry.click(),
      ]);
      await receiver.locator('[data-test="stock-updating"]').waitFor({ state: "detached" });
    } finally {
      receiver.off("request", record);
    }
    check("real: Receiving retries only stock balances, not verified products, shelves or movements",
      JSON.stringify(retryReads) === JSON.stringify([["GET", "list_balances"]]));

    check("real: a temporary stock read failure keeps verified receiving choices and the unsent draft",
      reads === 2 && writes === 0 && await product.inputValue() === sku && await shelf.isChecked() &&
      await receiver.locator('[data-test="quantity"]').inputValue() === "2" && await review.isEnabled());
  } finally {
    await receiver.close();
  }
}

// Search in a shared receiving draft even when its initial ERPNext catalog page omits the SKU.
{
  const colleagueTab = await context.newPage();
  const sku = "a0000000-0000-4000-8002-000000000001";
  const company = "a0000000-0000-4000-8000-000000000001";
  const initial = url => url.origin === BASE && url.pathname.endsWith(".list_products") && !url.searchParams.has("search");
  await colleagueTab.route(initial, async route => {
    const response = await route.fetch();
    const payload = await response.json();
    await route.fulfill({ response, json: { ...payload, message: {
      ...payload.message, products: payload.message.products.filter(product => product.product_id !== sku),
    } } });
  });
  let writes = 0;
  colleagueTab.on("request", request => {
    const url = new URL(request.url());
    if (request.method() === "POST" && url.origin === BASE && url.pathname.endsWith(".change_delivery_line")) writes++;
  });
  try {
    await colleagueTab.goto(`${BASE}/smartstock/#/${company}/receiving`);
    const shared = colleagueTab.locator(".delivery");
    await shared.locator("summary").click();
    await shared.locator('[data-test="delivery-shelf"]').selectOption("a0000000-0000-4000-8003-000000000001");
    await shared.locator("button").first().click();
    const product = shared.locator('[data-test="delivery-product"]');
    await product.waitFor();
    const option = product.locator(`option[value="${sku}"]`);
    assert.equal(await option.count(), 0);
    await shared.locator('[data-test="shared-delivery-sku-search"]').fill("RAM-001");
    await option.waitFor({ state: "attached" });
    await product.selectOption(sku);
    await shared.locator('[data-test="shared-delivery-sku-search"]').fill("");
    check("real: shared receiving finds an off-page SKU and retains it without writing a draft",
      await product.inputValue() === sku && await shared.locator('[data-test="delivery-save"]').isEnabled() && writes === 0);
  } finally {
    await colleagueTab.close();
  }
}

// Hide just this fixture SKU from the initial list; the searched result still comes from ERPNext.
const initialReceivingList = url => url.pathname.endsWith(".list_products") && !url.searchParams.has("search");
await page.route(initialReceivingList, async route => {
  const response = await route.fetch();
  const payload = await response.json();
  const products = payload.message.products.filter(product => product.sku !== "RAM-001");
  await route.fulfill({ response, json: { ...payload, message: { ...payload.message, products } } });
});
try {
  await page.reload();
  const picker = page.locator('[data-test="product"]');
  await picker.waitFor();
  assert.ok(!(await picker.locator("option").allTextContents()).some(label => label.includes("RAM-001")));
  await page.fill('[data-test="receiving-sku-search"]', "RAM-001");
  const sku = await picker.locator("option").filter({ hasText: /^RAM-001 ·/ }).getAttribute("value");
  assert.ok(sku);
  await picker.selectOption(sku);
  await page.fill('[data-test="receiving-sku-search"]', "");
  check("real: receiving finds a SKU omitted from the first list and retains its unit",
    (await picker.inputValue()) === sku && (await page.locator('[data-test="unit"]').innerText()) === "pcs");
} finally {
  await page.unroute(initialReceivingList);
}
// Post qty 3 on the first A-01 shelf, retaining the selected SKU from the search.
await page.fill('[data-test="shelf-search"]', "A-01");
const shelfCount = await page.getByRole("radio").count();
check("a real shelf matches the search", shelfCount >= 1);
const selectedShelf = page.getByRole("radio").first();
await selectedShelf.check();
const receiptScope = {
  company_id: new URL(page.url()).hash.split("/")[1],
  product_id: await page.inputValue('[data-test="product"]'),
  location_id: await selectedShelf.inputValue(),
};
const readShelf = () => page.evaluate(async scope => {
  const params = new URLSearchParams({ ...scope, page_size: "100" });
  const read = async method => {
    const response = await fetch("/api/method/smartstock.api.v1." + method + "?" + params, { credentials: "same-origin" });
    if (!response.ok) throw new Error("Fixture shelf check failed: HTTP " + response.status);
    return (await response.json()).message;
  };
  const [balances, ledger] = await Promise.all([read("list_balances"), read("list_movements")]);
  return { quantity: Number(balances.balances[0]?.total_quantity ?? 0), movements: ledger.movements, total: ledger.total };
}, receiptScope);
const beforeReceipt = await readShelf();
// An already-open review cannot replace an operation saved by the other fixture tab.
{
  const stale = await context.newPage();
  let writes = 0;
  stale.on("request", request => { if (isFixturePost(request, "post_receipt")) writes++; });
  let storageKey;
  try {
    await stale.goto(page.url());
    const picker = stale.locator('[data-test="product"]');
    await picker.waitFor();
    await stale.fill('[data-test="receiving-sku-search"]', "RAM-001");
    const wanted = picker.locator(`option[value="${receiptScope.product_id}"]`);
    await wanted.waitFor({ state: "attached" });
    await picker.selectOption(receiptScope.product_id);
    await stale.fill('[data-test="shelf-search"]', "A-01");
    await stale.locator(`input[type="radio"][value="${receiptScope.location_id}"]`).check();
    await stale.fill('[data-test="quantity"]', "5");
    await stale.click('[data-test="review"]');
    const simulated = {
      ...receiptScope, warehouse_id: "a0000000-0000-4000-8001-000000000001", quantity: "3",
      operation_ref: randomUUID(), expected_unit_code: "pcs",
    };
    storageKey = await page.evaluate(({ request, user }) => {
      const key = `smartstock:pending-receipt:${location.origin}:${request.company_id}:${user}`;
      if (localStorage.getItem(key) !== null) throw new Error("Expected an unused receiving fixture slot");
      localStorage.setItem(key, JSON.stringify(request));
      return key;
    }, { request: simulated, user: USER });
    await stale.click('[data-test="confirm"]');
    const pending = stale.locator('[data-test="pending"]');
    await pending.locator('[data-test="pending-check-notice"]').waitFor();
    const unchanged = await readShelf();
    check("real: an already-open receipt review adopts another tab's reference without a stock write",
      await pending.locator('[data-test="pending-operation-reference"]').innerText() === simulated.operation_ref &&
      await stale.locator('[data-test="confirm"]').count() === 0 && writes === 0 &&
      unchanged.total === beforeReceipt.total && unchanged.quantity === beforeReceipt.quantity);
  } finally {
    if (storageKey) await page.evaluate(key => localStorage.removeItem(key), storageKey);
    await stale.close();
  }
}

// Leave a second tab open on warehouse balances while the existing fixture receipt posts.
const warehouseObserver = await context.newPage();
const warehouseSearch = '[data-test="warehouse-search"]';
const observedTotal = warehouseObserver.locator('[data-test="warehouse-total-on-hand"]');
const watchedQuery = url => url.origin === BASE && url.pathname.endsWith(".list_shelf_contents")
  && url.searchParams.get("company_id") === receiptScope.company_id
  && url.searchParams.get("search") === "A-01";
await warehouseObserver.goto(`${BASE}/smartstock/#/${receiptScope.company_id}/warehouse?q=A-01`);
await observedTotal.waitFor();
assert.equal(await warehouseObserver.locator(warehouseSearch).inputValue(), "A-01");
await warehouseObserver.locator('[data-test="warehouse-shelf-code"]').filter({ hasText: "A-01" }).first().waitFor();
const warehouseBeforeReceipt = Number(await observedTotal.innerText());
assert.ok(Number.isFinite(warehouseBeforeReceipt));
await page.fill('[data-test="quantity"]', "٣٫٥");
await page.click('[data-test="review"]');
assert.equal(await page.locator('[data-test="confirm"]').count(), 0);
await page.fill('[data-test="quantity"]', "٣");
await page.click('[data-test="review"]');
const sent = await fixturePostReply(page, "post_receipt", () => page.click('[data-test="confirm"]'), { replaceReplyStatus: 503 });
check("real: direct receipt posts the reviewed Arabic-keypad quantity as three whole units", sent.body.quantity === "3");
await page.locator('[data-test="error"]').waitFor();
check("real: a direct receipt after a temporary server error keeps the original movement and blocks a fresh receipt",
  !!sent.data.movement_id && await page.locator('[data-test="review"]').isDisabled());
await page.reload();
await page.locator('[data-test="pending"]').waitFor();
check("real: the new receipt stays blocked after reloading an unresolved reference",
  await page.locator('[data-test="review"]').isDisabled());

// Prove the normal ERPNext-facing operator screen fails closed when its local slot is unreadable.
{
  const recovery = await context.newPage();
  let writes = 0;
  recovery.on("request", request => { if (isFixturePost(request, "post_receipt")) writes++; });
  let saved;
  try {
    await recovery.goto(page.url());
    const pending = recovery.locator('[data-test="pending"]');
    await pending.locator('[data-test="pending-operation-reference"]').waitFor();
    saved = await recovery.evaluate(expected => {
      const key = Object.keys(localStorage).find(key => key.startsWith("smartstock:pending-receipt:"));
      const raw = key && localStorage.getItem(key);
      if (!raw || JSON.parse(raw)?.operation_ref !== expected) throw new Error("Missing the original pending fixture reference");
      localStorage.setItem(key, "{damaged synthetic fixture");
      return { key, raw };
    }, sent.body.operation_ref);
    await recovery.reload();
    const blocked = recovery.locator('[data-test="pending-slot-blocked"]');
    await blocked.waitFor();
    check("real: an unreadable local receipt reference blocks new receiving without a stock write",
      await recovery.locator('[data-test="review"]').isDisabled() &&
      await recovery.locator('[data-test="confirm"]').count() === 0 && writes === 0);
    await recovery.evaluate(({ key, raw }) => localStorage.setItem(key, raw), saved);
    await blocked.locator('[data-test="pending-slot-recheck"]').click();
    const reference = pending.locator('[data-test="pending-operation-reference"]');
    await reference.waitFor();
    check("real: recovering the readable slot restores the same pending receipt without posting",
      await reference.innerText() === sent.body.operation_ref && await blocked.count() === 0 &&
      await recovery.locator('[data-test="review"]').isDisabled() && writes === 0);
  } finally {
    if (saved) await page.evaluate(({ key, raw }) => localStorage.setItem(key, raw), saved);
    await recovery.close();
  }
}
{
  let writes = 0;
  const tally = request => { if (isFixturePost(request, "post_receipt")) writes++; };
  page.on("request", tally);
  try {
    await page.locator('[data-test="receipt-check-result"]').click();
    const result = page.locator('[data-test="receipt-result-status"]');
    await result.getByText(new RegExp(sent.data.movement_id)).waitFor();
    check("real: confirmed receipt offers read-back without a retry or discard action",
      writes === 0 && await page.locator('[data-test="pending"]').isVisible() &&
      await page.locator('[data-test="view-recorded-receipt"]').isEnabled() &&
      await page.locator('[data-test="retry-pending"],[data-test="discard-pending-receipt"],[data-test="receipt-check-result"]').count() === 0);
  } finally {
    page.off("request", tally);
  }
}

// A stale tab must not post an older pending request over a newer saved receipt.
{
  const stale = await context.newPage();
  let writes = 0;
  stale.on("request", request => { if (isFixturePost(request, "post_receipt")) writes++; });
  let snapshot;
  try {
    await stale.goto(page.url());
    const pending = stale.locator('[data-test="pending"]');
    await pending.locator('[data-test="pending-receipt-sku"]').waitFor();
    snapshot = await page.evaluate(expected => {
      const key = Object.keys(localStorage).find(key => key.startsWith("smartstock:pending-receipt:"));
      const original = key && localStorage.getItem(key);
      const previous = original && JSON.parse(original);
      if (previous?.operation_ref !== expected) throw new Error("Expected the original fixture receipt");
      const next = { ...previous, operation_ref: crypto.randomUUID(), quantity: "4" };
      localStorage.setItem(key, JSON.stringify(next));
      return { key, original, next: next.operation_ref };
    }, sent.body.operation_ref);
    await pending.locator('[data-test="receipt-check-result"]').click();
    await pending.locator('[data-test="pending-check-notice"]').waitFor();
    check("real: a status check from a stale tab adopts the newer local reference without a stock write",
      await pending.locator('[data-test="pending-operation-reference"]').innerText() === snapshot.next &&
      await stale.locator('[data-test="review"]').isDisabled() && writes === 0);
    await pending.locator('[data-test="receipt-check-result"]').click();
    await pending.locator('[data-test="pending-operations-handoff"]').waitFor();
    check("real: unconfirmed receipt remains held for Operations with no action to resend or discard",
      await pending.locator('[data-test="pending-operation-reference"]').innerText() === snapshot.next &&
      await pending.locator('[data-test="retry-pending"],[data-test="discard-pending-receipt"],[data-test="view-recorded-receipt"]').count() === 0 &&
      await stale.locator('[data-test="review"]').isDisabled() && writes === 0);
    const beforeCopy = await readShelf();
    const handoff = pending.locator('[data-test="pending-operations-handoff"]');
    await stale.evaluate(() => {
      Object.defineProperty(navigator, "clipboard", {
        configurable: true,
        value: { writeText: () => Promise.reject(new DOMException("Fixture denied copy", "NotAllowedError")) },
      });
    });
    const fallback = handoff.locator('[data-test="pending-handoff-text"]');
    assert.equal(await fallback.count(), 0);
    await handoff.locator('[data-test="copy-operations-handoff"]').click();
    await fallback.waitFor();
    const lines = (await fallback.innerText()).split("\n");
    const afterCopy = await readShelf();
    check("real: manual handoff preserves the current unresolved reference, exact shelf and unchanged ledger",
      lines.includes("Pending operation reference: " + snapshot.next) &&
      !lines.some(line => line.includes(sent.body.operation_ref)) &&
      lines.includes("SKU: RAM-001") &&
      lines.includes("Quantity: 4 " + sent.body.expected_unit_code) &&
      lines.some(line => /^Shelf: .+ \/ A-01$/.test(line)) &&
      writes === 0 && afterCopy.total === beforeCopy.total && afterCopy.quantity === beforeCopy.quantity &&
      await stale.locator('[data-test="review"]').isDisabled());
  } finally {
    if (snapshot) await page.evaluate(({ key, original }) => localStorage.setItem(key, original), snapshot);
    await stale.close();
  }
}

// Verify that the read-only recovery works independently of the original tab's retry.
{
  const viewer = await context.newPage();
  let writes = 0;
  viewer.on("request", request => { if (isFixturePost(request, "post_receipt")) writes++; });
  try {
    await viewer.goto(page.url());
    const pending = viewer.locator('[data-test="pending"]');
    const savedSku = await pending.locator('[data-test="pending-receipt-sku"]').innerText();
    await pending.locator('[data-test="receipt-check-result"]').click();
    await pending.locator('[data-test="view-recorded-receipt"]').click();
    const receipt = viewer.locator('[data-test="done"]');
    await receipt.locator('[data-test="receipt-read-only"]').waitFor();
    assert.ok((await receipt.innerText()).includes(sent.data.movement_id));
    check("real: pending receipt and read-only result show the original reviewed SKU without reposting",
      savedSku === "RAM-001" && await receipt.locator('[data-test="receipt-result-sku"]').innerText() === savedSku &&
      writes === 0);
    const postedAt = receipt.locator('[data-test="receipt-posting-time"]');
    check("real: recorded receipt shows the same ERPNext submission timestamp, without replaying",
      await postedAt.getAttribute("datetime") === sent.data.posted_at &&
      (await receipt.innerText()).includes("Posted (UTC)") && writes === 0);
    await viewer.reload();
    await viewer.locator('[data-test="review"]').waitFor();
    const recoveryShelf = await readShelf();
    check("real: opening a recorded receipt releases the pending reference without sending a stock write",
      await pending.count() === 0 && writes === 0 &&
      recoveryShelf.quantity === beforeReceipt.quantity + 3 &&
      recoveryShelf.movements.filter(row => row.operation_ref === sent.body.operation_ref).length === 1);
  } finally {
    await viewer.close();
  }
}
// Native/API fixtures still verify identical replay. The operator reads back instead.
{
  let writes = 0;
  const tally = request => { if (isFixturePost(request, "post_receipt")) writes++; };
  page.on("request", tally);
  try {
    await page.locator('[data-test="view-recorded-receipt"]').click();
    await page.locator('[data-test="receipt-read-only"]').waitFor();
    const done = await page.locator('[data-test="done"]').innerText();
    check("real: operator recovers the original ERPNext reference without replaying",
      !/MOCK/.test(done) && done.includes(sent.data.movement_id) && writes === 0);
  } finally {
    page.off("request", tally);
  }
}
const afterReceipt = await readShelf();
const posted = afterReceipt.movements.filter(row => row.operation_ref === sent.body.operation_ref);
check("real: read-back leaves exactly one ERPNext movement and three added units",
  afterReceipt.quantity === beforeReceipt.quantity + 3 && afterReceipt.total === beforeReceipt.total + 1 &&
  posted.length === 1 && posted[0].movement_id === sent.data.movement_id && posted[0].quantity === "3");
await shot("real-receipt-done");

// Use the already assigned receiver's account. An Administrator without
// warehouse assignments is not a substitute for a warehouse movement reader.
{
  const movementDashboard = await context.newPage();
  try {
    const dashboardRead = movementDashboard.waitForResponse(response => {
      const url = new URL(response.url());
      return response.ok() && response.request().method() === "GET" && url.pathname.endsWith(".list_movements")
        && url.searchParams.get("company_id") === receiptScope.company_id && !url.searchParams.has("product_id");
    }, { timeout: 30000 });
    await movementDashboard.goto(`${BASE}/smartstock/#/${receiptScope.company_id}/home`);
    const movements = (await (await dashboardRead).json()).message.movements.slice(0, 5);
    const index = movements.findIndex(row => row.movement_id === sent.data.movement_id);
    assert.notEqual(index, -1, "The assigned receiver must see the newly posted fixture receipt.");
    const nativeMovement = movements[index];
    assert.ok(nativeMovement.sku && nativeMovement.warehouse_name && nativeMovement.location_code && nativeMovement.unit);
    const dashboard = movementDashboard.locator('[data-test="dashboard"]');
    const overview = dashboard.locator('[data-test="dashboard-overview"]');
    await overview.waitFor();
    if ((await overview.getAttribute("aria-pressed")) !== "true") await overview.click();
    const display = dashboard.locator('[data-test="dashboard-movement"]').nth(index);
    await display.getByText(nativeMovement.sku, { exact: true }).waitFor({ timeout: 15000 });
    const text = await display.innerText();
    const locale = await movementDashboard.locator("html").getAttribute("lang");
    const quantity = new Intl.NumberFormat(locale || "en", { signDisplay: "exceptZero", maximumFractionDigits: 8 })
      .format(Number(nativeMovement.quantity));
    check("real: Dashboard recent movement shows the ERPNext SKU, warehouse, shelf and signed quantity",
      text.includes(nativeMovement.warehouse_name) && text.includes(nativeMovement.location_code) &&
      text.includes(quantity + " " + nativeMovement.unit));
    const localDate = nativeMovement.posted_at_site;
    assert.match(localDate, /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$/);
    assert.equal(Date.parse(localDate), Date.parse(nativeMovement.posted_at));
    const renderedTime = display.locator("time");
    check("real: Dashboard stock movement keeps the ERPNext site clock and the original UTC instant",
      (await renderedTime.getAttribute("datetime")) === nativeMovement.posted_at &&
      (await renderedTime.innerText()) === localDate.slice(0, 16).replace("T", " ") + " " + localDate.slice(-6));
    const [shelfRead] = await Promise.all([
      movementDashboard.waitForResponse(response => {
        const url = new URL(response.url());
        return response.ok() && response.request().method() === "GET" && url.pathname.endsWith(".list_shelf_contents")
          && url.searchParams.get("company_id") === receiptScope.company_id
          && url.searchParams.get("warehouse_id") === nativeMovement.warehouse_id
          && url.searchParams.get("location_id") === nativeMovement.location_id;
      }, { timeout: 15000 }),
      display.locator('[data-test="dashboard-movement-shelf"]').click(),
    ]);
    const openedShelf = (await shelfRead.json()).message;
    assert.deepEqual(openedShelf.shelves.map(row => [row.warehouse_id, row.location_id]),
      [[nativeMovement.warehouse_id, nativeMovement.location_id]]);
    const shelfCards = movementDashboard.locator('[data-test="warehouse-shelf"]');
    const shelfCode = shelfCards.locator('[data-test="warehouse-shelf-code"]');
    await shelfCode.waitFor();
    assert.equal(await shelfCode.innerText(), nativeMovement.location_code);
    check("real: Dashboard recent movement opens its exact current-company shelf in ERPNext", (await shelfCards.count()) === 1);

    const valueRead = url => url.pathname.endsWith(".list_movements") &&
      url.searchParams.get("company_id") === receiptScope.company_id && !url.searchParams.has("product_id");
    await movementDashboard.route(valueRead, failed => failed.fulfill({ status: 503, json: {} }), { times: 1 });
    await movementDashboard.click('[data-test="nav-home"]');
    const retryRead = dashboard.locator('[data-test="dashboard-movement-retry"]');
    await retryRead.waitFor({ timeout: 15000 });
    const appReads = [];
    const recordRetry = request => {
      if (new URL(request.url()).pathname.startsWith("/api/method/smartstock.api.")) appReads.push(request);
    };
    movementDashboard.on("request", recordRetry);
    try {
      const [recovered] = await Promise.all([
        movementDashboard.waitForResponse(r => r.ok() && valueRead(new URL(r.url())), { timeout: 15000 }),
        retryRead.click(),
      ]);
      assert((await recovered.json()).message.movements.some(row => row.movement_id === nativeMovement.movement_id));
      await display.getByText(nativeMovement.sku, { exact: true }).waitFor();
      check("real: Dashboard movement retry recovers the native receipt with only one stock movement read",
        appReads.length === 1 && appReads[0].method() === "GET" && valueRead(new URL(appReads[0].url())) &&
        await retryRead.count() === 0);
    } finally {
      movementDashboard.off("request", recordRetry);
    }

    const refresh = dashboard.locator('[data-test="dashboard-movement-refresh"]');
    await refresh.waitFor();
    appReads.length = 0;
    movementDashboard.on("request", recordRetry);
    try {
      const [refreshed] = await Promise.all([
        movementDashboard.waitForResponse(r => r.ok() && valueRead(new URL(r.url())), { timeout: 15000 }),
        refresh.click(),
      ]);
      assert((await refreshed.json()).message.movements.some(row => row.movement_id === nativeMovement.movement_id));
      await display.getByText(nativeMovement.sku, { exact: true }).waitFor();
      check("real: Dashboard manual refresh reads only recent stock movements from ERPNext",
        appReads.length === 1 && appReads[0].method() === "GET" && valueRead(new URL(appReads[0].url())));
    } finally {
      movementDashboard.off("request", recordRetry);
    }
  } finally {
    await movementDashboard.close();
  }
}


// The fixture Owner can read assigned movements in Company A but has no
// warehouse assignment in Company B. Keep A's genuine reply in flight.
{
  const scopedContext = await smokeContext({ ignoreHTTPSErrors: true, viewport: { width: 900, height: 1100 }, locale: "en-US" });
  const ownerDashboard = await scopedContext.newPage();
  const companyA = receiptScope.company_id;
  const companyB = "a0000000-0000-4000-8000-000000000002";
  const movementUrl = company => url => url.pathname.endsWith(".list_movements") &&
    url.searchParams.get("company_id") === company && !url.searchParams.has("product_id");
  let receiptWrites = 0;
  const trackWrites = request => { if (isFixturePost(request, "post_receipt")) receiptWrites++; };
  try {
    assert.match(SITE, /^fixture-[a-z0-9-]+-a\.smartstock\.localhost$/);
    await ownerDashboard.goto(`${BASE}/smartstock/#/${companyA}/warehouse`);
    await ownerDashboard.fill('[data-test="usr"]', "owner@smartstock.example.com");
    await ownerDashboard.fill('[data-test="pwd"]', PASSWORD);
    await ownerDashboard.click('[data-test="signin-submit"]');
    const nav = ownerDashboard.locator('[data-test="nav-home"]');
    await nav.waitFor();
    const financeDenied = await receivablesRehearsalHttp(ownerDashboard, companyA);
    check("real: receivables rehearsal HTTPS denies a signed-in non-Finance user without returning data",
      financeDenied.status === 403 && financeDenied.code === "permission_denied" && !financeDenied.hasProjection
      && /no-store/i.test(financeDenied.cache));
    await ownerDashboard.click('[data-test="nav-warehouse"]');
    await ownerDashboard.locator('[data-test="warehouse-shelf"]').first().waitFor();
    ownerDashboard.on("request", trackWrites);
    await ownerDashboard.evaluate(({ company, receipt }) => {
      const original = window.fetch;
      let release;
      const held = new Promise(resolve => { release = resolve; });
      const state = window.__nativeDashboardMovement = { waiting: false, delivered: false, release };
      window.fetch = async function (input, init) {
        const url = new URL(input instanceof Request ? input.url : input, location.href);
        const response = await original.call(window, input, init);
        if (!state.waiting && url.pathname.endsWith(".list_movements") && url.searchParams.get("company_id") === company) {
          const reply = await response.clone().json();
          state.hasReceipt = response.ok && reply.message.movements.slice(0, 5).some(row => row.movement_id === receipt);
          state.waiting = true;
          await held;
          state.delivered = true;
        }
        return response;
      };
    }, { company: companyA, receipt: sent.data.movement_id });
    await nav.click();
    await ownerDashboard.waitForFunction(() => window.__nativeDashboardMovement?.waiting, null, { timeout: 15000 });
    assert(await ownerDashboard.evaluate(() => window.__nativeDashboardMovement.hasReceipt),
      "The earlier assigned ERPNext response must contain the known fixture receipt.");
    const section = ownerDashboard.locator('[data-test="dashboard-movements"]');
    await section.waitFor({ timeout: 15000 });
    const companies = ownerDashboard.locator('[data-test="company"]');
    const [responseB] = await Promise.all([
      ownerDashboard.waitForResponse(r => r.ok() && movementUrl(companyB)(new URL(r.url())), { timeout: 30000 }),
      companies.selectOption(companyB),
    ]);
    assert.deepEqual((await responseB.json()).message.movements, []);
    const empty = section.getByText("No stock movements yet.", { exact: true });
    await empty.waitFor();
    await ownerDashboard.evaluate(() => window.__nativeDashboardMovement.release());
    await ownerDashboard.waitForFunction(() => window.__nativeDashboardMovement?.delivered, null, { timeout: 15000 });
    await ownerDashboard.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    check("real: a delayed Dashboard movement from an assigned warehouse is not shown in another company",
      (await companies.inputValue()) === companyB && await empty.isVisible() &&
      await section.locator('[data-test="dashboard-movement"]').count() === 0 && receiptWrites === 0);
  } finally {
    await ownerDashboard.evaluate(() => window.__nativeDashboardMovement?.release()).catch(() => {});
    ownerDashboard.off("request", trackWrites);
    await scopedContext.close();
  }
}

try {
  assert.equal(Number(await observedTotal.innerText()), warehouseBeforeReceipt);
  const requests = [];
  const track = request => {
    const url = new URL(request.url());
    if (url.origin === BASE && url.pathname.startsWith("/api/method/smartstock.api.")) {
      requests.push([request.method(), url]);
    }
  };
  warehouseObserver.on("request", track);
  try {
    const [fresh] = await Promise.all([
      warehouseObserver.waitForResponse(response => watchedQuery(new URL(response.url())) && response.ok()),
      warehouseObserver.locator('[data-test="warehouse-refresh-stock"]').click(),
    ]);
    const reply = (await fresh.json()).message;
    assert.equal(reply.page, 1);
    assert.equal(Number(reply.totals.on_hand), warehouseBeforeReceipt + 3);
    await warehouseObserver.waitForFunction(expected =>
      Number(document.querySelector('[data-test="warehouse-total-on-hand"]')?.textContent) === expected,
    warehouseBeforeReceipt + 3);
    assert.equal(await warehouseObserver.locator(warehouseSearch).inputValue(), "A-01");
    assert.equal(requests.length, 1);
    assert.equal(requests[0][0], "GET");
    assert.ok(watchedQuery(requests[0][1]));
    assert.equal(requests[0][1].searchParams.get("page"), "1");
    check("real: warehouse refresh reads the three received units from another tab without resetting the filter or writing stock", true);
  } finally {
    warehouseObserver.off("request", track);
  }
} finally {
  await warehouseObserver.close();
}


await page.reload();
await page.waitForSelector('[data-test="balance"]', { timeout: 30000 });
check("balances render from the real backend", (await page.locator('[data-test="balance"]').count()) >= 1);
const movements = await page.locator('[data-test="movement"]').count();
check("reload shows the real posting history", movements >= 1);
await shot("real-balances-after-reload");

// Let an older successful read arrive while a newer real stock search is pending.
{
  const initialStock = page.waitForResponse(response => {
    const url = new URL(response.url());
    return url.origin === BASE && url.pathname.endsWith(".list_balances") && response.ok() &&
      url.searchParams.get("company_id") === receiptScope.company_id &&
      url.searchParams.get("page") === "1" && !url.searchParams.has("search");
  });
  await page.click('[data-test="nav-stock"]');
  await page.locator('[data-view="stock"]').waitFor();
  await initialStock;
  await page.locator('[data-test="stock-updating"]').waitFor({ state: "hidden" });
  await page.locator('[data-test="balance"]').first().waitFor();
  const isBalanceSearch = term => url => url.origin === BASE && url.pathname.endsWith(".list_balances")
    && url.searchParams.get("company_id") === receiptScope.company_id && url.searchParams.get("search") === term;
  const previous = isBalanceSearch("RAM-001");
  const current = isBalanceSearch("A-01");
  let releasePrevious, releaseCurrent;
  const previousGate = new Promise(resolve => { releasePrevious = resolve; });
  const currentGate = new Promise(resolve => { releaseCurrent = resolve; });
  const holdPrevious = async route => { await previousGate; await route.continue(); };
  const holdCurrent = async route => { await currentGate; await route.continue(); };
  const queryReads = [];
  const capture = request => {
    const url = new URL(request.url());
    const endpoint = url.pathname.split(".").at(-1);
    if (url.origin === BASE && ["list_products", "list_locations", "list_balances", "list_movements"].includes(endpoint)) {
      queryReads.push(endpoint);
    }
  };
  await page.route(previous, holdPrevious);
  await page.route(current, holdCurrent);
  page.on("request", capture);
  try {
    const filter = page.locator('[data-test="stock-filter"]');
    const oldRequest = page.waitForRequest(request => previous(new URL(request.url())));
    await filter.fill("RAM-001");
    await oldRequest;
    const newRequest = page.waitForRequest(request => current(new URL(request.url())));
    await filter.fill("A-01");
    await newRequest;
    const oldResult = page.waitForResponse(response => previous(new URL(response.url())) && response.ok());
    releasePrevious();
    const prior = (await (await oldResult).json()).message;
    assert.ok(prior.balances.length > 0);
    assert.equal(await page.locator('[data-test="balance"]').count(), 0);
    assert.equal(await page.locator('[data-test="stock-updating"]').count(), 1);
    const newResult = page.waitForResponse(response => current(new URL(response.url())) && response.ok());
    releaseCurrent();
    const latest = (await (await newResult).json()).message;
    await page.locator('[data-test="balance"]').first().waitFor();
    assert.equal(await filter.inputValue(), "A-01");
    assert.equal(await page.locator('[data-test="balance"]').count(), latest.balances.length);
    assert.equal(await page.locator('[data-test="stock-updating"]').count(), 0);
    check("real: a superseded stock search never shows its balances while the latest search is loading", true);
    assert.deepEqual(queryReads, ["list_balances", "list_balances"]);
    check("real: stock search reads only balances after the workspace has loaded", true);
  } finally {
    page.off("request", capture);
    releasePrevious();
    releaseCurrent();
    await page.unroute(previous, holdPrevious);
    await page.unroute(current, holdCurrent);
  }
  // Opening an old page after newer stock changes should keep the filter.
  const watchedPages = [];
  const countPages = request => {
    const url = new URL(request.url());
    if (isBalanceSearch("A-01")(url)) watchedPages.push(url.searchParams.get("page"));
  };
  page.on("request", countPages);
  try {
    const returned = page.waitForResponse(response => {
      const url = new URL(response.url());
      return isBalanceSearch("A-01")(url) && url.searchParams.get("page") === "1" && response.ok();
    });
    await page.evaluate(() => { location.hash = location.hash.split("?")[0] + "?q=A-01&page=3"; });
    const finalPage = (await (await returned).json()).message;
    await page.waitForFunction(() => {
      const params = new URLSearchParams(location.hash.split("?")[1]);
      return params.get("q") === "A-01" && !params.has("page");
    });
    assert.deepEqual(watchedPages, ["3", "1"]);
    assert.equal(finalPage.page, 1);
    await page.locator('[data-test="balance"]').first().waitFor();
    assert.equal(await page.locator('[data-test="balance"]').count(), finalPage.balances.length);
    check("real: an unavailable stock page returns to the remaining page of the same search", true);
  } finally {
    page.off("request", countPages);
  }
  const correctedAttempts = [];
  const isSavedSearch = isBalanceSearch("A-01");
  let interruptFirstPage = true;
  const interruptCorrection = route => {
    const number = new URL(route.request().url()).searchParams.get("page");
    correctedAttempts.push(number);
    if (number === "1" && interruptFirstPage) {
      interruptFirstPage = false;
      return route.fulfill({ status: 503, json: { error: { code: "server", message: "Temporary fallback fixture error" } } });
    }
    return route.continue();
  };
  await page.route(isSavedSearch, interruptCorrection);
  try {
    await page.evaluate(() => { location.hash = location.hash.split("?")[0] + "?q=A-01&page=3"; });
    const retry = page.locator('[data-test="stock-read-retry"]');
    await retry.waitFor();
    assert.equal(await page.locator('[data-test="balance"]').count(), 0);
    const params = new URLSearchParams(new URL(page.url()).hash.split("?")[1]);
    assert.equal(params.get("q"), "A-01");
    assert.equal(params.has("page"), false);
    await retry.click();
    await page.locator('[data-test="balance"]').first().waitFor();
    assert.deepEqual(correctedAttempts, ["3", "1", "1"]);
    check("real: Stock retries the corrected page directly after a fallback interruption", true);
  } finally {
    await page.unroute(isSavedSearch, interruptCorrection);
  }

  const refreshRequests = [];
  const trackRefresh = request => {
    if (isBalanceSearch("A-01")(new URL(request.url()))) {
      refreshRequests.push([request.method(), new URL(request.url()).searchParams.get("page")]);
    }
  };
  page.on("request", trackRefresh);
  try {
    const refresh = page.locator('[data-test="stock-refresh"]');
    const currentRoute = new URL(page.url()).hash;
    const [response] = await Promise.all([
      page.waitForResponse(response => isBalanceSearch("A-01")(new URL(response.url())) && response.ok()),
      refresh.evaluate(button => { button.click(); button.click(); }),
    ]);
    const readback = (await response.json()).message;
    await page.locator('[data-test="balance"]').first().waitFor();
    assert.deepEqual(refreshRequests, [["GET", "1"]]);
    assert.equal(new URL(page.url()).hash, currentRoute);
    assert.equal(await page.locator('[data-test="balance"]').count(), readback.balances.length);
    check("real: refreshing Stock keeps its search and page and sends one read despite two clicks", true);
  } finally {
    page.off("request", trackRefresh);
  }

  {
    const latest = page.locator('[data-test="movement-latest"]');
    await latest.waitFor();
    await page.waitForFunction(() => !document.querySelector('[data-test="movement-latest"]')?.disabled);
    const requests = [];
    const track = request => {
      const url = new URL(request.url());
      const endpoint = url.pathname.split(".").at(-1);
      if (url.origin === BASE && ["list_movements", "list_balances", "list_locations", "list_products"].includes(endpoint)) {
        requests.push([request.method(), endpoint, url.searchParams.get("page")]);
      }
    };
    const selectedRoute = new URL(page.url()).hash;
    page.on("request", track);
    try {
      const [response] = await Promise.all([
        page.waitForResponse(response => {
          const url = new URL(response.url());
          return url.origin === BASE && url.pathname.endsWith(".list_movements") &&
            url.searchParams.get("company_id") === receiptScope.company_id &&
            url.searchParams.get("page") === "1" && response.ok();
        }),
        latest.evaluate(button => { button.click(); button.click(); }),
      ]);
      assert.equal((await response.json()).message.page, 1);
      await page.waitForFunction(() => !document.querySelector('[data-test="movement-latest"]')?.disabled);
      assert.deepEqual(requests, [["GET", "list_movements", "1"]]);
      assert.equal(new URL(page.url()).hash, selectedRoute);
      check("real: refreshing latest Stock movements sends one isolated read despite two clicks", true);
    } finally {
      page.off("request", track);
    }
  }

  {
    const productMovements = page.locator('[data-test="stock-product-movements"]').first();
    await productMovements.waitFor();
    const productId = await productMovements.getAttribute("data-product-id");
    assert.ok(productId);
    const history = page.locator('[data-test="movement-history"]');
    const initialHash = new URL(page.url()).hash;
    const matches = (url, product) => url.origin === BASE && url.pathname.endsWith(".list_movements") &&
      url.searchParams.get("company_id") === receiptScope.company_id &&
      url.searchParams.get("page") === "1" && url.searchParams.get("product_id") === product;
    const [response] = await Promise.all([
      page.waitForResponse(response => response.ok() && matches(new URL(response.url()), productId)),
      productMovements.click(),
    ]);
    const filtered = (await response.json()).message.movements;
    assert.ok(filtered.length);
    assert.ok(filtered.every(row => row.product_id === productId));
    await history.locator('[data-test="movement"]:visible').first().waitFor();
    await Promise.all([
      page.waitForResponse(response => response.ok() && matches(new URL(response.url()), null)),
      history.locator('[data-test="clear-movement-product"]').click(),
    ]);
    await history.locator('[data-test="movement"]:visible').first().waitFor();
    assert.equal(await history.locator('[data-test="movement-product-filter"]').count(), 0);
    assert.equal(new URL(page.url()).hash, initialHash);
    check("real: viewing one Stock product filters authorized movements and leaves balance search intact", true);
  }

  const transientSearch = isBalanceSearch("RAM-001");
  const reads = [];
  const record = request => {
    const url = new URL(request.url());
    const endpoint = url.pathname.split(".").at(-1);
    if (url.origin === BASE && ["list_balances", "list_locations", "list_movements", "list_products"].includes(endpoint)) {
      reads.push([request.method(), url.href]);
    }
  };
  let interrupted = false;
  const cutFirst = route => {
    if (interrupted) return route.continue();
    interrupted = true;
    return route.fulfill({ status: 503, json: { error: { code: "server", message: "Temporary fixture read error" } } });
  };
  await page.route(transientSearch, cutFirst);
  page.on("request", record);
  try {
    await page.locator('[data-test="stock-filter"]').fill("RAM-001");
    const retry = page.locator('[data-test="stock-read-retry"]');
    await retry.waitFor();
    assert.equal(await page.locator('[data-test="balance"]').count(), 0);
    const [recovered] = await Promise.all([
      page.waitForResponse(response => transientSearch(new URL(response.url())) && response.ok()),
      retry.click(),
    ]);
    const currentBalances = (await recovered.json()).message;
    await page.locator('[data-test="balance"]').first().waitFor();
    check("real: a Stock retry repeats only the same balance read after an interruption",
      reads.length === 2 && reads[0][0] === "GET" && reads[1][0] === "GET" &&
      reads[0][1] === reads[1][1] && transientSearch(new URL(reads[0][1])) &&
      await page.locator('[data-test="balance"]').count() === currentBalances.balances.length);
  } finally {
    page.off("request", record);
    await page.unroute(transientSearch, cutFirst);
  }
  await page.click('[data-test="nav-receiving"]');
}

// Follow the clickable shelf from the real stock view without matching a printed
// shelf code that can appear in another warehouse.
{
  await page.click('[data-test="nav-stock"]');
  const exactLink = page.locator(`a[data-shelf="${receiptScope.product_id}${receiptScope.location_id}"]`);
  await exactLink.waitFor();
  const link = new URL(await exactLink.getAttribute("href"), BASE);
  const params = new URLSearchParams(link.hash.split("?")[1]);
  const warehouse = params.get("warehouse");
  assert.equal(params.get("shelf"), receiptScope.location_id);
  assert.ok(warehouse);
  const shelfRead = (response, direct) => {
    const url = new URL(response.url());
    return url.origin === BASE && url.pathname.endsWith(".list_shelf_contents") && response.ok()
      && url.searchParams.get("company_id") === receiptScope.company_id
      && url.searchParams.get("warehouse_id") === warehouse
      && url.searchParams.get("location_id") === (direct ? receiptScope.location_id : null);
  };
  const [focused] = await Promise.all([page.waitForResponse(response => shelfRead(response, true)), exactLink.click()]);
  const exactShelf = (await focused.json()).message;
  assert.deepEqual(exactShelf.shelves.map(shelf => shelf.location_id), [receiptScope.location_id]);
  assert.equal(exactShelf.staging, null);
  await page.locator('[data-test="warehouse-shelf"]').waitFor();
  assert.equal(await page.locator('[data-test="warehouse-shelf"]').count(), 1);
  assert.equal(Number(await page.locator('[data-test="warehouse-total-on-hand"]').innerText()), Number(exactShelf.totals.on_hand));
  const [expanded] = await Promise.all([
    page.waitForResponse(response => shelfRead(response, false)),
    page.locator('[data-test="warehouse-all-shelves"]').click(),
  ]);
  const sameWarehouse = (await expanded.json()).message;
  assert.ok(sameWarehouse.total > 1);
  assert.ok(sameWarehouse.shelves.every(shelf => shelf.warehouse_id === warehouse));
  check("real: stock opens the exact shelf and expands back to all shelves of the same warehouse", true);
  await page.click('[data-test="nav-receiving"]');
}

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
{
  const shelfSearch = url => url.origin === BASE && url.pathname.endsWith(".list_shelf_contents")
    && url.searchParams.get("search") === "B-03";
  const requested = [];
  const interruptOnce = async route => {
    assert.equal(route.request().method(), "GET");
    requested.push(route.request().url());
    if (requested.length === 1) return route.fulfill({ status: 503, json: {
      error: { code: "server", message: "Temporary fixture interruption" },
    } });
    if (requested.length === 2) {
      const real = await route.fetch();
      assert.ok(real.ok());
      const body = await real.json();
      assert.ok(body.message.shelves.length > 0);
      body.message.totals.on_hand = "";
      return route.fulfill({ response: real, json: body });
    }
    return route.continue();
  };
  await page.route(shelfSearch, interruptOnce);
  try {
    await page.fill('[data-test="warehouse-search"]', "B-03");
    const retry = page.locator('[data-test="warehouse-retry"]');
    await retry.waitFor();
    assert.equal(await page.locator('[data-test="warehouse-shelf"]').count(), 0);
    assert.equal(await page.locator('[data-test="warehouse-stats"]').count(), 0);
    const receivedInvalid = page.waitForResponse(response => shelfSearch(new URL(response.url())) && response.ok());
    await retry.click();
    assert.equal((await receivedInvalid).status(), 200);
    await retry.waitFor();
    assert.equal(await page.locator('[data-test="warehouse-shelf"]').count(), 0);
    assert.equal(await page.locator('[data-test="warehouse-total-on-hand"]').count(), 0);
    const recovered = page.waitForResponse(response => shelfSearch(new URL(response.url())) && response.ok());
    await retry.click();
    const native = await recovered;
    const { message } = await native.json();
    const onHand = page.locator('[data-test="warehouse-total-on-hand"]');
    await onHand.waitFor();
    await page.locator('[data-test="warehouse-shelf-code"]').filter({ hasText: "B-03" }).waitFor();
    assert.equal(Number((await onHand.innerText()).replace(/,/g, "")), Number(message.totals.on_hand));
    assert.equal(requested.length, 3);
    assert.ok(requested.every(url => url === requested[0]));
    assert.equal(new URL(requested[0]).searchParams.get("page"), "1");
    check("real: retry repeats the same shelf search after an interruption without showing old balances", true);
    check("real: an incomplete warehouse reply stays unavailable until a fresh native stock read", true);
    check("real warehouse search narrows to one shelf", (await page.locator('[data-test="warehouse-shelf"]').count()) === 1);
  } finally {
    await page.unroute(shelfSearch, interruptOnce);
  }
}
// Use real shelves and two real follow-up reads. Only inflate the first
// response's total to model a page becoming unavailable between requests.
{
  const exactSearch = url => url.origin === BASE && url.pathname.endsWith(".list_shelf_contents") &&
    url.searchParams.get("search") === "A-01";
  const pages = [];
  let survivingShelves = [];
  const modelStaleCount = async route => {
    assert.equal(route.request().method(), "GET");
    const pageNo = Number(new URL(route.request().url()).searchParams.get("page"));
    pages.push(pageNo);
    if (pages.length !== 1) return route.continue();
    assert.equal(pageNo, 1);
    const real = await route.fetch();
    assert.ok(real.ok());
    const body = await real.json();
    assert.ok(body.message.shelves.length > 0);
    survivingShelves = body.message.shelves.map(shelf => [shelf.warehouse_name, shelf.location_code]);
    body.message.total = body.message.page_size + 1;
    return route.fulfill({ response: real, json: body });
  };
  await page.route(exactSearch, modelStaleCount);
  try {
    await page.fill('[data-test="warehouse-search"]', "A-01");
    const below = page.locator('[data-test="warehouse-page-bottom"]');
    const next = below.getByRole("button", { name: "Next", exact: true });
    await next.waitFor();
    await next.focus();
    await next.press("Enter");
    await next.waitFor({ state: "detached" });
    const recoveredShelves = page.locator('[data-test="warehouse-shelf"]');
    await recoveredShelves.first().waitFor();
    const rendered = await recoveredShelves.evaluateAll(rows => rows.map(row => ({
      code: row.querySelector('[data-test="warehouse-shelf-code"]').textContent.trim(),
      description: row.querySelector("header").textContent,
    })));
    assert.equal(rendered.length, survivingShelves.length);
    for (const [warehouse, code] of survivingShelves) {
      assert.ok(rendered.some(row => row.code === code && row.description.includes(warehouse)));
    }
    assert.deepEqual(pages, [1, 2, 1]);
    assert.equal(await page.locator('[data-test="warehouse-empty"]').count(), 0);
    assert.equal(await page.locator('[data-test="warehouse-search"]').inputValue(), "A-01");
    check("real: a disappeared warehouse page returns to the surviving shelf with the same search", true);
    const heading = page.locator('[data-test="warehouse-results-heading"]');
    await page.waitForFunction(() => document.activeElement?.getAttribute("data-test") === "warehouse-results-heading");
    check("real: the lower warehouse pager keeps keyboard focus at the recovered shelf results",
      await heading.isVisible() && await below.count() === 0);
  } finally {
    await page.unroute(exactSearch, modelStaleCount);
  }
}
// Receiving must not present the saved results of a filtered Stock read.
{
  await page.click('[data-test="nav-stock"]');
  const search = page.locator('[data-test="stock-filter"]');
  const stockReply = page.waitForResponse(response => {
    const url = new URL(response.url());
    return url.origin === BASE && url.pathname.endsWith(".list_balances") && response.ok() &&
      url.searchParams.get("company_id") === receiptScope.company_id && url.searchParams.get("search") === "RAM-001";
  });
  await search.fill("RAM-001");
  await search.press("Enter");
  await stockReply;
  await page.locator('[data-test="balance"]').filter({ hasText: "RAM-001" }).first().waitFor();
  const receivingRead = url => url.origin === BASE && url.pathname.endsWith(".list_balances") &&
    url.searchParams.get("company_id") === receiptScope.company_id && url.searchParams.get("page") === "1" &&
    !url.searchParams.has("search");
  let releaseRead;
  const readGate = new Promise(resolve => { releaseRead = resolve; });
  const heldRead = async route => { await readGate; await route.continue(); };
  await page.route(receivingRead, heldRead, { times: 1 });
  try {
    const requested = page.waitForRequest(request => receivingRead(new URL(request.url())));
    await page.click('[data-test="nav-receiving"]');
    assert.equal((await requested).method(), "GET");
    const loading = page.locator('[data-test="stock-updating"]');
    await loading.waitFor();
    assert.equal(await page.locator('[data-test="balance"]').count(), 0);
    const fresh = page.waitForResponse(response => receivingRead(new URL(response.url())) && response.ok());
    releaseRead();
    const { message } = await (await fresh).json();
    const expected = message.balances.find(row => row.product_id === receiptScope.product_id);
    assert.ok(expected);
    const total = page.locator('[data-test="balance"]').filter({ hasText: expected.sku })
      .locator('[data-test="total"]').first();
    await total.waitFor();
    check("real: Receiving shows balances only from its fresh unfiltered stock read",
      Number((await total.innerText()).replace(/,/g, "")) === Number(expected.total_quantity) &&
      await loading.count() === 0);
  } finally {
    releaseRead();
    await page.unroute(receivingRead, heldRead);
  }
}

async function shot(name) { await page.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: true }); }

// Read-only stock exports on ERPNext: verify a fixture receipt and ignore a late CSV after switching companies.
{
  const companyA = "a0000000-0000-4000-8000-000000000001";
  const companyB = "a0000000-0000-4000-8000-000000000002";
  const endpoint = (company) => (url) => url.pathname.endsWith(".stock_report_csv") && url.searchParams.get("company_id") === company;
  const previous = endpoint(companyA);
  const next = endpoint(companyB);
  const button = '[data-test="report-download"]';
  const stockContext = await smokeContext({ ignoreHTTPSErrors: true, acceptDownloads: true });
  const owner = await stockContext.newPage();
  let release, releaseSameCompany;
  try {
    await page.click('[data-test="nav-stock"]');
    const [download] = await Promise.all([page.waitForEvent("download"), page.click(button)]);
    const rows = readFileSync(await download.path(), "utf8").replace(/^\uFEFF/, "").trim().split(/\r?\n/);
    const header = "warehouse,shelf,sku,unit,on_hand,reserved,available,unavailable,stock_value,currency";
    const ram = page.locator('[data-test="balance"]').filter({ hasText: "RAM-001" });
    const visible = await ram.locator("tbody tr").evaluateAll(entries => entries.map(tr => {
      const code = tr.cells[0].querySelector("span").textContent.trim();
      const warehouse = tr.cells[0].textContent.trim().slice(0, -code.length).trim();
      return [warehouse, code, Number(tr.cells[1].textContent.trim())];
    }));
    const body = rows.slice(1).map(row => row.split(","));
    check("real: the stock CSV matches displayed ERPNext quantities for both A-01 shelves",
      download.suggestedFilename() === "stock-report.csv" && rows[0] === header &&
      visible.filter(([, code]) => code === "A-01").length === 2 &&
      visible.every(([warehouse, code, quantity]) => body.some(([wh, shelf, sku, unit, onHand]) =>
        wh === warehouse && shelf === code && sku === "RAM-001" && unit === "pcs" && Number(onHand) === quantity)));

    await owner.goto(`${BASE}/smartstock?company=${companyA}`);
    await owner.waitForSelector('[data-test="signin"]');
    await owner.fill('[data-test="usr"]', "owner@smartstock.example.com");
    await owner.fill('[data-test="pwd"]', PASSWORD);
    await owner.click('[data-test="signin-submit"]');
    await owner.waitForURL(`**#/${companyA}/home`);
    await owner.click('[data-test="nav-stock"]');
    await owner.evaluate(() => {
      window.stockExportClicks = 0;
      const click = HTMLAnchorElement.prototype.click;
      HTMLAnchorElement.prototype.click = function () {
        if (this.download === "stock-report.csv") window.stockExportClicks++;
        return click.call(this);
      };
    });
    const held = new Promise(resolve => { release = resolve; });
    await owner.route(previous, async route => {
      await held;
      await route.continue();
    });
    const started = owner.waitForRequest(request => previous(new URL(request.url())));
    await owner.click(button);
    await started;
    await owner.selectOption('[data-test="company"]', companyB);
    await owner.waitForURL(`**#/${companyB}/home`);
    await owner.click('[data-test="nav-stock"]');
    await owner.waitForURL(`**#/${companyB}/stock`);
    const [nextFile, nextReply] = await Promise.all([
      owner.waitForEvent("download"),
      owner.waitForResponse(response => next(new URL(response.url()))),
      owner.click(button),
    ]);
    check("real: the second company's stock CSV contains no first-company rows",
      nextReply.ok() && readFileSync(await nextFile.path(), "utf8").replace(/^\uFEFF/, "").trim() === header);
    const previousReply = owner.waitForResponse(response => previous(new URL(response.url())));
    release();
    const oldResponse = await previousReply;
    await oldResponse.finished();
    await owner.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    check("real: a delayed stock report from a previously selected company does not download",
      oldResponse.ok() && (await owner.evaluate(() => window.stockExportClicks)) === 1);

    let reportRequests = 0;
    const sameCompanyGate = new Promise(resolve => { releaseSameCompany = resolve; });
    const holdFirst = async route => {
      if (++reportRequests === 1) await sameCompanyGate;
      await route.continue();
    };
    await owner.route(next, holdFirst);
    const original = owner.waitForRequest(request => next(new URL(request.url())));
    await owner.click(button);
    await original;
    await owner.click('[data-test="nav-home"]');
    await owner.waitForURL(`**#/${companyB}/home`);
    await owner.click('[data-test="nav-stock"]');
    await owner.waitForURL(`**#/${companyB}/stock`);
    await Promise.all([owner.waitForEvent("download"), owner.click(button)]);
    const lateSameCompany = owner.waitForResponse(response => next(new URL(response.url())));
    releaseSameCompany();
    await (await lateSameCompany).finished();
    await owner.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    check("real: reopening Stock in the same company allows a fresh CSV and discards the previous request",
      reportRequests === 2 && (await owner.evaluate(() => window.stockExportClicks)) === 2);
    await owner.unroute(next, holdFirst);

    const labelWrongCompany = async route => {
      const reply = await route.fetch();
      assert.ok(reply.ok());
      const received = await reply.json();
      assert.equal(received.message.company_id, companyB);
      await route.fulfill({ response: reply, json: {
        ...received, message: { ...received.message, company_id: companyA },
      } });
    };
    await owner.route(next, labelWrongCompany);
    try {
      await owner.click(button);
      await owner.locator('[data-test="report-error"]').waitFor();
      assert.equal(await owner.evaluate(() => window.stockExportClicks), 2);
    } finally {
      await owner.unroute(next, labelWrongCompany);
    }
    const [matching] = await Promise.all([owner.waitForEvent("download"), owner.click(button)]);
    check("real: a mismatched CSV company is discarded and an exact-company retry can download",
      matching.suggestedFilename() === "stock-report.csv" &&
      (await owner.evaluate(() => window.stockExportClicks)) === 3 &&
      await owner.locator('[data-test="report-error"]').count() === 0);
  } catch (error) {
    console.log("stock export flow failed:", String(error).slice(0, 400));
    check("real: stock export flow", false);
  } finally {
    release?.();
    releaseSameCompany?.();
    await stockContext.close();
    await page.click('[data-test="nav-receiving"]');
  }
}

// Catalog flow as the fixture administrator: supplier, draft order, receive onto a shelf, return.
{
  // This scenario intercepts Catalog GETs to emulate a deliberately omitted SKU.
  // Keep those requests under Playwright's routing, not a staff service worker.
  const adminCtx = await smokeContext({ ignoreHTTPSErrors: true, serviceWorkers: "block", viewport: { width: 900, height: 1100 } });
  const admin = await adminCtx.newPage();
  const stage = async (name) => { try { await admin.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: true }); } catch {} };
  try {
    await admin.goto(`${BASE}/smartstock`);
    await admin.waitForSelector('[data-test="signin"]', { timeout: 30000 });
    await admin.fill('[data-test="usr"]', process.env.SMOKE_ADMIN ?? "administrator@smartstock.example.com");
    await admin.fill('[data-test="pwd"]', PASSWORD);
    await admin.click('[data-test="signin-submit"]');
    await admin.waitForSelector('[data-test="nav-catalog"]', { timeout: 45000 });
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
      await admin.locator('[data-test="catalog-tab-count"]').click();
      assert.equal(await admin.locator('[data-test="count-shelf"] option').count(), 1);
      await admin.locator('[data-test="catalog-tab-shelves"]').click();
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
      check("real: catalog rejects another warehouse's shelves and restores the selected list without a write",
        !!failedScope.company && !!failedScope.warehouse && recovered.warehouse_id === failedScope.warehouse
          && await admin.locator('[data-test="warehouse"]').inputValue() === failedScope.warehouse
          && (await admin.locator('[data-test="shelf"]').count()) === recovered.locations.length
          && recovered.locations.every(row => row.warehouse_id === failedScope.warehouse) && shelfWrites === 0
          && await retryShelves.count() === 0);
    } finally { admin.off("request", trackShelfWrites); }
    await admin.click('[data-test="catalog-tab-suppliers"]');
    await admin.waitForSelector('[data-test="supplier-name"]', { timeout: 30000 });

    const catalogReview = await admin.evaluate(async (company_id) => {
      const prefix = "SMOKE-IMPORT-FIELD-";
      const base = { name: "Synthetic catalog review", unit_code: "pcs", tracking: "none" };
      const rows = [
        { ...base, sku: prefix + "UNIT", unit_code: ["pcs"] },
        { ...base, sku: prefix + "PRICE", sales_rate: "1.234" },
        { ...base, sku: prefix + "TRACKING", tracking: "unsupported" },
        { ...base, sku: prefix + "COLUMN", carton_size: "twenty" },
        { ...base, sku: prefix + "VALID", sales_rate: "7.50" },
      ];
      const root = "/api/method/smartstock.api.v1.";
      const headers = { Accept: "application/json" };
      const load = async () => {
        const response = await fetch(root + "list_products?" + new URLSearchParams({
          company_id, search: prefix,
        }), { cache: "no-store", headers, signal: AbortSignal.timeout(10000) });
        if (!response.ok) throw new Error("Could not read the disposable product list.");
        const body = await response.json();
        return body.message.products.map(product => product.sku);
      };
      const before = await load();
      const response = await fetch(root + "validate_catalog_import", {
        method: "POST", cache: "no-store",
        headers: { ...headers, "Content-Type": "application/json", "X-Frappe-CSRF-Token": window.csrf_token },
        body: JSON.stringify({ company_id, rows }), signal: AbortSignal.timeout(10000),
      });
      const body = await response.json();
      return { status: response.status, before, after: await load(), review: body.message };
    }, failedScope.company);
    check("real: the catalog import review reports the malformed columns and creates no products",
      catalogReview.status === 200 && catalogReview.review?.rows === 5 && catalogReview.review?.valid === 1
      && JSON.stringify(catalogReview.review?.errors?.map(row => [row.row, row.field])) ===
        JSON.stringify([[1, "unit_code"], [2, "sales_rate"], [3, "tracking"], [4, "carton_size"]])
      && catalogReview.before.length === 0 && catalogReview.after.length === 0);

    await admin.locator('[data-test="catalog-tab-products"]').click();
    const csvPane = admin.locator('[data-test="catalog-import-review"]');
    const csvRequests = [];
    let csvProductWrites = 0;
    const observeCsvReview = request => {
      if (isFixturePost(request, "validate_catalog_import")) csvRequests.push(request.postDataJSON());
      if (isFixturePost(request, "create_product") || isFixturePost(request, "update_product")) csvProductWrites++;
    };
    admin.on("request", observeCsvReview);
    try {
      const [template] = await Promise.all([
        admin.waitForEvent("download"), csvPane.locator('[data-test="catalog-review-template"]').click(),
      ]);
      assert.equal(template.suggestedFilename(), "smartstock-catalog-template.csv");
      const templatePath = await template.path();
      const templateText = readFileSync(templatePath, "utf8");
      assert.equal(templateText, "\uFEFFsku,name,unit_code,barcode,approved_rate,sales_rate,tracking\r\n");
      assert.equal(csvRequests.length, 0);
      await csvPane.locator('[data-test="catalog-review-file"]').setInputFiles({
        name: "synthetic-catalog-review.csv",
        mimeType: "text/csv",
        buffer: Buffer.from(templateText + '0007,"Synthetic\r\nCable",pcs,00042,,,\r\n0008,Adapter,box,00043,,,'),
      });
      const reviewButton = csvPane.locator('[data-test="catalog-review-submit"]');
      await reviewButton.waitFor();
      assert.equal(csvRequests.length, 0);
      await reviewButton.click();
      const rowIssue = csvPane.locator('[data-test="catalog-review-row-error"]');
      await rowIssue.waitFor();
      assert.equal(await rowIssue.count(), 1);
      const reportedLine = await rowIssue.locator("strong").textContent();
      const four = await admin.evaluate(() => new Intl.NumberFormat(document.documentElement.lang || "en").format(4));
      assert(reportedLine.includes(four));
      const [sent] = csvRequests;
      assert.equal(sent.company_id, failedScope.company);
      assert.equal(sent.rows[0].sku, "0007");
      assert.equal(sent.rows[0].barcode, "00042");
      check("real: the blank Catalog template downloads locally and optional empty cells do not need product defaults",
        !Object.hasOwn(sent.rows[0], "tracking") && !Object.hasOwn(sent.rows[0], "approved_rate") &&
        !Object.hasOwn(sent.rows[0], "sales_rate") && csvProductWrites === 0);
      const checked = csvPane.locator('[data-test="catalog-review-result"]');
      await csvPane.locator('[data-test="catalog-review-clear"]').click();
      await checked.waitFor({ state: "detached" });
      check("real: explicit Catalog CSV review preserves barcode zeros, reports the physical file line, and creates no product",
        csvRequests.length === 1 && csvProductWrites === 0 && await reviewButton.count() === 0);

      await csvPane.locator('[data-test="catalog-review-file"]').setInputFiles({
        name: "synthetic-catalog-duplicate.csv",
        mimeType: "text/csv",
        buffer: Buffer.from(templateText + 'CAT-RPT-01,"Test\r\nCable",pcs,000004233990,,,\r\nCAT-RPT-02,Adapter,pcs,000004233990,,,'),
      });
      await reviewButton.waitFor();
      assert.equal(csvRequests.length, 1);
      await reviewButton.click();
      await rowIssue.waitFor();
      assert.equal(await rowIssue.count(), 1);
      assert((await rowIssue.locator("strong").textContent()).includes(four));
      const two = await admin.evaluate(() => new Intl.NumberFormat(document.documentElement.lang || "en").format(2));
      const earlierLine = await rowIssue.locator("bdi").textContent();
      check("real: duplicate Catalog CSV barcode review references the earlier physical file line without writes",
        earlierLine.includes(two) && !earlierLine.includes("Repeats row 1.") && csvRequests.length === 2 && csvProductWrites === 0);
      await csvPane.locator('[data-test="catalog-review-clear"]').click();
      await checked.waitFor({ state: "detached" });

      const maxRowsHeader = "sku,name,unit_code\r\n";
      const rowsAtLimit = Array.from({ length: 499 }, (_, index) =>
        "SMOKE-CATALOG-REVIEW-LIMIT-" + String(index + 1).padStart(3, "0") + ",Synthetic catalog check,pcs");
      // RAM-001 is already present for this disposable company. The 499 new identities are only reviewed.
      rowsAtLimit.push("RAM-001,Existing synthetic item,pcs");
      await csvPane.locator('[data-test="catalog-review-file"]').setInputFiles({
        name: "synthetic-catalog-500-rows.csv", mimeType: "text/csv",
        buffer: Buffer.from(maxRowsHeader + rowsAtLimit.join("\r\n")),
      });
      await reviewButton.waitFor();
      assert.equal(csvRequests.length, 2);
      const reportPromise = admin.waitForResponse(response => isFixturePost(response.request(), "validate_catalog_import"));
      await reviewButton.click();
      const report = await reportPromise;
      const bodyAtLimit = (await report.json()).message;
      await checked.waitFor();
      const fileLine = await admin.evaluate(() => new Intl.NumberFormat(document.documentElement.lang || "en").format(501));
      check("real: a 500-row Catalog CSV reports the single existing identity without writing products",
        report.ok() && bodyAtLimit.rows === 500 && bodyAtLimit.valid === 499 &&
        bodyAtLimit.errors.length === 1 && bodyAtLimit.errors[0].row === 500 &&
        bodyAtLimit.errors[0].field === "sku" && bodyAtLimit.errors[0].reason === "existing_value" &&
        (await rowIssue.locator("strong").textContent()).includes(fileLine) && csvRequests.length === 3 && csvProductWrites === 0);
      await csvPane.locator('[data-test="catalog-review-clear"]').click();
      await checked.waitFor({ state: "detached" });

      let releaseReview = () => {};
      const stalledReview = new Promise(resolve => { releaseReview = resolve; });
      const validationRoute = url => url.pathname.endsWith(".validate_catalog_import");
      const holdReview = async route => {
        await stalledReview;
        // The browser cancels this attempt at its read-only deadline.
        await route.abort().catch(() => {});
      };
      await admin.route(validationRoute, holdReview, { times: 1 });
      try {
        await csvPane.locator('[data-test="catalog-review-file"]').setInputFiles({
          name: "synthetic-catalog-retry.csv", mimeType: "text/csv",
          buffer: Buffer.from("sku,name,unit_code\r\nSMOKE-CATALOG-RETRY,Review only,pcs\r\nRAM-001,Existing item,pcs"),
        });
        await reviewButton.waitFor();
        const beforeRetry = csvRequests.length;
        await reviewButton.click();
        await csvPane.locator('[data-test="catalog-review-issue"]').waitFor({ timeout: 30000 });
        assert.equal(csvRequests.length, beforeRetry + 1);
        assert.equal(await reviewButton.isEnabled(), true);
        releaseReview();
        const retried = admin.waitForResponse(res => res.ok() && isFixturePost(res.request(), "validate_catalog_import"));
        await reviewButton.click();
        const reviewed = (await (await retried).json()).message;
        await checked.waitFor();
        check("real: the Catalog CSV review retries the same file only after a stalled preview is cancelled",
          csvRequests.length === beforeRetry + 2 &&
          JSON.stringify(csvRequests.at(-1)) === JSON.stringify(csvRequests.at(-2)) &&
          reviewed.valid === 1 && reviewed.rows === 2 && reviewed.errors[0].reason === "existing_value" &&
          csvProductWrites === 0);
        await csvPane.locator('[data-test="catalog-review-clear"]').click();
        await checked.waitFor({ state: "detached" });
      } finally {
        releaseReview();
        await admin.unroute(validationRoute, holdReview);
      }
    } finally {
      admin.off("request", observeCsvReview);
    }

    // Workspace draft only: do not create a product or submit a business action.
    await admin.locator('[data-test="catalog-tab-add"]').click();
    const draftSku = admin.locator('[data-test="product-sku"]');
    const originalSku = await draftSku.inputValue();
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
      await admin.locator('[data-test="catalog-tab-add"]').click();
      const retryDraft = admin.locator('[data-test="productDraft-read-retry"]');
      await retryDraft.waitFor({ timeout: 45000 });
      const [read] = await Promise.all([
        admin.waitForResponse(response => response.ok() && response.request().method() === "GET" && productPref(new URL(response.url())), { timeout: 30000 }),
        retryDraft.click(),
      ]);
      await draftSku.locator("xpath=ancestor::form").getByText("Draft restored", { exact: true }).waitFor({ timeout: 30000 });
      const state = (await read.json()).message;
      check("real: a temporary draft read error retries the same workspace without posting a product or replacing the saved draft",
        new URL(read.url()).searchParams.get("company_id") === savedDraftPreference.request().postDataJSON().company_id &&
        state.value.fields.sku === fixtureSku && (await draftSku.inputValue()) === fixtureSku && recoveryWrites === 0);
    } finally { admin.off("request", countRecoveryWrites); }
    await draftSku.fill(originalSku);
    await draftSku.locator("xpath=ancestor::form").getByText("Draft saved", { exact: true }).waitFor({ timeout: 30000 });

    await admin.locator('[data-test="catalog-tab-suppliers"]').click();
    await admin.fill('[data-test="supplier-name"]', "Smoke Supplier");
    await admin.click('[data-test="supplier-add"]');
    await admin.waitForSelector('[data-test="supplier"]', { timeout: 30000 });
    check("real: a supplier is added", true);
    await admin.click('[data-test="catalog-tab-orders"]');
    await admin.selectOption('[data-test="order-supplier"]', { label: "Smoke Supplier" });
    await admin.selectOption('[data-test="order-product"]', { index: 1 });
    await admin.fill('[data-test="order-qty"]', "٤٫٥");
    await admin.click('[data-test="order-add-line"]');
    await admin.locator('[data-test="order-invalid"]').waitFor();
    assert.equal(await admin.locator('[data-test="order-line"]').count(), 0);
    await admin.fill('[data-test="order-qty"]', "٤");
    const draftBaseline = await admin.locator('[data-test="supplier-order"]').count();
    const lostDraft = await fixturePostReply(admin, "create_supplier_order",
      () => admin.click('[data-test="order-add"]'), { replaceReplyStatus: 503 });
    await admin.locator('[data-test="supplier-draft-pending"]').waitFor();
    await admin.reload();
    await admin.click('[data-test="catalog-tab-orders"]');
    await admin.locator('[data-test="supplier-draft-pending"]').waitFor();
    assert.ok(await admin.locator('[data-test="order-add"]').isDisabled());
    const retriedDraft = await fixturePostReply(admin, "create_supplier_order",
      () => admin.click('[data-test="supplier-draft-retry"]'));
    await admin.locator('[data-test="supplier-draft-saved"]').waitFor();
    await admin.waitForFunction(count => document.querySelectorAll('[data-test="supplier-order"]').length === count,
      draftBaseline + 1, { timeout: 30000 });
    assert.deepEqual(retriedDraft.body, lostDraft.body);
    check("real: a temporary supplier draft error keeps the same order and four Arabic-keypad units",
      lostDraft.body.lines.length === 1 && lostDraft.body.lines[0].quantity === 4 &&
        lostDraft.data.order_id === retriedDraft.data.order_id);
    const order = admin.locator('[data-test="supplier-order"]').last();
    const replenishment = admin.locator('[data-test="replenishment"]');
    await replenishment.getByRole("button", { name: "Stock replenishment", exact: true }).click();
    await replenishment.getByRole("combobox").nth(0).selectOption(lostDraft.body.lines[0].product_id);
    await replenishment.getByRole("combobox").nth(1).selectOption(lostDraft.body.supplier_id);
    await replenishment.getByLabel("Minimum stock").fill("500");
    await replenishment.getByLabel("Target stock").fill("600");
    await replenishment.getByRole("button", { name: "Save", exact: true }).click();
    const coverage = replenishment.locator('[data-test="replenishment-coverage"]');
    await coverage.filter({ hasText: /Incoming: 4$/ }).waitFor({ timeout: 45000 });
    await order.locator('[data-test="order-shelf"]').selectOption({ index: 1 });
    let receiptPosts = 0;
    const countSupplierPosts = request => {
      if (request.method() === "POST" && new URL(request.url()).pathname.endsWith(".receive_supplier_order")) receiptPosts++;
    };
    admin.on("request", countSupplierPosts);
    const fullReceipt = await fixturePostReply(admin, "receive_supplier_order",
      () => order.locator('[data-test="order-receive"]').click(), { failNextRead: "list_supplier_orders" });
    const listError = admin.locator('[data-test="supplier-order-refresh-error"]');
    await listError.waitFor();
    await order.locator('[data-test="order-return"]').waitFor({ timeout: 45000 });
    await coverage.filter({ hasText: /Incoming: 0$/ }).waitFor({ timeout: 45000 });
    check("real: an open replenishment panel stops counting a received order as incoming", true);
    check("real: the full receipt is shown as saved even if refreshing supplier orders fails",
      fullReceipt.data.status === "received" && !!fullReceipt.data.stock_entry &&
      await order.locator('[data-test="order-receive"]').count() === 0);
    await admin.click('[data-test="supplier-order-refresh"]');
    await listError.waitFor({ state: "hidden" });
    check("real: refreshing supplier orders never resends an acknowledged full receipt", receiptPosts === 1);
    admin.off("request", countSupplierPosts);
    await order.locator('[data-test="order-return"]').click();
    await order.locator('[data-test="supplier-return-confirm"]').click();
    await admin.waitForFunction(() => [...document.querySelectorAll('[data-test="supplier-order"]')].pop()?.textContent?.includes("returned"), null, { timeout: 45000 });
    check("real: the received order is returned", true);
    await stage("real-catalog-supplier-returned");

    // Partial receipt, then invoice, then return-and-void, through the real UI on a two-line order.
    const setRate = (dn, rate) => execSync(`../runtime/compose exec -T backend bench --site ${SITE} execute frappe.db.set_value --kwargs '${JSON.stringify({ dt: "SmartStock Company Product", dn, field: { approved_rate: rate } })}'`, { stdio: "pipe" });
    const setRateSafe = (dn, rate) => { try { setRate(dn, rate); } catch (e) { console.log("set rate failed:", String(e.stderr ?? e.message).slice(-600)); throw e; } };
    await admin.click('[data-test="catalog-tab-add"]');
    await admin.fill('[data-test="product-sku"]', "SMOKE-2");
    await admin.fill('[data-test="product-name"]', "Smoke second");
    await admin.click('[data-test="product-add"]');
    await admin.click('[data-test="catalog-tab-products"]');
    await admin.waitForFunction(() => document.body.innerText.includes("SMOKE-2"), null, { timeout: 30000 });
    check("real: a second product is added", true);
    const skuEditor = admin.locator('[data-test="product"]').filter({ hasText: "SMOKE-2" })
      .locator('[data-test="edit-product"]');
    const editProduct = admin.locator('[data-test="edit-form"]');
    let preflightEdits = 0;
    const trackPreflightEdits = request => { if (isFixturePost(request, "update_product")) preflightEdits++; };
    admin.on("request", trackPreflightEdits);
    try {
      await admin.route(url => url.pathname.endsWith(".get_product"), async route => {
        assert.equal(route.request().method(), "GET");
        const response = await route.fetch();
        const payload = await response.json();
        assert.equal(payload.message.sku, "SMOKE-2");
        await route.fulfill({ response, json: { message: { ...payload.message, sku: "OTHER-FIXTURE-SKU" } } });
      }, { times: 1 });
      await skuEditor.click();
      await admin.locator('[data-test="edit-product-unverified"]').waitFor();
      assert.equal(await editProduct.count(), 0);
      await skuEditor.click();
      await editProduct.waitFor();
      check("real: catalog does not open an editor with details from a different product",
        preflightEdits === 0 && (await editProduct.locator('[data-test="edit-name"]').inputValue()) === "Smoke second"
          && await admin.locator('[data-test="edit-product-unverified"]').count() === 0);
    } finally { admin.off("request", trackPreflightEdits); }
    await editProduct.locator('[data-test="edit-rate"]').fill("٥٫٠٠");
    const salesRate = editProduct.locator('[data-test="edit-sales-rate"]');
    await salesRate.fill("١٥٬٥٠");
    assert(await editProduct.locator('[data-test="edit-save"]').isDisabled());
    await salesRate.fill("۱۵٫۵۰");
    let savedRateWrites = 0;
    const countSavedRateWrites = request => { if (isFixturePost(request, "update_product")) savedRateWrites++; };
    admin.on("request", countSavedRateWrites);
    let savedRates;
    try {
      savedRates = await fixturePostReply(admin, "update_product",
        () => editProduct.locator('[data-test="edit-save"]').click(), { replaceReplyStatus: 503 });
      const verifySave = admin.locator('[data-test="edit-product-check-save"]');
      await verifySave.waitFor();
      assert(await editProduct.locator('[data-test="edit-save"]').isDisabled());
      const [readback] = await Promise.all([
        admin.waitForResponse(response => {
          const url = new URL(response.url());
          return response.ok() && response.request().method() === "GET" && url.pathname.endsWith(".get_product")
            && url.searchParams.get("product_id") === savedRates.body.product_id
            && url.searchParams.get("company_id") === savedRates.body.company_id;
        }),
        verifySave.click(),
      ]);
      const { message: recorded } = await readback.json();
      await admin.locator('[data-test="edit-product-save-matched"]').waitFor();
      check("real: a temporary product save error reads the exact recorded product without another update",
        savedRateWrites === 1 && recorded.approved_rate === "5.00" && recorded.sales_rate === "15.50");
    } finally { admin.off("request", countSavedRateWrites); }
    await editProduct.waitFor({ state: "hidden" });
    await skuEditor.click();
    await editProduct.waitFor();
    check("real: catalog keypad receipt and sales rates reopen at their exact cents",
      savedRates.body.approved_rate === "5.00" && savedRates.body.sales_rate === "15.50" &&
      await editProduct.locator('[data-test="edit-rate"]').inputValue() === "5.00" &&
      await editProduct.locator('[data-test="edit-sales-rate"]').inputValue() === "15.50");
    await salesRate.fill("15.75");
    let missingAckWrites = 0;
    const watchMissingAck = request => { if (isFixturePost(request, "update_product")) missingAckWrites++; };
    admin.on("request", watchMissingAck);
    try {
      await admin.route(url => url.pathname.endsWith(".update_product"), async route => {
        assert(isFixturePost(route.request(), "update_product"));
        const stored = await route.fetch();
        assert(stored.ok());
        await route.fulfill({ response: stored, json: {} });
      }, { times: 1 });
      const [reply] = await Promise.all([
        admin.waitForResponse(response => isFixturePost(response.request(), "update_product")),
        editProduct.locator('[data-test="edit-save"]').click(),
      ]);
      assert(reply.ok());
      const request = reply.request().postDataJSON();
      const checkSave = admin.locator('[data-test="edit-product-check-save"]');
      await checkSave.waitFor();
      assert(await editProduct.locator('[data-test="edit-save"]').isDisabled());
      const [stored] = await Promise.all([
        admin.waitForResponse(response => {
          const url = new URL(response.url());
          return response.ok() && response.request().method() === "GET" && url.pathname.endsWith(".get_product")
            && url.searchParams.get("company_id") === request.company_id && url.searchParams.get("product_id") === request.product_id;
        }),
        checkSave.click(),
      ]);
      const { message: recovered } = await stored.json();
      await admin.locator('[data-test="edit-product-save-matched"]').waitFor();
      check("real: missing product save confirmation verifies the original product without repeating the update",
        missingAckWrites === 1 && recovered.product_id === request.product_id && recovered.sales_rate === "15.75");
    } finally { admin.off("request", watchMissingAck); }
    await skuEditor.click();
    await editProduct.waitFor();
    const otherEditor = await admin.context().newPage();
    try {
      await otherEditor.goto(admin.url());
      await otherEditor.locator('[data-test="product"]').filter({ hasText: "SMOKE-2" })
        .locator('[data-test="edit-product"]').click();
      const otherForm = otherEditor.locator('[data-test="edit-form"]');
      await otherForm.locator('[data-test="edit-sales-rate"]').fill("17.50");
      const freshWrite = await fixturePostReply(otherEditor, "update_product",
        () => otherForm.locator('[data-test="edit-save"]').click());
      await salesRate.fill("99.00");
      const [staleWrite] = await Promise.all([
        admin.waitForResponse(r => isFixturePost(r.request(), "update_product")),
        editProduct.locator('[data-test="edit-save"]').click(),
      ]);
      await editProduct.locator('[data-test="edit-product-conflict"]').waitFor();
      assert.equal(staleWrite.status(), 409);
      assert.equal(await salesRate.inputValue(), "99.00");
      assert(await editProduct.locator('[data-test="edit-save"]').isDisabled());
      await editProduct.locator('[data-test="edit-product-reload"]').click();
      await editProduct.waitFor();
      const staleRevision = staleWrite.request().postDataJSON().revision;
      check("real: a stale catalog editor cannot replace the newer sales price from another tab",
        !!staleRevision && freshWrite.body.revision === staleRevision &&
        freshWrite.data.sales_rate === "17.50" && await salesRate.inputValue() === "17.50");
    } finally {
      await otherEditor.close();
    }
    await editProduct.locator('[data-test="edit-cancel"]').click();
    setRateSafe("a0000000-0000-4000-8002-000000000001", 10);
    // A reload must bring the suppliers and the earlier order back (they were only loaded after adding one).
    await admin.reload();
    await admin.click('[data-test="catalog-tab-orders"]');
    await admin.waitForSelector('[data-test="supplier-order"]', { timeout: 45000 });
    check("real: after a reload the suppliers and earlier orders are listed again", (await admin.locator('[data-test="order-supplier"] option:not([value=""])').count()) >= 1 && (await admin.locator('[data-test="supplier-order"]').count()) === 1);
    await admin.selectOption('[data-test="order-supplier"]', { label: "Smoke Supplier" });
    await admin.locator('[data-test="supplier-agreement-mode"]').check();
    await admin.selectOption('[data-test="order-product"]', { index: 1 });
    await admin.fill('[data-test="order-qty"]', "5");
    await admin.fill('[data-test="supplier-agreement-rate"]', "١٠٫٠٠");
    await admin.click('[data-test="order-add-line"]');
    await admin.selectOption('[data-test="order-product"]', { label: "SMOKE-2 · Smoke second" });
    await admin.fill('[data-test="order-qty"]', "3");
    await admin.fill('[data-test="supplier-agreement-rate"]', "۵٫۰۰");
    const agreed = await fixturePostReply(admin, "create_supplier_order", () => admin.click('[data-test="order-add"]'));
    check("real: Arabic keypad supplier rates keep the exact price for each SKU in the company currency",
      agreed.body.agreed_currency === "EUR" && agreed.body.lines.map(line => line.agreed_unit_rate).join(",") === "10.00,5.00");
    await admin.waitForFunction(() => document.querySelectorAll('[data-test="supplier-order"]').length === 2, null, { timeout: 30000 });
    const two = admin.locator('[data-test="supplier-order"]').last();
    check("real: a two-line supplier order is created", ((await two.innerText()).match(/×/g) ?? []).length === 2);
    await admin.reload();
    await admin.click('[data-test="catalog-tab-orders"]');
    await admin.waitForFunction(() => document.querySelectorAll('[data-test="supplier-order"]').length === 2, null, { timeout: 45000 });
    const savedPrices = await two.locator('[data-test="supplier-saved-agreement"]').innerText();
    check("real: Finance can reopen the exact saved prices without repricing the supplier draft",
      savedPrices.includes("10 EUR") && savedPrices.includes("5 EUR"));
    await two.locator('[data-test="order-shelf"]').selectOption({ index: 1 });
    await two.locator('[data-test="part-qty"]').first().fill("۲");
    const receivePart = (options) => fixturePostReply(admin, "receive_supplier_order",
      () => two.locator('[data-test="order-receive-part"]').click({ timeout: 30000 }), options);
    const fixtureProduct = "a0000000-0000-4000-8002-000000000001";
    let firstPart;
    setRateSafe(fixtureProduct, 13);
    try {
      firstPart = await receivePart({ replaceReplyStatus: 503 });
    } finally {
      setRateSafe(fixtureProduct, 10);
    }
    assert.ok(firstPart.data.stock_entry, "the fixture partial delivery must create a Stock Entry");
    await admin.locator('[data-test="supplier-receipt-pending"]').waitFor({ timeout: 30000 });
    await admin.reload();
    await admin.click('[data-test="catalog-tab-orders"]');
    await admin.locator('[data-test="supplier-receipt-pending"]').waitFor({ timeout: 45000 });
    await two.locator('[data-test="order-shelf"]').selectOption({ index: 1 });
    check("real: an unresolved partial delivery survives reload and blocks a new receipt", await two.locator('[data-test="order-receive"]').isDisabled());
    const replay = await fixturePostReply(admin, "receive_supplier_order",
      () => admin.locator('[data-test="supplier-receipt-retry"]').click({ timeout: 30000 }));
    await admin.locator('[data-test="supplier-receipt-pending"]').waitFor({ state: "hidden", timeout: 30000 });
    assert.deepEqual(replay.body, firstPart.body);
    check("real: a partial supplier receipt after a temporary server error keeps one stock entry and two units",
      firstPart.body.lines.length === 1 && firstPart.body.lines[0].quantity === 2 &&
        firstPart.data.receipt_reference === firstPart.body.reference && replay.data.receipt_reference === firstPart.body.reference &&
        firstPart.data.receipt_company_id === firstPart.body.company_id && replay.data.receipt_company_id === firstPart.body.company_id &&
        replay.data.stock_entry === firstPart.data.stock_entry && (await two.innerText()).includes("2/5"));
    await stage("real-catalog-supplier-partial");
    await two.locator('[data-test="supplier-proposal-open"]').first().click();
    const proposalPanel = two.locator('[data-test="supplier-proposal-panel"]');
    const beforeProposal = await proposalPanel.locator('[data-test="supplier-proposal-snapshot"]').innerText();
    await proposalPanel.locator('[data-test="supplier-proposal-rate"]').fill("١١");
    await proposalPanel.locator('[data-test="supplier-proposal-reason"]').fill("Synthetic supplier proposal in fixture");
    const proposedRate = await fixturePostReply(admin, "propose_supplier_price",
      () => proposalPanel.locator('[data-test="supplier-proposal-submit"]').click(), { replaceReplyStatus: 503 });
    await proposalPanel.locator('[data-test="supplier-proposal-pending"]').waitFor();
    assert.equal(await proposalPanel.locator('[data-test="supplier-proposal-submit"]').count(), 0);
    await proposalPanel.locator('[data-test="supplier-proposal-close"]').click();
    await two.locator('[data-test="supplier-proposal-open"]').first().click();
    const recoveredRate = await fixturePostReply(admin, "propose_supplier_price",
      () => proposalPanel.locator('[data-test="supplier-proposal-retry"]').click());
    await proposalPanel.locator('[data-test="supplier-proposal-saved"]').waitFor();
    check("real: a temporary supplier price proposal error recovers the exact proposal without another record",
      recoveredRate.data.proposal_id === proposedRate.data.proposal_id);
    assert.deepEqual(recoveredRate.body, proposedRate.body);
    check("real: Finance proposes 11 for only the three outstanding units and the old agreed price remains unchanged",
      proposedRate.body.proposed_unit_rate === "11" && beforeProposal.includes("3 × 10 EUR")
        && proposedRate.data.status === "pending" && proposedRate.data.open_units === 3 &&
      proposedRate.data.proposed_unit_rate === "11" && (await two.locator('[data-test="supplier-saved-agreement"]').innerText()).includes("10 EUR"));
    await proposalPanel.locator('[data-test="supplier-proposal-close"]').click();
    const reviewerContext = await smokeContext({ ignoreHTTPSErrors: true, viewport: { width: 900, height: 1100 } });
    try {
      const reviewer = await reviewerContext.newPage();
      const company = "a0000000-0000-4000-8000-000000000001";
      await reviewer.goto(`${BASE}/smartstock?company=${company}`);
      await reviewer.waitForSelector('[data-test="signin"]', { timeout: 45000 });
      await reviewer.fill('[data-test="usr"]', "owner@smartstock.example.com");
      await reviewer.fill('[data-test="pwd"]', PASSWORD);
      await reviewer.click('[data-test="signin-submit"]');
      await reviewer.waitForFunction((id) =>
        document.querySelector('[data-test="company"]')?.value === id &&
        document.querySelector('[data-test="nav-members"]')?.hash === `#/${id}/members`, company, { timeout: 45000 });
      await reviewer.click('[data-test="nav-members"]');
      const storedProposal = reviewer.locator('[data-test="supplier-price-review"]');
      await storedProposal.locator('[data-test="supplier-review-reference"]').fill(proposedRate.data.proposal_id);
      await storedProposal.locator('[data-test="supplier-review-load"]').click();
      const evidence = await storedProposal.locator('[data-test="supplier-review-evidence"]').innerText();
      check("real: a separate owner can review the exact proposal in Members, but an approval needs a reason",
        evidence.includes("10 → 11 EUR") && evidence.includes("3 outstanding units") &&
        evidence.includes("Synthetic supplier proposal in fixture") &&
        await storedProposal.locator('[data-test="supplier-review-approve"]').isDisabled());
      const proposalRead = url => url.origin === BASE && url.pathname.endsWith(".review_supplier_price_proposal")
        && url.searchParams.get("proposal_id") === proposedRate.data.proposal_id;
      let readCount = 0;
      const invalidRevisionOnce = async route => {
        assert.equal(route.request().method(), "GET");
        readCount++;
        if (readCount !== 1) return route.continue();
        const response = await route.fetch();
        assert.equal(response.status(), 200);
        const payload = await response.json();
        payload.message.price_revision = -1;
        return route.fulfill({ response, json: payload });
      };
      const attemptedApprovals = [];
      const recordApproval = request => {
        if (request.method() === "POST" && new URL(request.url()).pathname.endsWith(".approve_supplier_price_proposal")) {
          attemptedApprovals.push(request);
        }
      };
      reviewer.on("request", recordApproval);
      await reviewer.route(proposalRead, invalidRevisionOnce);
      try {
        await storedProposal.locator('[data-test="supplier-review-load"]').click();
        await storedProposal.getByRole("alert").waitFor();
        assert.equal(await storedProposal.locator('[data-test="supplier-review-evidence"]').count(), 0);
        assert.equal(await storedProposal.locator('[data-test="supplier-review-approve"]').count(), 0);
        await storedProposal.locator('[data-test="supplier-review-load"]').click();
        await storedProposal.locator('[data-test="supplier-review-evidence"]').getByText(/10 → 11 EUR/).waitFor();
        assert.equal(await storedProposal.locator('[data-test="supplier-review-approve"]').isDisabled(), true);
        assert.equal(readCount, 2);
        assert.equal(attemptedApprovals.length, 0);
        check("real: supplier price review hides a malformed revision and reopens the real proposal without approval", true);
      } finally {
        await reviewer.unroute(proposalRead, invalidRevisionOnce);
        reviewer.off("request", recordApproval);
      }
      // Do not approve in this browser journey. The seller invoice below must remain at its original value.
    } finally {
      await reviewerContext.close();
    }
    const previewHistory = two.locator('[data-test="supplier-receipt-history"]');
    await previewHistory.click();
    const previewLot = two.locator('[data-test="supplier-receipt-row"]').filter({ hasText: firstPart.data.stock_entry });
    const previewPosts = [];
    const countPreviewPosts = request => {
      const path = new URL(request.url()).pathname;
      if (request.method() === "POST" && path.includes("/api/method/smartstock.api.v1.")) {
        previewPosts.push(path.split(".").pop());
      }
    };
    admin.on("request", countPreviewPosts);
    try {
      const preview = await fixturePostReply(admin, "preview_supplier_bill",
        () => previewLot.locator('[data-test="supplier-bill-preview"]').click());
      const shown = await previewLot.locator('[data-test="supplier-bill-preview-result"]').innerText();
      check("real: Finance previews exactly two received units at their posted cost, without a bill or a stock write",
        preview.data.posted === false && preview.data.currency === "EUR" && preview.data.receipt_subtotal === "20.00" &&
        preview.data.lines.length === 1 && preview.data.lines[0].stock_entry === firstPart.data.stock_entry &&
        preview.data.lines[0].quantity === 2 && shown.includes("20.00 EUR") && shown.includes("Preview only") &&
        await two.locator('[data-test="invoice-save"]').count() === 0 &&
        JSON.stringify(previewPosts) === '["preview_supplier_bill"]');
      await previewLot.locator('[data-test="supplier-bill-preview-select"]').click();
      const quantity = previewLot.locator('[data-test="supplier-bill-preview-quantity"]');
      for (const invalid of ["٣", "١٫٥", "٠"]) {
        await quantity.fill(invalid);
        await previewLot.locator('[data-test="supplier-bill-preview-selected"]').click();
        await previewLot.locator('[data-test="supplier-bill-preview-quantity-error"]').waitFor();
        assert.equal(previewPosts.length, 1);
      }
      await quantity.fill("١");
      const selected = await fixturePostReply(admin, "preview_supplier_bill",
        () => previewLot.locator('[data-test="supplier-bill-preview-selected"]').click());
      const selectedSubtotal = await previewLot.locator('[data-test="supplier-bill-preview-total"]').innerText();
      const selectedLine = await previewLot.locator('[data-test="supplier-bill-preview-result-line"] bdi').allInnerTexts();
      check("real: Arabic keypad quantity previews one received supplier unit without posting a bill",
        selected.body.lines.length === 1 && selected.body.lines[0].quantity === 1 &&
        selected.data.posted === false && selected.data.lines[0].quantity === 1 && selected.data.receipt_subtotal === "10.00" &&
        selectedSubtotal === "10.00 EUR" && JSON.stringify(previewPosts) === '["preview_supplier_bill","preview_supplier_bill"]');
      check("real: supplier bill preview displays the exact SKU, selected quantity, original rate, and line subtotal",
        selectedLine.join("|") === `RAM-001|1|${selected.data.lines[0].unit_rate} EUR|10.00 EUR`);
      // Keep native receipt and price evidence intact; alter only the mock browser reply.
      const previewEndpoint = url => url.pathname.endsWith(".preview_supplier_bill");
      await admin.route(previewEndpoint, async route => {
        const response = await route.fetch();
        const body = await response.json();
        assert(response.ok() && body.message?.receipt_subtotal === "10.00");
        await route.fulfill({ response, json: { ...body, message: { ...body.message, receipt_subtotal: "10.01" } } });
      }, { times: 1 });
      const showSelected = previewLot.locator('[data-test="supplier-bill-preview-selected"]');
      await showSelected.click();
      await previewLot.getByRole("alert").waitFor();
      assert.equal(await previewLot.locator('[data-test="supplier-bill-preview-result"]').count(), 0);
      const corrected = await fixturePostReply(admin, "preview_supplier_bill", () => showSelected.click());
      const recoveredTotal = previewLot.locator('[data-test="supplier-bill-preview-total"]');
      await recoveredTotal.waitFor();
      assert.equal(await recoveredTotal.innerText(), "10.00 EUR");
      check("real: supplier preview hides a mismatched subtotal and rereads the same lot without billing",
        corrected.data.receipt_subtotal === "10.00" && JSON.stringify(corrected.body) === JSON.stringify(selected.body) &&
        await two.locator('[data-test="invoice-save"]').count() === 0 && previewPosts.length === 4 &&
        previewPosts.every(method => method === "preview_supplier_bill"));
    } finally {
      admin.off("request", countPreviewPosts);
      await previewHistory.click();
    }
    await two.locator('[data-test="order-shelf"]').selectOption({ label: "B-03" });
    await two.locator('[data-test="part-qty"]').first().fill("2");
    // Send the exact same delivery twice while both HTTPS requests are in flight.
    // Each request gets a real backend response; the app handles only the first.
    const supplierReceiptURL = url => url.pathname.endsWith(".receive_supplier_order");
    let concurrentPart;
    await admin.route(supplierReceiptURL, async route => {
      try {
        assert.equal(route.request().method(), "POST");
        const [first, second] = await Promise.all([route.fetch({ timeout: 30000 }), route.fetch({ timeout: 30000 })]);
        concurrentPart = { status: second.status(), data: (await second.json()).message };
        await route.fulfill({ response: first });
      } catch (error) {
        console.log("concurrent supplier fixture failed:", String(error).slice(0, 250));
        await route.abort();
      }
    }, { times: 1 });
    const secondPart = await receivePart();
    check("real: simultaneous submissions of the same supplier receipt return one stock entry",
      concurrentPart?.status === 200 && !!secondPart.data.stock_entry &&
      concurrentPart.data?.stock_entry === secondPart.data.stock_entry);
    await admin.waitForFunction(() => [...document.querySelectorAll('[data-test="supplier-order"]')].pop()?.textContent?.includes("4/5"), null, { timeout: 45000 });
    check("real: a separate delivery of the same quantity creates a different stock entry", !!secondPart.data.stock_entry &&
      secondPart.data.stock_entry !== firstPart.data.stock_entry && secondPart.body.reference !== firstPart.body.reference);
    await two.locator('[data-test="order-shelf"]').selectOption({ label: "A-01" });
    const fullRemainder = await fixturePostReply(admin, "receive_supplier_order",
      () => two.locator('[data-test="order-receive"]').click(), { loseReply: true });
    assert.ok(fullRemainder.data.stock_entry);
    await admin.locator('[data-test="supplier-receipt-pending"]').waitFor({ timeout: 30000 });
    await admin.reload();
    await admin.click('[data-test="catalog-tab-orders"]');
    await admin.locator('[data-test="supplier-receipt-pending"]').waitFor({ timeout: 45000 });
    const recoveredRemainder = await fixturePostReply(admin, "receive_supplier_order",
      () => admin.locator('[data-test="supplier-receipt-retry"]').click());
    assert.deepEqual(recoveredRemainder.body, fullRemainder.body);
    await admin.locator('[data-test="supplier-receipt-pending"]').waitFor({ state: "hidden" });
    await two.locator('[data-test="invoice-amount"]').waitFor({ timeout: 45000 });
    check("real: retrying all remaining stock after a lost reply reuses the original entry",
      recoveredRemainder.data.status === "received" && recoveredRemainder.data.stock_entry === fullRemainder.data.stock_entry);
    await two.locator('[data-test="supplier-receipt-history"]').click();
    const history = two.locator('[data-test="supplier-receipt-row"]');
    await history.first().waitFor({ timeout: 30000 });
    const stockEntries = await history.allInnerTexts();
    check("real: supplier history distinguishes separate deliveries but does not duplicate a replay", stockEntries.length === 3 &&
      [firstPart, secondPart, fullRemainder].every(receipt =>
        stockEntries.filter(entry => entry.includes(receipt.data.stock_entry)).length === 1));
    await admin.fill('[data-test="supplier-order-search"]', firstPart.data.stock_entry.toLowerCase());
    await admin.selectOption('[data-test="supplier-order-status"]', "received");
    check("real: the oldest receipt identifies its received supplier order after later receipts",
      (await admin.locator('[data-test="supplier-order"]').count()) === 1 &&
      (await admin.locator('[data-test="supplier-order"]').innerText()).includes("SMOKE-2 × 3"));
    await admin.click('[data-test="supplier-order-clear-filters"]');

    await two.locator('[data-test="invoice-amount"]').fill("65");
    await two.locator('[data-test="invoice-ref"]').fill("SMOKE-INV-1");
    await two.locator('[data-test="invoice-save"]').click();
    await two.locator('[data-test="order-invoice"]').waitFor({ timeout: 45000 });
    check("real: the supplier invoice (5 x 10 + 3 x 5 = 65) is recorded", (await two.innerText()).includes("SMOKE-INV-1"));
    let returnPosts = 0;
    // The catalog administrator can manage receipts but has no warehouse assignments
    // in this fixture. Read stock in the existing receiver session assigned both shelves.
    const readReturnBalances = () => page.evaluate(async scopes => Promise.all(scopes.map(async scope => {
      const params = new URLSearchParams(scope);
      const response = await fetch("/api/method/smartstock.api.v1.list_balances?" + params, { cache: "no-store" });
      if (!response.ok) throw new Error("Fixture return balance failed: HTTP " + response.status);
      return Number((await response.json()).message.balances[0]?.total_quantity ?? 0);
    })), [firstPart, secondPart].map(({ body }) => ({
      company_id: body.company_id, product_id: body.lines[0].product_id, location_id: body.location_id,
    })));
    const beforeReturn = await readReturnBalances();
    assert.ok(beforeReturn[0] >= 3 && beforeReturn[1] >= 2, "The assigned receiver must see the quantities to be returned");
    const countReturnPosts = request => {
      if (request.method() === "POST" && new URL(request.url()).pathname.endsWith(".reverse_supplier_order")) returnPosts++;
    };
    admin.on("request", countReturnPosts);
    await two.locator('[data-test="order-return"]').click();
    const review = two.locator('[data-test="supplier-return-review"]');
    await review.waitFor();
    const shelfLines = review.locator('[data-test="supplier-return-shelf-line"]');
    await shelfLines.first().waitFor();
    const reviewed = await shelfLines.allInnerTexts();
    const invoiceEffect = await review.locator('[data-test="supplier-return-invoice-effect"]').innerText();
    await review.locator('[data-test="supplier-return-dismiss"]').click();
    await review.waitFor({ state: "hidden" });
    check("real: reviewing and keeping a supplier order does not post a return",
      returnPosts === 0 && reviewed.length === 3 &&
      reviewed.some(line => line.includes("A-01") && line.includes("RAM-001 × 3")) &&
      reviewed.some(line => line.includes("B-03") && line.includes("RAM-001 × 2")) &&
      reviewed.some(line => line.includes("A-01") && line.includes("SMOKE-2 × 3")) &&
      invoiceEffect.includes("SMOKE-INV-1") && await two.locator('[data-test="order-invoice"]').isVisible());
    // In an isolated tab, an interruption before transport must not release the hold.
    // Re-open the original tab only for the independent after-commit exercise below.
    const beforeReturnTab = await adminCtx.newPage();
    try {
      const orderId = fullRemainder.data.order_id;
      const companyId = fullRemainder.body.company_id;
      assert.ok(orderId && companyId);
      await beforeReturnTab.goto(admin.url());
      await beforeReturnTab.click('[data-test="catalog-tab-orders"]');
      const search = beforeReturnTab.locator('[data-test="supplier-order-search"]');
      await search.fill(orderId);
      const isolatedOrder = beforeReturnTab.locator('[data-test="supplier-order"]');
      await isolatedOrder.locator('[data-test="order-invoice"]').waitFor();
      await isolatedOrder.locator('[data-test="order-return"]').click();
      const confirmInTab = isolatedOrder.locator('[data-test="supplier-return-confirm"]:enabled');
      await confirmInTab.waitFor();
      let sentBeforeTransport = 0;
      beforeReturnTab.on("request", request => {
        if (isFixturePost(request, "reverse_supplier_order")) ++sentBeforeTransport;
      });
      await beforeReturnTab.evaluate(() => {
        const normal = window.fetch.bind(window);
        window.fetch = (url, options) => {
          if (options?.method === "POST" && new URL(url, location.href).pathname.endsWith(".reverse_supplier_order")) {
            window.fetch = normal;
            return Promise.reject(new TypeError("Fixture supplier return interrupted before transport"));
          }
          return normal(url, options);
        };
      });
      await confirmInTab.click();
      const pending = beforeReturnTab.locator('[data-test="supplier-return-hold"]');
      await pending.getByText(orderId, { exact: true }).waitFor();
      await beforeReturnTab.reload();
      await beforeReturnTab.click('[data-test="catalog-tab-orders"]');
      await pending.getByText(orderId, { exact: true }).waitFor();
      await search.fill(orderId);
      await beforeReturnTab.evaluate(({ companyId, orderId }) => {
        const normal = window.fetch.bind(window);
        window.fetch = (input, options) => {
          const url = new URL(input, location.href);
          if ((options?.method ?? "GET") === "GET" && url.pathname.endsWith(".list_supplier_orders") &&
              url.searchParams.get("company_id") === companyId && url.searchParams.get("order_id") === orderId) {
            window.fetch = normal;
            return Promise.reject(new TypeError("Fixture supplier return status could not be read"));
          }
          return normal(input, options);
        };
      }, { companyId, orderId });
      const state = pending.locator('[data-test="supplier-return-read-result"]');
      await pending.locator('[data-test="supplier-return-check"]').click();
      await state.getByText("Could not check the recorded status.", { exact: false }).waitFor();
      assert(await isolatedOrder.locator('[data-test="order-return"]').isDisabled());
      assert.equal(sentBeforeTransport, 0);
      const [response] = await Promise.all([
        beforeReturnTab.waitForResponse(reply => {
          const url = new URL(reply.url());
          return reply.request().method() === "GET" && url.pathname.endsWith(".list_supplier_orders") &&
            url.searchParams.get("company_id") === companyId && url.searchParams.get("order_id") === orderId;
        }),
        pending.locator('[data-test="supplier-return-check"]').click(),
      ]);
      assert.ok(response.ok());
      const recorded = (await response.json()).message.orders;
      assert.equal(recorded.length, 1);
      assert.equal(recorded[0].order_id, orderId);
      assert.equal(recorded[0].status, "received");
      assert.ok(!recorded[0].return_stock_entry && !recorded[0].purchase_credit);
      await state.getByText("The status check did not confirm a matching return.", { exact: false }).waitFor();
      await pending.locator('[data-test="supplier-return-check"]:enabled').waitFor();
      assert(await isolatedOrder.locator('[data-test="order-return"]').isDisabled());
      assert.equal(await beforeReturnTab.locator('[data-test="supplier-return-recovered"]').count(), 0);
      assert.equal(sentBeforeTransport, 0);
      assert.deepEqual(await readReturnBalances(), beforeReturn);
      check("real: supplier return interrupted before transport stays held after reload without moving stock or sending a return", true);
      check("real: supplier return distinguishes unavailable status from a successful read with no return without replaying", true);
    } finally {
      await beforeReturnTab.close();
    }
    await two.locator('[data-test="order-return"]').click();
    const lostReturn = await fixturePostReply(admin, "reverse_supplier_order",
      () => review.locator('[data-test="supplier-return-confirm"]').click(), { replaceReplyStatus: 503 });
    const postedReturn = lostReturn.data;
    assert.equal(postedReturn.status, "returned");
    assert.ok(postedReturn.return_stock_entry);
    assert.ok(!postedReturn.purchase_invoice && !postedReturn.purchase_credit,
      "This fixture must record a bill reference without a native payable");
    const returnHold = admin.locator('[data-test="supplier-return-hold"]');
    await returnHold.getByText(postedReturn.order_id, { exact: true }).waitFor();
    await admin.reload();
    await admin.click('[data-test="catalog-tab-orders"]');
    await returnHold.getByText(postedReturn.order_id, { exact: true }).waitFor();
    const [readback] = await Promise.all([
      admin.waitForResponse(response => {
        const url = new URL(response.url());
        return response.request().method() === "GET" && url.pathname.endsWith(".list_supplier_orders") &&
          url.searchParams.get("company_id") === lostReturn.body.company_id &&
          url.searchParams.get("order_id") === postedReturn.order_id;
      }),
      returnHold.locator('[data-test="supplier-return-check"]').click(),
    ]);
    assert.ok(readback.ok());
    const recorded = (await readback.json()).message.orders;
    assert.equal(recorded.length, 1);
    assert.equal(recorded[0].order_id, postedReturn.order_id);
    assert.equal(recorded[0].return_stock_entry, postedReturn.return_stock_entry);
    assert.ok(!recorded[0].purchase_credit);
    const recovered = admin.locator('[data-test="supplier-return-recovered"]');
    await recovered.getByText(postedReturn.return_stock_entry, { exact: true }).waitFor();
    await recovered.getByText("supplier credit not verified", { exact: false }).waitFor();
    await returnHold.waitFor({ state: "detached" });
    assert.equal(returnPosts, 1);
    await two.locator('[data-test="order-invoice-voided"]').waitFor({ timeout: 45000 });
    const visibleReturn = await two.locator('[data-test="supplier-return-stock-entry"] bdi').innerText();
    check("real: supplier return displays its posted inventory reference, not a receipt reference",
      visibleReturn === postedReturn.return_stock_entry &&
      postedReturn.stock_entry === fullRemainder.data.stock_entry &&
      ![firstPart, secondPart, fullRemainder].some(receipt => receipt.data.stock_entry === visibleReturn));
    await admin.selectOption('[data-test="supplier-order-status"]', "returned");
    const returnsFound = [];
    for (const reference of [firstPart.data.stock_entry, visibleReturn]) {
      await admin.fill('[data-test="supplier-order-search"]', reference);
      const matched = admin.locator('[data-test="supplier-order"]');
      returnsFound.push((await matched.count()) === 1 && (await matched.innerText()).includes("SMOKE-INV-1"));
    }
    check("real: original receipt and return movement both identify the same returned order", returnsFound.every(Boolean));
    await admin.click('[data-test="supplier-order-clear-filters"]');
    admin.off("request", countReturnPosts);
    assert.equal(returnPosts, 1);
    const removedFromPreviewShelves = async () => {
      const balances = await readReturnBalances();
      return beforeReturn[0] - balances[0] === 3 && beforeReturn[1] - balances[1] === 2;
    };
    let exactReturn = false;
    for (let read = 0; read < 8 && !exactReturn; read++) {
      if (read) await admin.waitForTimeout(500);
      exactReturn = await removedFromPreviewShelves();
    }
    if (!exactReturn) console.log("fixture return balances before/after:", JSON.stringify([beforeReturn, await readReturnBalances()]));
    check("real: confirming one supplier return removes the previewed quantity from each receipt shelf", exactReturn);
    check("real: supplier return after a temporary server error recovers the stock voucher without a second write or credit claim",
      exactReturn && returnPosts === 1);
    check("real: returning the invoiced order voids the invoice", (await two.innerText()).includes("returned"));
    await stage("real-catalog-supplier-voided");

    // With three units open, either delivery can receive two, but not both.
    await admin.selectOption('[data-test="order-supplier"]', { label: "Smoke Supplier" });
    await admin.selectOption('[data-test="order-product"]', { label: "SMOKE-2 · Smoke second" });
    await admin.fill('[data-test="order-qty"]', "3");
    await admin.click('[data-test="order-add"]');
    const raceOrder = admin.locator('[data-test="supplier-order"]').filter({
      has: admin.locator('[data-test="order-cancel"]'),
    });
    await raceOrder.locator('[data-test="order-shelf"]').selectOption({ index: 1 });
    await raceOrder.locator('[data-test="part-line"]').filter({ hasText: "SMOKE-2" }).locator('[data-test="part-qty"]').fill("2");
    const staleTab = await adminCtx.newPage();
    await staleTab.goto(admin.url());
    await staleTab.click('[data-test="catalog-tab-orders"]');
    const staleCancel = staleTab.locator('[data-test="order-cancel"]');
    await staleCancel.waitFor();
    let raceResults;
    await admin.route(supplierReceiptURL, async route => {
      try {
        const original = route.request().postDataJSON();
        assert.equal(original.lines[0].quantity, 2);
        assert.equal(original.lines.length, 1);
        const other = { ...original, reference: `SMOKE-RACE-${randomUUID()}` };
        const responses = await Promise.all([
          route.fetch({ timeout: 30000 }),
          route.fetch({ postData: other, timeout: 30000 }),
        ]);
        raceResults = await Promise.all(responses.map(async response => ({ status: response.status(), body: await response.json() })));
        // Forward only this tab's response. The winning concurrent request can have a different reference.
        await route.fulfill({ response: responses[0] });
      } catch (error) {
        console.log("competing supplier fixture failed:", String(error).slice(0, 250));
        await route.abort();
      }
    }, { times: 1 });
    const [raceResponse] = await Promise.all([
      admin.waitForResponse(response => supplierReceiptURL(new URL(response.url())) &&
        response.request().method() === "POST"),
      raceOrder.locator('[data-test="order-receive-part"]').click(),
    ]);
    assert.equal(raceResponse.status(), raceResults?.[0]?.status);
    const accepted = raceResults?.filter(result => result.status >= 200 && result.status < 300) ?? [];
    assert.equal(accepted.length, 1);
    const winner = { body: raceResponse.request().postDataJSON(), data: accepted[0].body.message };
    await admin.locator('[data-test="supplier-receipt-pending"]').waitFor({ state: "hidden" });
    await admin.locator('[data-test="supplier-order"]').filter({ hasText: "SMOKE-2 × 2/3" }).waitFor();
    const rejected = raceResults?.filter(result => result.status === 409 && result.body.error?.code === "receipt_exceeds_order") ?? [];
    // Read the persisted history for the acknowledged order. The draft-only locator
    // no longer matches after the winning receipt moves the order to Partial.
    const readRaceHistory = () => admin.evaluate(async scope => {
      const params = new URLSearchParams(scope);
      const response = await fetch("/api/method/smartstock.api.v1.list_supplier_receipts?" + params);
      if (!response.ok) throw new Error("Fixture supplier history failed: HTTP " + response.status);
      return (await response.json()).message.receipts;
    }, { company_id: winner.body.company_id, order_id: winner.body.order_id });
    const [staleResponse] = await Promise.all([
      staleTab.waitForResponse(response => new URL(response.url()).pathname.endsWith(".reverse_supplier_order")),
      staleCancel.click(),
    ]);
    const staleReply = await staleResponse.json();
    await staleTab.locator('[data-test="catalog-error"]').waitFor();
    await staleTab.locator('[data-test="supplier-order"]').filter({ hasText: "SMOKE-2 × 2/3" }).waitFor();
    check("real: a stale cancel after another tab receives stock is not applied as a return",
      staleResponse.status() === 409 && staleReply.error?.code === "supplier_order_changed" &&
      staleResponse.request().postDataJSON()?.action === "cancel");
    await staleTab.close();
    const raceHistory = await readRaceHistory();
    const contested = winner.data.lines[0];
    check("real: competing supplier deliveries cannot exceed the open quantity",
      rejected.length === 1 && winner.data.status === "partial" && winner.data.lines.length === 1 &&
      contested?.received_quantity === 2 && contested.remaining_quantity === 1 &&
      raceHistory.length === 1 && raceHistory[0].stock_entry === winner.data.stock_entry);
    await admin.reload();
    await admin.click('[data-test="catalog-tab-orders"]');
    const oneProduct = admin.locator('[data-test="supplier-order"]').filter({ hasText: "SMOKE-2 × 2/3" });
    await oneProduct.locator('[data-test="order-shelf"]').selectOption({ index: 1 });
    const finalSingle = await fixturePostReply(admin, "receive_supplier_order",
      () => oneProduct.locator('[data-test="order-receive"]').click());
    const finishedHistory = await readRaceHistory();
    check("real: a single-product supplier order receives its final unit after a reload",
      finalSingle.data.status === "received" && finalSingle.body.lines[0].quantity === 1 &&
      finalSingle.data.lines[0].received_quantity === 3 && finalSingle.data.lines[0].remaining_quantity === 0 &&
      finalSingle.data.stock_entry !== winner.data.stock_entry && finishedHistory.length === 2 &&
      [winner, finalSingle].every(receipt => finishedHistory.some(row => row.stock_entry === receipt.data.stock_entry)));

    const draftCountBeforeSuggestion = await admin.locator('[data-test="supplier-order"]').count();
    await replenishment.getByRole("button", { name: "Stock replenishment", exact: true }).click();
    const suggest = replenishment.getByRole("button", { name: /^Draft order for / });
    const proposed = await fixturePostReply(admin, "create_reorder_draft", () => suggest.click(), { replaceReplyStatus: 503 });
    await replenishment.locator('[data-test="reorder-draft-pending"]').waitFor();
    await admin.reload();
    await admin.click('[data-test="catalog-tab-orders"]');
    await replenishment.locator('[data-test="reorder-draft-pending"]').waitFor();
    const replayed = await fixturePostReply(admin, "create_reorder_draft",
      () => replenishment.locator('[data-test="reorder-draft-retry"]').click());
    await replenishment.locator('[data-test="reorder-draft-saved"]').waitFor();
    await admin.waitForFunction(count => document.querySelectorAll('[data-test="supplier-order"]').length === count,
      draftCountBeforeSuggestion + 1, { timeout: 45000 });
    await coverage.filter({ hasText: new RegExp(`Incoming: ${proposed.body.quantity}$`) }).waitFor({ timeout: 45000 });
    assert.deepEqual(replayed.body, proposed.body);
    check("real: a temporary reorder draft error survives reload and counts one incoming draft",
      replayed.data.order_id === proposed.data.order_id && (await suggest.count()) === 0);
    await admin.fill('[data-test="supplier-order-search"]', "  smoke-inv-1  ");
    await admin.selectOption('[data-test="supplier-order-status"]', "draft");
    await admin.locator('[data-test="supplier-orders-no-match"]').waitFor();
    await admin.selectOption('[data-test="supplier-order-status"]', "returned");
    await admin.locator('[data-test="supplier-return-stock-entry"]').waitFor();
    check("real: supplier order filters combine status and invoice reference",
      (await admin.locator('[data-test="supplier-order"]').count()) === 1 &&
      (await admin.locator('[data-test="supplier-order"]').innerText()).includes("SMOKE-INV-1"));
    await admin.click('[data-test="supplier-order-clear-filters"]');
    await admin.waitForFunction(count => document.querySelectorAll('[data-test="supplier-order"]').length === count,
      draftCountBeforeSuggestion + 1, { timeout: 30000 });

    // Model the first Catalog page omitting one product while keeping the order API real.
    const productList = url => url.pathname.endsWith(".list_products");
    let catalogPagesWithoutSku = 0;
    await admin.route(productList, async route => {
      const request = new URL(route.request().url());
      if (request.searchParams.has("search")) return route.continue();
      const response = await route.fetch();
      const payload = await response.json();
      const initial = payload.message.products;
      const products = initial.filter(product => product.sku !== "SMOKE-2");
      if (products.length < initial.length) catalogPagesWithoutSku++;
      await route.fulfill({ response, json: { ...payload, message: { ...payload.message, products } } });
    });
    try {
      const draftRead = admin.waitForResponse(response => {
        const url = new URL(response.url());
        return url.pathname.endsWith(".workspace_preference") && url.searchParams.get("category") === "purchase";
      });
      await admin.reload();
      await admin.click('[data-test="catalog-tab-orders"]');
      const preference = (await (await draftRead).json()).message;
      const draftPicker = admin.locator('[data-test="order-product"]');
      await draftPicker.waitFor();
      const restoredSku = preference.revision ? preference.value?.fields?.orderProduct?.product_id : null;
      if (restoredSku) {
        // A restored draft legitimately keeps its selected SKU outside the
        // first Catalog page. Clear it only after restoration finishes.
        await admin.waitForFunction(id => document.querySelector('[data-test="order-product"]')?.value === id, restoredSku);
        await draftPicker.selectOption("");
      }
      await admin.locator('[data-test="supplier-order-search"]').waitFor();
      await admin.fill('[data-test="supplier-order-search"]', "smoke-2");
      await admin.selectOption('[data-test="supplier-order-status"]', "returned");
      const matched = admin.locator('[data-test="supplier-order"]');
      await matched.first().waitFor();
      const returnedRows = await matched.allInnerTexts();
      const initialChoices = await admin.locator('[data-test="order-product"] option').allTextContents();
      const outsideCatalog = catalogPagesWithoutSku > 0 && initialChoices.length > 1 &&
        initialChoices.every(label => !label.includes("SMOKE-2"));
      const returnedOrderMatches = returnedRows.length === 1 && returnedRows[0].includes("SMOKE-2 × 3") &&
        returnedRows[0].includes(postedReturn.return_stock_entry);
      if (!outsideCatalog || !returnedOrderMatches) console.log("synthetic off-page supplier evidence", {
        catalogPagesWithoutSku, initialChoiceCount: initialChoices.length,
        skuInitiallyVisible: initialChoices.some(label => label.includes("SMOKE-2")),
        returnedRows: returnedRows.length, returnedOrderMatches,
      });
      check("real: supplier orders show and find a SKU outside the initial Catalog response", outsideCatalog && returnedOrderMatches);

      await admin.click('[data-test="supplier-order-clear-filters"]');
      await admin.selectOption('[data-test="order-supplier"]', { label: "Smoke Supplier" });
      const skuSearch = admin.locator('[data-test="supplier-draft-sku-search"]');
      const searchResponse = admin.waitForResponse(response => {
        const query = new URL(response.url());
        return query.pathname.endsWith(".list_products") && query.searchParams.get("search") === "smoke-2" &&
          query.searchParams.get("active") === "1";
      });
      await skuSearch.fill("smoke-2");
      const found = (await (await searchResponse).json()).message.products[0];
      assert.equal(found.sku, "SMOKE-2");
      await admin.selectOption('[data-test="order-product"]', found.product_id);
      await skuSearch.fill("no-matching-product");
      await admin.locator('[data-test="supplier-draft-search-empty"]').waitFor();
      assert.equal(await admin.locator('[data-test="order-product"]').inputValue(), found.product_id);
      await admin.fill('[data-test="order-qty"]', "2");
      await admin.click('[data-test="order-add-line"]');
      await admin.locator('[data-test="order-line"]').filter({ hasText: /SMOKE-2 × 2/ }).waitFor();
      const offPageDraft = await fixturePostReply(admin, "create_supplier_order", () => admin.click('[data-test="order-add"]'));
      check("real: a manual supplier draft can select an active SKU outside the first Catalog page",
        offPageDraft.body.lines.length === 1 && offPageDraft.body.lines[0].product_id === found.product_id &&
        offPageDraft.data.lines[0].sku === "SMOKE-2" && offPageDraft.data.lines[0].quantity === 2);

      const receiptRow = admin.locator('[data-test="supplier-order"]')
        .filter({ hasText: /Smoke Supplier · SMOKE-2 × 2 · Draft/i });
      await receiptRow.locator('[data-test="order-shelf"]').selectOption({ index: 1 });
      const partQuantity = receiptRow.locator('[data-test="part-qty"]');
      await partQuantity.fill("3");
      await receiptRow.locator('[data-test="order-receive-part"]').click();
      const receiptWarning = await receiptRow.locator('[data-test="part-input-error"]').innerText();
      check("real: an invalid partial receipt names its SKU even outside the first Catalog page",
        receiptWarning.includes("SMOKE-2") && !receiptWarning.includes(found.product_id));
      await partQuantity.fill("");

      const isRulesRead = response => new URL(response.url()).pathname.endsWith(".reorder_rules") &&
        response.request().method() === "GET";
      const initialRules = admin.waitForResponse(isRulesRead);
      await replenishment.getByRole("button", { name: "Stock replenishment", exact: true }).click();
      await (await initialRules).json();
      const rulePicker = replenishment.locator('[data-test="reorder-product"]');
      assert.ok((await rulePicker.locator("option").allTextContents()).every(label => !label.includes("SMOKE-2")));
      const ruleSearch = replenishment.locator('[data-test="reorder-sku-search"]');
      await ruleSearch.fill("smoke-2");
      await rulePicker.selectOption(found.product_id);
      const supplierSelect = replenishment.getByRole("combobox").nth(1);
      await supplierSelect.selectOption({ label: "Smoke Supplier" });
      await replenishment.getByLabel("Minimum stock").fill("١١");
      const reorderTarget = replenishment.getByLabel("Target stock");
      const reorderSave = replenishment.locator('[data-test="reorder-save"]');
      await reorderTarget.fill("١١");
      assert(await reorderSave.isDisabled());
      await reorderTarget.fill("٢٣");
      await replenishment.getByLabel("Supplier lead time in days").fill("۴");
      await ruleSearch.fill("no-matching-reorder-sku");
      await replenishment.locator('[data-test="reorder-search-empty"]').waitFor();
      assert.equal(await rulePicker.inputValue(), found.product_id);
      const rulesRead = admin.waitForResponse(isRulesRead);
      const savedRule = await fixturePostReply(admin, "set_reorder_rule",
        () => replenishment.getByRole("button", { name: "Save", exact: true }).click());
      const rules = (await (await rulesRead).json()).message.rules;
      const retrieved = rules.find(rule => rule.product_id === found.product_id);
      check("real: Arabic keypad replenishment thresholds save and reload for a SKU outside the first Catalog page",
        savedRule.body.product_id === found.product_id && retrieved?.sku === "SMOKE-2" &&
        retrieved.supplier_id === savedRule.body.supplier_id && retrieved.minimum === 11 &&
        retrieved.target === 23 && retrieved.lead_days === 4);
      const remove = replenishment.getByRole("button", { name: "Remove replenishment rule", exact: true });
      const retryRules = replenishment.locator('[data-test="replenishment-retry"]');
      let removalWrites = 0;
      const countRemoval = request => { if (isFixturePost(request, "set_reorder_rule")) removalWrites++; };
      admin.on("request", countRemoval);
      try {
        const removed = await fixturePostReply(admin, "set_reorder_rule", () => remove.click(),
          { failNextRead: "reorder_rules" });
        assert.equal(removed.data.product_id, found.product_id);
        assert.deepEqual(removed.body, { company_id: savedRule.body.company_id, product_id: found.product_id });
        await retryRules.waitFor({ timeout: 30000 });
        const readError = replenishment.locator('[data-test="replenishment-refresh-error"]').getByRole("alert");
        assert.match(await readError.innerText(), /replenishment rule change was saved/);
        assert.equal(await replenishment.getByRole("button", { name: "Save", exact: true }).isDisabled(), true);
        const [recovered] = await Promise.all([
          admin.waitForResponse(response => isRulesRead(response) && response.ok(), { timeout: 30000 }),
          retryRules.click(),
        ]);
        const current = (await recovered.json()).message.rules;
        await retryRules.waitFor({ state: "detached" });
        await remove.waitFor({ state: "detached" });
        await replenishment.getByRole("button", { name: "SMOKE-2", exact: true }).waitFor({ state: "hidden" });
        check("real: an acknowledged replenishment removal reloads the same company and clears the old fields without another write",
          new URL(recovered.url()).searchParams.get("company_id") === removed.body.company_id &&
          current.every(rule => rule.product_id !== found.product_id) &&
          await rulePicker.inputValue() === found.product_id &&
          await supplierSelect.inputValue() === "" &&
          await replenishment.getByLabel("Minimum stock").inputValue() === "0" &&
          await replenishment.getByLabel("Target stock").inputValue() === "1" &&
          await replenishment.getByLabel("Supplier lead time in days").inputValue() === "0" &&
          await remove.count() === 0 && removalWrites === 1);
      } finally { admin.off("request", countRemoval); }
    } finally {
      await admin.unroute(productList);
    }
  } catch (error) {
    console.log("catalog flow failed:", String(error).slice(0, 300));
    console.log((await admin.locator("body").innerText()).slice(0, 600));
    await stage("real-catalog-failed");
    check("real: catalog supplier flow", false);
  }
}

// Orders flow as the fixture administrator: import, reserve, pick, dispatch and both printouts, on the real backend.
{
  const adminCtx = await smokeContext({ ignoreHTTPSErrors: true, viewport: { width: 900, height: 1100 } });
  const admin = await adminCtx.newPage();
  const stage = async (name) => { try { await admin.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: true }); } catch {} };
  try {
    await admin.goto(`${BASE}/smartstock`);
    await admin.waitForSelector('[data-test="signin"]', { timeout: 30000 });
    await admin.fill('[data-test="usr"]', process.env.SMOKE_ADMIN ?? "administrator@smartstock.example.com");
    await admin.fill('[data-test="pwd"]', PASSWORD);
    await admin.click('[data-test="signin-submit"]');
    await admin.waitForSelector('[data-test="nav-orders"]', { timeout: 45000 });
    await admin.route(url => url.pathname.endsWith(".list_import_reviews"), route => route.abort("failed"), { times: 1 });
    await admin.click('[data-test="nav-orders"]');
    await admin.click('[data-test="tab-sellerFiles"]');
    await admin.waitForSelector('[data-test="import-file"]', { timeout: 30000 });
    await admin.locator('[data-test="review-error"]').waitFor();
    check("real: a failed import review read leaves the orders screen available",
      (await admin.locator('[data-test="import-file"]').count()) === 1 &&
      (await admin.locator('[data-test="orders-refresh-error"]').count()) === 0);
    await admin.click('[data-test="review-refresh"]');
    await admin.locator('[data-test="review-error"]').waitFor({ state: "hidden" });
    const H = "order-id\torder-item-id\tpurchase-date\tsku\tquantity-purchased";
    await admin.fill('[data-test="import-seller"]', "Smoke Seller");
    await admin.fill('[data-test="import-marketplace"]', "DE");
    let importPosts = 0;
    const recordImport = request => {
      if (request.method() === "POST" && new URL(request.url()).pathname.endsWith(".import_orders")) importPosts++;
    };
    admin.on("request", recordImport);
    const [template] = await Promise.all([
      admin.waitForEvent("download"), admin.click('[data-test="import-template"]'),
    ]);
    const header = readFileSync(await template.path(), "utf8").trim();
    check("real: the order template has the required CSV headers and no data rows", header === H.replaceAll("\t", ",") && importPosts === 0);
    const csv = header + "\nSMOKE-100-1,i1,2026-12-01,RAM-001,1";
    await admin.locator('[data-test="import-picker"]').setInputFiles({ name: "synthetic-order.csv", mimeType: "text/csv", buffer: Buffer.from(csv) });
    await admin.waitForFunction(value => document.querySelector('[data-test="import-file"]')?.value === value, csv);
    check("real: selecting a local order file fills the draft without importing", importPosts === 0);
    admin.off("request", recordImport);
    let importSaves = 0;
    const countImportSaves = request => {
      if (isFixturePost(request, "import_orders") && request.postDataJSON().dry_run === "0") ++importSaves;
    };
    admin.on("request", countImportSaves);
    const saved = await fixturePostReply(admin, "import_orders", () => admin.click('[data-test="import-run"]'), { replaceReplyStatus: 503 });
    const unconfirmed = admin.locator('[data-test="import-unconfirmed"]');
    await admin.locator('[data-test="tab-sellerFiles"]').click();
    await unconfirmed.waitFor();
    check("real: a seller import after a temporary server error keeps the original draft for a read-only check",
      saved.data.orders_new === 1 && await admin.inputValue('[data-test="import-file"]') === csv);
    await admin.reload();
    await admin.locator('[data-test="tab-sellerFiles"]').click();
    await unconfirmed.waitFor();
    assert.equal(await admin.inputValue('[data-test="import-file"]'), "");
    const marker = await admin.evaluate(() => {
      const key = Object.keys(sessionStorage).find(key => key.startsWith("smartstock:pending-seller-import:"));
      return key ? sessionStorage.getItem(key) : "";
    });
    assert.match(marker ?? "", /^[a-f0-9]{64}$/);
    await admin.fill('[data-test="import-seller"]', saved.body.seller_account);
    await admin.fill('[data-test="import-marketplace"]', saved.body.marketplace);
    await admin.fill('[data-test="import-file"]', csv + "\nSMOKE-UNMATCHED-COPY,i1,2026-12-01,RAM-001,1");
    let wrongFileRequests = 0;
    const observeWrongFile = request => { if (isFixturePost(request, "import_orders")) ++wrongFileRequests; };
    admin.on("request", observeWrongFile);
    await admin.click('[data-test="import-preview"]');
    await admin.locator('[data-test="import-hold-mismatch"]').waitFor();
    assert.equal(wrongFileRequests, 0);
    assert(await admin.locator('[data-test="import-run"]').isDisabled());
    admin.off("request", observeWrongFile);
    await admin.locator('[data-test="import-picker"]').setInputFiles({
      name: "same-synthetic-order.csv", mimeType: "text/csv", buffer: Buffer.from(csv),
    });
    await admin.waitForFunction(value => document.querySelector('[data-test="import-file"]')?.value === value, csv);
    const reconciled = await fixturePostReply(admin, "import_orders", () => admin.click('[data-test="import-preview"]'));
    assert.deepEqual(reconciled.body, { ...saved.body, dry_run: "1" });
    await unconfirmed.waitFor({ state: "hidden" });
    check("real: preview after a temporary server error recognizes the saved order without adding another",
      reconciled.data.dry_run === true && reconciled.data.orders_new === 0 && reconciled.data.orders_duplicate === 1);
    await admin.locator('[data-test="import-already-present"]').waitFor();
    assert.equal(await admin.inputValue('[data-test="import-file"]'), "");
    assert.equal(importSaves, 1);
    assert(await admin.evaluate(() => !Object.keys(sessionStorage).some(key => key.startsWith("smartstock:pending-seller-import:"))));
    admin.off("request", countImportSaves);
    check("real: refreshing a held import remembers only a fingerprint and retrieves the original order without another save", true);

    // An interrupted save before transport is different from a committed write with a missing reply.
    // Keep its test draft in an independent tab so the original order flow can continue unchanged.
    const heldImportTab = await adminCtx.newPage();
    try {
      await heldImportTab.goto(admin.url());
      const originalDraft = csv + "\nSMOKE-UNSENT-1,i1,2026-12-01,RAM-001,1";
      await heldImportTab.locator('[data-test="tab-sellerFiles"]').click();
      await heldImportTab.fill('[data-test="import-seller"]', "Smoke Seller");
      await heldImportTab.fill('[data-test="import-marketplace"]', "DE");
      await heldImportTab.fill('[data-test="import-file"]', originalDraft);
      let actualSaves = 0;
      heldImportTab.on("request", request => {
        if (isFixturePost(request, "import_orders") && request.postDataJSON().dry_run === "0") ++actualSaves;
      });
      await heldImportTab.evaluate(() => {
        const originalFetch = window.fetch.bind(window);
        window.fetch = (url, options) => {
          if (options?.method === "POST" && new URL(url, location.href).pathname.endsWith(".import_orders")
              && JSON.parse(options.body).dry_run === "0") {
            window.fetch = originalFetch;
            return Promise.reject(new TypeError("Fixture import interrupted before transport"));
          }
          return originalFetch(url, options);
        };
      });
      await heldImportTab.locator('[data-test="import-run"]').click();
      const heldImport = heldImportTab.locator('[data-test="import-unconfirmed"]');
      await heldImport.waitFor();
      const preview = await fixturePostReply(heldImportTab, "import_orders",
        () => heldImportTab.locator('[data-test="import-preview"]').click());
      await heldImport.getByText("This preview can’t account for every order.", { exact: false }).waitFor();
      assert.equal(preview.body.file_text, originalDraft);
      assert.equal(preview.body.dry_run, "1");
      assert.deepEqual([preview.data.orders_duplicate, preview.data.orders_new, preview.data.orders_review], [1, 1, 0]);
      assert.deepEqual(preview.data.preview_missing_order_refs, ["SMOKE-UNSENT-1"]);
      const missing = heldImportTab.locator('[data-test="import-missing-refs"]');
      await missing.getByText("SMOKE-UNSENT-1", { exact: true }).waitFor();
      assert.equal(await missing.locator("li").count(), 1);
      assert.equal(await missing.getByText("SMOKE-100-1", { exact: true }).count(), 0);
      check("real: the held preview identifies the exact missing order reference without listing the saved match", true);
      assert.equal(actualSaves, 0);
      assert(await heldImportTab.locator('[data-test="import-run"]').isDisabled());
      assert.equal(await heldImportTab.inputValue('[data-test="import-file"]'), originalDraft);
      check("real: an interrupted seller save with a mix of present and missing orders stays held without resending", true);
    } finally {
      await heldImportTab.close();
    }
    await admin.click('[data-test="tab-ordersTitle"]');
    await admin.waitForSelector('[data-test="order"]', { timeout: 30000 });
    // The fixture site may already hold orders from earlier checks; pick ours by its marketplace order id.
    const ord = admin.locator('[data-test="order"]').filter({ hasText: "SMOKE-100-1" });
    await ord.first().waitFor({ timeout: 30000 });
    const found = await ord.count();
    console.log("imported orders matching:", found, "of", await admin.locator('[data-test="order"]').count());
    check("real: an order is imported", found === 1);
    await admin.click('[data-test="tab-sellerFiles"]');
    await admin.fill('[data-test="import-file"]', header);
    const [emptyImport] = await Promise.all([
      admin.waitForResponse(response => new URL(response.url()).pathname.endsWith(".import_orders") && response.status() === 400),
      admin.click('[data-test="import-run"]'),
    ]);
    const emptyResult = await emptyImport.json();
    const emptyError = admin.locator('[data-test="orders-error"]');
    await emptyError.waitFor();
    check("real: trying to import a header-only template asks for an order row",
      emptyResult.error.code === "import_empty_rows" && await ord.count() === 1 &&
      await admin.locator('[data-test="import-result"]').count() === 0);
    await admin.fill('[data-test="import-file"]', header.replace(",sku,", ","));
    await admin.click('[data-test="import-preview"]');
    const importFile = admin.locator('[data-test="import-file"]');
    const fieldError = admin.locator("#orders-import-file-error");
    await fieldError.waitFor();
    check("real: invalid import headers identify the missing column on the file field",
      (await fieldError.innerText()).includes("Missing columns: sku") && await importFile.getAttribute("aria-invalid") === "true" &&
      await importFile.getAttribute("aria-describedby") === "orders-import-file-error");
    const previewFile = [H, ...Array.from({ length: 102 }, (_, i) =>
      `SMOKE-BAD-PREVIEW-${i}\ti1\t2026-12-01\tSMOKE-MISSING-SKU\t1`)].join("\n");
    await admin.fill('[data-test="import-file"]', previewFile);
    const problemPreview = await fixturePostReply(admin, "import_orders", () => admin.click('[data-test="import-preview"]'));
    const limit = admin.locator('[data-test="import-problem-limit"]');
    await limit.waitFor();
    check("real: preview reports the full problem count even when only 100 details are shown",
      problemPreview.data.dry_run === true && problemPreview.data.source_ref === null && problemPreview.data.problems_total === 102 &&
      /100.*102/.test(await limit.innerText()) && await admin.locator('[data-test="import-problem"]').count() === 100);
    const affectedRefs = await admin.locator('[data-test="import-problem-ref"]').allTextContents();
    check("real: preview identifies each affected order alongside the faulty row",
      affectedRefs.length === 100 &&
      JSON.stringify(affectedRefs) === JSON.stringify(problemPreview.data.problems.map(problem => problem.order_id)));
    await admin.fill('[data-test="import-file"]', "");
    // Fail only the first read after the confirmed write on the isolated site.
    await admin.click('[data-test="tab-ordersTitle"]');
    const isOrdersList = (url) => url.pathname.endsWith(".list_orders");
    const confirmButton = ord.locator('[data-test="order-confirm"]');
    let confirmationPosts = 0;
    const recordConfirm = (request) => {
      if (request.method() === "POST" && new URL(request.url()).pathname.endsWith(".confirm_order")) confirmationPosts++;
    };
    admin.on("request", recordConfirm);
    await admin.route(isOrdersList, route => route.abort("failed"), { times: 1 });
    const confirmed = await fixturePostReply(admin, "confirm_order", () => confirmButton.click());
    await admin.locator('[data-test="orders-refresh-error"]').waitFor();
    check("real: losing the order list refresh blocks actions on the stale row without undoing confirmation",
      confirmed.data.status === "confirmed" && await confirmButton.isDisabled() &&
      (await ord.locator('[data-test="order-status"]').getAttribute("data-status")) === "imported");
    await admin.locator('[data-test="orders-refresh"]').click();
    await ord.locator('[data-test="order-status"][data-status="confirmed"]').waitFor({ timeout: 45000 });
    check("real: refreshing shows the confirmed order without a second confirmation request",
      confirmationPosts === 1 && (await admin.locator('[data-test="orders-refresh-error"]').count()) === 0);
    admin.off("request", recordConfirm);
    await admin.locator('[data-test="locale"]').selectOption("en");
    await ord.locator('[data-test="order-documents"]').click();
    const pickPrintRead = url => url.pathname.endsWith(".print_pick_list");
    await admin.route(pickPrintRead, async route => {
      const response = await route.fetch();
      const envelope = await response.json();
      await route.fulfill({ response, json: { ...envelope, message: {
        ...envelope.message, scope: { ...envelope.message.scope, order_id: "wrong-order-fixture" },
      } } });
    }, { times: 1 });
    const tabsBeforePickPrint = adminCtx.pages().length;
    const printPick = ord.locator('[data-test="order-print-picklist"]');
    await printPick.click();
    await admin.locator('[data-test="orders-error"]').waitFor({ timeout: 30000 });
    const wrongPickWithheld = adminCtx.pages().length === tabsBeforePickPrint;
    await ord.locator('[data-test="order-documents"]').click();
    const [pl, pickPrintResponse] = await Promise.all([
      adminCtx.waitForEvent("page", { timeout: 45000 }),
      admin.waitForResponse(response => pickPrintRead(new URL(response.url())) && response.ok(), { timeout: 45000 }),
      printPick.click(),
    ]);
    const pickPrintScope = (await pickPrintResponse.json()).message.scope;
    const pickPrintQuery = new URL(pickPrintResponse.url()).searchParams;
    check("real: an unrelated pick list stays closed and an exact retry opens the selected order",
      wrongPickWithheld && pickPrintResponse.request().method() === "GET" &&
      pickPrintScope.company_id === pickPrintQuery.get("company_id") && pickPrintScope.order_id === pickPrintQuery.get("order_id") &&
      pickPrintScope.locale === "en");
    await pl.waitForLoadState();
    await pl.getByRole("heading", { name: "Pick list", exact: true }).waitFor();
    check("real: the pick list printout opens from the backend in the selected language", await pl.locator("html").getAttribute("lang") === "en");
    await pl.close();
    const pickRead = url => url.pathname.endsWith(".get_pick_list");
    let unexpectedPicks = 0;
    const watchPick = request => {
      if (request.method() === "POST" && new URL(request.url()).pathname.endsWith(".confirm_pick")) unexpectedPicks++;
    };
    admin.on("request", watchPick);
    await admin.route(pickRead, async route => {
      const response = await route.fetch();
      const envelope = await response.json();
      await route.fulfill({ response, json: { ...envelope, message: {
        ...envelope.message, order_id: "wrong-order-fixture",
      } } });
    }, { times: 1 });
    await ord.locator('[data-test="order-pick"]').click();
    await admin.locator('[data-test="orders-error"]').waitFor({ timeout: 30000 });
    const wrongListWithheld = await ord.locator('[data-test="picklist"]').count() === 0;
    await ord.locator('[data-test="order-documents"]').click();
    const [verifiedPick] = await Promise.all([
      admin.waitForResponse(response => pickRead(new URL(response.url())) && response.ok(), { timeout: 30000 }),
      ord.locator('[data-test="order-picklist"]').click(),
    ]);
    await ord.locator('[data-test="pick-collected"]').waitFor({ timeout: 30000 });
    const verifiedData = (await verifiedPick.json()).message;
    const verifiedQuery = new URL(verifiedPick.url()).searchParams;
    check("real: a picking read for another order cannot stage stock and an exact retry opens the selected list",
      wrongListWithheld && unexpectedPicks === 0 && verifiedPick.request().method() === "GET" &&
      verifiedData.company_id === verifiedQuery.get("company_id") && verifiedData.order_id === verifiedQuery.get("order_id"));
    admin.off("request", watchPick);
    const reserved = ord.locator('[data-test="collect-qty"]');
    check("real: the recovered order still has exactly its one reserved unit to pick",
      await reserved.count() === 1 && await reserved.inputValue() === "1");
    const confirmCollected = ord.locator('[data-test="pick-collected"]');
    for (const invalid of ["١٫٥", "٢"]) {
      await reserved.fill(invalid);
      assert(await confirmCollected.isDisabled() && await reserved.getAttribute("aria-invalid") === "true");
    }
    await reserved.fill("١");
    const collected = await fixturePostReply(admin, "confirm_pick", () => confirmCollected.click());
    await admin.waitForSelector('[data-status="picked"]', { timeout: 45000 });
    check("real: Arabic keypad picking confirms the exact reserved whole quantity",
      collected.body.picked?.length === 1 && collected.body.picked[0].quantity === 1);
    await ord.locator('[data-test="order-dispatch"]').click();
    await admin.waitForSelector('[data-status="dispatched"]', { timeout: 45000 });
    check("real: the order is dispatched", true);
    await ord.locator('[data-test="order-documents"]').click();
    const deliveryPrintRead = url => url.pathname.endsWith(".print_delivery_note");
    await admin.route(deliveryPrintRead, async route => {
      const response = await route.fetch();
      const envelope = await response.json();
      await route.fulfill({ response, json: { ...envelope, message: {
        ...envelope.message, scope: { ...envelope.message.scope, shipment_id: "wrong-shipment-fixture" },
      } } });
    }, { times: 1 });
    const tabsBeforeDelivery = adminCtx.pages().length;
    const printDelivery = ord.locator('[data-test="order-print-delivery"]');
    await printDelivery.click();
    await admin.locator('[data-test="orders-error"]').waitFor({ timeout: 30000 });
    const wrongDeliveryWithheld = adminCtx.pages().length === tabsBeforeDelivery;
    await ord.locator('[data-test="order-documents"]').click();
    const [dn, deliveryResponse] = await Promise.all([
      adminCtx.waitForEvent("page", { timeout: 45000 }),
      admin.waitForResponse(response => deliveryPrintRead(new URL(response.url())) && response.ok(), { timeout: 45000 }),
      printDelivery.click(),
    ]);
    const deliveryScope = (await deliveryResponse.json()).message.scope;
    const deliveryQuery = new URL(deliveryResponse.url()).searchParams;
    check("real: an unrelated shipment print stays closed and an exact retry opens the selected delivery note",
      wrongDeliveryWithheld && deliveryResponse.request().method() === "GET" &&
      deliveryScope.company_id === deliveryQuery.get("company_id") && deliveryScope.order_id === deliveryQuery.get("order_id") &&
      deliveryScope.shipment_id === null && deliveryScope.locale === "en" && !!deliveryScope.delivery_note);
    await dn.waitForLoadState();
    await dn.getByRole("heading", { name: "Delivery note", exact: true }).waitFor();
    check("real: the delivery note printout opens from the backend in the selected language", await dn.locator("html").getAttribute("lang") === "en");
    await dn.close();
    await stage("real-orders-dispatched");
    // Synthetic accounting destination that loses its acknowledgement: the outcome is unclear and Finance must reconcile.
    const siteConf = (args) => execSync(`../runtime/compose exec -T backend bench --site ${SITE} ${args}`, { stdio: "pipe", timeout: 60000 });
    siteConf("set-config smartstock_accounting_destination smartstock.test_invoice.synthetic");
    setAccountingMode("lose_ack");
    const recordedInvoice = await fixturePostReply(admin, "issue_invoice",
      () => ord.locator('[data-test="invoice-issue"]').click(), { replaceReplyStatus: 503 });
    const invoiceCheck = admin.locator('[data-test="invoice-issue-check"]');
    await invoiceCheck.waitFor();
    assert(await ord.locator('[data-test="invoice-issue"]').isDisabled());
    const invoiceMarker = await admin.evaluate(() => Object.entries(sessionStorage)
      .find(([key]) => key.startsWith("smartstock:pending-sales-invoice:"))?.[1]);
    assert.deepEqual(JSON.parse(invoiceMarker), { orderId: recordedInvoice.body.order_id });
    // The invoice recovery reload also clears unrelated import fields.
    const { seller_account: returnSeller, marketplace: returnMarket } = saved.body;
    assert(returnSeller && returnMarket);
    await admin.reload();
    await invoiceCheck.waitFor();
    const invoiceRead = admin.waitForRequest(request => request.method() === "GET"
      && new URL(request.url()).pathname.endsWith(".get_invoice"));
    let repeatedIssuePosts = 0;
    const observeInvoiceRecovery = request => { if (isFixturePost(request, "issue_invoice")) repeatedIssuePosts++; };
    admin.on("request", observeInvoiceRecovery);
    try {
      await invoiceCheck.click();
      const readOrder = new URL((await invoiceRead).url()).searchParams.get("order_id");
      await ord.getByText(recordedInvoice.data.invoice, { exact: true }).waitFor();
      check("real: an invoice with a temporary server error is recovered by exact read-back without another issue",
        readOrder === recordedInvoice.body.order_id && await invoiceCheck.count() === 0 && repeatedIssuePosts === 0);
    } finally { admin.off("request", observeInvoiceRecovery); }
    await ord.locator('[data-test="invoice-panel"]').waitFor({ timeout: 60000 });
    check("real: an invoice is issued and shows its number and transfer state", (await ord.locator('[data-test="invoice-number"]').innerText()).trim().length > 0 && (await ord.locator('[data-test="invoice-sync"]').innerText()).trim().length > 0);
    await stage("real-orders-invoiced");
    try {
      // Read the stored state while the background worker processes the transfer.
      const invoiceNumber = await ord.locator('[data-test="invoice-number"]').innerText();
      await admin.route(url => url.pathname.endsWith(".get_invoice"), async route => {
        const response = await route.fetch();
        const body = await response.json();
        body.message.invoice = "FIXTURE-DIFFERENT-INVOICE";
        body.message.synchronization = { status: "confirmed", destination: "default", external_reference: "FIXTURE-WRONG-REF" };
        await route.fulfill({ response, json: body });
      }, { times: 1 });
      await ord.locator('[data-test="transfer-refresh"]').click();
      await ord.locator('[data-test="transfer-unverified"]').waitFor();
      check("real: a simulated wrong-invoice status reply cannot change the visible invoice transfer state",
        (await ord.locator('[data-test="invoice-number"]').innerText()) === invoiceNumber &&
        (await ord.locator('[data-test="invoice-external"]').count()) === 0);
      for (let i = 0; i < 6; i++) {
        if (i > 0) await admin.waitForTimeout(3000);
        const [response] = await Promise.all([
          admin.waitForResponse((response) =>
            response.request().method() === "GET" && new URL(response.url()).pathname.endsWith(".get_invoice"),
            { timeout: 20000 },
          ),
          ord.locator('[data-test="transfer-refresh"]').click(),
        ]);
        if (!response.ok()) throw new Error("Invoice status refresh failed");
        const refreshed = (await response.json()).message;
        if (refreshed.invoice !== invoiceNumber) throw new Error("Invoice refresh read a different invoice");
        if (refreshed.synchronization.status === "needs_reconciliation") {
          await ord.locator('[data-test="transfer-earlier"]').waitFor();
          break;
        }
      }
      check("real: transfer status refresh keeps the same invoice open", await ord.locator('[data-test="invoice-number"]').innerText() === invoiceNumber);
      if ((await ord.locator('[data-test="transfer-earlier"]').count()) === 0) {
        await ord.locator('[data-test="transfer-retry"]').click();
      }
      await ord.locator('[data-test="transfer-earlier"]').waitFor({ timeout: 20000 }).catch(async (e) => {
        console.log("transfer panel:", (await ord.locator('[data-test="invoice-panel"]').innerText()).replace(/\s+/g, " ").slice(0, 400));
        console.log("alerts:", JSON.stringify(await admin.locator('[role="alert"]').allInnerTexts()));
        throw e;
      });
      check("real: an unclear accounting delivery asks Finance whether the earlier posting happened", true);
      await stage("real-orders-reconcile");
      await ord.locator('[data-test="transfer-earlier"]').selectOption("posted");
      await ord.locator('[data-test="transfer-reference"]').fill("EXT-SMOKE-1");
      let reconciliationPosts = 0;
      const observeReconciliation = request => { if (isFixturePost(request, "retry_transfer")) reconciliationPosts++; };
      admin.on("request", observeReconciliation);
      try {
        const reconciledTransfer = await fixturePostReply(admin, "retry_transfer",
          () => ord.locator('[data-test="transfer-retry"]').click(), { replaceReplyStatus: 503 });
        await ord.locator('[data-test="transfer-unverified"]').waitFor();
        assert(await ord.locator('[data-test="transfer-retry"]').isDisabled());
        assert.equal(await ord.locator('[data-test="transfer-earlier"]').inputValue(), "");
        await ord.locator('[data-test="transfer-refresh"]').click();
        await ord.locator('[data-test="invoice-external"]').filter({ hasText: "EXT-SMOKE-1" }).waitFor({ timeout: 45000 });
        check("real: accounting reconciliation after a temporary server error is read back without another write",
          reconciliationPosts === 1 && reconciledTransfer.body.invoice === invoiceNumber
          && reconciledTransfer.data.external_reference === "EXT-SMOKE-1"
          && await ord.locator('[data-test="transfer-unverified"]').count() === 0);
      } finally { admin.off("request", observeReconciliation); }
      check("real: stating the earlier posting confirms the transfer with its reference and ends the retry", (await ord.locator('[data-test="transfer-retry"]').count()) === 0);
    } finally {
      // bench has no remove-config: an empty value switches the destination off (the connector treats it as not configured).
      try { setAccountingMode("accept"); } catch (e) { console.log("could not reset fixture mode", String(e).slice(0, 200)); }
      try { siteConf("set-config smartstock_accounting_destination ''"); } catch (e) { console.log("could not clear fixture destination", String(e).slice(0, 200)); }
    }
    await ord.locator('[data-test="order-documents"]').click();
    const invoicePrintRead = url => url.pathname.endsWith(".print_invoice") &&
      url.searchParams.get("order_id") === recordedInvoice.body.order_id;
    await admin.route(invoicePrintRead, async route => {
      const response = await route.fetch();
      const envelope = await response.json();
      await route.fulfill({ response, json: { ...envelope, message: {
        ...envelope.message, scope: { ...envelope.message.scope, invoice: "wrong-invoice-fixture" },
      } } });
    }, { times: 1 });
    const tabsBeforePrint = adminCtx.pages().length;
    const printInvoice = ord.locator('[data-test="invoice-print"]');
    await printInvoice.click();
    await admin.locator('[data-test="orders-error"]').waitFor({ timeout: 30000 });
    const withheldInvoice = adminCtx.pages().length === tabsBeforePrint;
    await ord.locator('[data-test="order-documents"]').click();
    const [bill, printResponse] = await Promise.all([
      adminCtx.waitForEvent("page", { timeout: 45000 }),
      admin.waitForResponse(response => invoicePrintRead(new URL(response.url())) && response.ok(), { timeout: 45000 }),
      printInvoice.click(),
    ]);
    const invoiceScope = (await printResponse.json()).message.scope;
    check("real: an unrelated invoice print cannot open and retry uses the selected invoice",
      withheldInvoice && invoiceScope.company_id === recordedInvoice.body.company_id &&
      invoiceScope.order_id === recordedInvoice.body.order_id && invoiceScope.shipment_id === null &&
      invoiceScope.invoice === recordedInvoice.data.invoice && invoiceScope.locale === "en");
    await bill.waitForLoadState();
    await bill.getByRole("heading", { name: "Invoice", exact: true }).waitFor();
    check("real: the invoice printout opens from the backend in the selected language", await bill.locator("html").getAttribute("lang") === "en");
    await bill.close();
    await ord.locator('[data-test="order-more"]').click();
    const openReturn = ord.locator('[data-test="return-select-lines"]');
    await ord.locator('[data-test="return-select-lines"]:enabled').waitFor();
    const returnLookup = url => url.pathname.endsWith(".returnable_items") &&
      url.searchParams.get("company_id") === recordedInvoice.body.company_id &&
      url.searchParams.get("order_id") === recordedInvoice.body.order_id;
    const returnReads = [];
    const observeReturnReads = request => {
      const method = new URL(request.url()).pathname.split(".").at(-1);
      if (["returnable_items", "list_orders", "return_shipment"].includes(method)) {
        returnReads.push([request.method(), method]);
      }
    };
    admin.on("request", observeReturnReads);
    try {
      await admin.route(returnLookup, route => route.fulfill({
        status: 503, json: { error: { code: "server", message: "Temporary synthetic return lookup interruption." } },
      }), { times: 1 });
      const interrupted = admin.waitForResponse(response => returnLookup(new URL(response.url())) && response.status() === 503);
      await openReturn.click();
      await interrupted;
      await admin.locator('[data-test="orders-error"]').waitFor();
      assert.equal(await ord.locator('[data-test="return-quantities"]').count(), 0);
      await ord.locator('[data-test="order-more"]').click();
      const readAgain = admin.waitForResponse(response => returnLookup(new URL(response.url())) &&
        response.request().method() === "GET" && response.ok());
      await openReturn.click();
      const returnedScope = (await (await readAgain).json()).message;
      const nativeOptions = returnedScope.lines;
      await ord.locator('[data-test="return-quantities"]').waitFor();
      check("real: retrying a temporary return lookup failure reads only the same invoiced order without posting",
        returnedScope.company_id === recordedInvoice.body.company_id &&
        returnedScope.order_id === recordedInvoice.body.order_id && returnedScope.shipment_id === null &&
        Array.isArray(nativeOptions) && nativeOptions.length === 1 && nativeOptions[0].quantity === 1 &&
        JSON.stringify(returnReads) === JSON.stringify([["GET", "returnable_items"], ["GET", "returnable_items"]]) &&
        await admin.locator('[data-test="orders-refresh-error"]').count() === 0);
    } finally { admin.off("request", observeReturnReads); }
    const keypadReturn = ord.locator('[data-test="return-line-quantity"]');
    const submitKeypadReturn = ord.locator('[data-test="return-selected-submit"]');
    for (const invalid of ["١٫٥", "٢"]) {
      await keypadReturn.fill(invalid);
      assert(await submitKeypadReturn.isDisabled());
    }
    await keypadReturn.fill("١");
    const initialReturn = await fixturePostReply(admin, "return_shipment",
      () => submitKeypadReturn.click(), { replaceReplyStatus: 503 });
    const pendingReceipt = admin.locator('[data-test="return-receipt-pending"]');
    await pendingReceipt.waitFor();
    await admin.reload();
    await pendingReceipt.waitFor();
    await ord.locator('[data-status="return_inspection"]').waitFor({ timeout: 60000 });
    assert(await ord.locator('[data-test="return-restock"]').isDisabled());
    const recoveredReturn = await fixturePostReply(admin, "return_shipment",
      () => pendingReceipt.locator('[data-test="return-receipt-retry"]').click());
    assert.deepEqual(recoveredReturn.body, initialReturn.body);
    const voucher = initialReturn.data.delivery_return;
    assert.ok(voucher && recoveredReturn.data.delivery_return === voucher);
    await admin.locator('[data-test="return-receipt-confirmed"]').getByText(voucher, { exact: true }).waitFor();
    const returnHistory = await admin.evaluate(async ({ company_id, order_id }) => {
      const result = await fetch("/api/method/smartstock.api.v1.return_history?" + new URLSearchParams({ company_id, order_id }),
        { cache: "no-store" });
      if (!result.ok) throw new Error("Fixture return history failed: " + result.status);
      return (await result.json()).message.returns;
    }, initialReturn.body);
    assert.deepEqual(returnHistory.map(row => [row.delivery_return, row.disposition, row.credit_note]),
      [[voucher, null, null]]);
    check("real: quarantine receipt with a temporary server error recovers its original voucher and one selected unit",
      initialReturn.body.lines.length === 1 && initialReturn.body.lines[0].quantity === 1);
    await ord.locator('[data-status="return_inspection"]').waitFor({ timeout: 60000 });
    check("real: the returned shipment waits in quarantine without a credit note", (await ord.locator('[data-test="credit-note"]').count()) === 0);

    // Separate tab, so a local unresolved hold never gets cleared to resume or replay an approval.
    // The committed-response-loss scenario below remains an independent operation in the original tab.
    assert.match(SITE, /^fixture-[a-z0-9-]+-a\.smartstock\.localhost$/);
    assert.equal(await ord.locator('[data-test="credit-note"]').count(), 0);
    const creditSource = recoveredReturn.data.invoice;
    assert.ok(creditSource);
    function inspectionArtifacts() {
      const args = [initialReturn.body.company_id, initialReturn.body.order_id, voucher, creditSource];
      const out = execFileSync("../runtime/compose", ["exec", "-T", "backend", "bench", "--site", SITE,
        "execute", "smartstock.test_invoice.fixture_inspection_artifacts", "--args", JSON.stringify(args)],
      { timeout: 30000, encoding: "utf8", stdio: "pipe" });
      const items = JSON.parse(out.trim().split(/\r?\n/).at(-1));
      assert.deepEqual(Object.keys(items).sort(), ["audit", "credits", "stock"]);
      for (const names of Object.values(items)) assert(Array.isArray(names));
      return items;
    }
    const heldBefore = inspectionArtifacts();
    assert.deepEqual(heldBefore, { stock: [], credits: [], audit: [] });
    const holdTab = await adminCtx.newPage();
    try {
      await holdTab.goto(admin.url());
      const held = holdTab.locator('[data-test="order"]').filter({ hasText: "SMOKE-100-1" });
      await held.locator('[data-status="return_inspection"]').waitFor({ timeout: 60000 });
      let sent = 0;
      holdTab.on("request", request => { if (isFixturePost(request, "inspect_return")) ++sent; });
      await holdTab.evaluate(() => {
        const realFetch = window.fetch.bind(window);
        window.fetch = (url, options) => {
          if (options?.method === "POST" && new URL(url, location.href).pathname.endsWith(".inspect_return")) {
            window.fetch = realFetch;
            window.__inspectionBeforeTransport = Object.entries(sessionStorage)
              .find(([key]) => key.startsWith("smartstock:return-inspection-status:"))?.[1];
            return Promise.reject(new TypeError("Fixture interruption before transport"));
          }
          return realFetch(url, options);
        };
      });
      await held.locator('[data-test="return-scrap"]').click();
      const hold = holdTab.locator('[data-test="return-inspection-pending"]');
      await hold.getByText(voucher, { exact: true }).waitFor();
      const beforeTransport = JSON.parse(await holdTab.evaluate(() => window.__inspectionBeforeTransport));
      assert.deepEqual(beforeTransport, {
        company_id: initialReturn.body.company_id, order_id: initialReturn.body.order_id,
        delivery_return: voucher, return_id: recoveredReturn.data.return_id,
      });
      await holdTab.reload();
      await hold.getByText(voucher, { exact: true }).waitFor();
      for (let i = 0; i < 2; ++i) {
        const read = holdTab.waitForResponse(response => new URL(response.url()).pathname.endsWith(".return_history"), { timeout: 45000 });
        await hold.locator('[data-test="return-inspection-recheck"]').click();
        assert((await read).ok());
        await hold.getByText("The return is still shown in quarantine.", { exact: false }).waitFor();
      }
      assert(await held.locator('[data-test="return-restock"]').isDisabled());
      assert(await held.locator('[data-test="return-scrap"]').isDisabled());
      assert.equal(await holdTab.locator('[data-test="return-inspection-recorded"]').count(), 0);
      assert.equal(sent, 0);
      assert.deepEqual(inspectionArtifacts(), heldBefore);
      check("real: an inspection interrupted before transport stays held after reload without stock, credit or audit writes", true);
    } finally {
      await holdTab.close();
    }
    await ord.locator('[data-test="return-shelf"]').selectOption({ index: 1 });
    let inspectionWrites = 0;
    const watchApproval = request => { if (isFixturePost(request, "inspect_return")) ++inspectionWrites; };
    admin.on("request", watchApproval);
    const inspection = await fixturePostReply(admin, "inspect_return",
      () => ord.locator('[data-test="return-restock"]').click(), { loseReply: true });
    assert.equal(inspection.data.order_id, initialReturn.body.order_id);
    assert.equal(inspection.data.delivery_return, voucher);
    assert.equal(inspection.data.return_id, recoveredReturn.data.return_id);
    assert.equal(inspection.data.disposition, "restock");
    const pendingInspection = admin.locator('[data-test="return-inspection-pending"]');
    await pendingInspection.getByText(voucher, { exact: true }).waitFor();
    assert(await ord.locator('[data-test="return-restock"]').isDisabled());
    await admin.reload();
    await pendingInspection.getByText(voucher, { exact: true }).waitFor();
    await pendingInspection.locator('[data-test="return-inspection-recheck"]').click();
    const recorded = admin.locator('[data-test="return-inspection-recorded"]');
    await recorded.getByText(voucher, { exact: true }).waitFor();
    for (const reference of [inspection.data.stock_entry, inspection.data.credit_note]) {
      assert(reference);
      await recorded.getByText(reference, { exact: true }).waitFor();
    }
    await pendingInspection.waitFor({ state: "detached" });
    assert.equal(inspectionWrites, 1);
    admin.off("request", watchApproval);
    const completedHistory = await admin.evaluate(async ({ company_id, order_id }) => {
      const result = await fetch("/api/method/smartstock.api.v1.return_history?" + new URLSearchParams({ company_id, order_id }),
        { cache: "no-store" });
      if (!result.ok) throw new Error("Fixture completed return history failed: " + result.status);
      return (await result.json()).message.returns;
    }, initialReturn.body);
    assert.deepEqual(completedHistory.map(row => [row.delivery_return, row.disposition, row.stock_entry, row.credit_note]),
      [[voucher, "restock", inspection.data.stock_entry, inspection.data.credit_note]]);
    const committedArtifacts = inspectionArtifacts();
    assert.deepEqual(committedArtifacts.stock, [inspection.data.stock_entry]);
    assert.deepEqual(committedArtifacts.credits, [inspection.data.credit_note]);
    assert.equal(committedArtifacts.audit.length, 1);
    check("real: inspection readback shows the original stock and credit vouchers without another approval", true);
    await ord.locator('[data-status="returned"]').waitFor({ timeout: 60000 });
    check("real: approving the inspected return shows the credit note", (await ord.locator('[data-test="credit-note"]').count()) === 1);
    await stage("real-orders-returned");

    // The same fixture browser must reconcile a lost split-shipment reply before shipping the remainder.
    await admin.locator('[data-test="tab-sellerFiles"]').click();
    await admin.fill('[data-test="import-seller"]', returnSeller);
    await admin.fill('[data-test="import-marketplace"]', returnMarket);
    const splitRef = "SMOKE-SPLIT-LOST-1";
    await admin.fill('[data-test="import-file"]', [H, `${splitRef}\ti1\t2026-12-01\tRAM-001\t2`].join("\n"));
    const splitImport = await fixturePostReply(admin, "import_orders", () => admin.click('[data-test="import-run"]'));
    assert.equal(splitImport.data.orders_new, 1);
    assert.equal(splitImport.data.orders_review, 0);
    await admin.click('[data-test="tab-ordersTitle"]');
    const split = admin.locator('[data-test="order"]').filter({
      has: admin.getByText(splitRef, { exact: true }),
    });
    await split.locator('[data-test="order-confirm"]').click();
    const [quickListRead, quickPick] = await Promise.all([
      admin.waitForResponse(response => pickRead(new URL(response.url())) && response.ok(), { timeout: 30000 }),
      fixturePostReply(admin, "confirm_pick", () => split.locator('[data-test="order-pick"]').click()),
    ]);
    const quickRows = (await quickListRead.json()).message.lines;
    const quickSelection = quickRows.map(({ reservation_id, location_id, sku, quantity }) =>
      ({ reservation_id, location_id, sku, quantity }));
    assert(quickSelection.length > 0 && quickSelection.every(line => line.reservation_id));
    assert.deepEqual(quickPick.body.picked, quickSelection);
    check("real: quick pick submits only the reservation IDs and quantities from the fresh list", quickPick.data.status === "picked");
    await split.locator('[data-test="order-more"]').click();
    await split.locator('[data-test="shipment-select"]').click();
    const splitForm = split.locator('[data-test="shipment-quantities"]');
    const splitQuantity = splitForm.locator('[data-test="shipment-line-quantity"]');
    const submitSplitButton = splitForm.locator('button:not([type])');
    for (const invalid of ["١٫٥", "٣"]) {
      await splitQuantity.fill(invalid);
      assert(await submitSplitButton.isDisabled());
    }
    await splitQuantity.fill("١");
    const submitSplit = () => submitSplitButton.click();
    const sent = await fixturePostReply(admin, "dispatch_order", submitSplit, { replaceReplyStatus: 503 });
    await split.locator('[data-status="partially_dispatched"]').waitFor();
    await admin.locator('[data-test="shipment-pending"]').waitFor();
    await admin.route(url => url.pathname.endsWith(".list_orders"), route => route.fulfill({
      status: 503, json: { error: { code: "server", message: "Temporary order list outage." } },
    }), { times: 1 });
    await admin.reload();
    await admin.locator('[data-test="orders-refresh-error"]').waitFor();
    await admin.locator('[data-test="shipment-pending"]').waitFor();
    const remaining = split.locator('[data-test="shipment-dispatch-remaining"]');
    check("real: an unconfirmed split shipment survives reload and blocks dispatch of the remainder",
      await admin.locator('[data-test="shipment-retry"]').isDisabled() && await remaining.count() === 0);
    const readBack = admin.waitForResponse(response => response.request().method() === "GET" &&
      new URL(response.url()).pathname.endsWith(".dispatch_result") && response.ok());
    let firstRecoveryPosts = 0;
    const observeRecovery = req => { if (isFixturePost(req, "dispatch_order")) firstRecoveryPosts++; };
    admin.on("request", observeRecovery);
    try {
      await admin.locator('[data-test="shipment-check"]').click();
      const saved = (await (await readBack).json()).message;
      await admin.locator('[data-test="shipment-pending"]').waitFor({ state: "hidden" });
      check("real: a temporary order list outage does not block the exact shipment readback",
        await admin.locator('[data-test="orders-refresh-error"]').count() === 1 && await remaining.count() === 0 &&
        (await admin.locator('[data-test="shipment-recorded"]').innerText()).includes(saved.delivery_note));
      await admin.locator('[data-test="orders-refresh"]').click();
      await split.waitFor();
      const shipmentRows = split.locator('[data-test="order-shipment"]');
      check("real: Arabic keypad shipped one unit and a read-only check recovered the exact delivery note",
        firstRecoveryPosts === 0 && sent.body.lines.length === 1 && sent.body.lines[0].quantity === 1 &&
        saved.status === "recorded" && saved.shipment_id === sent.data.shipment_id &&
        saved.delivery_note === sent.data.delivery_note && (await shipmentRows.count()) === 1);
      assert.equal(saved.company_id, sent.body.company_id);
      assert.equal(saved.order_id, sent.body.order_id);
      assert.equal(saved.operation_reference, sent.body.operation_reference);
    } finally { admin.off("request", observeRecovery); }
    const shipmentRows = split.locator('[data-test="order-shipment"]');
    const remainingRead = admin.waitForResponse(response => {
      const url = new URL(response.url());
      return url.pathname.endsWith(".shipment_options") && url.searchParams.get("order_id") === sent.body.order_id
        && response.request().method() === "GET" && response.ok();
    });
    let postedRemainder;
    await admin.route(url => url.pathname.endsWith(".dispatch_order"), async route => {
      const real = await route.fetch();
      const response = await real.json();
      assert(real.ok());
      postedRemainder = response.message;
      response.message = { ...postedRemainder, operation_reference: sent.body.operation_reference };
      await route.fulfill({ response: real, json: response });
    }, { times: 1 });
    let earlyRemainderWrites = 0;
    const countEarlyRemainder = req => { if (isFixturePost(req, "dispatch_order")) earlyRemainderWrites++; };
    admin.on("request", countEarlyRemainder);
    const confirmRemainder = split.locator('[data-test="shipment-quantities"]').locator('button:not([type])');
    try {
      await remaining.click();
      await remainingRead;
      await confirmRemainder.waitFor();
      check("real: reviewing the remaining staged unit reads without posting another Delivery Note",
        earlyRemainderWrites === 0 && await shipmentRows.count() === 1 &&
        await split.locator('[data-test="shipment-line-quantity"]').inputValue() === "1");
    } finally { admin.off("request", countEarlyRemainder); }
    const wrongAck = await fixturePostReply(admin, "dispatch_order", () => confirmRemainder.click());
    const pendingRemainder = admin.locator('[data-test="shipment-pending"]');
    await split.locator('[data-status="dispatched"]').waitFor();
    await pendingRemainder.waitFor();
    await admin.evaluate(() => {
      const original = Storage.prototype.removeItem;
      Storage.prototype.removeItem = function (key) {
        if (this === sessionStorage && key.startsWith("smartstock:pending-shipment:")) throw new Error("Cannot remove the fixture marker");
        return original.call(this, key);
      };
      window.restoreShipmentRemoval = () => { Storage.prototype.removeItem = original; };
    });
    let final;
    try {
      final = await fixturePostReply(admin, "dispatch_order",
        () => admin.locator('[data-test="shipment-retry"]').click());
      await admin.locator('[data-test="shipment-storage-error"]').waitFor();
      await admin.locator('[data-test="shipment-recorded"]').getByText(new RegExp(postedRemainder.delivery_note)).waitFor();
      check("real: blocked marker removal keeps the verified delivery visible without another dispatch attempt",
        await pendingRemainder.count() === 1 && await admin.locator('[data-test="shipment-retry"]').isDisabled());
    } finally { await admin.evaluate(() => window.restoreShipmentRemoval?.()); }
    let cleanupPosts = 0;
    const observeCleanup = req => { if (isFixturePost(req, "dispatch_order")) cleanupPosts++; };
    admin.on("request", observeCleanup);
    try {
      await admin.locator('[data-test="shipment-check"]').click();
      await pendingRemainder.waitFor({ state: "detached" });
      assert.equal(cleanupPosts, 0);
    } finally { admin.off("request", observeCleanup); }
    assert.deepEqual(final.body, wrongAck.body);
    assert.equal(final.data.company_id, sent.body.company_id);
    assert.equal(final.data.order_id, sent.body.order_id);
    assert.equal(final.data.operation_reference, final.body.operation_reference);
    assert.notEqual(wrongAck.data.operation_reference, final.body.operation_reference);
    assert.equal(final.data.shipment_id, postedRemainder.shipment_id);
    assert.equal(final.data.delivery_note, postedRemainder.delivery_note);
    const verifiedRemaining = (await (await remainingRead).json()).message;
    assert.equal(verifiedRemaining.company_id, sent.body.company_id);
    assert.equal(verifiedRemaining.order_id, sent.body.order_id);
    assert.equal(verifiedRemaining.lines.length, 1);
    assert.equal(verifiedRemaining.lines[0].quantity, 1);
    await split.locator('[data-status="dispatched"]').waitFor();
    const [firstLine] = sent.body.lines;
    check("real: dispatching the remainder creates a second delivery with only the remaining unit",
      (await shipmentRows.count()) === 2 && final.data.delivery_note !== sent.data.delivery_note &&
      final.body.operation_reference !== sent.body.operation_reference &&
      final.body.lines.length === 1 && final.body.lines[0].item_code === firstLine.item_code &&
      firstLine.quantity === 1 && final.body.lines[0].quantity === 1);
    const fulfillmentClosed = await admin.evaluate(async ({ company_id, order_id }) => {
      const url = "/api/method/smartstock.api.v1.order_fulfillment_rehearsal?" + new URLSearchParams({ company_id, order_id });
      const observe = async (credentials) => {
        const response = await fetch(url, {
          credentials, headers: { Accept: "application/json" }, cache: "no-store", signal: AbortSignal.timeout(10000),
        });
        const body = await response.json();
        return { status: response.status, code: body.error?.code, hasProjection: body.message != null,
          noStore: /no-store/i.test(response.headers.get("cache-control") ?? "") };
      };
      return { signedIn: await observe("same-origin"), guest: await observe("omit") };
    }, sent.body);
    check("real: the default-off fulfillment preview returns no data over HTTPS to an order manager or guest",
      fulfillmentClosed.signedIn.status === 404 && fulfillmentClosed.signedIn.code === "order_state" &&
      fulfillmentClosed.signedIn.noStore && !fulfillmentClosed.signedIn.hasProjection &&
      [401, 403, 404].includes(fulfillmentClosed.guest.status) && !fulfillmentClosed.guest.hasProjection &&
      (await shipmentRows.count()) === 2);
    assert.equal(await split.locator('[data-test="fulfillment-preview-toggle"]').count(), 0);
    const configureFulfillment = mode => execFileSync("../runtime/compose", [
      "exec", "-T", "backend", "bench", "--site", SITE, "execute",
      "smartstock.fixtures.configure_browser_fulfillment_rehearsal", "--args", JSON.stringify([mode]),
    ], { encoding: "utf8", timeout: 60000 });
    const reloadFixtureWorkers = async () => {
      execFileSync("../runtime/compose", ["restart", "backend"], { encoding: "utf8", timeout: 60000 });
      const deadline = Date.now() + 45000;
      do {
        try {
          if (await admin.evaluate(async () => {
            const response = await fetch("/api/method/ping", { cache: "no-store", signal: AbortSignal.timeout(2500) });
            return response.ok && (await response.json()).message === "pong";
          })) return;
        } catch {
          // The disposable gateway may return a temporary error while workers start.
        }
        await new Promise(resolve => setTimeout(resolve, 500));
      } while (Date.now() < deadline);
      throw new Error("The fulfillment fixture worker did not return over HTTPS.");
    };
    const fulfillmentRead = (scope, credentials = "same-origin") => admin.evaluate(async ({ scope, credentials }) => {
      const query = new URLSearchParams({ company_id: scope.company_id, order_id: scope.order_id });
      const response = await fetch(`/api/method/smartstock.api.v1.order_fulfillment_rehearsal?${query}`, {
        credentials, headers: { Accept: "application/json" }, cache: "no-store", signal: AbortSignal.timeout(10000),
      });
      const body = await response.json();
      return { status: response.status, noStore: /no-store/i.test(response.headers.get("cache-control") ?? ""),
        projection: body.message ?? null };
    }, { scope, credentials });
    const countFulfillmentWrites = req => {
      if (isFixturePost(req, "dispatch_order") || isFixturePost(req, "confirm_pick")) fulfillmentWrites++;
    };
    let fulfillmentWrites = 0;
    admin.on("request", countFulfillmentWrites);
    try {
      configureFulfillment("enable");
      await reloadFixtureWorkers();
      const observed = await fulfillmentRead(sent.body);
      assert.deepEqual(observed, {
        status: 200, noStore: true,
        projection: { company_id: sent.body.company_id, order_id: sent.body.order_id, lines: [
          { line_number: 1, sku: verifiedRemaining.lines[0].sku, ordered: 2, shelf_reserved: 0,
            staged: 0, shipped: 2, unclassified: 0 },
        ] },
      });
      const previewTab = await admin.context().newPage();
      const previewWrites = [];
      previewTab.on("request", req => {
        if (req.method() === "POST" && new URL(req.url()).pathname.startsWith("/api/method/smartstock.api.")) {
          previewWrites.push(req.url());
        }
      });
      try {
        const previewUrl = new URL(admin.url());
        previewUrl.hash = "#/" + sent.body.company_id + "/orders?record=" + sent.body.order_id;
        await previewTab.goto(previewUrl.toString(), { waitUntil: "domcontentloaded", timeout: 30000 });
        const exact = previewTab.locator('[data-test="order"]');
        await exact.waitFor({ timeout: 30000 });
        assert.equal(await exact.count(), 1);
        assert.equal(await exact.locator('[data-test="order-ref"]').textContent(), await split.locator('[data-test="order-ref"]').textContent());
        const control = exact.locator('[data-test="fulfillment-preview-toggle"]');
        await control.waitFor({ timeout: 15000 });
        assert.equal(await exact.locator('[data-test="fulfillment-preview"]').count(), 0);
        await control.click();
        const line = exact.locator('[data-test="fulfillment-preview-line"]');
        await line.waitFor({ timeout: 15000 });
        const quantities = await line.locator("[data-bucket]").evaluateAll(cells => {
          const formatter = new Intl.NumberFormat(document.documentElement.lang || "de");
          return Object.fromEntries(cells.map(cell => {
            const number = [0, 1, 2].find(value => formatter.format(value) === cell.textContent?.trim());
            return [cell.getAttribute("data-bucket"), number];
          }));
        });
        assert.deepEqual(quantities, { ordered: 2, shelf_reserved: 0, staged: 0, shipped: 2, unclassified: 0 });
        assert.equal(await line.locator("bdi[dir=ltr]").textContent(), verifiedRemaining.lines[0].sku);
        await control.click();
        await exact.locator('[data-test="fulfillment-preview"]').waitFor({ state: "detached" });
        check("real: the enabled Orders panel reads only the exact synthetic order and closes without writes",
          previewWrites.length === 0 && (await shipmentRows.count()) === 2);
        let lifecycleReads = 0;
        const observeLifecycleRead = req => {
          if (req.method() === "GET" && new URL(req.url()).pathname.endsWith(".order_fulfillment_rehearsal")) lifecycleReads++;
        };
        previewTab.on("request", observeLifecycleRead);
        try {
          await control.click();
          await line.waitFor({ timeout: 15000 });
          await previewTab.evaluate(() => window.dispatchEvent(new PageTransitionEvent("pagehide", { persisted: true })));
          await exact.locator('[data-test="fulfillment-preview"]').waitFor({ state: "detached" });
          await previewTab.evaluate(async () => {
            window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true }));
            await new Promise(resolve => setTimeout(resolve, 0));
          });
          check("real: leaving the Orders page clears the fixture quantities and returning does not automatically reread",
            lifecycleReads === 1 && (await exact.locator('[data-test="fulfillment-preview"]').count()) === 0 &&
            previewWrites.length === 0 && (await shipmentRows.count()) === 2);
        } finally {
          previewTab.off("request", observeLifecycleRead);
        }
      } finally {
        await previewTab.close();
      }
      const [unrelatedOrder, guest] = await Promise.all([
        fulfillmentRead({ ...sent.body, order_id: randomUUID() }),
        fulfillmentRead(sent.body, "omit"),
      ]);
      check("real: the enabled fulfillment preview returns only exact synthetic SKU quantities over HTTPS",
        unrelatedOrder.status === 404 && unrelatedOrder.projection === null &&
        [401, 403, 404].includes(guest.status) && guest.projection === null &&
        (await shipmentRows.count()) === 2 && fulfillmentWrites === 0);
    } finally {
      admin.off("request", countFulfillmentWrites);
      configureFulfillment("disable");
      await reloadFixtureWorkers();
    }
    const closedAgain = await fulfillmentRead(sent.body);
    check("real: removing the fulfillment opt-in again hides the previous projection",
      closedAgain.status === 404 && closedAgain.noStore && closedAgain.projection === null);
    await stage("real-split-shipment-recovered");

    // Use a dedicated order in the disposable fixture. Confirming its return restores the starting stock.
    assert.match(SITE, /^fixture-[a-z0-9-]+-a\.smartstock\.localhost$/);
    // The split-shipment recovery reload cleared the import form.
    await admin.locator('[data-test="tab-sellerFiles"]').click();
    await admin.fill('[data-test="import-seller"]', returnSeller);
    await admin.fill('[data-test="import-marketplace"]', returnMarket);
    const cancellationRef = "SMOKE-CANCEL-READBACK-1";
    await admin.fill('[data-test="import-file"]', [H, `${cancellationRef}\ti1\t2026-12-01\tRAM-001\t2`].join("\n"));
    const cancellationImport = await fixturePostReply(admin, "import_orders", () => admin.click('[data-test="import-run"]'));
    await admin.locator('[data-test="tab-ordersTitle"]').click();
    assert.equal(cancellationImport.data.orders_new, 1);
    const cancellationOrder = admin.locator('[data-test="order"]').filter({
      has: admin.getByText(cancellationRef, { exact: true }),
    });
    const stagingQuantity = () => admin.evaluate(async (company_id) => {
      const url = "/api/method/smartstock.api.v1.list_shelf_contents?" + new URLSearchParams({ company_id });
      const response = await fetch(url, { cache: "no-store" });
      if (!response.ok) throw new Error("Fixture staging read failed: " + response.status);
      const data = (await response.json()).message;
      return Number(data.staging?.items.find(item => item.sku === "RAM-001")?.quantity ?? 0);
    }, cancellationImport.body.company_id);
    const stagedBefore = await stagingQuantity();
    assert(Number.isFinite(stagedBefore));
    await cancellationOrder.locator('[data-test="order-confirm"]').click();
    await cancellationOrder.locator('[data-status="confirmed"]').waitFor({ timeout: 60000 });
    const recoveryPickList = cancellationOrder.locator('[data-test="order-picklist"]');
    const recoveryQuantities = cancellationOrder.locator('[data-test="collect-qty"]');
    const recoveryConfirm = cancellationOrder.locator('[data-test="pick-collected"]');
    await cancellationOrder.locator('[data-test="order-documents"]').click();
    await recoveryPickList.click();
    await recoveryQuantities.first().waitFor();
    const quantityCount = await recoveryQuantities.count();
    let reservedTotal = 0;
    for (let index = 0; index < quantityCount; index++) {
      const input = recoveryQuantities.nth(index);
      reservedTotal += Number(await input.inputValue());
      await input.fill(index === 0 ? "1" : "0");
    }
    assert.equal(reservedTotal, 2);
    const recoveryPosts = [];
    const watchRecoveryPick = req => { if (isFixturePost(req, "confirm_pick")) recoveryPosts.push(req); };
    admin.on("request", watchRecoveryPick);
    try {
      const committedPick = await fixturePostReply(admin, "confirm_pick", () => recoveryConfirm.click(), { loseReply: true });
      assert.equal(committedPick.data.status, "picking");
      assert.equal(committedPick.body.picked.reduce((sum, line) => sum + line.quantity, 0), 1);
      assert(committedPick.body.picked.find(line => line.quantity === 1)?.reservation_id);
      await cancellationOrder.locator('[data-test="pick-result-unconfirmed"]').waitFor();
      await recoveryConfirm.waitFor({ state: "detached" });
      assert(await cancellationOrder.locator('[data-test="order-pick"]').isDisabled());
      assert.equal(await stagingQuantity(), stagedBefore + 1);

      await cancellationOrder.locator('[data-test="order-documents"]').click();
      const [reply] = await Promise.all([
        admin.waitForResponse(response => {
          const url = new URL(response.url());
          return response.ok() && response.request().method() === "GET" && pickRead(url) &&
            url.searchParams.get("company_id") === committedPick.body.company_id &&
            url.searchParams.get("order_id") === committedPick.body.order_id;
        }, { timeout: 30000 }),
        recoveryPickList.click(),
      ]);
      const readback = (await reply.json()).message;
      assert.equal(readback.order_id, committedPick.body.order_id);
      assert.equal(readback.company_id, committedPick.body.company_id);
      assert.equal(readback.lines.length, 1);
      assert.equal(readback.lines[0].quantity, 1);
      assert.equal(readback.picked.reduce((sum, line) => sum + line.quantity, 0), 1);
      await cancellationOrder.locator('[data-test="picked-line"]').waitFor();
      assert.equal(await recoveryQuantities.inputValue(), "1");
      assert.equal(recoveryPosts.length, 1);
      assert.equal(await stagingQuantity(), stagedBefore + 1);
      check("real: a lost partial pick reply reads one staged and one remaining without another write", true);

      await admin.reload();
      await cancellationOrder.locator('[data-status="picking"]').waitFor({ timeout: 60000 });
      assert.equal(await cancellationOrder.locator('[data-test="pick-result-unconfirmed"]').count(), 0);
      const reviewRemaining = cancellationOrder.locator('[data-test="order-pick"]');
      const [reviewReply] = await Promise.all([
        admin.waitForResponse(response => {
          const url = new URL(response.url());
          return response.ok() && response.request().method() === "GET" && pickRead(url) &&
            url.searchParams.get("company_id") === committedPick.body.company_id &&
            url.searchParams.get("order_id") === committedPick.body.order_id;
        }, { timeout: 30000 }),
        reviewRemaining.click(),
      ]);
      const reloadedPick = (await reviewReply.json()).message;
      assert.equal(reloadedPick.company_id, committedPick.body.company_id);
      assert.equal(reloadedPick.order_id, committedPick.body.order_id);
      assert.deepEqual(reloadedPick.lines, readback.lines);
      assert.deepEqual(reloadedPick.picked, readback.picked);
      await cancellationOrder.locator('[data-test="picked-line"]').waitFor();
      assert.equal(await recoveryQuantities.inputValue(), "1");
      assert.equal(recoveryPosts.length, 1);
      assert.equal(await stagingQuantity(), stagedBefore + 1);
      check("real: after a reload reviewing a partial pick reads the same quantities without another write", true);

      const remainingPick = await fixturePostReply(admin, "confirm_pick", () => recoveryConfirm.click());
      assert.equal(remainingPick.data.status, "picked");
      assert.equal(remainingPick.body.picked.length, 1);
      assert.equal(remainingPick.body.picked[0].reservation_id, readback.lines[0].reservation_id);
      assert.equal(remainingPick.body.picked[0].quantity, 1);
      assert.equal(recoveryPosts.length, 2);
    } finally { admin.off("request", watchRecoveryPick); }
    await cancellationOrder.locator('[data-status="picked"]').waitFor({ timeout: 60000 });
    assert.equal(await stagingQuantity(), stagedBefore + 2);
    // An isolated tab interrupts the request before transport; one read cannot authorize a retry.
    const unconfirmedCancelTab = await adminCtx.newPage();
    try {
      await unconfirmedCancelTab.goto(admin.url());
      const held = unconfirmedCancelTab.locator('[data-test="order"]').filter({
        has: unconfirmedCancelTab.getByText(cancellationRef, { exact: true }),
      });
      await held.locator('[data-status="picked"]').waitFor({ timeout: 60000 });
      let cancellationsSent = 0;
      unconfirmedCancelTab.on("request", request => { if (isFixturePost(request, "cancel_order")) ++cancellationsSent; });
      await unconfirmedCancelTab.evaluate(() => {
        const originalFetch = window.fetch.bind(window);
        window.fetch = (url, options) => {
          if (options?.method === "POST" && new URL(url, location.href).pathname.endsWith(".cancel_order")) {
            window.fetch = originalFetch;
            return Promise.reject(new TypeError("Fixture cancellation interrupted before transport"));
          }
          return originalFetch(url, options);
        };
      });
      await held.locator('[data-test="order-more"]').click();
      await held.locator('[data-test="order-cancel"]').click();
      const pending = unconfirmedCancelTab.locator('[data-test="order-cancel-pending"]');
      await pending.getByText(cancellationRef, { exact: true }).waitFor();
      await unconfirmedCancelTab.reload();
      await pending.getByText(cancellationRef, { exact: true }).waitFor();
      await pending.locator('[data-test="order-cancel-check"]').click();
      await pending.getByText("The status check did not confirm cancellation", { exact: false }).waitFor();
      assert.equal(cancellationsSent, 0);
      assert(await held.locator('[data-test="order-dispatch"]').isDisabled());
      assert.equal(await held.locator('[data-test="order-return"]').count(), 0);
      assert.equal(await stagingQuantity(), stagedBefore + 2);
      check("real: cancellation lost before transport stays unresolved after reload and leaves staging untouched", true);
    } finally {
      await unconfirmedCancelTab.close();
    }
    let cancellationPosts = 0;
    const watchCancellation = request => { if (isFixturePost(request, "cancel_order")) ++cancellationPosts; };
    admin.on("request", watchCancellation);
    await cancellationOrder.locator('[data-test="order-more"]').click();
    const heldCancellation = await fixturePostReply(admin, "cancel_order",
      () => cancellationOrder.locator('[data-test="order-cancel"]').click(), { replaceReplyStatus: 503 });
    assert.equal(heldCancellation.data.status, "return_pending");
    const cancellationPending = admin.locator('[data-test="order-cancel-pending"]');
    await cancellationPending.getByText(cancellationRef, { exact: true }).waitFor();
    assert(await cancellationOrder.locator('[data-test="order-dispatch"]').isDisabled());
    const cancellationMarker = await admin.evaluate(() => {
      const key = Object.keys(sessionStorage).find(key => key.startsWith("smartstock:pending-order-cancellations:"));
      return key ? JSON.parse(sessionStorage.getItem(key)) : [];
    });
    assert.deepEqual(cancellationMarker, [{ companyId: heldCancellation.body.company_id,
      orderId: heldCancellation.body.order_id, orderReference: cancellationRef }]);
    await admin.reload();
    await cancellationPending.getByText(cancellationRef, { exact: true }).waitFor();
    const confirmPieces = cancellationOrder.locator('[data-test="order-return"]');
    await confirmPieces.waitFor();
    assert(await confirmPieces.isDisabled());
    await cancellationPending.locator('[data-test="order-cancel-check"]').click();
    await admin.locator('[data-test="order-cancel-readback"]').getByText(cancellationRef, { exact: true }).waitFor();
    await cancellationOrder.locator('[data-status="return_pending"]').waitFor({ timeout: 60000 });
    assert.equal(cancellationPosts, 1);
    assert.equal(await stagingQuantity(), stagedBefore + 2);
    admin.off("request", watchCancellation);
    check("real: a temporary cancellation error leaves the units in staging and reads it without another cancel", true);
    assert(await admin.evaluate(() => !Object.keys(sessionStorage).some(key => key.startsWith("smartstock:pending-order-cancellations:"))));
    check("real: refreshing a held cancellation restores the exact order and never resends the cancel", true);
    const returned = await fixturePostReply(admin, "confirm_return", () => cancellationOrder.locator('[data-test="order-return"]').click());
    assert.equal(returned.data.status, "cancelled");
    await cancellationOrder.locator('[data-status="cancelled"]').waitFor();
    assert.equal(await stagingQuantity(), stagedBefore);
    check("real: separately confirming the physical return releases the staged units", true);

    const confirmRef = "SMOKE-ORDER-CONFIRM-READBACK-1";
    await admin.locator('[data-test="tab-sellerFiles"]').click();
    await admin.fill('[data-test="import-seller"]', returnSeller);
    await admin.fill('[data-test="import-marketplace"]', returnMarket);
    await admin.fill('[data-test="import-file"]', [H, `${confirmRef}\ti1\t2026-12-01\tRAM-001\t1`].join("\n"));
    const confirmImport = await fixturePostReply(admin, "import_orders", () => admin.click('[data-test="import-run"]'));
    await admin.locator('[data-test="tab-ordersTitle"]').click();
    assert.equal(confirmImport.data.orders_new, 1);
    const confirmOrder = admin.locator('[data-test="order"]').filter({ has: admin.getByText(confirmRef, { exact: true }) });
    // Losing a confirmation before transport cannot prove that it is safe to send again.
    const interruptedConfirmTab = await adminCtx.newPage();
    try {
      await interruptedConfirmTab.goto(admin.url());
      const held = interruptedConfirmTab.locator('[data-test="order"]').filter({
        has: interruptedConfirmTab.getByText(confirmRef, { exact: true }),
      });
      await held.locator('[data-status="imported"]').waitFor({ timeout: 60000 });
      let posts = 0;
      interruptedConfirmTab.on("request", request => { if (isFixturePost(request, "confirm_order")) ++posts; });
      await interruptedConfirmTab.evaluate(() => {
        const originalFetch = window.fetch.bind(window);
        window.fetch = (url, options) => {
          if (options?.method === "POST" && new URL(url, location.href).pathname.endsWith(".confirm_order")) {
            window.fetch = originalFetch;
            return Promise.reject(new TypeError("Fixture confirmation interrupted before transport"));
          }
          return originalFetch(url, options);
        };
      });
      const confirmButton = held.locator('[data-test="order-confirm"]');
      await confirmButton.click();
      const pending = interruptedConfirmTab.locator('[data-test="order-confirm-pending"]');
      await pending.getByText(confirmRef, { exact: true }).waitFor();
      await interruptedConfirmTab.reload();
      await pending.getByText(confirmRef, { exact: true }).waitFor();
      await confirmButton.waitFor();
      assert(await confirmButton.isDisabled());
      const [reply] = await Promise.all([
        interruptedConfirmTab.waitForResponse(response => {
          const url = new URL(response.url());
          return response.request().method() === "GET" && url.pathname.endsWith(".list_orders") &&
            url.searchParams.get("company_id") === confirmImport.body.company_id &&
            url.searchParams.get("order_reference") === confirmRef;
        }),
        pending.locator('[data-test="order-confirm-check"]').click(),
      ]);
      assert(reply.ok());
      const exact = (await reply.json()).message.orders;
      assert.equal(exact.length, 1);
      assert.equal(exact[0].external_order_id, confirmRef);
      assert.equal(exact[0].status, "imported");
      assert.equal(exact[0].sales_order, null);
      await pending.locator('[data-test="order-confirm-check"]:enabled').waitFor();
      assert(await confirmButton.isDisabled());
      assert.equal(await held.locator('[data-test="order-pick"]').count(), 0);
      assert.equal(await interruptedConfirmTab.locator('[data-test="order-confirm-readback"]').count(), 0);
      assert.equal(posts, 0);
      check("real: confirmation interrupted before transport stays unresolved after reload without a sales order or a retry", true);
    } finally {
      await interruptedConfirmTab.close();
    }
    let sentConfirms = 0;
    const observeConfirms = request => { if (isFixturePost(request, "confirm_order")) ++sentConfirms; };
    admin.on("request", observeConfirms);
    const savedConfirmation = await fixturePostReply(admin, "confirm_order",
      () => confirmOrder.locator('[data-test="order-confirm"]').click(), { replaceReplyStatus: 503 });
    assert.equal(savedConfirmation.data.status, "confirmed");
    assert(savedConfirmation.data.sales_order);
    const heldConfirmation = admin.locator('[data-test="order-confirm-pending"]');
    await heldConfirmation.getByText(confirmRef, { exact: true }).waitFor();
    assert(await confirmOrder.locator('[data-test="order-confirm"]').isDisabled());
    const confirmationMarker = await admin.evaluate(() => {
      const key = Object.keys(sessionStorage).find(key => key.startsWith("smartstock:pending-order-confirmations:"));
      return key ? JSON.parse(sessionStorage.getItem(key)) : [];
    });
    assert.deepEqual(confirmationMarker, [{ companyId: savedConfirmation.body.company_id,
      orderId: savedConfirmation.body.order_id, orderReference: confirmRef }]);
    await admin.reload();
    await heldConfirmation.getByText(confirmRef, { exact: true }).waitFor();
    await confirmOrder.locator('[data-test="order-pick"]').waitFor();
    assert(await confirmOrder.locator('[data-test="order-pick"]').isDisabled());
    await heldConfirmation.locator('[data-test="order-confirm-check"]').click();
    const evidence = admin.locator('[data-test="order-confirm-readback"]');
    await evidence.getByText(savedConfirmation.data.sales_order, { exact: true }).waitFor();
    await confirmOrder.locator('[data-status="confirmed"]').waitFor({ timeout: 60000 });
    assert.equal(sentConfirms, 1);
    admin.off("request", observeConfirms);
    await confirmOrder.locator('[data-test="order-documents"]').click();
    await confirmOrder.locator('[data-test="order-picklist"]').click();
    const reservedOnce = confirmOrder.locator('[data-test="collect-qty"]');
    await reservedOnce.waitFor();
    assert.equal(await reservedOnce.count(), 1);
    assert.equal(await reservedOnce.inputValue(), "1");
    check("real: a temporary confirmation error reads one original sales order and keeps exactly one reserved unit without another confirmation", true);
    assert(await admin.evaluate(() => !Object.keys(sessionStorage).some(key => key.startsWith("smartstock:pending-order-confirmations:"))));
    check("real: a held confirmation survives tab reload and recovers the exact sales order without repeating its reservation", true);
    await confirmOrder.locator('[data-test="order-more"]').click();
    await confirmOrder.locator('[data-test="order-cancel"]').click();
    await confirmOrder.locator('[data-status="cancelled"]').waitFor({ timeout: 60000 });
  } catch (error) {
    console.log("orders flow failed:", String(error).slice(0, 400));
    console.log((await admin.locator("body").innerText()).slice(0, 800));
    await stage("real-orders-failed");
    check("real: orders flow", false);
  }
}

// Accounting transfer failure paths as the fixture administrator: a rejected delivery retries until the
// destination recovers, and a "not posted" answer reposts an unclear transfer. Synthetic destination only.
{
  const adminCtx = await smokeContext({ ignoreHTTPSErrors: true, viewport: { width: 900, height: 1100 } });
  const admin = await adminCtx.newPage();
  const stage = async (name) => { try { await admin.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: true }); } catch {} };
  const siteConf = (args) => execSync(`../runtime/compose exec -T backend bench --site ${SITE} ${args}`, { stdio: "pipe", timeout: 60000 });
  try {
    await admin.goto(`${BASE}/smartstock`);
    await admin.waitForSelector('[data-test="signin"]', { timeout: 30000 });
    await admin.fill('[data-test="usr"]', process.env.SMOKE_ADMIN ?? "administrator@smartstock.example.com");
    await admin.fill('[data-test="pwd"]', PASSWORD);
    await admin.click('[data-test="signin-submit"]');
    await admin.waitForSelector('[data-test="nav-orders"]', { timeout: 45000 });
    await admin.click('[data-test="nav-orders"]');
    await admin.click('[data-test="tab-sellerFiles"]');
    await admin.waitForSelector('[data-test="import-file"]', { timeout: 30000 });
    const H = "order-id\torder-item-id\tpurchase-date\tsku\tquantity-purchased";
    const importOrder = async (orderId) => {
      await admin.click('[data-test="tab-sellerFiles"]');
      await admin.fill('[data-test="import-seller"]', "Smoke Seller");
      await admin.fill('[data-test="import-marketplace"]', "DE");
      await admin.fill('[data-test="import-file"]', [H, `${orderId}\ti1\t2026-12-01\tRAM-001\t1`].join("\n"));
      await admin.click('[data-test="import-run"]');
    await admin.click('[data-test="tab-ordersTitle"]');
      const ord = admin.locator('[data-test="order"]').filter({ hasText: orderId });
      await ord.first().waitFor({ timeout: 30000 });
      return ord;
    };
    const dispatch = async (ord) => {
      await ord.locator('[data-test="order-confirm"]').click();
      await ord.locator('[data-status="confirmed"]').waitFor({ timeout: 45000 });
      await ord.locator('[data-test="order-documents"]').click();
      await ord.locator('[data-test="order-picklist"]').click();
      await ord.locator('[data-test="pick-collected"]').waitFor({ timeout: 30000 });
      await ord.locator('[data-test="pick-collected"]').click();
      await ord.locator('[data-status="picked"]').waitFor({ timeout: 45000 });
      await ord.locator('[data-test="order-dispatch"]').click();
      await ord.locator('[data-status="dispatched"]').waitFor({ timeout: 45000 });
    };
    // Poll the stored transfer state until the panel offers the given control (the delivery job runs in the background).
    const refreshUntil = async (ord, selector, rounds = 8) => {
      for (let i = 0; i < rounds; i++) {
        if ((await ord.locator(selector).count()) === 1) return true;
        await ord.locator('[data-test="transfer-refresh"]').click();
        await admin.waitForTimeout(3000);
      }
      return (await ord.locator(selector).count()) === 1;
    };

    // Poll the open panel until the transfer confirms: the periodic scan (every 5 minutes) can deliver a
    // pending transfer in the background, so re-read and retry only while the retry is still offered.
    const awaitConfirmed = async (ord, rounds = 15) => {
      for (let i = 0; i < rounds; i++) {
        if ((await ord.locator('[data-test="invoice-external"]').count()) === 1) return true;
        await ord.locator('[data-test="transfer-refresh"]').click();
        await admin.waitForTimeout(2000);
        if ((await ord.locator('[data-test="invoice-external"]').count()) === 1) return true;
        const retry = ord.locator('[data-test="transfer-retry"]');
        if (await retry.count() === 1 && await retry.isEnabled()) await retry.click();
        await admin.waitForTimeout(2000);
      }
      return (await ord.locator('[data-test="invoice-external"]').count()) === 1;
    };

    // A rejecting destination: the delivery stays pending and only confirms once the destination recovers.
    siteConf("set-config smartstock_accounting_destination smartstock.test_invoice.synthetic");
    setAccountingMode("reject");
    const ordA = await importOrder("SMOKE-101-1");
    await dispatch(ordA);
    await ordA.locator('[data-test="invoice-issue"]').click();
    await ordA.locator('[data-test="invoice-panel"]').waitFor({ timeout: 60000 });
    const offered = await refreshUntil(ordA, '[data-test="transfer-retry"]');
    check("real: a rejected accounting delivery stays pending and offers a retry", offered);
    await stage("real-transfer-rejected");
    let repeatedRejection;
    for (let attempt = 0; attempt < 4; attempt++) {
      try {
        repeatedRejection = await fixturePostReply(admin, "retry_transfer", () => ordA.locator('[data-test="transfer-retry"]').click());
        break;
      } catch (error) {
        // On this disposable fixture, the scheduler may already be delivering the rejected
        // transfer. The server deliberately refuses an overlapping retry without writing.
        if (error.status !== 409 || error.code !== "transfer_not_retryable" || attempt === 3) throw error;
        await ordA.locator('[data-test="transfer-refresh"]').click();
        await admin.waitForTimeout(500);
        await refreshUntil(ordA, '[data-test="transfer-retry"]');
      }
    }
    // Wait for the acknowledged result and for the UI to finish its own orders refresh.
    // A slow runner can still be processing the retry after an arbitrary sleep.
    const retryReady = ordA.locator('[data-test="transfer-retry"]').and(admin.locator("button:enabled"));
    const pendingAgain = repeatedRejection.data.status === "pending" ||
      (repeatedRejection.data.status === "in_flight" && await refreshUntil(ordA, '[data-test="transfer-retry"]'));
    if (pendingAgain) await retryReady.waitFor({ timeout: 45000 });
    check("real: retrying while the destination still rejects keeps the transfer pending",
      pendingAgain && !repeatedRejection.data.external_reference &&
      await ordA.locator('[data-test="invoice-external"]').count() === 0);
    setAccountingMode("accept");
    check("real: the retry confirms the transfer once the destination recovers", (await awaitConfirmed(ordA)) && (await ordA.locator('[data-test="transfer-retry"]').count()) === 0);
    await stage("real-transfer-retry-confirmed");

    // A lost acknowledgement: Finance states the earlier posting did not happen and the transfer reposts.
    setAccountingMode("lose_ack");
    const ordB = await importOrder("SMOKE-102-1");
    await dispatch(ordB);
    await ordB.locator('[data-test="invoice-issue"]').click();
    await ordB.locator('[data-test="invoice-panel"]').waitFor({ timeout: 60000 });
    const unclear = await refreshUntil(ordB, '[data-test="transfer-earlier"]');
    check("real: a lost acknowledgement asks Finance to reconcile the second invoice", unclear);
    check("real: a lost acknowledgement cannot be retried before Finance selects an outcome", await ordB.locator('[data-test="transfer-retry"]').isDisabled());
    // The destination recovers before Finance answers, so the repost below can confirm.
    setAccountingMode("accept");
    await ordB.locator('[data-test="transfer-earlier"]').selectOption("not_posted");
    await ordB.locator('[data-test="transfer-retry"]').click();
    check("real: stating no earlier posting reposts the transfer and confirms it", (await awaitConfirmed(ordB)) && (await ordB.locator('[data-test="transfer-retry"]').count()) === 0);
    await stage("real-transfer-not-posted");
  } catch (error) {
    console.log("transfer failure paths failed:", String(error).slice(0, 400));
    console.log((await admin.locator("body").innerText()).slice(0, 800));
    await stage("real-transfer-failures-failed");
    check("real: transfer failure paths", false);
  } finally {
    // bench has no remove-config: an empty value switches the destination off (the connector treats it as not configured).
    try { setAccountingMode("accept"); } catch (e) { console.log("could not reset fixture mode", String(e).slice(0, 200)); }
    try { siteConf("set-config smartstock_accounting_destination ''"); } catch (e) { console.log("could not clear fixture destination", String(e).slice(0, 200)); }
  }
}

// Members screen as the fixture administrator: list, invite, revoke, company profile that survives a reload.
{
  const adminCtx = await smokeContext({ ignoreHTTPSErrors: true, viewport: { width: 900, height: 1100 } });
  const admin = await adminCtx.newPage();
  const stage = async (name) => { try { await admin.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: true }); } catch {} };
  try {
    await admin.goto(`${BASE}/smartstock`);
    await admin.waitForSelector('[data-test="signin"]', { timeout: 30000 });
    await admin.fill('[data-test="usr"]', process.env.SMOKE_ADMIN ?? "administrator@smartstock.example.com");
    await admin.fill('[data-test="pwd"]', PASSWORD);
    await admin.click('[data-test="signin-submit"]');
    const trace = [];
    admin.on("response", async (r) => {
      const u = r.url();
      if (!/get_company_profile|update_company_profile|set_notifications|set_order_limit|set_max_line/.test(u)) return;
      let note = "";
      try { const j = await r.json(); note = j?.data?.legal_name ?? j?.message?.legal_name ?? ""; } catch {}
      trace.push(`${new Date().toISOString().slice(11, 23)} ${r.request().method()} ${u.split("/").pop().split("?")[0]} ${r.status()} ${note}`);
    });
    await admin.waitForSelector('[data-test="nav-members"]', { timeout: 45000 });
    const matchProfile = url => url.pathname.endsWith(".get_company_profile");
    let failedCompany = "";
    await admin.route(matchProfile, async route => {
      const request = route.request();
      assert.equal(request.method(), "GET");
      failedCompany = new URL(request.url()).searchParams.get("company_id");
      await route.fulfill({ status: 503, json: { error: { code: "server", message: "Temporary company profile read error." } } });
    }, { times: 1 });
    await admin.click('[data-test="nav-members"]');
    await admin.waitForSelector('[data-test="member"]', { timeout: 30000 });
    check("real: members are listed", (await admin.locator('[data-test="member"]').count()) >= 1);
    const profileRetry = admin.locator('[data-test="profile-read-retry"]');
    await profileRetry.waitFor();
    assert.equal(await admin.locator('[data-test="profile-save"]').count(), 0);
    const [recoveredProfile] = await Promise.all([
      admin.waitForResponse(response => response.request().method() === "GET" && response.ok() && matchProfile(new URL(response.url()))),
      profileRetry.click(),
    ]);
    await admin.locator('[data-test="profile-save"]').waitFor();
    const restoredProfile = (await recoveredProfile.json()).message;
    check("real: a temporary company profile read error hides editing until the exact profile is reloaded",
      !!failedCompany && restoredProfile.company_id === failedCompany &&
        await admin.locator('[data-test="profile-order-limit"]').inputValue() === String(restoredProfile.max_line_quantity) &&
        !trace.some(row => row.includes(" POST ")));
    await admin.fill('[data-test="invite-email"]', "smoke.invitee@example.invalid");
    await admin.selectOption('[data-test="invite-role"]', "Viewer");
    await admin.click('[data-test="invite-send"]');
    await admin.waitForSelector('[data-test="invite-link"]', { timeout: 30000 });
    await admin.waitForSelector('[data-test="invitation"]', { timeout: 30000 });
    check("real: an invitation is created, its link shown and it is listed", (await admin.locator('[data-test="invitation"]').filter({ hasText: "smoke.invitee@example.invalid" }).count()) === 1);
    await stage("real-members-invited");
    await admin.locator('[data-test="invitation"]').filter({ hasText: "smoke.invitee@example.invalid" }).locator('[data-test="revoke"]').click();
    await admin.waitForFunction(() => ![...document.querySelectorAll('[data-test="invitation"]')].some((e) => e.textContent.includes("smoke.invitee@example.invalid")), null, { timeout: 30000 });
    check("real: the invitation is revoked", true);
    await admin.fill('[data-test="profile-legal-name"]', "Smoke Company GmbH");
    await admin.fill('[data-test="profile-email"]', "office@example.invalid");
    await admin.fill('[data-test="profile-address"]', "1 Example Street, 10115 Berlin");
    await admin.check('[data-test="profile-notify-dispatch"]');
    const limit = admin.locator('[data-test="profile-order-limit"]');
    const saveProfile = admin.locator('[data-test="profile-save"]');
    await limit.fill("٥٫٥");
    assert(await saveProfile.isDisabled());
    await limit.fill("٥٠٠");
    const writes = [];
    const trackProfileWrites = request => {
      for (const method of ["update_company_profile", "set_order_limit", "set_notifications"]) {
        if (isFixturePost(request, method)) writes.push(method);
      }
    };
    admin.on("request", trackProfileWrites);
    const savedProfile = await fixturePostReply(admin, "update_company_profile",
      () => saveProfile.click(), { replaceReplyStatus: 503 });
    const checkProfileSave = admin.locator('[data-test="profile-check-save"]');
    await checkProfileSave.waitFor();
    assert(await saveProfile.isDisabled());
    const [observedProfile] = await Promise.all([
      admin.waitForResponse(response => response.request().method() === "GET" && response.ok() && matchProfile(new URL(response.url()))),
      checkProfileSave.click(),
    ]);
    const checked = (await observedProfile.json()).message;
    await admin.locator('[data-test="profile-save-readback"]').getByText("The saved settings match your changes.").waitFor();
    admin.off("request", trackProfileWrites);
    check("real: a temporary company profile error reads the saved settings without a second write",
      writes.join(",") === "update_company_profile" && savedProfile.body.max_line_quantity === 500
        && savedProfile.body.notify_dispatch === true && savedProfile.data.legal_name === "Smoke Company GmbH"
        && checked.company_id === savedProfile.data.company_id && checked.max_line_quantity === 500
        && /^[0-9a-f]{64}$/.test(savedProfile.body.expected_revision)
        && savedProfile.body.expected_revision === restoredProfile.profile_revision
        && checked.profile_revision === savedProfile.data.profile_revision
        && checked.profile_revision !== restoredProfile.profile_revision);
    await admin.reload();
    await admin.waitForSelector('[data-test="profile-legal-name"]', { timeout: 45000 });
    await admin.waitForFunction(() => document.querySelector('[data-test="profile-legal-name"]')?.value === "Smoke Company GmbH", null, { timeout: 30000 }).catch(async (e) => {
      console.log("profile requests:", trace.join(" | "));
      console.log("profile after reload:", JSON.stringify({ legal: await admin.inputValue('[data-test="profile-legal-name"]'), email: await admin.inputValue('[data-test="profile-email"]'), address: await admin.inputValue('[data-test="profile-address"]'), company: await admin.locator("select").first().evaluate((el) => el.options[el.selectedIndex]?.text), url: admin.url() }));
      throw e;
    });
    check("real: the company profile is saved and still there after a reload", true);
    await admin.waitForFunction(() => document.querySelector('[data-test="profile-order-limit"]')?.value === "500" && document.querySelector('[data-test="profile-notify-dispatch"]')?.checked === true, null, { timeout: 30000 });
    check("real: the dispatch setting and Arabic keypad order line limit are kept after a reload", true);
    await stage("real-members-profile");
    // A member whose role may be changed (not the signed-in administrator): change role, deactivate, reload, then restore.
    const rows = admin.locator('[data-test="member"]');
    const total = await rows.count();
    let target = null;
    for (let i = 0; i < total && !target; i++) {
      const row = rows.nth(i);
      const user = await row.getAttribute("data-user");
      const role = await row.locator('[data-test="role"]').inputValue();
      // Never touch the signed-in administrator or an owner: changing them could lock later flows out.
      if (user !== (process.env.SMOKE_ADMIN ?? "administrator@smartstock.example.com") && role !== "Owner" && role !== "Administrator" && await row.locator('[data-test="role"]').isEnabled()) target = user;
    }
    check("real: a member whose role can be changed exists", target !== null);
    if (target) {
      const row = () => admin.locator(`[data-test="member"][data-user="${target}"]`);
      const original = await row().locator('[data-test="role"]').inputValue();
      const other = original === "Viewer" ? "Warehouse Staff" : "Viewer";
      const options = await row().locator('[data-test="role"] option').evaluateAll((o) => o.map((x) => x.value));
      const next = options.includes(other) ? other : options.find((v) => v !== original);
      await row().locator('[data-test="role"]').selectOption(next);
      await admin.waitForFunction(([u, v]) => document.querySelector(`[data-test="member"][data-user="${u}"] [data-test="role"]`)?.value === v && !document.querySelector(`[data-test="member"][data-user="${u}"] [data-test="role"]`).disabled, [target, next], { timeout: 30000 });
      await admin.reload();
      await admin.waitForSelector(`[data-test="member"][data-user="${target}"]`, { timeout: 45000 });
      await admin.waitForFunction(([u, v]) => document.querySelector(`[data-test="member"][data-user="${u}"] [data-test="role"]`)?.value === v, [target, next], { timeout: 30000 });
      check("real: a changed member role is kept after a reload", true);
      const toggleActive = row().locator('[data-test="toggle-active"]');
      let directoryWrites = 0;
      const countDirectoryWrites = request => { if (isFixturePost(request, "update_member")) directoryWrites++; };
      admin.on("request", countDirectoryWrites);
      try {
        const saved = await fixturePostReply(admin, "update_member", () => toggleActive.click(), { failNextRead: "list_members" });
        assert.equal(saved.body.user, target);
        assert.equal(saved.body.active, 0);
        const retryDirectory = admin.locator('[data-test="members-directory-retry"] button');
        await retryDirectory.waitFor({ timeout: 30000 });
        assert.equal(await toggleActive.isDisabled(), true);
        assert.equal(await admin.locator('[data-test="invite-send"]').isDisabled(), true);
        const [directory] = await Promise.all([
          admin.waitForResponse(response => response.ok() && response.request().method() === "GET" &&
            new URL(response.url()).pathname.endsWith(".list_members"), { timeout: 30000 }),
          retryDirectory.click(),
        ]);
        await retryDirectory.waitFor({ state: "detached" });
        const { members: refreshed } = (await directory.json()).message;
        check("real: an acknowledged member change requires a fresh directory and retry does not repeat the write",
          directoryWrites === 1 && new URL(directory.url()).searchParams.get("company_id") === saved.body.company_id &&
          refreshed.some(member => member.user === target && !member.active) && await toggleActive.isEnabled());
      } finally { admin.off("request", countDirectoryWrites); }
      await admin.waitForFunction((u) => /–/.test(document.querySelector(`[data-test="member"][data-user="${u}"]`)?.textContent ?? ""), target, { timeout: 30000 });
      check("real: a member can be deactivated", true);
      await stage("real-members-role");
      await row().locator('[data-test="toggle-active"]').click();
      await admin.waitForFunction((u) => /✓/.test(document.querySelector(`[data-test="member"][data-user="${u}"]`)?.textContent ?? ""), target, { timeout: 30000 });
      await row().locator('[data-test="role"]').selectOption(original);
      await admin.waitForFunction(([u, v]) => document.querySelector(`[data-test="member"][data-user="${u}"] [data-test="role"]`)?.value === v && !document.querySelector(`[data-test="member"][data-user="${u}"] [data-test="role"]`).disabled, [target, original], { timeout: 30000 });
      check("real: the member is reactivated and the role restored", true);
    }
  } catch (error) {
    console.log("members flow failed:", String(error).slice(0, 400));
    console.log((await admin.locator("body").innerText()).slice(0, 800));
    await stage("real-members-failed");
    check("real: members flow", false);
  }
}

// Stock count as the fixture administrator: a count posts one correction and is listed; the form refuses empty input.
{
  const adminCtx = await smokeContext({ ignoreHTTPSErrors: true, viewport: { width: 900, height: 1100 } });
  const admin = await adminCtx.newPage();
  const stage = async (name) => { try { await admin.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: true }); } catch {} };
  try {
    await admin.goto(`${BASE}/smartstock`);
    await admin.waitForSelector('[data-test="signin"]', { timeout: 30000 });
    await admin.fill('[data-test="usr"]', process.env.SMOKE_ADMIN ?? "administrator@smartstock.example.com");
    await admin.fill('[data-test="pwd"]', PASSWORD);
    await admin.click('[data-test="signin-submit"]');
    await admin.waitForSelector('[data-test="nav-catalog"]', { timeout: 45000 });
    // Start from the same product as the ordinary flow but omit it from the
    // baseline list. SKU lookup, the count write and its replay stay real.
    const productList = url => url.pathname.endsWith(".list_products");
    let omitted;
    await admin.route(productList, async route => {
      if (new URL(route.request().url()).searchParams.has("search")) return route.continue();
      const response = await route.fetch();
      const payload = await response.json();
      const products = payload.message.products;
      omitted = products.find(product => product.active);
      await route.fulfill({ response, json: { ...payload, message: { ...payload.message,
        products: products.filter(product => product.product_id !== omitted?.product_id),
      } } });
    });
    await admin.click('[data-test="nav-catalog"]');
    await admin.click('[data-test="catalog-tab-count"]');
    await admin.waitForSelector('[data-test="count-form"]', { timeout: 30000 });
    await admin.waitForFunction(() => document.querySelector('[data-test="count-shelf"]').options.length >= 2, null, { timeout: 30000 });
    await admin.click('[data-test="count-save"]');
    check("real: an empty count is refused in the form", (await admin.locator('[data-test="count-invalid"]').count()) === 1);
    const before = await admin.locator('[data-test="count-row"]').count();
    assert.ok(omitted?.sku);
    const picker = admin.locator('[data-test="count-product"]');
    assert.ok(!(await picker.locator("option").allTextContents()).some(label => label.startsWith(omitted.sku + " · ")));
    const search = admin.locator('[data-test="count-sku-search"]');
    const searchResponse = admin.waitForResponse(response => {
      const query = new URL(response.url());
      return productList(query) && query.searchParams.get("search") === omitted.sku && query.searchParams.get("active") === "1";
    });
    await search.fill(omitted.sku);
    assert.ok((await (await searchResponse).json()).message.products.some(product => product.product_id === omitted.product_id));
    await picker.selectOption(omitted.product_id);
    await admin.selectOption('[data-test="count-shelf"]', { index: 1 });
    await admin.fill('[data-test="count-qty"]', "٤٩٩٫٥");
    await admin.click('[data-test="count-save"]');
    await admin.locator('[data-test="count-invalid"]').waitFor();
    await admin.fill('[data-test="count-qty"]', "٤٩٩");
    await search.fill("no-matching-stock-count-sku");
    await admin.locator('[data-test="count-search-empty"]').waitFor();
    assert.equal(await picker.inputValue(), omitted.product_id);
    const first = await countReply(admin, '[data-test="count-save"]', { replaceReplyStatus: 503 });
    check("real: Arabic keypad stock count saves exactly 499 for the SKU outside the first Catalog page",
      first.body.product_id === omitted.product_id && first.count.product_id === omitted.product_id &&
      first.count.counted_quantity === 499);
    await admin.unroute(productList);
    await admin.locator('[data-test="count-pending"]').waitFor({ timeout: 30000 });
    await admin.reload();
    await admin.click('[data-test="catalog-tab-count"]');
    await admin.locator('[data-test="count-pending"]').filter({ hasText: omitted.sku }).waitFor({ timeout: 45000 });
    check("real: an unconfirmed count survives a browser reload", await admin.locator('[data-test="count-save"]').isDisabled());
    const replay = await countReply(admin, '[data-test="count-retry"]');
    await admin.locator('[data-test="count-saved"]').waitFor({ timeout: 30000 });
    assert.deepEqual(replay.body, first.body);
    assert.ok(first.count.stock_entry, "the fixture count must create an ERPNext correction");
    check("real: a temporary server error reuses the same count and ERPNext stock entry", replay.count.replayed &&
      replay.count.operation_reference === first.body.operation_reference && replay.count.company_id === first.body.company_id &&
      replay.count.count_id === first.count.count_id && replay.count.stock_entry === first.count.stock_entry);
    await admin.waitForFunction((n) => document.querySelectorAll('[data-test="count-row"]').length === n + 1, before, { timeout: 45000 });
    check("real: a stock count is posted and listed", (await admin.locator('[data-test="count-row"]').first().innerText()).includes("499") || (await admin.locator('[data-test="count-row"]').last().innerText()).includes("499"));
    await admin.selectOption('[data-test="count-product"]', first.body.product_id);
    await admin.selectOption('[data-test="count-shelf"]', first.body.location_id);
    const sku = (await admin.locator('[data-test="count-product"] option:checked').textContent()).split(" · ")[0];
    await admin.click('[data-test="catalog-tab-orders"]');
    const panel = admin.locator('[data-test="replenishment"]');
    await panel.getByRole("button", { name: "Stock replenishment", exact: true }).click();
    await panel.getByRole("combobox").nth(0).selectOption(first.body.product_id);
    await panel.getByRole("combobox").nth(1).selectOption({ label: "Smoke Supplier" });
    await panel.getByLabel("Minimum stock").fill("500");
    await panel.getByLabel("Target stock").fill("600");
    await panel.getByRole("button", { name: "Save", exact: true }).click();
    const coverage = panel.getByRole("button", { name: sku, exact: true }).locator("..").locator('[data-test="replenishment-coverage"]');
    const availableBefore = Number((await coverage.innerText()).match(/Available: (-?[\d.]+)/)?.[1]);
    assert.ok(Number.isFinite(availableBefore));
    const editedMinimum = panel.getByLabel("Minimum stock");
    await editedMinimum.fill("501");
    const readRules = url => url.origin === BASE && url.pathname.endsWith(".reorder_rules");
    let rulesReads = 0;
    let ruleWrites = 0;
    const interruptRules = route => {
      assert.equal(route.request().method(), "GET");
      rulesReads++;
      if (rulesReads !== 1) return route.continue();
      return route.fulfill({ status: 503, json: { error: { code: "server", message: "Temporary fixture interruption" } } });
    };
    const countRuleWrite = request => {
      if (request.method() === "POST" && new URL(request.url()).pathname.endsWith(".set_reorder_rule")) ruleWrites++;
    };
    await admin.route(readRules, interruptRules);
    admin.on("request", countRuleWrite);
    await admin.click('[data-test="catalog-tab-count"]');
    const savedCount = await admin.locator('[data-test="count-saved"]').isVisible();
    try {
      await admin.fill('[data-test="count-qty"]', "500");
      const finalCount = await countReply(admin, '[data-test="count-save"]', { failNextRead: "list_counts" });
      await admin.locator('[data-test="count-history-error"]').waitFor();
      await admin.click('[data-test="catalog-tab-orders"]');
      const retryRules = panel.locator('[data-test="replenishment-retry"]');
      await retryRules.waitFor();
      assert.equal(await editedMinimum.inputValue(), "501");
      assert.equal(await panel.getByRole("button", { name: "Save", exact: true }).isDisabled(), true);
      assert.equal(await panel.getByRole("button", { name: "Remove replenishment rule", exact: true }).isDisabled(), true);
      await retryRules.click();
      const availableAfter = availableBefore + finalCount.count.difference;
      await coverage.filter({ hasText: `Available: ${availableAfter} ·` }).waitFor({ timeout: 45000 });
      assert.equal(await editedMinimum.inputValue(), "501");
      assert.equal(await panel.getByRole("button", { name: "Save", exact: true }).isEnabled(), true);
      assert.equal(ruleWrites, 0);
      assert.equal(rulesReads, 2);
      check("real: replenishment preserves edits and allows no rule write until its list recovers", true);
      check("real: a saved count refreshes open replenishment independently of count history",
        finalCount.count.difference === 1 && savedCount);
    } finally {
      admin.off("request", countRuleWrite);
      await admin.unroute(readRules, interruptRules);
    }
    await admin.click('[data-test="catalog-tab-count"]');
    await admin.click('[data-test="count-history-refresh"]');
    await admin.locator('[data-test="count-history-error"]').waitFor({ state: "hidden" });
    await stage("real-stock-count");
  } catch (error) {
    console.log("count flow failed:", String(error).slice(0, 400));
    console.log((await admin.locator("body").innerText()).slice(0, 800));
    await stage("real-count-failed");
    check("real: stock count flow", false);
  }
}

// Reports as the fixture administrator: summary figures, period change, audit history and the stock ageing download.
{
  const adminCtx = await smokeContext({ ignoreHTTPSErrors: true, acceptDownloads: true, viewport: { width: 900, height: 1300 } });
  const admin = await adminCtx.newPage();
  const stage = async (name) => { try { await admin.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: true }); } catch {} };
  try {
    await admin.goto(`${BASE}/smartstock`);
    await admin.waitForSelector('[data-test="signin"]', { timeout: 30000 });
    await admin.fill('[data-test="usr"]', process.env.SMOKE_ADMIN ?? "administrator@smartstock.example.com");
    await admin.fill('[data-test="pwd"]', PASSWORD);
    await admin.click('[data-test="signin-submit"]');
    await admin.waitForSelector('[data-test="nav-reports"]', { timeout: 45000 });
    await admin.click('[data-test="nav-reports"]');
    const reports = admin.locator('[data-test="reports"]');
    await reports.getByText("Audit history").waitFor({ timeout: 30000 });
    // The backlog history table can repeat this label after the day's snapshot.
    await reports.getByRole("term").filter({ hasText: /^Orders awaiting work$/ }).waitFor({ timeout: 30000 });
    check("real: reports show the open-work and stock figures from ERPNext", true);
    const auditPanel = reports.locator('[data-test="reports-audit"]');
    const auditRows = auditPanel.locator("ul li");
    await auditRows.first().waitFor({ timeout: 30000 });
    check("real: the audit history lists the actions earlier flows recorded", await auditRows.count() >= 1);
    await admin.fill('input[type="date"] >> nth=0', "2020-01-01");
    await reports.getByRole("button", { name: "Apply" }).first().click().catch(() => {});
    await admin.waitForTimeout(1500);
    check("real: changing the period keeps the report open without an error", (await reports.locator('[role="alert"]').count()) === 0);
    const [download, exportReply] = await Promise.all([
      admin.waitForEvent("download", { timeout: 30000 }),
      admin.waitForResponse(reply => reply.ok() && new URL(reply.url()).pathname.endsWith(".stock_ageing_csv")),
      reports.getByRole("button", { name: /ageing/i }).click(),
    ]);
    const cutoff = await reports.locator('input[type="date"]').nth(1).inputValue();
    const ageingScope = (await exportReply.json()).message;
    check("real: the stock ageing CSV matches the requested company and displayed cutoff", !!cutoff &&
      download.suggestedFilename() === `stock-ageing-${cutoff}.csv` && ageingScope.as_of === cutoff &&
      ageingScope.company_id === new URL(exportReply.url()).searchParams.get("company_id"));
    // Hold one genuine ERPNext export while the operator changes the date.
    const ageingButton = reports.getByRole("button", { name: /ageing/i });
    const endDate = reports.locator('input[type="date"]').nth(1);
    const currentCutoff = new Date(Date.parse(cutoff) - 86400000).toISOString().slice(0, 10);
    const downloadNames = [];
    const saveDownloadName = file => downloadNames.push(file.suggestedFilename());
    let allowOldDownload;
    const oldDownloadGate = new Promise(resolve => { allowOldDownload = resolve; });
    let oldRequestArrived;
    let oldReadDeadline;
    const oldRequestStarted = new Promise(resolve => { oldRequestArrived = resolve; });
    const oldAgeing = url => url.pathname.endsWith(".stock_ageing_csv") && url.searchParams.get("as_of") === cutoff;
    const oldRequest = async route => {
      try {
        const response = await route.fetch({ timeout: 15000 });
        oldRequestArrived(response.ok());
        await oldDownloadGate;
        await route.fulfill({ response });
      } catch {
        oldRequestArrived(false);
        await route.abort().catch(() => {});
      }
    };
    admin.on("download", saveDownloadName);
    await admin.route(oldAgeing, oldRequest, { times: 1 });
    try {
      await ageingButton.click();
      await endDate.fill(currentCutoff);
      const notice = reports.locator('[data-test="reports-ageing-date-changed"]');
      await notice.waitFor({ timeout: 15000 });
      const oldReadOk = await Promise.race([oldRequestStarted, new Promise(resolve => {
        oldReadDeadline = setTimeout(() => resolve(false), 18000);
      })]);
      if (!oldReadOk) throw new Error("Old stock ageing read did not finish on ERPNext.");
      allowOldDownload();
      await admin.waitForFunction(() => {
        const form = document.querySelector('[data-test="reports-summary-period"]');
        return form && [...form.querySelectorAll("button")].some(button => /ageing/i.test(button.textContent || "") && !button.disabled);
      }, null, { timeout: 15000 });
      const [newDownload] = await Promise.all([admin.waitForEvent("download", { timeout: 30000 }), ageingButton.click()]);
      check("real: changing the cutoff suppresses the old export and downloads only the newly selected day",
        newDownload.suggestedFilename() === `stock-ageing-${currentCutoff}.csv` &&
        downloadNames.length === 1 && downloadNames[0] === newDownload.suggestedFilename() &&
        (await notice.count()) === 0);
    } finally {
      clearTimeout(oldReadDeadline);
      allowOldDownload();
      admin.off("download", saveDownloadName);
      await admin.unroute(oldAgeing, oldRequest);
    }
    // Simulate one interrupted read, then let the browser retry against the disposable ERPNext site.
    const reportMethod = (url, method) => new URL(url).pathname.endsWith("." + method);
    await admin.click('[data-test="nav-stock"]');
    await reports.waitFor({ state: "detached" });
    await admin.route(url => url.pathname.endsWith(".operations_audit"),
      route => route.fulfill({ status: 503, json: {} }), { times: 1 });
    await admin.click('[data-test="nav-reports"]');
    const retry = auditPanel.getByRole("button", { name: "Reload audit history", exact: true });
    const workFigure = reports.getByRole("term").filter({ hasText: /^Orders awaiting work$/ });
    await retry.waitFor({ timeout: 30000 });
    await workFigure.waitFor({ timeout: 30000 });
    const applyPeriod = reports.locator('[data-test="reports-summary-period"]')
      .getByRole("button", { name: "Apply period", exact: true });
    check("real: a failed audit read leaves the ERPNext summary and ageing controls usable",
      (await applyPeriod.isEnabled()) && (await reports.getByRole("button", { name: /ageing/i }).isEnabled()));

    const retryRequests = [];
    const recordReportRead = request => {
      if (["operations_audit", "operations_summary", "backlog_history"].some(method => reportMethod(request.url(), method))) {
        retryRequests.push(request);
      }
    };
    admin.on("request", recordReportRead);
    try {
      const [reloaded] = await Promise.all([
        admin.waitForResponse(response => reportMethod(response.url(), "operations_audit") && response.ok(),
          { timeout: 30000 }),
        retry.click(),
      ]);
      await auditRows.first().waitFor({ timeout: 30000 });
      check("real: retry returns ERPNext audit rows with one read and no summary or backlog reload",
        retryRequests.length === 1 && retryRequests[0].url() === reloaded.url() &&
        reloaded.request().method() === "GET" && (await retry.count()) === 0 &&
        (await workFigure.isVisible()) && (await applyPeriod.isEnabled()));
    } finally {
      admin.off("request", recordReportRead);
    }
    // Interrupt the summary and return a mismatched backlog independently. Native audit rows still load.
    await admin.click('[data-test="nav-stock"]');
    await reports.waitFor({ state: "detached" });
    await admin.route(url => url.pathname.endsWith(".operations_summary"),
      route => route.fulfill({ status: 503, json: {} }), { times: 1 });
    await admin.route(url => url.pathname.endsWith(".backlog_history"),
      route => route.fulfill({ json: { message: { company_id: "wrong-company-fixture", days: [
        { day: "1900-01-01", orders: 987654321, purchases: 987654321, captured: "1900-01-01T10:00:00Z" },
      ] } } }), { times: 1 });
    await admin.click('[data-test="nav-reports"]');
    const retrySummary = reports.getByRole("button", { name: "Reload operations summary", exact: true });
    await retrySummary.waitFor({ timeout: 30000 });
    await auditRows.first().waitFor({ timeout: 30000 });
    check("real: a failed summary read keeps the native audit rows visible",
      (await auditRows.count()) >= 1 && (await applyPeriod.count()) === 0);
    retryRequests.length = 0;
    admin.on("request", recordReportRead);
    try {
      const [reloaded] = await Promise.all([
        admin.waitForResponse(response => reportMethod(response.url(), "operations_summary") && response.ok(),
          { timeout: 30000 }),
        retrySummary.click(),
      ]);
      await workFigure.waitFor({ timeout: 30000 });
      await retrySummary.waitFor({ state: "detached" });
      const appliedDate = await reports.locator('[data-test="reports-summary-period"] input[type="date"]').first().inputValue();
      const payload = (await reloaded.json()).message;
      check("real: the summary retry uses the ERPNext period without reloading the other reports",
        retryRequests.length === 1 && retryRequests[0].url() === reloaded.url() &&
        reloaded.request().method() === "GET" && (await auditRows.count()) >= 1 &&
        appliedDate === payload.period_start && (await applyPeriod.isEnabled()));
    } finally {
      admin.off("request", recordReportRead);
    }
    const backlog = reports.locator('[data-test="reports-backlog-history"]');
    await backlog.locator("summary").click();
    const retryBacklog = backlog.getByRole("button", { name: "Reload daily backlog", exact: true });
    await retryBacklog.waitFor({ timeout: 30000 });
    const withheldWrongBacklog = (await backlog.locator("td[title]").count()) === 0;
    retryRequests.length = 0;
    admin.on("request", recordReportRead);
    try {
      const [reloaded] = await Promise.all([
        admin.waitForResponse(response => reportMethod(response.url(), "backlog_history") && response.ok(),
          { timeout: 30000 }),
        retryBacklog.click(),
      ]);
      const { company_id, days } = (await reloaded.json()).message;
      await retryBacklog.waitFor({ state: "detached" });
      const ready = days.length ? backlog.locator("td[title]").first() : backlog.getByText("No snapshot available", { exact: true });
      await ready.waitFor({ timeout: 30000 });
      const dateCells = await backlog.locator("td[title]").allTextContents();
      check("real: backlog rejects snapshots from another company and retries the exact ERPNext read",
        withheldWrongBacklog && company_id === new URL(reloaded.url()).searchParams.get("company_id") &&
        retryRequests.length === 1 && retryRequests[0].url() === reloaded.url() &&
        reloaded.request().method() === "GET" && JSON.stringify(dateCells) === JSON.stringify(days.map(row => row.day)) &&
        (await workFigure.isVisible()) && (await auditRows.count()) >= 1);
    } finally {
      admin.off("request", recordReportRead);
    }
    // Keep the first page's native audit rows. Only adjust its paging metadata so this
    // scenario does not depend on the number of audit records made by earlier flows.
    await admin.click('[data-test="nav-stock"]');
    await reports.waitFor({ state: "detached" });
    const firstAuditPage = url => url.pathname.endsWith(".operations_audit") && url.searchParams.get("page") === "1";
    let firstAuditCompany;
    await admin.route(firstAuditPage, async route => {
      const response = await route.fetch();
      if (!response.ok()) return route.fulfill({ response });
      const envelope = await response.json();
      const result = envelope.message;
      firstAuditCompany = new URL(route.request().url()).searchParams.get("company_id");
      result.total = Math.max(result.total, result.page_size + 1);
      await route.fulfill({ response, json: envelope });
    }, { times: 2 });
    await admin.click('[data-test="nav-reports"]');
    await Promise.all([
      auditRows.first().waitFor({ timeout: 30000 }),
      workFigure.waitFor({ timeout: 30000 }),
    ]);
    const secondAuditPage = url => url.pathname.endsWith(".operations_audit") && url.searchParams.get("page") === "2";
    const auditPage = auditPanel.locator('[data-test="reports-audit-page"]');
    const initialAuditPage = await auditPage.innerText();
    const firstAuditRows = await auditRows.allTextContents();
    await admin.route(secondAuditPage, async route => {
      const response = await route.fetch();
      const envelope = await response.json();
      await route.fulfill({ response, json: { ...envelope, message: {
        ...envelope.message, page: 1, rows: [],
      } } });
    }, { times: 1 });
    const [wrongAuditPage] = await Promise.all([
      admin.waitForResponse(response => secondAuditPage(new URL(response.url())) && response.ok(), { timeout: 30000 }),
      auditPanel.getByRole("button", { name: "Next", exact: true }).click(),
    ]);
    await retry.waitFor({ timeout: 30000 });
    const keptAuditPage = await auditPage.innerText() === initialAuditPage &&
      JSON.stringify(await auditRows.allTextContents()) === JSON.stringify(firstAuditRows);
    const [exactAuditPage] = await Promise.all([
      admin.waitForResponse(response => secondAuditPage(new URL(response.url())) && response.ok(), { timeout: 30000 }),
      retry.click(),
    ]);
    await retry.waitFor({ state: "detached", timeout: 30000 });
    const pageTextIs = (text, same) =>
      admin.waitForFunction(([expected, equal]) => {
        const pager = document.querySelector('[data-test="reports-audit-page"]');
        return pager && (pager.textContent?.trim() === expected.trim()) === equal;
      }, [text, same], { timeout: 30000 });
    await pageTextIs(initialAuditPage, false);
    const exactAuditData = (await exactAuditPage.json()).message;
    check("real: audit rejects the wrong page without replacing verified rows and retries the exact ERPNext page",
      keptAuditPage && (await wrongAuditPage.json()).message.page === 1 && exactAuditPage.request().method() === "GET" &&
      wrongAuditPage.url() === exactAuditPage.url() && exactAuditData.company_id === firstAuditCompany &&
      exactAuditData.page === 2 && (await auditPage.innerText()) !== initialAuditPage);
    await auditPanel.getByRole("button", { name: "Previous", exact: true }).click();
    await pageTextIs(initialAuditPage, true);
    await auditRows.first().waitFor({ timeout: 30000 });
    await admin.route(secondAuditPage, route => route.fulfill({
      status: 403, json: { error: { code: "permission_denied", message: "Fixture: audit access refused." } },
    }), { times: 1 });
    const [refused] = await Promise.all([
      admin.waitForResponse(response => secondAuditPage(new URL(response.url())) && response.status() === 403, { timeout: 30000 }),
      auditPanel.getByRole("button", { name: "Next", exact: true }).click(),
    ]);
    const auditAccessError = auditPanel.locator('[data-test="reports-audit-access-error"]');
    await auditAccessError.waitFor({ timeout: 30000 });
    check("real: an audit access refusal clears previously loaded native rows and pagination but leaves the summary usable",
      !!firstAuditCompany && new URL(refused.url()).searchParams.get("company_id") === firstAuditCompany &&
      refused.request().method() === "GET" && (await auditRows.count()) === 0 &&
      (await auditPanel.getByRole("button").count()) === 0 && (await retry.count()) === 0 &&
      (await auditAccessError.textContent()).trim() === "You do not have access to this company, warehouse or action." &&
      (await workFigure.isVisible()) && (await applyPeriod.isEnabled()));
    // Exercise the summary's UI response to a temporary error and an explicit
    // fixture denial without changing the administrator or ERPNext permissions.
    const attemptedPeriod = url => reportMethod(url.href, "operations_summary")
      && url.searchParams.has("period_start") && url.searchParams.has("period_end");
    const reportForm = reports.locator('[data-test="reports-summary-period"]');
    const datesBefore = await reportForm.locator('input[type="date"]').evaluateAll(nodes => nodes.map(node => node.value));
    const workCard = workFigure.locator("..");
    const metricBefore = await workCard.innerText();
    await admin.route(attemptedPeriod, async route => {
      const response = await route.fetch();
      const payload = await response.json();
      await route.fulfill({ response, json: { ...payload, message: {
        ...payload.message, period_start: "1900-01-01", orders_waiting: 987654321,
      } } });
    }, { times: 1 });
    const summaryError = reports.getByRole("alert").filter({ hasText: /^Could not load this section\.$/ });
    const [wrongPeriod] = await Promise.all([
      admin.waitForResponse(response => attemptedPeriod(new URL(response.url())) && response.ok()),
      applyPeriod.click(),
    ]);
    await summaryError.waitFor();
    const keptVerifiedFigure = await workCard.innerText() === metricBefore;
    const [exactPeriod] = await Promise.all([
      admin.waitForResponse(response => attemptedPeriod(new URL(response.url())) && response.ok()),
      applyPeriod.click(),
    ]);
    await summaryError.waitFor({ state: "detached" });
    const exactScope = (await exactPeriod.json()).message;
    check("real: reports rejects totals from the wrong period and reinstates the exact ERPNext read on retry",
      keptVerifiedFigure && (await wrongPeriod.json()).message.period_start === "1900-01-01" &&
      wrongPeriod.url() === exactPeriod.url() && exactPeriod.request().method() === "GET" &&
      exactScope.company_id === firstAuditCompany &&
      exactScope.period_start === datesBefore[0] && exactScope.period_end === datesBefore[1] &&
      (await workCard.innerText()) === metricBefore);
    await admin.route(attemptedPeriod, route => route.fulfill({
      status: 503, json: { error: { code: "server", message: "Fixture: summary temporarily unavailable." } },
    }), { times: 1 });
    const [temporarySummary] = await Promise.all([
      admin.waitForResponse(response => attemptedPeriod(new URL(response.url())) && response.status() === 503),
      applyPeriod.click(),
    ]);
    await reports.getByRole("alert").filter({ hasText: /^Could not load this section\.$/ }).waitFor();
    assert.equal(await workCard.innerText(), metricBefore);
    assert(await reportForm.isVisible());
    await admin.route(attemptedPeriod, route => route.fulfill({
      status: 403, json: { error: { code: "permission_denied", message: "Fixture: summary access refused." } },
    }), { times: 1 });
    const [refusedSummary] = await Promise.all([
      admin.waitForResponse(response => attemptedPeriod(new URL(response.url())) && response.status() === 403),
      applyPeriod.click(),
    ]);
    await reports.locator('[data-test="reports-summary-access-error"]').waitFor({ timeout: 30000 });
    const refusedPeriod = new URL(refusedSummary.url()).searchParams;
    check("real: temporary summary error keeps the verified period but a refusal clears figures and export",
      temporarySummary.request().method() === "GET" && refusedSummary.request().method() === "GET" &&
      refusedSummary.url() === temporarySummary.url() && refusedPeriod.get("company_id") === firstAuditCompany &&
      refusedPeriod.get("period_start") === datesBefore[0] && refusedPeriod.get("period_end") === datesBefore[1] &&
      (await reportForm.count()) === 0 && (await workFigure.count()) === 0 &&
      (await reports.getByRole("button", { name: /ageing/i }).count()) === 0 &&
      (await reports.locator('[data-test="reports-summary-retry"]').count()) === 0 &&
      (await reports.locator('[data-test="reports-backlog-history"]').count()) === 1);
    await stage("real-reports");
    const overviewLayout = url => url.pathname.endsWith(".workspace_preference") &&
      /^((personal)|(template))-overview$/.test(url.searchParams.get("category") ?? "");
    await admin.route(url => overviewLayout(url) && url.searchParams.get("category") === "personal-overview",
      route => route.fulfill({ status: 503, json: {} }), { times: 1 });
    await admin.click('[data-test="nav-home"]');
    const dashboard = admin.locator('[data-test="dashboard"]');
    const overview = dashboard.locator('[data-test="dashboard-overview"]');
    if ((await overview.getAttribute("aria-pressed")) !== "true") {
      await overview.click();
      await dashboard.locator('[data-test="dashboard-overview"][aria-pressed="true"]').waitFor();
    }
    const waitingMetric = dashboard.getByRole("button", { name: "Orders awaiting work", exact: true });
    await waitingMetric.waitFor({ timeout: 30000 });
    const retryLayout = dashboard.locator('[data-test="dashboard-layout-retry"]');
    const customize = dashboard.getByText("Customize metrics", { exact: true });
    await retryLayout.waitFor({ timeout: 30000 });
    const retriedLayoutReads = [];
    const recordLayout = request => {
      const url = new URL(request.url());
      if (overviewLayout(url) || ["save_workspace", "operations_summary", "list_shelf_contents"]
        .some(method => reportMethod(url.href, method))) retriedLayoutReads.push(request);
    };
    admin.on("request", recordLayout);
    try {
      await retryLayout.click();
      await customize.waitFor({ timeout: 30000 });
      await retryLayout.waitFor({ state: "detached" });
      check("real: dashboard layout recovery reads both saved settings and does not write or reload figures",
        retriedLayoutReads.length === 2 && retriedLayoutReads.every(request =>
          request.method() === "GET" && overviewLayout(new URL(request.url()))) &&
        retriedLayoutReads.map(request => new URL(request.url()).searchParams.get("category")).sort().join(",") ===
          "personal-overview,template-overview" && (await waitingMetric.isVisible()));
    } finally {
      admin.off("request", recordLayout);
    }
    const waitingRead = url => url.pathname.endsWith(".list_orders") && url.searchParams.get("stage") === "waiting";
    await admin.route(waitingRead, async route => {
      const response = await route.fetch();
      const envelope = await response.json();
      await route.fulfill({ response, json: { ...envelope, message: {
        ...envelope.message, company_id: "wrong-waiting-company",
      } } });
    }, { times: 1 });
    await waitingMetric.click();
    const waitingPreview = dashboard.locator('[data-test="metric-preview"]');
    const retryWaiting = waitingPreview.locator('[data-test="waiting-preview-retry"]');
    await retryWaiting.waitFor({ timeout: 30000 });
    const withheldWrongOrders = (await waitingPreview.locator("a.dash-row").count()) === 0;
    const dashboardReads = [];
    const recordDashboardRead = request => {
      const url = new URL(request.url());
      if (waitingRead(url) || ["operations_summary", "list_shelf_contents"].some(method => reportMethod(url.href, method))) {
        dashboardReads.push(request);
      }
    };
    let previewOrder;
    let previewCompany;
    admin.on("request", recordDashboardRead);
    try {
      const [reloaded] = await Promise.all([
        admin.waitForResponse(response => waitingRead(new URL(response.url())) && response.ok(), { timeout: 30000 }),
        retryWaiting.click(),
      ]);
      const { company_id, stage: returnedStage, orders } = (await reloaded.json()).message;
      [previewOrder] = orders;
      previewCompany = new URL(reloaded.url()).searchParams.get("company_id");
      const displayed = waitingPreview.locator("a.dash-row b");
      const ready = orders.length ? displayed.first() : waitingPreview.getByText("No orders yet. Import a seller file above.", { exact: true });
      await ready.waitFor({ timeout: 30000 });
      check("real: dashboard rejects another company's waiting list and retries the exact ERPNext preview",
        withheldWrongOrders && company_id === previewCompany && returnedStage === "waiting" &&
        dashboardReads.length === 1 && dashboardReads[0].url() === reloaded.url() &&
        reloaded.request().method() === "GET" && new URL(reloaded.url()).searchParams.get("page_size") === "5" &&
        orders.length <= 5 && (await waitingMetric.getAttribute("aria-expanded")) === "true" &&
        JSON.stringify(await displayed.allTextContents()) === JSON.stringify(orders.slice(0, 5).map(row => row.display_code || row.external_order_id)));
    } finally {
      admin.off("request", recordDashboardRead);
    }
    await stage("real-dashboard-waiting-retry");

    assert.ok(previewOrder && previewCompany, "The disposable Dashboard fixture needs one waiting order");
    const exactOrderReply = response => {
      const url = new URL(response.url());
      return response.ok() && response.request().method() === "GET" && url.pathname.endsWith(".list_orders") &&
        url.searchParams.get("order_id") === previewOrder.order_id;
    };
    const matching = await waitingPreview.locator("a.dash-row").first().getAttribute("href");
    assert.equal(new URL(matching, admin.url()).hash.split("?")[1], "record=" + previewOrder.order_id);
    const [linked] = await Promise.all([
      admin.waitForResponse(exactOrderReply, { timeout: 30000 }),
      waitingPreview.locator("a.dash-row").first().click(),
    ]);
    const scope = new URL(linked.url()).searchParams;
    const visibleOrders = admin.locator('[data-test="order"]');
    const linkRow = visibleOrders.locator('[data-test="order-ref"]').filter({ hasText: previewOrder.display_code || previewOrder.external_order_id });
    await linkRow.waitFor({ timeout: 30000 });
    assert.equal(scope.get("company_id"), previewCompany);
    assert.equal(scope.get("page_size"), "1");
    assert.equal(scope.has("search") || scope.has("order_reference"), false);
    assert.deepEqual((await linked.json()).message.orders.map(order => order.order_id), [previewOrder.order_id]);
    assert.equal(await visibleOrders.count(), 1);
    const [reopened] = await Promise.all([
      admin.waitForResponse(exactOrderReply, { timeout: 30000 }),
      admin.reload(),
    ]);
    const nativeOrders = (await reopened.json()).message.orders;
    await linkRow.waitFor({ timeout: 30000 });
    await admin.waitForFunction(() => document.activeElement?.id === "ordersTitle", null, { timeout: 10000 });
    check("real: the exact order heading receives keyboard focus after a reload", true);
    const allOrders = admin.locator('[data-test="orders-open-all"]');
    check("real: a waiting Dashboard link opens one native order and retains its ID after reload",
      nativeOrders.length === 1 && nativeOrders[0].order_id === previewOrder.order_id &&
      new URL(reopened.url()).searchParams.get("company_id") === previewCompany &&
      (await visibleOrders.count()) === 1 && (await allOrders.isVisible()));
    await allOrders.click();
    await admin.locator('[data-test="orders-search"]').waitFor({ timeout: 30000 });
    await admin.click('[data-test="nav-home"]');
    await dashboard.waitFor({ timeout: 30000 });

    const bell = admin.getByRole("button", { name: /^Notifications [0-9]+$/ });
    const inbox = admin.getByRole("dialog", { name: "Notifications", exact: true });
    const inboxRead = url => url.pathname.endsWith(".inbox");
    const alertSettings = url => url.pathname.endsWith(".workspace_preference") && url.searchParams.get("category") === "alerts";
    const [inboxResponse] = await Promise.all([
      admin.waitForResponse(response => inboxRead(new URL(response.url())) && response.ok(), { timeout: 30000 }),
      bell.click(),
    ]);
    const { events } = (await inboxResponse.json()).message;
    const sample = events.find(event => event.view === "orders");
    assert.ok(sample, "The disposable site should have an outstanding order alert");
    // The localized summary isolates the public order code after its description.
    const orderAlertsByLabel = inbox.getByRole("button").filter({ hasText: '\u2068' + sample.label + '\u2069' });
    const alert = orderAlertsByLabel.first();
    await alert.waitFor({ timeout: 30000 });
    await inbox.locator("header button").click();
    await inbox.waitFor({ state: "hidden" });

    await admin.route(inboxRead, route => route.fulfill({ status: 503, json: {} }), { times: 1 });
    await bell.click();
    const retryInbox = inbox.locator('[data-test="inbox-retry"]');
    await retryInbox.waitFor({ timeout: 30000 });
    const markAll = inbox.locator('[data-test="inbox-mark-all"]');
    check("real: a transient inbox failure preserves ERPNext alerts but disables marking them read",
      (await alert.isVisible()) && (await markAll.isDisabled()));

    // Inject an authorization response without changing the signed-in fixture's real membership.
    await admin.route(alertSettings, route => route.fulfill({
      status: 403, json: { error: { code: "permission_denied", message: "Access changed for this test" } },
    }), { times: 1 });
    await Promise.all([
      admin.waitForResponse(response => alertSettings(new URL(response.url())) && response.status() === 403, { timeout: 30000 }),
      retryInbox.click(),
    ]);
    await alert.waitFor({ state: "hidden", timeout: 30000 });
    check("real: an inbox permission refusal clears the previously verified alerts",
      (await markAll.count()) === 0 && (await retryInbox.isVisible()) &&
      (await admin.locator('[aria-label="Notifications 0"]').isVisible()));

    await Promise.all([
      admin.waitForResponse(response => inboxRead(new URL(response.url())) && response.ok(), { timeout: 30000 }),
      retryInbox.click(),
    ]);
    await alert.waitFor({ timeout: 30000 });
    check("real: inbox alerts reappear only after authorized reads succeed",
      (await retryInbox.count()) === 0 && (await alert.isVisible()));
    await stage("real-inbox-recovery");

    // Only change the isolated fixture user's notification preference, and restore it before leaving.
    const orderAlerts = inbox.locator('[data-test="inbox-mute-orders"]');
    await inbox.locator('[data-test="inbox-mute-orders"]:enabled').waitFor();
    assert.equal(await orderAlerts.isChecked(), true);
    const preferenceSave = request => reportMethod(request.url(), "save_workspace") &&
      request.method() === "POST" && request.postDataJSON()?.category === "alerts";
    await admin.route(url => url.pathname.endsWith(".save_workspace"),
      route => route.fulfill({ status: 503, json: {} }), { times: 1 });
    await orderAlerts.click();
    await retryInbox.waitFor({ timeout: 30000 });
    check("real: a failed inbox preference save keeps the acknowledged checkbox and alerts",
      (await orderAlerts.isChecked()) && (await alert.isVisible()));
    await retryInbox.click();
    await inbox.locator('[data-test="inbox-mute-orders"]:enabled').waitFor();
    const setOrders = () => Promise.all([
      admin.waitForResponse(response => preferenceSave(response.request()) && response.ok(), { timeout: 30000 }),
      orderAlerts.click(),
    ]);
    try {
      const [saved] = await setOrders();
      await alert.waitFor({ state: "hidden", timeout: 30000 });
      check("real: saving the inbox preference hides the order alerts only after ERPNext confirms it",
        (await saved.json()).message.value.muted.includes("orders") && !(await orderAlerts.isChecked()));
    } finally {
      await inbox.locator('[data-test="inbox-mute-orders"]:enabled').waitFor();
      if (!(await orderAlerts.isChecked())) await setOrders();
    }
    await alert.waitFor({ timeout: 30000 });
    assert.ok(sample.record && sample.source, "The native order alert must identify its record and seller context");
    const exactAlert = orderAlertsByLabel
      .filter({ has: admin.getByText(sample.source, { exact: true }) }).first();
    await exactAlert.waitFor({ timeout: 30000 });
    const [followed] = await Promise.all([
      admin.waitForResponse(response => {
        const url = new URL(response.url());
        return response.ok() && response.request().method() === "GET" &&
          url.pathname.endsWith(".list_orders") && url.searchParams.get("order_id") === sample.record;
      }, { timeout: 30000 }),
      exactAlert.click(),
    ]);
    const alertQuery = new URL(followed.url()).searchParams;
    const { orders: alertOrders } = (await followed.json()).message;
    const alertRows = admin.locator('[data-test="order"]');
    await alertRows.first().waitFor({ timeout: 30000 });
    check("real: a seller-labelled alert opens its exact native order without broadening the search",
      alertQuery.get("company_id") === previewCompany && !alertQuery.has("search") && !alertQuery.has("order_reference") &&
      alertOrders.length === 1 && alertOrders[0].order_id === sample.record &&
      [alertOrders[0].seller_account, alertOrders[0].marketplace].filter(Boolean).join(" · ") === sample.source &&
      (await alertRows.count()) === 1 && (await alertRows.locator('[data-test="order-ref"]').innerText()) === sample.label);
  } catch (error) {
    console.log("reports flow failed:", String(error).slice(0, 400));
    console.log((await admin.locator("body").innerText()).slice(0, 800));
    await stage("real-reports-failed");
    check("real: reports flow", false);
  }
}

// Build-to-order: a dedicated mapped product, one default BOM, and five fresh shelf components.
{
  const ctx = await smokeContext({ ignoreHTTPSErrors: true, locale: "en-US", viewport: { width: 900, height: 1100 } });
  const admin = await ctx.newPage();
  const company = "a0000000-0000-4000-8000-000000000001";
  const ref = "SMOKE-BUILD-1";
  const part = "SMOKE-BUILD-PART";
  const device = "SMOKE-BUILD-DEVICE";
  try {
    execSync(`../runtime/compose exec -T backend bench --site ${SITE} execute smartstock.fixtures.seed_browser_assembly`, { stdio: "pipe", timeout: 60000 });
    const entry = new URL("/smartstock", BASE);
    entry.searchParams.set("company", company);
    await admin.goto(entry.href);
    await admin.waitForSelector('[data-test="signin"]');
    await admin.fill('[data-test="usr"]', process.env.SMOKE_ADMIN ?? "administrator@smartstock.example.com");
    await admin.fill('[data-test="pwd"]', PASSWORD);
    await admin.click('[data-test="signin-submit"]');
    await admin.waitForURL(`**#/${company}/home`);
    await admin.click('[data-test="nav-orders"]');
    await admin.click('[data-test="tab-sellerFiles"]');
    await admin.fill('[data-test="import-seller"]', "Assembly Smoke Seller");
    await admin.fill('[data-test="import-marketplace"]', "DE");
    const header = "order-id\torder-item-id\tpurchase-date\tsku\tquantity-purchased";
    await admin.fill('[data-test="import-file"]', `${header}\n${ref}\ti1\t2026-12-01\t${device}\t1`);
    await admin.click('[data-test="import-run"]');
    await admin.click('[data-test="tab-ordersTitle"]');
    const order = admin.locator('[data-test="order"]').filter({ has: admin.getByText(ref, { exact: true }) });
    const action = (method, selector) => fixturePostReply(admin, method, () => order.locator(selector).click());
    await order.locator('[data-test="order-more"]').click();
    const started = (await action("assemble_order", '[data-test="order-assemble"]')).data;
    await order.locator('[data-status="assembling"]').waitFor();
    check("real: assembly reserves a work order for the default BOM", started.status === "assembling" && !!started.work_order);
    await order.locator('[data-test="order-documents"]').click();
    const partsPrintRead = url => url.pathname.endsWith(".print_build_pick_list");
    await admin.route(partsPrintRead, async route => {
      const response = await route.fetch();
      const envelope = await response.json();
      await route.fulfill({ response, json: { ...envelope, message: {
        ...envelope.message, scope: { ...envelope.message.scope, work_order: "wrong-work-order-fixture" },
      } } });
    }, { times: 1 });
    const tabsBeforeParts = ctx.pages().length;
    const printParts = order.locator('[data-test="build-print"]');
    await printParts.click();
    await admin.locator('[data-test="orders-error"]').waitFor({ timeout: 30000 });
    const wrongPartsWithheld = ctx.pages().length === tabsBeforeParts;
    await order.locator('[data-test="order-documents"]').click();
    const [parts, partsResponse] = await Promise.all([
      ctx.waitForEvent("page", { timeout: 30000 }),
      admin.waitForResponse(response => partsPrintRead(new URL(response.url())) && response.ok(), { timeout: 30000 }),
      printParts.click(),
    ]);
    const partsScope = (await partsResponse.json()).message.scope;
    const partsQuery = new URL(partsResponse.url()).searchParams;
    check("real: an unrelated build print stays closed and an exact retry opens the selected parts list",
      wrongPartsWithheld && partsResponse.request().method() === "GET" && partsScope.company_id === company &&
      partsScope.work_order === started.work_order && partsScope.locale === partsQuery.get("locale"));
    await parts.getByRole("heading", { name: "Parts list", exact: true }).waitFor();
    const partRow = parts.locator("tbody tr").filter({ hasText: part });
    const partCells = await partRow.locator("td").allTextContents();
    check("real: the assembly parts list shows the component, shelf and two pieces",
      partCells[0]?.trim() === "A-01" && partCells[1]?.trim() === part && partCells[3]?.trim() === "2");
    await parts.close();

    const picked = (await action("pick_build", '[data-test="build-pick"]')).data;
    const completed = (await action("complete_build", '[data-test="build-complete"]')).data;
    await order.locator('[data-status="picked"]').waitFor();
    check("real: picking and completion produce one finished device ready to ship",
      picked.work_order === started.work_order && picked.status === "picked" && completed.work_order === started.work_order &&
      completed.status === "completed" && completed.produced === 1 && !!completed.stock_entry);
    await order.locator('[data-test="order-more"]').click();
    await order.locator('[data-test="assembly-inspection-open"]').click();
    const inspectionPanel = order.locator('[data-test="assembly-inspection-status"]');
    await inspectionPanel.getByText("No device inspection is recorded yet.", { exact: true }).waitFor();
    check("real: a finished order shows its work order and correctly reports that no inspection was recorded",
      (await inspectionPanel.innerText()).includes(started.work_order));

    const recordInspection = inspectionPanel.locator('[data-test="assembly-inspection-record"]');
    const inspectionForm = inspectionPanel.locator('[data-test="assembly-inspection-form"]');
    const saveInspection = inspectionForm.locator('[data-test="assembly-inspection-save"]');
    const deviceLabel = "FIXTURE-ASSEMBLY-INSPECTION-001";
    const labelInput = inspectionForm.locator('[data-test="assembly-inspection-serial"]');
    const fillInspection = async (failedCheck) => {
      const rows = await inspectionForm.locator("[data-check]").all();
      assert.equal(rows.length, 7);
      for (const row of rows) {
        const name = await row.getAttribute("data-check");
        await row.locator('[data-test="assembly-inspection-result"]').selectOption(name === failedCheck ? "fail" : "pass");
        await row.locator('[data-test="assembly-inspection-evidence"]').fill(`FIXTURE-${failedCheck ?? "RETEST"}-${name}`);
      }
    };
    await recordInspection.click();
    await labelInput.fill("FIXTURE-OTHER-LABEL");
    assert(await saveInspection.isDisabled(), "An incomplete inspection must not be submitted.");
    await fillInspection("memory");
    assert(await saveInspection.isEnabled());
    const inspectionRead = url => url.pathname.endsWith(".latest_assembly_inspection")
      && url.searchParams.get("order_id") === started.order_id;
    let inspectionWrites = 0;
    const countInspection = request => {
      if (request.method() === "POST" && new URL(request.url()).pathname.endsWith(".record_assembly_inspection")) inspectionWrites++;
    };
    admin.on("request", countInspection);
    try {
      // Simulate another technician recording the intended label while this
      // form is open. No fixture inspection is written by this interception.
      await admin.route(inspectionRead, route => route.fulfill({ json: { message: {
        work_order: started.work_order, can_record: true, latest: {
          inspection_id: "fixture-competing-check", device_serial: deviceLabel, passed: false,
          recorded_at: "2026-12-17 10:00:00", serial_status: "unverified", checks: [],
        },
      } } }), { times: 1 });
      await inspectionPanel.locator('[data-test="assembly-inspection-refresh"]').click();
      await inspectionPanel.locator('[data-test="assembly-inspection-label-conflict"]').waitFor();
      assert.equal(await labelInput.inputValue(), "FIXTURE-OTHER-LABEL");
      assert(await saveInspection.isDisabled());
      await inspectionForm.evaluate(form => form.dispatchEvent(new Event("submit", { cancelable: true })));
      await admin.evaluate(() => new Promise(resolve => requestAnimationFrame(resolve)));
      assert.equal(inspectionWrites, 0);
      await inspectionPanel.locator('[data-test="assembly-inspection-restart"]').click();
      assert.equal(await labelInput.inputValue(), deviceLabel);
      assert((await inspectionForm.locator('[data-test="assembly-inspection-evidence"]').evaluateAll(nodes =>
        nodes.map(input => input.value))).every(value => value === ""));
      assert(await saveInspection.isDisabled());
      await inspectionPanel.locator('[data-test="assembly-inspection-refresh"]').click();
      await inspectionPanel.getByText("No device inspection is recorded yet.", { exact: true }).waitFor();
      assert.equal(inspectionWrites, 0);
      check("real: a changed assembly label blocks the old checklist and starts blank without an inspection write", true);
    } finally {
      admin.off("request", countInspection);
    }
    await fillInspection("memory");
    const firstInspection = await fixturePostReply(admin, "record_assembly_inspection", () => saveInspection.click(), { replaceReplyStatus: 503 });
    const retryInspection = inspectionPanel.locator('[data-test="assembly-inspection-retry"]');
    await retryInspection.waitFor();
    const replayedInspection = await fixturePostReply(admin, "record_assembly_inspection", () => retryInspection.click(), {
      failNextRead: "latest_assembly_inspection",
    });
    await inspectionPanel.getByText("Could not load the inspection. Try again.", { exact: true }).waitFor();
    check("real: a temporary assembly inspection error returns the original failing result",
      firstInspection.data.passed === false && replayedInspection.data.passed === false
        && firstInspection.data.work_order === started.work_order
        && replayedInspection.data.inspection_id === firstInspection.data.inspection_id
        && JSON.stringify(replayedInspection.body) === JSON.stringify(firstInspection.body)
        && (await inspectionPanel.locator('[data-test="assembly-inspection-confirmed"]').innerText()).includes(firstInspection.data.inspection_id));
    await inspectionPanel.locator('[data-test="assembly-inspection-refresh"]').click();
    await inspectionPanel.getByText("The latest inspection failed.", { exact: true }).waitFor();
    await recordInspection.click();
    assert.equal(await labelInput.inputValue(), deviceLabel);
    assert(await labelInput.getAttribute("readonly") !== null);
    await fillInspection(null);
    const retest = await fixturePostReply(admin, "record_assembly_inspection", () => saveInspection.click());
    await inspectionPanel.getByText("Latest checks passed. This is not shipment clearance.", { exact: true }).waitFor();
    check("real: the same device receives a separate passing retest without dispatching the order",
      retest.data.passed && retest.data.inspection_id !== firstInspection.data.inspection_id
        && retest.body.device_serial === deviceLabel && retest.data.work_order === started.work_order
        && (await order.locator('[data-test="order-status"]').getAttribute("data-status")) === "picked");
    check("real: a passing inspection on an untracked build does not claim native serial verification",
      (await inspectionPanel.locator('[data-test="assembly-inspection-serial-status"]').innerText()) === "Label not verified in ERPNext inventory.");
    const sent = (await action("dispatch_order", '[data-test="order-dispatch"]')).data;
    await order.locator('[data-status="dispatched"]').waitFor();
    await order.locator('[data-test="order-documents"]').click();
    const [delivery] = await Promise.all([ctx.waitForEvent("page", { timeout: 30000 }), order.locator('[data-test="order-print-delivery"]').click()]);
    await delivery.getByRole("heading", { name: "Delivery note", exact: true }).waitFor();
    const deliveryCells = await delivery.locator("tbody tr").filter({ hasText: device }).locator("td").allTextContents();
    const publicNumber = (await order.locator('[data-test="order-ref"]').innerText()).trim();
    assert.match(publicNumber, /^SO-\d{4}-\d{4,}$/);
    check("real: the assembled device dispatches with a matching delivery note",
      sent.order_id === started.order_id && sent.status === "dispatched" && !!sent.delivery_note &&
      (await delivery.locator("body").innerText()).includes(publicNumber) && deliveryCells[0]?.trim() === device && deliveryCells[2]?.trim() === "1");
    await delivery.close();
    await admin.screenshot({ path: `${SHOTS}/real-assembly-dispatched.png`, fullPage: true });
    // The isolated fixture has no live accounting destination. Verify the ERPNext invoice and its print.
    const billed = (await action("issue_invoice", '[data-test="invoice-issue"]')).data;
    const number = order.locator('[data-test="invoice-number"]');
    await number.waitFor();
    check("real: the assembled delivery is invoiced for one device at the selling price",
      !!billed.invoice && billed.order_id === sent.order_id && billed.delivery_note === sent.delivery_note && billed.currency === "EUR" &&
      Number(billed.total) === 40 && billed.lines.length === 1 && billed.lines[0].quantity === 1 &&
      Number(billed.lines[0].rate) === 40 && (await number.innerText()).trim() === billed.invoice);
    await order.locator('[data-test="order-documents"]').click();
    const [bill] = await Promise.all([ctx.waitForEvent("page", { timeout: 30000 }), order.locator('[data-test="invoice-print"]').click()]);
    await bill.getByRole("heading", { name: "Invoice", exact: true }).waitFor();
    const billText = await bill.locator("body").innerText();
    const itemCells = await bill.locator("tbody tr").filter({ hasText: "Synthetic assembled device" }).locator("td").allTextContents();
    check("real: the assembled device invoice print matches its invoice, delivery and amount",
      billText.includes(billed.invoice) && billText.includes(sent.delivery_note) &&
      itemCells[1]?.trim() === "1" && Number(itemCells[2]?.trim()) === 40 && Number(itemCells[3]?.trim()) === 40);
    await bill.close();

    await admin.reload();
    await order.locator('[data-test="order-documents"]').click();
    await order.locator('[data-test="invoice-show"]').click();
    await number.waitFor();
    check("real: reopening the assembled order shows the same invoice and no new issue action",
      (await number.innerText()).trim() === billed.invoice && (await order.locator('[data-test="invoice-issue"]').count()) === 0);
    await admin.screenshot({ path: `${SHOTS}/real-assembly-invoiced.png`, fullPage: true });
  } catch (error) {
    const details = [error.stderr, error.stdout].map((value) => value?.toString().trim()).filter(Boolean).join("\n");
    const message = details ? details.split("\n").slice(-5).join(" ") : String(error);
    console.log("assembly flow failed:", message.slice(0, 400));
    try { await admin.screenshot({ path: `${SHOTS}/real-assembly-failed.png`, fullPage: true }); } catch {}
    check("real: build-to-order browser flow", false);
  } finally {
    await ctx.close();
  }
}

// Ownership transfer between two fixture accounts, then back, so later runs see the original owner. Synthetic users only.
{
  const OWNER = "owner@smartstock.example.com";
  const NEXT = "viewer@smartstock.example.com";
  const ownerCompany = "a0000000-0000-4000-8000-000000000001";
  const signIn = async (user) => {
    const ctx = await smokeContext({ ignoreHTTPSErrors: true, viewport: { width: 900, height: 1100 } });
    const page = await ctx.newPage();
    const trace = [];
    page.on("response", (response) => {
      const url = new URL(response.url());
      const endpoint = url.pathname.split("/").pop();
      if (endpoint !== "login" && endpoint !== "smartstock.api.v1.context") return;
      const company = url.searchParams.get("company_id");
      trace.push({ endpoint, status: response.status(), company: company ? (company === ownerCompany ? "fixture-A" : "other") : "none" });
      if (trace.length > 15) trace.shift();
    });
    // Request the fixture company at the start, before the UI's first context
    // load. The login reload preserves this link even if the account has multiple companies.
    const entry = new URL("/smartstock", BASE);
    entry.searchParams.set("company", ownerCompany);
    try {
      await page.goto(entry.href);
      await page.waitForSelector('[data-test="signin"]', { timeout: 45000 });
      await page.fill('[data-test="usr"]', user);
      await page.fill('[data-test="pwd"]', PASSWORD);
      await page.click('[data-test="signin-submit"]');
      await page.waitForFunction((id) =>
        document.querySelector('[data-test="company"]')?.value === id &&
        document.querySelector('[data-test="nav-members"]')?.hash === `#/${id}/members`, ownerCompany, { timeout: 45000 });
      assert.ok(trace.some(({ endpoint, company, status }) =>
        endpoint === "smartstock.api.v1.context" && company === "fixture-A" && status === 200),
      "The fixture must load its Company A context from ERPNext");
    } catch (error) {
      console.log("owner fixture sign-in did not reach Company A:", JSON.stringify({
        company: await page.locator('[data-test="company"]').evaluateAll((elements, id) =>
          elements[0]?.value === id ? "fixture-A" : elements.length ? "other" : "none", ownerCompany),
        trace,
      }));
      throw error;
    }
    await page.click('[data-test="nav-members"]');
    await page.waitForSelector('[data-test="member"]', { timeout: 60000 });
    return page;
  };
  const transfer = async (page, to) => {
    await page.waitForSelector('[data-test="transfer-target"]', { timeout: 30000 });
    await page.waitForFunction((u) => [...document.querySelectorAll('[data-test="transfer-target"] option')].some((o) => o.value === u), to, { timeout: 30000 });
    await page.selectOption('[data-test="transfer-target"]', to);
    let transferPosts = 0;
    const countTransfer = request => {
      if (request.method() === "POST" && new URL(request.url()).pathname.endsWith(".transfer_ownership")) transferPosts++;
    };
    page.on("request", countTransfer);
    try {
      await page.click('[data-test="transfer-submit"]');
      await page.locator('[data-test="transfer-confirm"]').waitFor();
      assert.equal(transferPosts, 0, "Opening the review must not transfer ownership.");
      const result = await fixturePostReply(page, "transfer_ownership", () => page.click('[data-test="transfer-confirm"]'));
      assert.equal(result.data.owner, to);
      await page.waitForSelector('[data-test="transfer-done"]', { timeout: 30000 });
      assert.equal(transferPosts, 1);
    } finally {
      page.off("request", countTransfer);
    }
  };
  const roleOf = (page, user) => page.locator(`[data-test="member"][data-user="${user}"] [data-test="role"]`).inputValue();
  let restored = false;
  try {
    const first = await signIn(OWNER);
    const stage = async (name) => { try { await first.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: true }); } catch {} };
    await transfer(first, NEXT);
    check("real: the owner transfers ownership to another active member", true);
    await first.waitForFunction(([u]) => document.querySelector(`[data-test="member"][data-user="${u}"] [data-test="role"]`)?.value === "Owner", [NEXT], { timeout: 30000 });
    check("real: the new owner is listed as Owner and the previous owner is demoted to Administrator", (await roleOf(first, OWNER)) === "Administrator");
    await stage("real-owner-transferred");
    const second = await signIn(NEXT);
    await transfer(second, OWNER);
    await second.waitForFunction(([u]) => document.querySelector(`[data-test="member"][data-user="${u}"] [data-test="role"]`)?.value === "Owner", [OWNER], { timeout: 30000 });
    restored = true;
    check("real: ownership is handed back and the original owner is restored", (await roleOf(second, NEXT)) === "Administrator");
    // Refusal: an administrator who is not the owner must not reach the transfer at all.
    const adminPage = await signIn(process.env.SMOKE_ADMIN ?? "administrator@smartstock.example.com");
    check("real: a non-owner administrator is not offered the ownership transfer form", (await adminPage.locator('[data-test="transfer"]').count()) === 0);
    check("real: a non-owner administrator cannot promote a member to Owner", (await adminPage.locator(`[data-test="member"][data-user="${NEXT}"] [data-test="role"] option[value="Owner"]`).count()) === 0);
    check("real: a non-owner administrator cannot change the owner's role", await adminPage.locator(`[data-test="member"][data-user="${OWNER}"] [data-test="role"]`).isDisabled());
    await stage("real-owner-refusals");
  } catch (error) {
    console.log("owner transfer flow failed:", String(error).slice(0, 400));
    check("real: owner transfer flow", false);
  }
  if (!restored) console.log("WARNING: fixture ownership was not restored; the fixture site is disposable");
}

// Keep the bulk import last so its 101 synthetic drafts do not hide other test orders.
{
  const ctx = await smokeContext({ ignoreHTTPSErrors: true, locale: "en-US", viewport: { width: 900, height: 1100 } });
  const admin = await ctx.newPage();
  try {
    assert.match(SITE, /^fixture-[a-z0-9-]+-a\.smartstock\.localhost$/, "Sales order and bulk import require a disposable fixture site");
    await admin.goto(`${BASE}/smartstock`);
    await admin.fill('[data-test="usr"]', process.env.SMOKE_ADMIN ?? "administrator@smartstock.example.com");
    await admin.fill('[data-test="pwd"]', PASSWORD);
    await admin.click('[data-test="signin-submit"]');
    const randomPrefix = randomUUID().slice(0, 8);

    // Make a real direct order first so the bulk import pushes it off the initial page.
    const buyer = `Fixture link buyer ${randomPrefix}`;
    const priceList = `Fixture link rates ${randomPrefix}`;
    await admin.click('[data-test="nav-quotes"]');
    await admin.fill('[data-test="quote-customer-name"]', buyer);
    await admin.fill('[data-test="quote-customer-address"]', "Fixture address, Berlin");
    await admin.fill('[data-test="quote-customer-country"]', "DE");
    await fixturePostReply(admin, "create_sales_customer", () => admin.click('[data-test="quote-customer-save"]'));
    await admin.fill('[data-test="quote-price-list-name"]', priceList);
    const priceProduct = admin.locator('[data-test="quote-price-product"]');
    const ram = await priceProduct.locator("option").filter({ hasText: /^RAM-001 ·/ }).getAttribute("value");
    assert.ok(ram);
    await priceProduct.selectOption(ram);
    for (const invalid of ["١٥٫٥٠١", "١٥٬٥٠", "٠"]) {
      await admin.fill('[data-test="quote-price-value"]', invalid);
      assert(await admin.locator('[data-test="quote-price-add"]').isDisabled());
    }
    await admin.fill('[data-test="quote-price-value"]', "١٥٫٥٠");
    await admin.click('[data-test="quote-price-add"]');
    const keypadPrice = await fixturePostReply(admin, "save_sales_price_list", () => admin.click('[data-test="quote-price-list-save"]'));
    assert.equal(keypadPrice.body.prices[ram], "15.50");
    const draftList = admin.locator('[data-test="quote-select-price-list"]');
    await draftList.locator("option").filter({ hasText: priceList }).waitFor({ state: "attached" });
    check("real: saving a price list does not change the current quote's selected pricing source",
      await draftList.inputValue() === "");
    await admin.selectOption('[data-test="quote-select-customer"]', { label: `${buyer} · DE` });
    await admin.selectOption('[data-test="quote-select-price-list"]', { label: priceList });
    await admin.selectOption('[data-test="quote-product"]', ram);
    await admin.fill('[data-test="quote-quantity"]', "٢٫٥");
    assert(await admin.locator('[data-test="quote-line-add"]').isDisabled());
    await admin.fill('[data-test="quote-quantity"]', "٢");
    await admin.click('[data-test="quote-line-add"]');
    const search = admin.locator('[data-test="quote-sku-search"]');
    const quotePicker = admin.locator('[data-test="quote-product"]');
    const matchesSearch = (response, query) => {
      const url = new URL(response.url());
      return response.ok() && response.request().method() === "GET" && url.pathname.endsWith(".list_products") &&
        url.searchParams.get("search") === query && url.searchParams.get("active") === "1";
    };
    const [matched] = await Promise.all([
      admin.waitForResponse(response => matchesSearch(response, "RAM-001"), { timeout: 30000 }),
      search.fill("RAM-001"),
    ]);
    const { message: products } = await matched.json();
    const excludedMatch = admin.locator('[data-test="quote-search-not-selectable"]');
    await excludedMatch.waitFor({ timeout: 30000 });
    assert.deepEqual(products.products.map(product => product.product_id), [ram]);
    assert.deepEqual(await quotePicker.locator("option").evaluateAll(options => options.map(option => option.value)), [""]);
    assert.match(await excludedMatch.innerText(), /matching products cannot be selected here/i);
    const absent = "no-quote-sku-" + randomPrefix;
    const [unmatched] = await Promise.all([
      admin.waitForResponse(response => matchesSearch(response, absent), { timeout: 30000 }),
      search.fill(absent),
    ]);
    const { message: empty } = await unmatched.json();
    await admin.locator('[data-test="quote-search-empty"]').waitFor({ timeout: 30000 });
    assert.equal(empty.total, 0);
    assert.equal(await excludedMatch.count(), 0);
    const selectedSource = await draftList.inputValue();
    const lineSource = admin.locator('[data-test="quote-line-price-source"]');
    assert.equal((await lineSource.innerText()).trim(), "Price list override");
    await draftList.selectOption("");
    await admin.locator('[data-test="quote-source-review"]').waitFor();
    assert(await admin.locator('[data-test="quote-create"]').isDisabled());
    assert.equal(await draftList.inputValue(), selectedSource);
    await admin.locator('[data-test="quote-source-confirm"]').click();
    assert.equal(await draftList.inputValue(), "");
    assert.equal((await lineSource.innerText()).trim(), "Catalog price");
    await draftList.selectOption(selectedSource);
    await admin.locator('[data-test="quote-source-confirm"]').click();
    check("real: a populated quote draft requires explicit pricing-source review before issuing",
      await draftList.inputValue() === selectedSource &&
      (await admin.locator('[data-test="quote-draft-lines"]').innerText()).includes("RAM-001 × 2") &&
      await admin.locator('[data-test="quote-create"]').isEnabled());
    check("real: draft lines distinguish the selected price-list override from the catalog fallback",
      (await lineSource.innerText()).trim() === "Price list override");
    await admin.locator('[data-test="quote-line-edit"]').click();
    const lineUnits = admin.locator('[data-test="quote-line-edit-units"]');
    await lineUnits.fill("٢٫٥");
    assert(await admin.locator('[data-test="quote-line-apply"]').isDisabled());
    assert(await admin.locator('[data-test="quote-create"]').isDisabled());
    await lineUnits.fill("٣");
    await admin.locator('[data-test="quote-line-apply"]').click();
    assert((await admin.locator('[data-test="quote-draft-lines"]').innerText()).includes("RAM-001 × 3"));
    await admin.locator('[data-test="quote-line-edit"]').click();
    await lineUnits.fill("٢");
    await admin.locator('[data-test="quote-line-apply"]').click();
    check("real: Arabic keypad whole quantities edit the exact staged quote line without changing its price source",
      (await admin.locator('[data-test="quote-draft-lines"]').innerText()).includes("RAM-001 × 2") &&
      await draftList.inputValue() === selectedSource);
    await admin.route(url => url.pathname.endsWith(".create_sales_quote"),
      route => route.fulfill({ status: 409, json: { error: { code: "invoice_rate_missing", fields: { sku: "RAM-001" } } } }), { times: 1 });
    await admin.locator('[data-test="quote-create"]').click();
    const quoteMissingPrice = admin.locator('[data-test="quote-missing-sales-price"]');
    await quoteMissingPrice.waitFor();
    check("real: a simulated missing quote price names the SKU and preserves the draft",
      (await quoteMissingPrice.innerText()).includes("RAM-001 has no selling price") &&
      (await admin.locator('[data-test="quote-draft-lines"]').innerText()).includes("RAM-001 × 2") &&
      await draftList.inputValue() === selectedSource && await admin.locator('[data-test="quote-create"]').isEnabled());
    await admin.route(url => url.pathname.endsWith(".create_sales_quote"),
      route => route.fulfill({ status: 400, json: { error: { code: "validation_error", fields: {
        lines: "Use active company products.", product_id: ram,
      } } } }), { times: 1 });
    await admin.locator('[data-test="quote-create"]').click();
    const unavailableQuoteLine = admin.locator('[data-test="quote-line-unavailable"]');
    await unavailableQuoteLine.waitFor();
    check("real: simulated unavailable quote product focuses the exact draft row without removing it",
      (await unavailableQuoteLine.innerText()).includes("RAM-001 × 2") &&
      (await unavailableQuoteLine.innerText()).includes("Item unavailable") &&
      await unavailableQuoteLine.evaluate(row => row === document.activeElement) &&
      await draftList.inputValue() === selectedSource);
    const sentQuote = await fixturePostReply(admin, "create_sales_quote", () => admin.click('[data-test="quote-create"]'), { replaceReplyStatus: 503 });
    check("real: Arabic keypad quantity stages one native quote line with two units, even after a SKU search",
      sentQuote.body.lines.length === 1 && sentQuote.body.lines[0].product_id === ram && sentQuote.body.lines[0].quantity === 2);
    const quotePending = admin.locator('[data-test="quote-pending"]');
    await quotePending.waitFor();
    const quoteLists = url => url.pathname.endsWith(".list_sales");
    await admin.route(quoteLists, route => route.fulfill({ status: 503, json: {} }), { times: 1 });
    const unexpectedQuoteWrites = [];
    const observeQuoteWrites = request => {
      if (isFixturePost(request, "create_sales_quote")) unexpectedQuoteWrites.push(request);
    };
    admin.on("request", observeQuoteWrites);
    try {
      await admin.reload();
      const reloadLists = admin.locator('[data-test="quote-lists-retry"]');
      const storedQuote = admin.locator('[data-test="quote-recovery-waiting"]');
      await reloadLists.waitFor({ timeout: 30000 });
      assert((await storedQuote.innerText()).includes("RAM-001 × 2"));
      assert.equal(await admin.locator('[data-test="quote-create"], [data-test="quote-retry"]').count(), 0);
      const [read] = await Promise.all([
        admin.waitForResponse(response => quoteLists(new URL(response.url())) && response.ok(), { timeout: 30000 }),
        reloadLists.click(),
      ]);
      await quotePending.waitFor({ timeout: 30000 });
      check("real: a temporary quote-list outage preserves the original quote and reloads it without a write",
        read.request().method() === "GET" && unexpectedQuoteWrites.length === 0);
    } finally {
      admin.off("request", observeQuoteWrites);
    }
    check("real: a temporary quote error remains pending after reload",
      (await quotePending.innerText()).includes("RAM-001 × 2") && (await admin.locator('[data-test="quote-create"]').count()) === 0);
    const retriedQuote = await fixturePostReply(admin, "create_sales_quote", () => admin.click('[data-test="quote-retry"]'));
    assert.deepEqual(retriedQuote.body, sentQuote.body);
    assert.deepEqual(retriedQuote.data, sentQuote.data);
    assert.deepEqual([retriedQuote.data.company_id, retriedQuote.data.operation_ref],
      [sentQuote.body.company_id, sentQuote.body.operation_ref]);
    await quotePending.waitFor({ state: "detached" });
    const savedQuote = retriedQuote.data;
    check("real: an Arabic keypad price persists at exact cents and is used by its two-unit quote",
      keypadPrice.data.prices[ram] === "15.50" && savedQuote.total === "31.00");
    const quote = admin.locator('[data-test="quote-result"]').filter({ hasText: savedQuote.quote_id });
    await quote.waitFor();
    check("real: retry returns the original quote without a duplicate",
      (await admin.locator('[data-test="quote-result"]').filter({ hasText: buyer }).count()) === 1 && savedQuote.total === "31.00");
    const exactQuoteRead = url => url.pathname.endsWith(".get_sales_quote") &&
      url.searchParams.get("quote_id") === savedQuote.quote_id;
    await admin.route(exactQuoteRead, async route => {
      const response = await route.fetch();
      const envelope = await response.json();
      await route.fulfill({ response, json: { ...envelope, message: { ...envelope.message, quote_id: "wrong-quote-fixture" } } });
    }, { times: 1 });
    await admin.locator('[data-test="quote-lookup-reference"]').fill(savedQuote.quote_id.toUpperCase());
    const lookupSubmit = admin.locator('[data-test="quote-lookup-submit"]');
    await lookupSubmit.click();
    await admin.locator('[data-test="sales-quotes"]').getByRole("alert").waitFor({ timeout: 30000 });
    const noUnexpectedQuote = await admin.locator('[data-test="quote-result"],[data-test="quote-convert"]').count() === 0;
    const [lookupReply] = await Promise.all([
      admin.waitForResponse(response => exactQuoteRead(new URL(response.url())) && response.ok(), { timeout: 30000 }),
      lookupSubmit.click(),
    ]);
    await quote.waitFor({ timeout: 30000 });
    const exactQuote = (await lookupReply.json()).message;
    check("real: a mismatched exact quote lookup hides conversion until the requested quote is verified",
      noUnexpectedQuote && lookupReply.request().method() === "GET" && exactQuote.quote_id === savedQuote.quote_id &&
      exactQuote.company_id === sentQuote.body.company_id && (await admin.locator('[data-test="quote-result"]').count()) === 1);
    await admin.locator('[data-test="quote-lookup-clear"]').click();
    const priceName = admin.locator('[data-test="quote-price-list-name"]');
    await admin.getByRole("button", { name: priceList, exact: true }).click();
    const otherPriceEditor = await ctx.newPage();
    try {
      await otherPriceEditor.goto(admin.url());
      await otherPriceEditor.getByRole("button", { name: priceList, exact: true }).click();
      await otherPriceEditor.locator('[data-test="quote-price-sku-search"]').fill("RAM-001");
      await otherPriceEditor.locator('[data-test="quote-price-product"]').selectOption(ram);
      await otherPriceEditor.locator('[data-test="quote-price-value"]').fill("17.50");
      await otherPriceEditor.locator('[data-test="quote-price-add"]').click();
      const current = await fixturePostReply(otherPriceEditor, "save_sales_price_list",
        () => otherPriceEditor.locator('[data-test="quote-price-list-save"]').click());
      assert.equal(current.data.prices[ram], "17.50");
      await priceName.fill(priceList + " stale draft");
      const [stale] = await Promise.all([
        admin.waitForResponse(response => isFixturePost(response.request(), "save_sales_price_list")),
        admin.locator('[data-test="quote-price-list-save"]').click(),
      ]);
      assert.equal(stale.status(), 409);
      await admin.locator('[data-test="price-list-conflict"]').waitFor();
      assert.equal(await priceName.inputValue(), priceList + " stale draft");
      assert(await admin.locator('[data-test="quote-price-list-save"]').isDisabled());
      const [exact] = await Promise.all([
        admin.waitForResponse(response => {
          const url = new URL(response.url());
          return response.ok() && response.request().method() === "GET" && url.pathname.endsWith(".get_sales_price_list")
            && url.searchParams.get("price_list_id") === current.data.price_list_id;
        }),
        admin.locator('[data-test="price-list-reload"]').click(),
      ]);
      const { message: latest } = await exact.json();
      await admin.locator('[data-test="price-list-conflict"]').waitFor({ state: "detached" });
      check("real: a stale sales price list cannot overwrite the latest rate or reprice a saved quote",
        current.body.expected_revision === stale.request().postDataJSON().expected_revision &&
        latest.prices[ram] === "17.50" && await priceName.inputValue() === priceList &&
        (await quote.innerText()).includes("31.00"));
    } finally { await otherPriceEditor.close(); }
    const reviewedTitle = priceList + " checked";
    let priceWrites = 0;
    const countPriceWrites = request => { if (isFixturePost(request, "save_sales_price_list")) priceWrites++; };
    admin.on("request", countPriceWrites);
    try {
      await priceName.fill(reviewedTitle);
      const posted = await fixturePostReply(admin, "save_sales_price_list",
        () => admin.locator('[data-test="quote-price-list-save"]').click(), { replaceReplyStatus: 503 });
      await admin.locator('[data-test="price-list-save-pending"]').waitFor();
      assert(await admin.locator('[data-test="quote-price-list-save"]').isDisabled());
      const [checked] = await Promise.all([
        admin.waitForResponse(response => {
          const url = new URL(response.url());
          return response.ok() && response.request().method() === "GET" && url.pathname.endsWith(".get_sales_price_list")
            && url.searchParams.get("price_list_id") === posted.data.price_list_id;
        }),
        admin.locator('[data-test="price-list-check-save"]').click(),
      ]);
      const { message: recoveredList } = await checked.json();
      await admin.locator('[data-test="price-list-save-pending"]').waitFor({ state: "detached" });
      check("real: a temporary price list error reads exact saved rates without another write",
        priceWrites === 1 && recoveredList.revision === posted.data.revision && recoveredList.title === reviewedTitle &&
        recoveredList.prices[ram] === "17.50" && (await quote.innerText()).includes("31.00"));
    } finally { admin.off("request", countPriceWrites); }
    priceWrites = 0;
    admin.on("request", countPriceWrites);
    try {
      const refreshedTitle = reviewedTitle + " reopened";
      await priceName.fill(refreshedTitle);
      const posted = await fixturePostReply(admin, "save_sales_price_list",
        () => admin.locator('[data-test="quote-price-list-save"]').click(), { loseReply: true });
      await admin.locator('[data-test="price-list-save-pending"]').waitFor();
      const stored = await admin.evaluate(() => Object.entries(sessionStorage)
        .filter(([key]) => key.startsWith("smartstock:pending-price-list:")).map(([, value]) => value));
      assert.deepEqual(stored, [posted.data.price_list_id]);
      await admin.reload();
      await admin.locator('[data-test="price-list-save-pending"]').waitFor();
      assert.equal(await priceName.inputValue(), "");
      await admin.locator('[data-test="price-list-check-save"]').click();
      await admin.locator('[data-test="price-list-save-review"]').waitFor();
      check("real: a price list save reload retains only its opaque reference and never resends",
        priceWrites === 1 && await priceName.inputValue() === refreshedTitle &&
        (await admin.locator('[data-test="quote-price-lines"]').innerText()).includes("17.50") &&
        (await quote.innerText()).includes("31.00"));
    } finally { admin.off("request", countPriceWrites); }
    const company = new URL(admin.url()).hash.split("/")[1];
    const beforeUnsent = await priceName.inputValue();
    const interceptedListSave = url => url.pathname.endsWith(".save_sales_price_list");
    let blockedBeforeSend = 0;
    await admin.route(interceptedListSave, route => { blockedBeforeSend++; return route.abort("failed"); }, { times: 1 });
    await priceName.fill(beforeUnsent + " unsent draft");
    await admin.locator('[data-test="quote-price-list-save"]').click();
    await admin.locator('[data-test="price-list-save-pending"]').waitFor();
    await admin.locator('[data-test="price-list-check-save"]').click();
    const mismatch = admin.locator('[data-test="price-list-conflict"]');
    await mismatch.waitFor();
    assert(await admin.locator('[data-test="quote-price-list-save"]').isDisabled());
    assert.equal(await priceName.inputValue(), beforeUnsent + " unsent draft");
    assert.match(await mismatch.innerText(), /does not match the changes you tried to save/);
    await admin.locator('[data-test="price-list-reload"]').click();
    await mismatch.waitFor({ state: "detached" });
    check("real: an unsent price list edit stays for review without claiming that another price was saved",
      blockedBeforeSend === 1 && await priceName.inputValue() === beforeUnsent &&
      (await admin.locator('[data-test="quote-price-lines"]').innerText()).includes("17.50"));
    const unavailableKey = "smartstock:pending-price-list:" + JSON.stringify([company, process.env.SMOKE_ADMIN ?? "administrator@smartstock.example.com"]);
    await admin.evaluate(({ key, id }) => sessionStorage.setItem(key, id),
      { key: unavailableKey, id: keypadPrice.data.price_list_id });
    await admin.reload();
    await admin.locator('[data-test="price-list-save-pending"]').waitFor();
    await admin.route(url => url.pathname.endsWith(".get_sales_price_list"),
      route => route.fulfill({ status: 404, json: { error: { code: "quote_not_found" } } }), { times: 1 });
    let unavailableWrites = 0;
    const countUnavailableWrite = request => {
      if (isFixturePost(request, "save_sales_price_list")) unavailableWrites++;
    };
    admin.on("request", countUnavailableWrite);
    try {
      await admin.locator('[data-test="price-list-check-save"]').click();
      await admin.locator('[data-test="price-list-discard-unavailable"]').waitFor();
      assert.equal(await admin.evaluate(key => sessionStorage.getItem(key), unavailableKey), keypadPrice.data.price_list_id);
      await admin.locator('[data-test="price-list-check-save"]').click();
      await admin.locator('[data-test="price-list-save-review"]').waitFor();
      check("real: an unavailable price-list reference can be checked again with no price write",
        unavailableWrites === 0 && await admin.evaluate(key => sessionStorage.getItem(key), unavailableKey) === null &&
        (await admin.locator('[data-test="quote-price-lines"]').innerText()).includes("17.50"));
    } finally { admin.off("request", countUnavailableWrite); }
    const conversionState = () => admin.evaluate(async ({ company, quoteId }) => {
      const query = new URLSearchParams({ company_id: company, page_size: "10" });
      const read = async method => {
        const response = await fetch(`/api/method/smartstock.api.v1.${method}?${query}`, { credentials: "same-origin" });
        if (!response.ok) throw new Error(`Fixture ${method} read failed: ${response.status}`);
        return (await response.json()).message;
      };
      const [audit, movements] = await Promise.all([read("operations_audit"), read("list_movements")]);
      return {
        auditTotal: audit.total, movements: movements.total,
        quoteAudits: audit.rows.filter(row => row.action === "sales_quote_converted" && row.target_user === quoteId).length,
      };
    }, { company, quoteId: savedQuote.quote_id });
    const beforeConversion = await conversionState();
    const secondQuotes = await ctx.newPage();
    let converted;
    try {
      await secondQuotes.goto(admin.url());
      const sameQuote = secondQuotes.locator('[data-test="quote-result"]').filter({ hasText: savedQuote.quote_id });
      await sameQuote.waitFor();
      await admin.route(exactQuoteRead, route => route.fulfill({ status: 503, json: {} }), { times: 1 });
      let conversionPosts = 0;
      const recordConversion = request => { if (isFixturePost(request, "convert_sales_quote")) conversionPosts++; };
      admin.on("request", recordConversion);
      let firstReply, secondReply;
      try {
        [firstReply, secondReply] = await Promise.all([
          fixturePostReply(admin, "convert_sales_quote", () => quote.locator('[data-test="quote-convert"]').click(), { replaceReplyStatus: 503 }),
          fixturePostReply(secondQuotes, "convert_sales_quote", () => sameQuote.locator('[data-test="quote-convert"]').click()),
        ]);
        const readConverted = quote.locator('[data-test="quote-conversion-readback"]');
        await readConverted.waitFor({ timeout: 30000 });
        assert.equal(await quote.locator('[data-test="quote-convert"]').count(), 0);
        const storedConversion = () => admin.evaluate(id => Object.entries(sessionStorage)
          .filter(([key]) => key.startsWith("smartstock:pending-quote-conversion:") && key.endsWith(":" + id))
          .map(([, value]) => value), savedQuote.quote_id);
        assert.deepEqual(await storedConversion(), ["1"]);
        const [recoveredConversion] = await Promise.all([
          admin.waitForResponse(response => exactQuoteRead(new URL(response.url())) && response.ok(), { timeout: 30000 }),
          readConverted.click(),
        ]);
        await quote.locator('[data-test="quote-converted"]').waitFor({ timeout: 30000 });
        const readback = (await recoveredConversion.json()).message;
        check("real: lost quote conversion acknowledgement recovers by exact GET without another conversion",
          recoveredConversion.request().method() === "GET" && conversionPosts === 1 &&
          readback.quote_id === savedQuote.quote_id && readback.order_id === firstReply.data.order_id &&
          (await storedConversion()).length === 0);
      } finally {
        admin.off("request", recordConversion);
      }
      converted = firstReply.data;
      await sameQuote.locator('[data-test="quote-converted"]').waitFor();
      check("real: submitting the same quote from two tabs returns one order and the saved price",
        !!converted.order_id && secondReply.data.order_id === converted.order_id
          && converted.total === "31.00" && secondReply.data.total === converted.total);
    } finally {
      await secondQuotes.close();
    }
    assert.ok(converted.order_id);
    assert.equal(converted.quote_id, savedQuote.quote_id);
    await quote.locator('[data-test="quote-converted"]').waitFor();
    const afterConversion = await conversionState();
    check("real: converting from two tabs records one audit entry and does not post stock",
      afterConversion.auditTotal === beforeConversion.auditTotal + 1
        && beforeConversion.quoteAudits === 0 && afterConversion.quoteAudits === 1
        && afterConversion.movements === beforeConversion.movements);

    // Use only the exact synthetic direct order just created on the disposable site.
    const portalLogin = "viewer@smartstock.example.com";
    const contacts = admin.locator('[data-test="portal-contacts"]');
    await contacts.getByRole("combobox").selectOption({ label: buyer });
    await contacts.locator('input[type="email"]').fill(portalLogin);
    const grant = await fixturePostReply(admin, "set_portal_access", () =>
      contacts.getByRole("button", { name: "Grant portal access", exact: true }).click());
    assert.ok(grant.data.grant_id && grant.data.active);
    const contact = contacts.locator("li").filter({ hasText: portalLogin });
    const portalCtx = await smokeContext({ ignoreHTTPSErrors: true, locale: "en-US", viewport: { width: 390, height: 844 } });
    try {
      const portal = await portalCtx.newPage();
      // The hash entry is development-only; test the actual ERPNext website route.
      const entry = await portal.goto(BASE + "/smartstock-portal");
      assert.equal(entry.status(), 200);
      await portal.locator("#app[data-customer-portal]").waitFor({ state: "attached" });
      await portal.fill('[data-test="usr"]', portalLogin);
      await portal.fill('[data-test="pwd"]', PASSWORD);
      const [opened] = await Promise.all([
        portal.waitForResponse(response => {
          const url = new URL(response.url());
          return url.pathname.endsWith(".portal_orders") && url.searchParams.get("account_id") === grant.data.grant_id;
        }),
        portal.click('[data-test="signin-submit"]'),
      ]);
      assert.equal(opened.status(), 200, "The granted synthetic portal account must load its orders.");
      const initialOrders = (await opened.json()).message.orders;
      assert.deepEqual(initialOrders.map(row => row.order_id), [converted.order_id]);
      const initial = initialOrders[0];
      assert.equal(initial.lines.length, 1);
      assert.equal(initial.lines[0].sku, "RAM-001");
      assert.equal(Number(initial.lines[0].quantity), 2);
      const portalOrder = portal.locator('[data-test="portal-order"]');
      await portalOrder.getByText(initial.reference, { exact: true }).waitFor();
      const visibleOrder = await portalOrder.innerText();
      const trialSearch = (url, method) => url.pathname.endsWith("." + method)
        && url.searchParams.get("account_id") === grant.data.grant_id
        && url.searchParams.get("search") === converted.order_id;
      const searchOrders = url => trialSearch(url, "portal_orders");
      const searchRepairs = url => trialSearch(url, "portal_repairs");
      await portal.route(searchOrders, route => route.fulfill({ status: 503, json: {} }), { times: 1 });
      await portal.getByRole("searchbox").fill(converted.order_id);
      await Promise.all([
        portal.waitForResponse(response => searchOrders(new URL(response.url())) && response.status() === 503),
        portal.getByRole("button", { name: "Search", exact: true }).click(),
      ]);
      const issue = portal.locator('[data-test="portal-records-error"]');
      await issue.getByRole("alert").waitFor();
      assert.match(await issue.innerText(), /Could not load orders and repairs/);
      assert.equal(await portalOrder.count(), 0);
      assert.equal(await portal.locator("#navRepairs").count(), 0);
      const requests = [];
      const observe = request => {
        const url = new URL(request.url());
        if (url.pathname.startsWith("/api/method/smartstock.api.v1.")) requests.push([request.method(), url]);
      };
      portal.on("request", observe);
      try {
        const [orderRead] = await Promise.all([
          portal.waitForResponse(response => searchOrders(new URL(response.url())) && response.ok()),
          portal.waitForResponse(response => searchRepairs(new URL(response.url())) && response.ok()),
          issue.locator('[data-test="portal-records-retry"]').click(),
        ]);
        assert.deepEqual((await orderRead.json()).message.orders.map(row => row.order_id), [converted.order_id]);
        await portalOrder.getByText(initial.reference, { exact: true }).waitFor();
        assert.equal(await portalOrder.innerText(), visibleOrder);
        assert.equal(await issue.count(), 0);
        assert.equal(requests.filter(([method, url]) => method === "GET" && (searchOrders(url) || searchRepairs(url))).length, 2);
        assert.equal(requests.filter(([method]) => method === "POST").length, 0);
        check("real: the customer portal retries the same order and repair search without writing or showing a partial result", true);
      } finally {
        portal.off("request", observe);
      }
    } finally {
      await portalCtx.close();
      const revoked = await fixturePostReply(admin, "set_portal_access", () =>
        contact.getByRole("button", { name: "Revoke access", exact: true }).click());
      assert.equal(revoked.data.grant_id, grant.data.grant_id);
      assert.equal(revoked.data.active, false);
    }
    await admin.click('[data-test="nav-orders"]');
    await admin.click('[data-test="tab-sellerFiles"]');
    const refs = Array.from({ length: 101 }, (_, i) => `SMOKE-PAGE-${randomPrefix}-${String(i + 1).padStart(3, "0")}`);
    const header = "order-id\torder-item-id\tpurchase-date\tsku\tquantity-purchased";
    await admin.fill('[data-test="import-seller"]', "Smoke Pagination");
    await admin.fill('[data-test="import-marketplace"]', "DE");
    await admin.fill('[data-test="import-file"]', [header, ...refs.map(ref => `${ref}\ti1\t2026-12-01\tRAM-001\t1`)].join("\n"));
    const { data } = await fixturePostReply(admin, "import_orders", () => admin.click('[data-test="import-run"]'));
    assert.equal(data.orders_new, 101);
    assert.equal(data.orders_review, 0);

    await admin.click('[data-test="tab-ordersTitle"]');
    const rows = admin.locator('[data-test="order-external"]');
    const next = admin.locator('[data-test="orders-next"]');
    const prev = admin.locator('[data-test="orders-prev"]');
    const waitForRows = n => admin.waitForFunction(({ n, prefix }) =>
      [...document.querySelectorAll('[data-test="order-external"]')].filter(el => el.textContent.startsWith(prefix)).length === n,
      { n, prefix: `SMOKE-PAGE-${randomPrefix}-` });
    await waitForRows(100);
    check("real: orders page one displays the first 100 synthetic drafts", await rows.count() === 100 && await prev.isDisabled());

    const pageOne = await rows.allTextContents();
    const [pageTwoResponse] = await Promise.all([
      admin.waitForResponse(response => {
        const url = new URL(response.url());
        return url.pathname.endsWith(".list_orders") && url.searchParams.get("page") === "2" && response.ok();
      }),
      next.click(),
    ]);
    const { message: listing } = await pageTwoResponse.json();
    await waitForRows(1);
    const pageTwo = await rows.allTextContents();
    assert.equal(listing.page, 2);
    assert.equal(listing.page_size, 100);
    assert.deepEqual(pageTwo, listing.orders.map(order => order.external_order_id).filter(ref => !/[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}/i.test(ref)));
    const number = value => new Intl.NumberFormat("en").format(value);
    const range = admin.locator('[data-test="orders-range"]');
    // An internal UUID has no external-reference badge but still occupies a row.
    assert.equal(await admin.locator('[data-test="order"]').count(), listing.orders.length);
    const expectedRange = listing.orders.length === 1 ? `Showing order 101 of ${number(listing.total)}` :
      `Showing 101 to ${number(100 + listing.orders.length)} of ${number(listing.total)} orders`;
    check("real: the result count matches the total across pages", (await range.innerText()).trim() === expectedRange);
    const imported = new Set(refs);
    const seen = [...pageOne, ...pageTwo].filter(ref => imported.has(ref));
    check("real: page two shows the 101st synthetic draft with no duplicate or omission across pages",
      seen.length === refs.length && new Set(seen).size === refs.length);
    await prev.click();
    await waitForRows(100);
    check("real: Previous returns to the same first page in the same order",
      await prev.isDisabled() && JSON.stringify(await rows.allTextContents()) === JSON.stringify(pageOne));

    await next.click();
    await waitForRows(1);
    const newRef = `SMOKE-NEW-${randomPrefix}`;
    await admin.click('[data-test="tab-sellerFiles"]');
    await admin.fill('[data-test="import-file"]', [header, `${newRef}\ti1\t2026-12-01\tRAM-001\t1`].join("\n"));
    const extra = await fixturePostReply(admin, "import_orders", () => admin.click('[data-test="import-run"]'));
    assert.equal(extra.data.orders_new, 1);
    await admin.click('[data-test="tab-ordersTitle"]');
    await admin.getByText(newRef, { exact: true }).waitFor();
    check("real: adding a new order while on page two shows the new draft on page one",
      await rows.count() === 100 && await prev.isDisabled());

    const offPage = pageTwo.find(ref => imported.has(ref));
    assert.ok(offPage);
    assert.ok(!(await rows.allTextContents()).includes(offPage));
    await admin.fill('[data-test="orders-search"]', offPage);
    await admin.click('[data-test="orders-search-submit"]');
    await admin.getByText(offPage, { exact: true }).waitFor();
    check("real: finding a full order reference searches beyond the first page",
      await rows.count() === 1 && await next.count() === 0);
    check("real: the result count reflects the exact order search", (await range.innerText()).trim() === "Showing order 1 of 1");
    await admin.selectOption('[data-test="orders-status"]', "confirmed");
    await admin.locator('[data-test="orders-empty"]').waitFor();
    check("real: the status filter excludes the draft even when its exact reference matches", await rows.count() === 0);
    await admin.selectOption('[data-test="orders-status"]', "imported");
    await admin.getByText(offPage, { exact: true }).waitFor();
    check("real: changing the status keeps the exact reference applied", await rows.count() === 1);
    await admin.selectOption('[data-test="orders-status"]', "");
    await admin.fill('[data-test="orders-search"]', offPage.slice(0, -1));
    await admin.click('[data-test="orders-search-submit"]');
    await admin.locator('[data-test="orders-empty"]').waitFor();
    check("real: a partial order reference does not produce an exact match", await rows.count() === 0);
    await admin.click('[data-test="orders-search-clear"]');
    await admin.getByText(newRef, { exact: true }).waitFor();
    check("real: clearing an order search restores the first page", await rows.count() === 100 && await prev.isDisabled());

    const reviewRefs = Array.from({ length: 102 }, (_, i) => `SMOKE-REVIEW-${randomPrefix}-${i}`);
    const reviewPrefix = `SMOKE-REVIEW-${randomPrefix}-`;
    const reviewRows = reviewRefs.map(ref => `${ref}\ti1\t2026-12-01\tSMOKE-MISSING-SKU\t1`);
    await admin.click('[data-test="tab-sellerFiles"]');
    await admin.fill('[data-test="import-file"]', [header, ...reviewRows].join("\n"));
    const reviewImport = await fixturePostReply(admin, "import_orders", () => admin.click('[data-test="import-run"]'));
    assert.equal(reviewImport.data.orders_review, 102);
    assert.equal(reviewImport.data.orders_new, 0);
    const shownReviews = admin.locator('[data-test="review-ref"]');
    const waitForReviewCount = n => admin.waitForFunction(({ n, prefix }) =>
      [...document.querySelectorAll('[data-test="review-ref"]')].filter(el => el.textContent.startsWith(prefix)).length === n,
      { n, prefix: reviewPrefix });
    await waitForReviewCount(100);
    const firstReviews = await shownReviews.allTextContents();
    await admin.click('[data-test="review-next"]');
    await waitForReviewCount(2);
    const lastReviews = (await shownReviews.allTextContents()).filter(ref => ref.startsWith(reviewPrefix));
    const allReviews = [...firstReviews, ...lastReviews];
    check("real: 102 stored import reviews are reachable across pages without duplicates",
      allReviews.length === reviewRefs.length && new Set(allReviews).size === reviewRefs.length &&
      allReviews.every(ref => reviewRefs.includes(ref)) && await rows.count() === 100);

    let orderReads = 0;
    const observeOrders = request => {
      if (new URL(request.url()).pathname.endsWith(".list_orders")) orderReads++;
    };
    admin.on("request", observeOrders);
    const [reloadedReviews] = await Promise.all([
      admin.waitForResponse(response => new URL(response.url()).pathname.endsWith(".list_import_reviews") && response.ok()),
      admin.click('[data-test="review-refresh"]'),
    ]);
    const { message: reviewPage } = await reloadedReviews.json();
    await admin.waitForFunction(() => document.querySelector('[data-test="review-panel"]')?.getAttribute("aria-busy") === "false");
    check("real: manually reloading import reviews stays on review page two without rereading orders",
      reviewPage.page === 2 && orderReads === 0);
    admin.off("request", observeOrders);

    check("real: the converted quote order is no longer on the initial order page",
      await admin.locator('[data-test="order-ref"]').count() === 100 && !(await admin.locator('[data-test="order-ref"]').allTextContents()).includes(converted.display_code));
    await admin.click('[data-test="nav-quotes"]');
    const matchQuoteListing = response => {
      const url = new URL(response.url());
      return url.pathname.endsWith(".list_orders") && url.searchParams.get("search") === converted.display_code && response.ok();
    };
    const [linkedListing] = await Promise.all([
      admin.waitForResponse(matchQuoteListing),
      quote.locator('[data-test="quote-converted"]').click(),
    ]);
    const { message: orderListing } = await linkedListing.json();
    const linkedRows = admin.locator('[data-test="order-ref"]');
    await linkedRows.filter({ hasText: converted.display_code }).waitFor();
    check("real: the converted quote link retrieves the original order beyond the first page",
      orderListing.total === 1 && orderListing.orders[0]?.order_id === converted.order_id
        && JSON.stringify(await linkedRows.allTextContents()) === JSON.stringify([converted.display_code]));
    const [afterReload] = await Promise.all([admin.waitForResponse(matchQuoteListing), admin.reload()]);
    const { message: reloadedOrderListing } = await afterReload.json();
    await admin.getByText(converted.display_code, { exact: true }).waitFor();
    check("real: reloading the quote's order link keeps the same exact order",
      reloadedOrderListing.total === 1 && reloadedOrderListing.orders[0]?.order_id === converted.order_id
        && (await admin.locator('[data-test="orders-search"]').inputValue()) === converted.display_code);
  } catch (error) {
    console.log("real order pagination or quote link failed:", String(error).slice(0, 350));
    check("real: order pagination across 101 synthetic drafts", false);
  } finally {
    await ctx.close();
  }
}

// Use only synthetic stock and customer data. Run last so the extra receipt and
// material issue cannot change balances that the earlier warehouse exercises expect.
{
  const ctx = await smokeContext({ ignoreHTTPSErrors: true, locale: "en-US", viewport: { width: 900, height: 1100 } });
  const admin = await ctx.newPage();
  try {
    assert.match(SITE, /^fixture-[a-z0-9-]+-a\.smartstock\.localhost$/, "Repair replay requires a disposable fixture site");
    execSync(`../runtime/compose exec -T backend bench --site ${SITE} execute smartstock.fixtures.seed_browser_repair_serials`, {
      stdio: "pipe", timeout: 60000,
    });
    execSync(`../runtime/compose exec -T backend bench --site ${SITE} execute smartstock.fixtures.seed_browser_assembly --args '["component_check"]'`, {
      stdio: "pipe", timeout: 60000,
    });
    await page.goto(`${BASE}/smartstock/#/${receiptScope.company_id}/receiving`);
    await page.selectOption('[data-test="product"]', receiptScope.product_id);
    await page.locator(`input[type="radio"][value="${receiptScope.location_id}"]`).check();
    await page.fill('[data-test="quantity"]', "3");
    await page.click('[data-test="review"]');
    await fixturePostReply(page, "post_receipt", () => page.click('[data-test="confirm"]'));
    await page.locator('[data-test="done"]').waitFor();
    const beforeRepair = await readShelf();

    await admin.goto(`${BASE}/smartstock/#/${receiptScope.company_id}/quotes`);
    await admin.fill('[data-test="usr"]', process.env.SMOKE_ADMIN ?? "administrator@smartstock.example.com");
    await admin.fill('[data-test="pwd"]', PASSWORD);
    await admin.click('[data-test="signin-submit"]');
    await admin.click('[data-test="nav-quotes"]');
    const token = randomUUID().slice(0, 8);
    const buyer = `Fixture part-replay buyer ${token}`;
    const serial = `PART-REPLAY-${token}`;
    const hostSku = "SMOKE-CHECK-DEVICE";
    const hostProduct = "a0000000-0000-4000-8f00-000000000007";
    await admin.fill('[data-test="quote-customer-name"]', buyer);
    await admin.fill('[data-test="quote-customer-address"]', "Fixture shipping address, Berlin");
    await admin.fill('[data-test="quote-customer-country"]', "DE");
    await fixturePostReply(admin, "create_sales_customer", () => admin.click('[data-test="quote-customer-save"]'));

    // A real posted Manufacture entry is required before the component-check form may accept the host.
    await admin.click('[data-test="nav-orders"]');
    await admin.click('[data-test="tab-sellerFiles"]');
    await admin.fill('[data-test="import-seller"]', "Component check fixture");
    await admin.fill('[data-test="import-marketplace"]', "DE");
    const assemblyRef = `CHECK-BUILD-${token}`;
    await admin.fill('[data-test="import-file"]', [
      "order-id\torder-item-id\tpurchase-date\tsku\tquantity-purchased",
      `${assemblyRef}\ti1\t2026-12-01\t${hostSku}\t1`,
    ].join("\n"));
    await fixturePostReply(admin, "import_orders", () => admin.click('[data-test="import-run"]'));
    await admin.click('[data-test="tab-ordersTitle"]');
    const hostOrder = admin.locator('[data-test="order"]').filter({ has: admin.getByText(assemblyRef, { exact: true }) });
    const onHost = (method, button) => fixturePostReply(admin, method, () => hostOrder.locator(`[data-test="${button}"]`).click());
    await hostOrder.locator('[data-test="order-more"]').click();
    await onHost("assemble_order", "order-assemble");
    await onHost("pick_build", "build-pick");
    await hostOrder.locator('[data-test="build-complete"]').click();
    await hostOrder.locator('[data-test="build-serial-value"]').fill(serial);
    const hostBuild = await onHost("complete_build", "build-serial-confirm");
    assert.equal(hostBuild.data.device_serial, serial);
    assert.ok(hostBuild.data.stock_entry);
    await onHost("dispatch_order", "order-dispatch");
    await hostOrder.locator('[data-status="dispatched"]').waitFor();

    await admin.click('[data-test="nav-repairs"]');
    const panel = admin.locator('[data-test="repairs"]');
    await panel.getByRole("combobox").first().selectOption({ label: buyer });
    await panel.getByLabel("Device and model", { exact: true }).fill("Fixture part-replay device");
    await panel.getByLabel("Serial number", { exact: true }).fill(serial);
    await panel.getByLabel("Condition on arrival", { exact: true }).fill("Fixture fault");
    let intakePosts = 0;
    const observeIntake = request => { if (isFixturePost(request, "receive_repair")) intakePosts++; };
    admin.on("request", observeIntake);
    const intakeSubmit = panel.locator('[data-test="repair-intake-submit"]');
    const { body: intake, data: ticket } = await fixturePostReply(admin, "receive_repair",
      () => intakeSubmit.click(), { loseReply: true });
    const intakePending = panel.locator('[data-test="repair-intake-pending"]');
    await intakePending.waitFor();
    const stored = await admin.evaluate(() => Object.keys(sessionStorage)
      .filter(key => key.startsWith("smartstock:pending-repair-intake:")).map(key => sessionStorage.getItem(key)));
    assert.deepEqual(stored, [intake.operation_reference]);
    await admin.reload();
    await intakePending.waitFor();
    check("real: restoring the intake tab keeps only its reference and blocks a second submission",
      await intakeSubmit.isDisabled());
    const detail = panel.locator('[data-test="repair-detail"]');
    await admin.route(url => url.pathname.endsWith(".repair_detail"), route => route.abort(), { times: 1 });
    await panel.locator('[data-test="repair-intake-check"]').click();
    const staleIntake = panel.locator('[data-test="repair-history-stale"]');
    await staleIntake.waitFor();
    const confirmation = panel.locator('[data-test="repair-intake-confirmed"]');
    assert((await confirmation.innerText()).includes(ticket.display_code));
    assert.equal(await detail.count(), 0);
    await panel.locator('[data-test="repair-history-retry"]').click();
    await detail.getByRole("button", { name: "Start repair", exact: true }).waitFor();
    check("real: checking intake after reload opens its exact record without posting it again",
      intakePosts === 1 && (await intakePending.count()) === 0 && (await staleIntake.count()) === 0
        && (await confirmation.innerText()).includes(serial));
    admin.off("request", observeIntake);
    const byReference = (reference) => admin.evaluate(async ({ company_id, operation_reference }) => {
      const query = new URLSearchParams({ company_id, operation_reference });
      const response = await fetch("/api/method/smartstock.api.v1.repair_intake_result?" + query, { cache: "no-store" });
      if (!response.ok) throw new Error("Repair intake lookup failed: " + response.status);
      return (await response.json()).message;
    }, { company_id: intake.company_id, operation_reference: reference });
    assert.deepEqual(await byReference(intake.operation_reference), { repair_id: ticket.repair_id, display_code: ticket.display_code });
    assert.deepEqual(await byReference(randomUUID()), { repair_id: null });
    check("real: the exact intake reference resolves only its repair ID, and an unused reference resolves nothing", true);
    await detail.getByRole("button", { name: "Start repair", exact: true }).click();
    const approvalForm = detail.locator('[data-test="repair-approval-form"]');
    const approvalSummary = detail.locator('[data-test="repair-approval-summary"]');
    await approvalSummary.getByText(/No current approval/).waitFor();
    await detail.locator('[data-test="repair-part-product"]').selectOption(receiptScope.product_id);
    assert(await detail.getByRole("button", { name: "Use part", exact: true }).isDisabled());
    await approvalForm.locator('[data-test="repair-approval-time"]').fill("2025-01-01T10:30:00+01:00");
    await approvalForm.locator('[data-test="repair-approval-channel"]').selectOption("written");
    await approvalForm.locator('[data-test="repair-approval-evidence"]').fill(`FIXTURE-APPROVAL-${token}`);
    const approvedAmount = approvalForm.locator('[data-test="repair-approval-amount"]');
    await approvedAmount.fill("٠٫٠٠");
    await approvalForm.locator('[data-test="repair-approval-product"]').selectOption(receiptScope.product_id);
    const approvalQuantity = approvalForm.locator('[data-test="repair-approval-quantity"]');
    const addApprovedPart = approvalForm.locator('[data-test="repair-approval-add-part"]');
    await approvalQuantity.fill("١٫٥");
    assert(await addApprovedPart.isDisabled());
    await approvalQuantity.fill("۱");
    await addApprovedPart.click();
    const saveApproval = approvalForm.locator('[data-test="repair-approval-submit"]');
    assert(await saveApproval.isDisabled());
    await approvalForm.locator('[data-test="repair-approval-attest"]').check();
    const firstApproval = await fixturePostReply(admin, "record_repair_approval", () => saveApproval.click(), { replaceReplyStatus: 503 });
    const pendingApproval = panel.locator('[data-test="repair-approval-pending"]');
    await pendingApproval.waitFor();
    assert.equal(firstApproval.body.repair_id, ticket.repair_id);
    assert.deepEqual(firstApproval.body.parts, [{ product_id: receiptScope.product_id, quantity: 1 }]);
    const replayedApproval = await fixturePostReply(admin, "record_repair_approval",
      () => panel.locator('[data-test="repair-approval-retry"]').click(), { failNextRead: "repair_detail" });
    await panel.locator('[data-test="repair-history-stale"]').waitFor();
    const approvalConfirmation = panel.locator('[data-test="repair-approval-saved"]');
    check("real: a temporary approval error replays the original ID even if its history read fails",
      replayedApproval.data.approval_id === firstApproval.data.approval_id
        && JSON.stringify(replayedApproval.body) === JSON.stringify(firstApproval.body)
        && (await approvalConfirmation.innerText()).includes(firstApproval.data.approval_id));
    const [approvedDetail] = await Promise.all([
      admin.waitForResponse(response => {
        const url = new URL(response.url());
        return url.pathname.endsWith(".repair_detail") && url.searchParams.get("repair_id") === ticket.repair_id && response.ok();
      }),
      panel.locator('[data-test="repair-history-retry"]').click(),
    ]);
    const { message: reviewedRepair } = await approvedDetail.json();
    await approvalSummary.getByText(firstApproval.data.approval_id, { exact: true }).waitFor();
    const afterApproval = await readShelf();
    check("real: recording a free warranty approval does not move stock or issue an invoice",
      firstApproval.body.max_gross === "0.00" && reviewedRepair.current_approval.max_gross === "0"
        && (await approvalSummary.innerText()).includes("RAM-001 × 1") && afterApproval.quantity === beforeRepair.quantity
        && reviewedRepair.invoice === null && reviewedRepair.activities.length === 0);
    await detail.locator('[data-test="repair-part-product"]').selectOption(receiptScope.product_id);
    await detail.locator('[data-test="repair-part-shelf"]').selectOption(receiptScope.location_id);
    const issueQuantity = detail.locator('[data-test="repair-part-quantity"]');
    const issuePart = detail.getByRole("button", { name: "Use part", exact: true });
    await issueQuantity.fill("٢");
    assert(await issuePart.isDisabled());
    await issueQuantity.fill("١");
    const sentPart = await fixturePostReply(admin, "issue_repair_part",
      () => detail.getByRole("button", { name: "Use part", exact: true }).click(), { loseReply: true });
    assert.equal(sentPart.body.repair_id, ticket.repair_id);
    check("real: Arabic keypad input records a one-part approval and issues exactly one approved unit",
      sentPart.body.quantity === 1 && firstApproval.body.parts[0].quantity === 1);
    const pending = panel.locator('[data-test="repair-part-pending"]');
    await pending.waitFor();
    await admin.reload();
    await pending.waitFor();
    check("real: pending repair part keeps the SKU and quantity after a lost reply and reload",
      (await pending.innerText()).includes("RAM-001 × 1"));
    const retriedPart = await fixturePostReply(admin, "issue_repair_part",
      () => panel.locator('[data-test="repair-part-retry"]').click(), { failNextRead: "repair_detail" });
    assert.deepEqual(retriedPart.body, sentPart.body);
    assert.deepEqual(retriedPart.data, sentPart.data);
    const stale = panel.locator('[data-test="repair-history-stale"]');
    await stale.waitFor();
    check("real: the original repair stock voucher remains visible when loading history fails",
      (await panel.locator('[data-test="repair-part-confirmed"]').innerText()).includes(sentPart.data.stock_entry)
        && (await pending.count()) === 0);

    let extraPosts = 0;
    const observePosts = request => {
      if (request.method() === "POST" && new URL(request.url()).pathname.endsWith(".issue_repair_part")) extraPosts++;
    };
    admin.on("request", observePosts);
    try {
      const [historyResponse] = await Promise.all([
        admin.waitForResponse(response => {
          const url = new URL(response.url());
          return url.pathname.endsWith(".repair_detail") && url.searchParams.get("repair_id") === ticket.repair_id && response.ok();
        }),
        panel.locator('[data-test="repair-history-retry"]').click(),
      ]);
      const { message: history } = await historyResponse.json();
      const activities = history.activities.filter(row => row.kind === "parts");
      const issuedLine = detail.getByRole("listitem").filter({
        has: admin.getByText(sentPart.data.stock_entry, { exact: true }),
      });
      await issuedLine.waitFor();
      await issuedLine.getByText("Issued from stock. Installation not confirmed.", { exact: true }).waitFor();
      check("real: a posted repair issue is not described as an installed part", activities[0].stock_issue_state === "posted");
      const afterRepair = await readShelf();
      check("real: repair history refresh sends no part issue and stock falls by one unit only",
        extraPosts === 0 && activities.length === 1 && activities[0].stock_entry === sentPart.data.stock_entry
          && (await issuedLine.innerText()).includes("RAM-001 × 1") && afterRepair.quantity === beforeRepair.quantity - 1);
      await approvalSummary.getByText("Remaining approved quantity: 0", { exact: true }).waitFor();
      await detail.locator('[data-test="repair-part-product"]').selectOption(receiptScope.product_id);
      check("real: a consumed approval shows zero remaining and prevents a fresh part issue",
        await detail.getByRole("button", { name: "Use part", exact: true }).isDisabled() && extraPosts === 0);
    } finally {
      admin.off("request", observePosts);
    }

    const trackedProduct = "a0000000-0000-4000-8f00-000000000005";
    const trackedShelf = "a0000000-0000-4000-8003-000000000001";
    const stockSerial = "FIXTURE-BROWSER-REPAIR-B";
    // This is a separate, recorded consent for one serialized part on the same synthetic visit.
    await approvalForm.locator('[data-test="repair-approval-time"]').fill("2025-01-01T11:30:00+01:00");
    await approvalForm.locator('[data-test="repair-approval-channel"]').selectOption("written");
    await approvalForm.locator('[data-test="repair-approval-evidence"]').fill(`FIXTURE-APPROVAL-SCAN-${token}`);
    await approvedAmount.fill("۹۶٫۵۰");
    await approvalForm.locator('[data-test="repair-approval-part-sku-search"]').fill("SMOKE-SERIAL-REPAIR");
    await approvalForm.locator('[data-test="repair-approval-product"]').selectOption(trackedProduct);
    await approvalForm.locator('[data-test="repair-approval-add-part"]').click();
    await approvalForm.locator('[data-test="repair-approval-attest"]').check();
    for (const invalid of ["٩٦٬٥٠", "96,500", "٩٦٫٥٠٠٠٠٠١"]) {
      await approvedAmount.fill(invalid);
      assert(await saveApproval.isDisabled());
    }
    await approvedAmount.fill("۹۶٫۵۰");
    const [trackedApproval, approvalReadback] = await Promise.all([
      fixturePostReply(admin, "record_repair_approval", () => saveApproval.click()),
      admin.waitForResponse(response => {
        const url = new URL(response.url());
        return url.pathname.endsWith(".repair_detail") && url.searchParams.get("repair_id") === ticket.repair_id && response.ok();
      }),
    ]);
    const { message: trackedDetails } = await approvalReadback.json();
    await approvalSummary.getByText(trackedApproval.data.approval_id, { exact: true }).waitFor();
    check("real: repair consent records the exact Arabic keypad approval limit without a new part or invoice write",
      trackedApproval.body.max_gross === "96.50" && trackedDetails.current_approval.max_gross === "96.5"
        && trackedDetails.invoice === null && trackedDetails.activities.length === 1
        && trackedDetails.activities[0].stock_entry === sentPart.data.stock_entry);
    await detail.locator('[data-test="repair-part-sku-search"]').fill("SMOKE-SERIAL-REPAIR");
    await detail.locator('[data-test="repair-part-product"]').selectOption(trackedProduct);
    await detail.locator('[data-test="repair-part-shelf"]').selectOption(trackedShelf);
    const issueTracked = detail.getByRole("button", { name: "Use part", exact: true });
    assert(await issueTracked.isDisabled(), "Approval alone is not enough to issue an unidentified serialized part");
    await detail.locator('[data-test="repair-part-serial"]').fill(stockSerial);
    const lostScan = await fixturePostReply(admin, "issue_repair_part", () => issueTracked.click(), { replaceReplyStatus: 503 });
    assert.equal(lostScan.body.part_serial, stockSerial);
    assert.equal(lostScan.body.product_id, trackedProduct);
    assert.equal(lostScan.body.location_id, trackedShelf);
    await pending.getByText(stockSerial, { exact: true }).waitFor();
    await admin.reload();
    await pending.getByText(stockSerial, { exact: true }).waitFor();
    const replayedScan = await fixturePostReply(admin, "issue_repair_part",
      () => panel.locator('[data-test="repair-part-retry"]').click());
    assert.deepEqual(replayedScan.body, lostScan.body);
    assert.deepEqual(replayedScan.data, lostScan.data);
    const scanConfirmation = panel.locator('[data-test="repair-part-confirmed"]');
    await scanConfirmation.getByText(stockSerial, { exact: true }).waitFor();
    const trackedHistory = detail.getByRole("listitem").filter({
      has: admin.getByText(replayedScan.data.stock_entry, { exact: true }),
    });
    await trackedHistory.getByText(stockSerial, { exact: true }).waitFor();
    await trackedHistory.getByText("Issued from stock. Installation not confirmed.", { exact: true }).waitFor();
    check("real: repair scan survives a temporary server error and reload with the same native stock entry", true);

    const tracePart = identifier => admin.evaluate(async criteria => {
      const query = new URLSearchParams(criteria);
      const response = await fetch("/api/method/smartstock.api.v1.trace_inventory?" + query, { cache: "no-store" });
      if (!response.ok) throw new Error("Fixture part trace failed: " + response.status);
      return (await response.json()).message.movements;
    }, { company_id: receiptScope.company_id, product_id: trackedProduct, kind: "serial", identifier });
    const outbound = rows => rows.filter(row => Number(row.quantity) < 0);
    const issued = outbound(await tracePart(stockSerial));
    // ERPNext may rename the Stock Ledger Entry after the first read. The exact
    // serial's posted voucher, shelf, timestamp and quantity are the movement proof.
    const movementFacts = rows => rows.map(({ movement_id, ...facts }) => facts);
    const assertOriginalIssue = rows => assert.deepEqual(movementFacts(outbound(rows)), movementFacts(issued));
    const other = outbound(await tracePart("FIXTURE-BROWSER-REPAIR-A"));
    assert.equal(issued.length, 1);
    assert.equal(issued[0].voucher_no, replayedScan.data.stock_entry);
    assert.equal(Number(issued[0].quantity), -1);
    assert.equal(other.length, 0);
    check("real: repair stock trace records one outbound movement for only the scanned replacement", true);

    const physical = panel.locator('[data-test="repair-component-check"]');
    const chosenHost = physical.locator('[data-test="repair-component-host-product"]');
    const saveSlots = physical.locator('[data-test="repair-component-save"]');
    const oldSerial = "FIXTURE-PHYSICALLY-OBSERVED-OLD";
    const fillPhysicalCheck = async (partLabel, evidence) => {
      await physical.locator('[data-test="repair-component-host-sku-search"]').fill(hostSku);
      await chosenHost.selectOption(hostProduct);
      await physical.locator('[data-test="repair-component-verify"]').click();
      await physical.locator('[data-test="repair-component-slot"]').fill("MEMORY-2");
      await physical.locator('[data-test="repair-component-part-sku-search"]').fill("SMOKE-SERIAL-REPAIR");
      await physical.locator('[data-test="repair-component-part-product"]').selectOption(trackedProduct);
      await physical.locator('[data-test="repair-component-serial"]').fill(partLabel);
      await physical.locator('[data-test="repair-component-add"]').click();
      await physical.locator('[data-test="repair-component-evidence"]').fill(evidence);
      assert(await saveSlots.isDisabled());
      await physical.locator('[data-test="repair-component-attest"]').check();
    };
    await fillPhysicalCheck(oldSerial, "FIXTURE-BEFORE-INSTALL");
    const beforeSlots = await fixturePostReply(admin, "record_repair_component_check", () => saveSlots.click());
    await physical.locator('[data-test="repair-component-check-confirmed"]')
      .getByText(beforeSlots.data.component_check_id, { exact: true }).waitFor();

    await trackedHistory.locator('[data-test="repair-installation-open"]').click();
    const installation = detail.locator('[data-test="repair-installation-form"]');
    const sendInstall = installation.locator('[data-test="repair-installation-submit"]');
    await installation.locator('[data-test="repair-installation-serial"]').fill(stockSerial);
    await installation.locator('[data-test="repair-installation-evidence"]').fill("FIXTURE-PHYSICAL-CHECK");
    assert(await sendInstall.isDisabled(), "An installation is not presumed from an issue and matching serial");
    await installation.locator('[data-test="repair-installation-attest"]').check();
    const recorded = await fixturePostReply(admin, "record_repair_installation", () => sendInstall.click(), { replaceReplyStatus: 503 });
    const recovery = panel.locator('[data-test="repair-installation-pending"]');
    await recovery.getByText(stockSerial, { exact: true }).waitFor();
    await admin.reload();
    await recovery.getByText(stockSerial, { exact: true }).waitFor();
    const restored = await fixturePostReply(admin, "record_repair_installation", () => recovery.locator('[data-test="repair-installation-retry"]').click());
    assert.deepEqual(restored, recorded);
    const list = detail.locator('[data-test="repair-installations"]');
    await list.getByText("FIXTURE-PHYSICAL-CHECK", { exact: true }).waitFor();
    assert.equal(await list.locator("li").count(), 1);
    assertOriginalIssue(await tracePart(stockSerial));
    assert.equal(outbound(await tracePart("FIXTURE-BROWSER-REPAIR-A")).length, 0);
    check("real: a temporary installation error survives reload without moving either part again", true);

    const preview = list.locator('[data-test="repair-replacement-preview"]');
    const openPreview = preview.locator('[data-test="repair-replacement-preview-open"]');
    const previewResult = preview.locator('[data-test="repair-replacement-preview-result"]');
    await openPreview.click();
    await previewResult.getByText(/No matching before and after checks/).waitFor();
    check("real: an installation without a later observation has no eligible replacement evidence", true);
    await preview.locator('[data-test="repair-replacement-preview-close"]').click();

    await physical.locator('[data-test="repair-component-host-sku-search"]').fill("SMOKE-SERIAL-REPAIR");
    await chosenHost.selectOption(trackedProduct);
    await physical.locator('[data-test="repair-component-verify"]').click();
    await physical.locator('[data-test="repair-component-host-rejected"]').waitFor();
    await fillPhysicalCheck(stockSerial, "FIXTURE-SLOTS-CHECKED");
    let componentWrites = 0;
    let savedSlots;
    const countComponentWrites = request => { if (isFixturePost(request, "record_repair_component_check")) componentWrites++; };
    admin.on("request", countComponentWrites);
    try {
      savedSlots = await fixturePostReply(admin, "record_repair_component_check",
        () => saveSlots.click(), { replaceReplyStatus: 503 });
      const waitingSlots = physical.locator('[data-test="repair-component-check-pending"]');
      await waitingSlots.getByText(serial, { exact: true }).waitFor();
      await admin.reload();
      await waitingSlots.getByText(serial, { exact: true }).waitFor();
      assert.equal(componentWrites, 1);
      const replaySlots = await fixturePostReply(admin, "record_repair_component_check",
        () => waitingSlots.locator('[data-test="repair-component-check-retry"]').click());
      assert.deepEqual(savedSlots, replaySlots);
      await physical.locator('[data-test="repair-component-check-confirmed"]')
        .getByText(savedSlots.data.component_check_id, { exact: true }).waitFor();
      check("real: a temporary repair component check error recovers the same observation after reload",
        componentWrites === 2);
    } finally { admin.off("request", countComponentWrites); }

    // Recovering a pending check restores its confirmation, not the selected repair.
    const targetRow = panel.locator('[data-test="repair-row"]').filter({
      has: admin.getByText(serial, { exact: true }),
    });
    const [reopened] = await Promise.all([
      admin.waitForResponse(response => {
        const url = new URL(response.url());
        return response.ok() && url.pathname.endsWith(".repair_detail")
          && url.searchParams.get("repair_id") === ticket.repair_id;
      }),
      targetRow.getByRole("button").click(),
    ]);
    assert.equal((await reopened.json()).message.repair_id, ticket.repair_id);

    const [previewResponse] = await Promise.all([
      admin.waitForResponse(response => {
        const url = new URL(response.url());
        return response.ok() && response.request().method() === "GET"
          && url.pathname.endsWith(".repair_replacement_candidates")
          && url.searchParams.get("repair_id") === ticket.repair_id
          && url.searchParams.get("installation_id") === restored.data.installation_id;
      }),
      openPreview.click(),
    ]);
    const { message: proof } = await previewResponse.json();
    assert.deepEqual(proof.candidates, [{
      slot: "MEMORY-2", observed_before_serial: oldSerial, installed_serial: stockSerial,
      before_check_id: beforeSlots.data.component_check_id, after_check_id: savedSlots.data.component_check_id,
    }]);
    await previewResult.getByText(oldSerial, { exact: true }).waitFor();
    const shownProof = await previewResult.innerText();
    assert.ok(shownProof.includes("Observed serial before installation"));
    assert.ok(shownProof.includes(beforeSlots.data.component_check_id) && shownProof.includes(savedSlots.data.component_check_id));
    assert.ok(!shownProof.includes("Removed serial"));
    assert.equal(await detail.locator('[data-test="repair-replacement-row"]').count(), 0);
    assertOriginalIssue(await tracePart(stockSerial));
    check("real: repair preview shows the exact paired observations without saving a replacement or moving stock", true);

    await previewResult.locator('[data-test="repair-replacement-select"]').click();
    const replacementForm = preview.locator('[data-test="repair-replacement-form"]');
    const saveReplacement = replacementForm.locator('[data-test="repair-replacement-save"]');
    const rescan = replacementForm.locator('[data-test="repair-replacement-rescan"]');
    await replacementForm.locator('[data-test="repair-replacement-evidence"]').fill("FIXTURE-REPLACEMENT-ATTESTED");
    await rescan.fill(oldSerial);
    assert(await saveReplacement.isDisabled(), "Correct serial alone does not attest physical replacement");
    await replacementForm.locator('[data-test="repair-replacement-attest"]').check();
    await rescan.fill("WRONG-SCANNED-LABEL");
    assert(await saveReplacement.isDisabled(), "A different scanned serial cannot be submitted");
    await rescan.fill(oldSerial);
    const attestReplacement = replacementForm.locator('[data-test="repair-replacement-attest"]');
    assert(!(await attestReplacement.isChecked()), "Rescanning cannot reuse the earlier attestation");
    assert(await saveReplacement.isDisabled(), "Restoring the original serial requires fresh attestation");
    await attestReplacement.check();
    await replacementForm.locator('[data-test="repair-replacement-evidence"]').fill("FIXTURE-REPLACEMENT-UPDATED");
    assert(!(await attestReplacement.isChecked()), "Changing the evidence reference clears attestation");
    assert(await saveReplacement.isDisabled(), "The updated reference requires fresh attestation");
    await attestReplacement.check();
    check("real: changed repair serial or evidence requires fresh physical attestation", true);
    let replacementPosts = 0;
    const observeReplacement = request => {
      if (isFixturePost(request, "record_repair_replacement")) replacementPosts++;
    };
    admin.on("request", observeReplacement);
    try {
      await admin.evaluate(() => {
        const set = Storage.prototype.setItem;
        window.restoreReplacementStorage = () => { Storage.prototype.setItem = set; };
        Storage.prototype.setItem = function (key, value) {
          if (key.startsWith("smartstock:pending-repair-replacement:")) {
            throw new DOMException("Fixture storage full", "QuotaExceededError");
          }
          return set.call(this, key, value);
        };
      });
      try {
        await saveReplacement.click();
        await panel.getByRole("alert").filter({ hasText: "Cannot store the retry reference in this tab" }).waitFor();
        assert.equal(replacementPosts, 0);
        assert.equal(await rescan.inputValue(), oldSerial);
        assert.equal(await panel.locator('[data-test="repair-replacement-pending"]').count(), 0);
        check("real: blocked tab storage preserves the replacement draft without sending any write", true);
      } finally { await admin.evaluate(() => window.restoreReplacementStorage()); }

      const savedReplacement = await fixturePostReply(admin, "record_repair_replacement", () => saveReplacement.click(), { loseReply: true });
      assert.equal(savedReplacement.body.removed_serial, oldSerial);
      assert.equal(savedReplacement.body.evidence_reference, "FIXTURE-REPLACEMENT-UPDATED");
      assert.equal(savedReplacement.body.before_check_id, beforeSlots.data.component_check_id);
      assert.equal(savedReplacement.body.after_check_id, savedSlots.data.component_check_id);
      assert.equal(savedReplacement.body.physical_replacement_confirmed, true);
      const replacementPending = panel.locator('[data-test="repair-replacement-pending"]');
      await replacementPending.getByText(oldSerial, { exact: true }).waitFor();
      await admin.reload();
      await replacementPending.getByText(oldSerial, { exact: true }).waitFor();
      assert.equal(replacementPosts, 1, "Reload must not automatically resend the recorded operation");
      await admin.route(url => url.pathname.endsWith(".record_repair_replacement"), async route => {
        const response = await route.fetch();
        const body = await response.json();
        body.message.installation_id = "a0000000-0000-4000-8000-000000000009";
        await route.fulfill({ response, json: body });
      }, { times: 1 });
      const mismatched = await fixturePostReply(admin, "record_repair_replacement",
        () => replacementPending.locator('[data-test="repair-replacement-retry"]').click());
      await panel.getByRole("alert").filter({ hasText: "The service is unavailable. Try again in a moment." }).waitFor();
      check("real: a mismatched replacement confirmation keeps the same safe retry pending",
        replacementPosts === 2 && mismatched.body.operation_reference === savedReplacement.body.operation_reference
          && await replacementPending.count() === 1
          && await panel.locator('[data-test="repair-replacement-confirmed"]').count() === 0);
      const replay = await fixturePostReply(admin, "record_repair_replacement",
        () => replacementPending.locator('[data-test="repair-replacement-retry"]').click(), { failNextRead: "repair_detail" });
      assert.deepEqual(replay, savedReplacement);
      await panel.locator('[data-test="repair-replacement-confirmed"]')
        .getByText(savedReplacement.data.replacement_id, { exact: true }).waitFor();
      await panel.locator('[data-test="repair-history-stale"]').waitFor();
      assert.equal(await replacementPending.count(), 0);
      const postsBeforeHistoryRefresh = replacementPosts;
      assert.equal(postsBeforeHistoryRefresh, 3);
      await panel.locator('[data-test="repair-history-retry"]').click();
      const replacementRow = detail.locator('[data-test="repair-replacement-row"]');
      await replacementRow.getByText(oldSerial, { exact: true }).waitFor();
      assert.equal(await replacementRow.count(), 1);
      assert.equal(await preview.count(), 0, "Once recorded, the installation is no longer eligible");
      assert.equal(replacementPosts, 3);
      assertOriginalIssue(await tracePart(stockSerial));
      check("real: physical replacement requires the matching rescan and retries as one record without moving stock", true);
      check("real: refreshing the acknowledged replacement history after a failed read does not resend the write", replacementPosts === postsBeforeHistoryRefresh);
    } finally { admin.off("request", observeReplacement); }

    const beforeLabor = await readShelf();
    const laborMinutes = detail.locator('[data-test="repair-labor-minutes"]');
    const saveLabor = detail.getByRole("button", { name: "Record labor", exact: true });
    const laborRate = detail.locator('[data-test="repair-labor-rate"]');
    await laborRate.fill("٦٢٫٥٠");
    for (const invalid of ["٣٠٫٥", "٠", "١٠٠٨١"]) {
      await laborMinutes.fill(invalid);
      assert(await saveLabor.isDisabled());
    }
    await laborMinutes.fill("٣٠");
    for (const invalid of ["٦٢٫٥٠٥", "٦٢٬٥٠", "٠"]) {
      await laborRate.fill(invalid);
      assert(await saveLabor.isDisabled());
    }
    await laborRate.fill("٦٢٫٥٠");
    const sentLabor = await fixturePostReply(admin, "record_repair_labor", () => saveLabor.click(), { replaceReplyStatus: 503 });
    const laborPending = panel.locator('[data-test="repair-labor-pending"]');
    await laborPending.waitFor();
    const replayedLabor = await fixturePostReply(admin, "record_repair_labor",
      () => laborPending.locator('[data-test="repair-labor-retry"]').click());
    await panel.locator('[data-test="repair-labor-confirmed"]').getByText(sentLabor.data.activity_id, { exact: true }).waitFor();
    const recordedLabor = detail.getByRole("listitem").filter({ hasText: /Labor minutes 30/ });
    await recordedLabor.waitFor();
    await detail.getByText(/Labor cost 31\.25 EUR/).waitFor();
    const afterLabor = await readShelf();
    check("real: a temporary labor error recovers one exact Arabic-keypad activity without an extra charge or stock movement",
      sentLabor.body.minutes === 30 && sentLabor.body.hourly_cost === "62.50"
        && replayedLabor.data.activity_id === sentLabor.data.activity_id
        && await recordedLabor.count() === 1 && beforeLabor.quantity === afterLabor.quantity);
    assert.deepEqual(replayedLabor.body, sentLabor.body);
    check("real: Arabic keypad hourly cost preserves cents and yields exactly 31.25 for 30 minutes",
      sentLabor.body.hourly_cost === "62.50" && (await recordedLabor.innerText()).includes("62.5"));

    await detail.getByLabel("Diagnosis and work performed", { exact: true }).fill("Completed the synthetic inspection.");
    await detail.getByRole("button", { name: "Mark ready for pickup", exact: true }).click();
    await detail.locator('[data-test="repair-service-fee"]').fill("٨٠٫٢٥");
    const issueInvoice = detail.getByRole("button", { name: "Issue invoice", exact: true });
    const invoicePending = panel.locator('[data-test="repair-invoice-pending"]');
    let invoiceWrites = 0;
    const observeInvoice = request => { if (isFixturePost(request, "issue_repair_invoice")) invoiceWrites++; };
    admin.on("request", observeInvoice);
    try {
      const issued = await fixturePostReply(admin, "issue_repair_invoice", () => issueInvoice.click(), { replaceReplyStatus: 503 });
      assert.equal(issued.body.repair_id, ticket.repair_id);
      assert.equal(issued.body.fee, "80.25");
      assert.equal(Number(issued.data.net_total), 80.25);
      assert.equal(issued.data.lines.length, 1);
      assert.equal(issued.data.lines[0].item_code, "SS-BROWSER-REPAIR-SERVICE");
      await invoicePending.getByText(ticket.repair_id, { exact: true }).waitFor();
      assert(await issueInvoice.isDisabled());
      const readOpaqueInvoiceVisit = () => admin.evaluate(() =>
        Object.keys(sessionStorage).filter(key => key.startsWith("smartstock:pending-repair-invoice:"))
          .map(key => sessionStorage.getItem(key)));
      assert.deepEqual(await readOpaqueInvoiceVisit(), [ticket.repair_id]);
      await admin.reload();
      await invoicePending.getByText(ticket.repair_id, { exact: true }).waitFor();
      const [invoiceRead] = await Promise.all([
        admin.waitForResponse(response => {
          const url = new URL(response.url());
          return response.request().method() === "GET" && response.ok() && url.pathname.endsWith(".repair_detail")
            && url.searchParams.get("repair_id") === ticket.repair_id && url.searchParams.get("company_id") === intake.company_id;
        }),
        invoicePending.locator('[data-test="repair-invoice-check"]').click(),
      ]);
      const { message: checkedInvoice } = await invoiceRead.json();
      await panel.locator('[data-test="repair-invoice-confirmed"]').getByText(issued.data.invoice, { exact: true }).waitFor();
      await invoicePending.waitFor({ state: "detached" });
      check("real: a temporary repair invoice error survives reload with only its visit reference and one exact read",
        checkedInvoice.repair_id === ticket.repair_id && checkedInvoice.invoice === issued.data.invoice
          && invoiceWrites === 1 && (await readOpaqueInvoiceVisit()).length === 0 && (await readShelf()).quantity === afterLabor.quantity);
    } finally { admin.off("request", observeInvoice); }

    await admin.click('[data-test="nav-catalog"]');
    await admin.click('[data-test="catalog-tab-trace"]');
    const catalogTrace = admin.locator('[data-test="inventory-trace"]');
    await catalogTrace.locator('[data-test="trace-sku-search"]').fill(hostSku);
    await catalogTrace.locator('[data-test="trace-product"]').selectOption(hostProduct);
    await catalogTrace.locator('[data-test="trace-identifier"]').fill(serial);
    await catalogTrace.getByRole("button", { name: "Find movements", exact: true }).click();
    const lastCheck = catalogTrace.locator('[data-test="trace-component-check"]');
    await lastCheck.getByText(stockSerial, { exact: true }).waitFor();
    assert.equal(await lastCheck.locator('[data-test="trace-observed-slot"]').count(), 1);
    assert.equal(await lastCheck.locator('[data-test="trace-observed-slot"]').innerText(), "MEMORY-2");
    assert.match(await lastCheck.innerText(), /Other slots are unknown, not empty/);
    const original = catalogTrace.locator('[data-test="trace-original-assembly"]');
    assert.ok((await original.innerText()).includes(hostBuild.data.stock_entry));
    assert.ok(!(await original.innerText()).includes(stockSerial));
    assertOriginalIssue(await tracePart(stockSerial));
    assert.equal(outbound(await tracePart("FIXTURE-BROWSER-REPAIR-A")).length, 0);
    check("real: Catalog distinguishes observed slots from original assembly and checking parts does not move stock", true);
  } catch (error) {
    const details = [error.stderr, error.stdout].map(value => value?.toString().trim()).filter(Boolean).join("\n");
    console.log("real repair part replay failed:", (details ? details.split("\n").slice(-6).join(" ") : String(error)).slice(0, 500));
    check("real: repair part replay after lost reply and failed history refresh", false);
  } finally {
    await ctx.close();
  }
}

// Direct receiving must bind captured serials to the final assigned shelf.
{
  const receiver = await context.newPage();
  const tracked = "a0000000-0000-4000-8f00-000000000005";
  const initialShelf = "a0000000-0000-4000-8003-000000000001";
  const nextShelf = "a0000000-0000-4000-8003-000000000002";
  let posts = 0;
  receiver.on("request", request => {
    if (request.method() === "POST" && new URL(request.url()).pathname.endsWith(".post_receipt")) posts++;
  });
  try {
    await receiver.goto(`${BASE}/smartstock/#/${receiptScope.company_id}/receiving`);
    await receiver.locator('[data-test="receiving-sku-search"]').fill("SMOKE-SERIAL-REPAIR");
    const picker = receiver.locator('[data-test="product"]');
    await picker.locator(`option[value="${tracked}"]`).waitFor({ state: "attached" });
    await picker.selectOption(tracked);
    await receiver.locator(`input[name="shelf"][value="${initialShelf}"]`).check();
    await receiver.locator('[data-test="quantity"]').fill("1");
    const serials = receiver.locator('[data-test="receipt-serials"]');
    await serials.fill("FIXTURE-DIRECT-SHELF-RECHECK");
    await receiver.locator(`input[name="shelf"][value="${nextShelf}"]`).check();
    await receiver.locator('[data-test="review"]').click();
    check("real: a new direct-receipt shelf requires fresh serial capture without sending stock",
      await serials.inputValue() === "" && await receiver.locator('[data-test="quantity"]').inputValue() === "1" &&
      await receiver.locator('[data-test="confirm"]').count() === 0 && posts === 0);
  } finally {
    await receiver.close();
  }
}

// Exercise the existing real shared-receiving path with a serialized fixture SKU.
{
  const deliveryRead = url => url.pathname.endsWith(".delivery_lines");
  const deliveryChange = url => url.pathname.endsWith(".change_delivery_line");
  const scopedReads = [];
  let recoveryWrites = 0;
  let recoveryPassed = false;
  let draftRecoveryPassed = false;
  const draftProof = "real: an acknowledged shared receiving draft survives a failed refresh and retry does not resend or move stock";
  const proof = "real: shared receiving retries the same initial ERPNext read before editing without writing a line";
  const captureRecovery = request => {
    const url = new URL(request.url());
    if (request.method() === "GET" && deliveryRead(url)) scopedReads.push(url.search);
    if (request.method() === "POST" && deliveryChange(url)) recoveryWrites++;
  };
  try {
    assert.match(SITE, /^fixture-[a-z0-9-]+-a\.smartstock\.localhost$/);
    const sku = "a0000000-0000-4000-8f00-000000000005";
    const startShelf = "a0000000-0000-4000-8003-000000000001";
    await page.goto(`${BASE}/smartstock/#/${receiptScope.company_id}/receiving`);
    await page.reload();
    const shared = page.locator(".delivery");
    const summary = shared.locator("summary");
    await summary.waitFor();
    if ((await shared.getAttribute("open")) === null) await summary.click();
    const shelf = shared.locator('[data-test="delivery-shelf"]');
    await shelf.selectOption(startShelf);
    page.on("request", captureRecovery);
    await page.route(deliveryRead, route => route.fulfill({ status: 503, json: {} }), { times: 1 });
    const [unavailable] = await Promise.all([
      page.waitForResponse(response => response.status() === 503 && deliveryRead(new URL(response.url()))),
      shared.locator("button").first().click(),
    ]);
    const retry = shared.locator('[data-test="delivery-read-retry"]');
    await retry.waitFor();
    assert.equal(await shared.locator('[data-test="delivery-product"]').count(), 0);
    assert.equal(await shared.locator('[data-test="delivery-confirm-mine"]').count(), 0);
    await page.route(deliveryRead, async route => {
      const real = await route.fetch();
      assert.ok(real.ok());
      const payload = await real.json();
      await route.fulfill({ response: real, json: { ...payload, message: { ...payload.message, lines: null } } });
    }, { times: 1 });
    await Promise.all([
      page.waitForResponse(response => response.ok() && deliveryRead(new URL(response.url()))),
      retry.click(),
    ]);
    await retry.waitFor();
    assert.equal(await shared.locator('[data-test="delivery-product"]').count(), 0);
    assert.equal(await shared.locator('[data-test="delivery-confirm-mine"]').count(), 0);
    check("real: an incomplete shared receiving reply keeps the editor closed without a write", recoveryWrites === 0);
    const [opened] = await Promise.all([
      page.waitForResponse(response => response.ok() && deliveryRead(new URL(response.url()))),
      retry.click(),
    ]);
    const url = new URL(opened.url());
    await shared.locator('[data-test="delivery-product"]').waitFor();
    assert.equal(await retry.count(), 0);
    assert.equal(url.searchParams.get("company_id"), receiptScope.company_id);
    assert.equal(url.searchParams.get("warehouse"), "a0000000-0000-4000-8001-000000000001");
    assert.match(url.searchParams.get("delivery") ?? "", /^[0-9a-f-]{36}$/);
    assert.equal(url.search, new URL(unavailable.url()).search);
    assert.deepEqual(scopedReads, [url.search, url.search, url.search]);
    assert.equal(recoveryWrites, 0);
    page.off("request", captureRecovery);
    recoveryPassed = true;
    check(proof, true);
    const nextShelf = await shelf.locator("option").filter({ hasText: / · B-03$/ }).getAttribute("value");
    assert.ok(nextShelf && nextShelf !== startShelf);
    const product = shared.locator('[data-test="delivery-product"]');
    const serials = shared.locator('[data-test="delivery-serials"]');
    const save = shared.locator('[data-test="delivery-save"]');
    const fixtureSerial = () => "SHARED-" + randomUUID();
    const readStock = () => page.evaluate(async ({ company_id, product_id, shelves }) => {
      const totals = await Promise.all(shelves.map(async location_id => {
        const params = new URLSearchParams({ company_id, product_id, location_id, page_size: "20" });
        const response = await fetch("/api/method/smartstock.api.v1.list_movements?" + params, { cache: "no-store" });
        if (!response.ok) throw new Error("Fixture tracking ledger read failed: " + response.status);
        const { message } = await response.json();
        return { total: message.total, ids: message.movements.map(row => row.movement_id) };
      }));
      return totals;
    }, { company_id: receiptScope.company_id, product_id: sku, shelves: [startShelf, nextShelf] });
    const before = await readStock();
    await product.selectOption(sku);
    await serials.fill(fixtureSerial());
    assert(await save.isEnabled());
    await product.selectOption(receiptScope.product_id);
    await product.selectOption(sku);
    assert.equal(await serials.inputValue(), "");
    assert(await save.isDisabled());
    await serials.fill(fixtureSerial());
    await shelf.selectOption(nextShelf);
    assert.equal(await serials.inputValue(), "");
    assert(await save.isDisabled());
    const observedSerial = fixtureSerial();
    const localizedQuantity = shared.locator('[data-test="delivery-quantity"]');
    await localizedQuantity.fill("١٫٥");
    await serials.fill(observedSerial);
    assert(await save.isDisabled(), "A shared-receiving quantity must be a positive whole number.");
    await localizedQuantity.fill("١");
    assert(await save.isEnabled());
    let sentDrafts = 0;
    let interruptedRead = false;
    const postSaveReads = [];
    const countAfterWrite = request => {
      const requested = new URL(request.url());
      if (request.method() === "POST" && deliveryChange(requested)) sentDrafts++;
      if (sentDrafts && request.method() === "GET" && deliveryRead(requested)) postSaveReads.push(requested.search);
    };
    const interruptRead = route => {
      if (route.request().method() === "GET" && sentDrafts === 1 && !interruptedRead) {
        interruptedRead = true;
        return route.fulfill({ status: 503, json: {} });
      }
      return route.continue();
    };
    page.on("request", countAfterWrite);
    await page.route(deliveryRead, interruptRead);
    let saved;
    try {
      saved = await fixturePostReply(page, "change_delivery_line", () => save.click());
      const acknowledged = shared.locator('[data-test="delivery-saved-readback"]');
      await acknowledged.getByText("The line change was saved.", { exact: false }).waitFor();
      assert(await product.isDisabled());
      assert(await save.isDisabled());
      assert(await shared.locator('[data-test="delivery-confirm-mine"]').isDisabled());
      await page.route(deliveryRead, async route => {
        const reply = await route.fetch();
        assert.ok(reply.ok());
        const payload = await reply.json();
        assert.equal(payload.message.lines.length, 1);
        payload.message.lines[0].request.quantity = "";
        await route.fulfill({ response: reply, json: payload });
      }, { times: 1 });
      await Promise.all([
        page.waitForResponse(response => response.ok() && deliveryRead(new URL(response.url()))),
        acknowledged.locator('[data-test="delivery-saved-read-retry"]').click(),
      ]);
      await acknowledged.waitFor();
      check("real: an incomplete saved receiving readback cannot reopen the editor or repeat the draft write",
        await product.count() === 0 && await shared.locator("article").count() === 0 && sentDrafts === 1);
      await page.route(deliveryRead, async route => {
        const reply = await route.fetch();
        assert.ok(reply.ok());
        const payload = await reply.json();
        assert.equal(payload.message.lines.length, 1);
        payload.message.lines = [];
        await route.fulfill({ response: reply, json: payload });
      }, { times: 1 });
      await Promise.all([
        page.waitForResponse(response => response.ok() && deliveryRead(new URL(response.url()))),
        acknowledged.locator('[data-test="delivery-saved-read-retry"]').click(),
      ]);
      await acknowledged.waitFor();
      check("real: an older empty delivery read does not clear the acknowledged draft protection",
        await product.count() === 0 && await shared.locator("article").count() === 0 && sentDrafts === 1);
      const [refreshed] = await Promise.all([
        page.waitForResponse(response => response.ok() && deliveryRead(new URL(response.url()))),
        acknowledged.locator('[data-test="delivery-saved-read-retry"]').click(),
      ]);
      assert.equal(new URL(refreshed.url()).search, url.search);
      await shared.locator("article").getByText(/SMOKE-SERIAL-REPAIR/).waitFor();
      assert.equal(await shared.locator("article").count(), 1);
      assert.equal(await acknowledged.count(), 0);
      assert(await product.isEnabled());
      assert.equal(sentDrafts, 1);
      assert.deepEqual(postSaveReads, [url.search, url.search, url.search, url.search]);
      assert(interruptedRead);
    } finally {
      page.off("request", countAfterWrite);
      await page.unroute(deliveryRead, interruptRead);
    }
    assert.equal(saved.body.action, "add");
    assert.equal(saved.body.delivery, url.searchParams.get("delivery"));
    assert.equal(saved.data.request.location_id, nextShelf);
    assert.equal(saved.data.request.product_id, sku);
    assert.deepEqual(saved.data.request.serial_numbers, [observedSerial]);
    assert.equal(saved.data.result, null);
    await shared.locator("article").getByText(/SMOKE-SERIAL-REPAIR/).waitFor();
    assert.deepEqual(await readStock(), before, "A shared receiving draft cannot post inventory");
    check("real: Arabic digits in shared receiving produce a canonical draft quantity without posting stock",
      saved.body.request.quantity === "1" && Number(saved.data.request.quantity) === 1);
    draftRecoveryPassed = true;
    check(draftProof, true);
    check("real: changing shared receiving SKU or shelf requires a fresh serial and saves only a draft", true);

    // Model another operator's newer revision using a genuine fixture read.
    // Do not submit a second line or change the fixture's stock.
    const edit = shared.locator("article").getByRole("button", { name: "Edit", exact: true });
    await edit.click();
    await localizedQuantity.fill("2");
    await serials.fill([observedSerial, fixtureSerial()].join("\n"));
    assert(await save.isEnabled());
    const newerRead = url => deliveryRead(url) && url.search === new URL(opened.url()).search;
    let staleWrites = 0;
    const countStaleWrite = request => { if (isFixturePost(request, "change_delivery_line")) staleWrites++; };
    const reflectNewerRevision = async route => {
      const reply = await route.fetch();
      assert.ok(reply.ok());
      const payload = await reply.json();
      assert.equal(payload.message.lines.length, 1);
      payload.message.lines[0].revision++;
      await route.fulfill({ response: reply, json: payload });
    };
    await page.bringToFront();
    page.on("request", countStaleWrite);
    await page.route(newerRead, reflectNewerRevision);
    try {
      await shared.locator('[data-test="delivery-stale-edit"]').waitFor();
      assert(await save.isDisabled());
      assert(await edit.isDisabled());
      check("real: a newer receiving line revision blocks the earlier unsent edit",
        await localizedQuantity.inputValue() === "2" && staleWrites === 0);
      await shared.locator('[data-test="delivery-cancel-edit"]').click();
    } finally {
      page.off("request", countStaleWrite);
      await page.unroute(newerRead, reflectNewerRevision);
    }
  } catch (error) {
    console.log("real shared receiving tracking failed:", String(error).slice(0, 450));
    if (!recoveryPassed) check(proof, false);
    if (!draftRecoveryPassed) check(draftProof, false);
    check("real: changing shared receiving SKU or shelf requires a fresh serial and saves only a draft", false);
  } finally {
    page.off("request", captureRecovery);
  }
}

function setCompanyBFixtureMembership(enabled) {
  // Bench execute parses arguments as Python values. These fixed string arrays work in both formats.
  const args = enabled ? '["grant"]' : '["revoke"]';
  execSync(`../runtime/compose exec -T backend bench --site ${SITE} execute smartstock.fixtures.set_browser_diagnosis_membership --args '${args}'`, {
    stdio: "pipe", timeout: 60000,
  });
}

// Company B is configured for diagnosis only when the disposable site is seeded.
{
  const ctx = await smokeContext({ ignoreHTTPSErrors: true, locale: "en-US", viewport: { width: 900, height: 1100 } });
  const admin = await ctx.newPage();
  let granted = false;
  try {
    assert.match(SITE, /^fixture-[a-z0-9-]+-a\.smartstock\.localhost$/, "Diagnosis mode requires a disposable fixture site");
    setCompanyBFixtureMembership(true);
    granted = true;
    const companyB = "a0000000-0000-4000-8000-000000000002";
    await admin.goto(`${BASE}/smartstock/#/${companyB}/quotes`);
    await admin.fill('[data-test="usr"]', "administrator@smartstock.example.com");
    await admin.fill('[data-test="pwd"]', PASSWORD);
    await admin.click('[data-test="signin-submit"]');
    await admin.click('[data-test="nav-quotes"]');
    const token = randomUUID().slice(0, 8);
    const buyer = `Fixture diagnosis buyer ${token}`;
    await admin.fill('[data-test="quote-customer-name"]', buyer);
    await admin.fill('[data-test="quote-customer-address"]', "Fixture address, Berlin");
    await admin.fill('[data-test="quote-customer-country"]', "DE");
    const customer = await fixturePostReply(admin, "create_sales_customer", () => admin.click('[data-test="quote-customer-save"]'));
    assert.equal(customer.body.company_id, companyB);

    await admin.click('[data-test="nav-repairs"]');
    const panel = admin.locator('[data-test="repairs"]');
    await panel.locator('[data-test="repair-diagnosis-only"]').waitFor();
    await panel.getByRole("combobox").first().selectOption({ label: buyer });
    await panel.getByLabel("Device and model", { exact: true }).fill("Fixture diagnostic device");
    await panel.getByLabel("Serial number", { exact: true }).fill(`DIAG-ONLY-${token}`);
    await panel.getByLabel("Condition on arrival", { exact: true }).fill("Fixture symptom");
    const ticket = await fixturePostReply(admin, "receive_repair", () => panel.locator('[data-test="repair-intake-submit"]').click());
    assert.equal(ticket.body.company_id, companyB);
    const detail = panel.locator('[data-test="repair-detail"]');
    await detail.getByRole("button", { name: "Start repair", exact: true }).click();
    await detail.getByLabel("Diagnosis and work performed", { exact: true }).fill("Checked fixture device; no parts replaced.");
    check("real: diagnosis-only company allows intake and diagnosis, hiding the repair part form",
      (await detail.locator('[data-test="repair-part-product"]').count()) === 0);
    await detail.getByRole("button", { name: "Mark ready for pickup", exact: true }).click();
    const handBack = detail.getByRole("button", { name: "Hand device back", exact: true });
    await handBack.waitFor();
    const [returned] = await Promise.all([
      admin.waitForResponse(response => {
        const url = new URL(response.url());
        return url.pathname.endsWith(".repair_detail") && url.searchParams.get("repair_id") === ticket.data.repair_id && response.ok();
      }),
      handBack.click(),
    ]);
    const { message: record } = await returned.json();
    await detail.getByText(/Returned · Fixture symptom/).waitFor();
    check("real: diagnosis-only handover keeps custody history without a new part or invoice",
      record.status === "returned" && record.activities.length === 0 && record.invoice === null
        && (await detail.getByRole("button", { name: "Issue invoice", exact: true }).count()) === 0);
  } catch (error) {
    console.log("real diagnosis-only repair failed:", String(error).slice(0, 350));
    check("real: diagnosis-only repair custody", false);
  } finally {
    try { await ctx.close(); } finally { if (granted) setCompanyBFixtureMembership(false); }
  }
}

// Exercise the serialized shipping gate without changing Company A's ungated build flow.
{
  const ctx = await smokeContext({ ignoreHTTPSErrors: true, locale: "en-US", viewport: { width: 900, height: 1100 } });
  const admin = await ctx.newPage();
  const company = "a0000000-0000-4000-8000-000000000002";
  const product = "a0000000-0000-4000-8f00-000000000004";
  const ref = "SMOKE-TRACKED-1";
  const serial = "FIXTURE-TRACKED-BUILD-001";
  let granted = false;
  try {
    assert.match(SITE, /^fixture-[a-z0-9-]+-a\.smartstock\.localhost$/, "Tracked build requires a disposable fixture site");
    execSync(`../runtime/compose exec -T backend bench --site ${SITE} execute smartstock.fixtures.seed_browser_assembly --args '["tracked"]'`, {
      stdio: "pipe", timeout: 60000,
    });
    setCompanyBFixtureMembership(true);
    granted = true;
    await admin.goto(`${BASE}/smartstock/#/${company}/orders`);
    await admin.fill('[data-test="usr"]', process.env.SMOKE_ADMIN ?? "administrator@smartstock.example.com");
    await admin.fill('[data-test="pwd"]', PASSWORD);
    await admin.click('[data-test="signin-submit"]');
    await admin.click('[data-test="nav-orders"]');
    await admin.click('[data-test="tab-sellerFiles"]');
    await admin.fill('[data-test="import-seller"]', "Tracked Assembly Fixture");
    await admin.fill('[data-test="import-marketplace"]', "DE");
    const header = "order-id\torder-item-id\tpurchase-date\tsku\tquantity-purchased";
    await admin.fill('[data-test="import-file"]', `${header}\n${ref}\ti1\t2026-12-01\tSMOKE-TRACKED-DEVICE\t1`);
    const imported = await fixturePostReply(admin, "import_orders", () => admin.click('[data-test="import-run"]'));
    assert.equal(imported.body.company_id, company);
    assert.equal(imported.data.orders_new, 1);
    await admin.click('[data-test="tab-ordersTitle"]');
    const order = admin.locator('[data-test="order"]').filter({ has: admin.getByText(ref, { exact: true }) });
    const act = (method, name, options) => fixturePostReply(admin, method, () => order.locator(`[data-test="${name}"]`).click(), options);
    await order.locator('[data-test="order-more"]').click();
    const started = (await act("assemble_order", "order-assemble")).data;
    assert.equal(started.status, "assembling");
    assert.ok(started.work_order);
    await act("pick_build", "build-pick");
    const ready = order.locator('[data-test="build-complete"]:enabled');
    await ready.waitFor();
    const preparationCalls = [];
    const observePreparation = request => {
      const action = new URL(request.url()).pathname.split(".").pop();
      if (["build_completion_options", "list_orders", "complete_build"].includes(action)) {
        preparationCalls.push([request.method(), action]);
      }
    };
    admin.on("request", observePreparation);
    try {
      await ready.click();
      await order.locator('[data-test="build-serial-value"]').fill(serial);
    } finally { admin.off("request", observePreparation); }
    check("real: opening the native serial scanner only reads the tracking mode",
      JSON.stringify(preparationCalls) === JSON.stringify([["GET", "build_completion_options"]]));
    let completionWrites = 0;
    const countCompletion = request => { if (isFixturePost(request, "complete_build")) completionWrites++; };
    admin.on("request", countCompletion);
    let replay;
    try {
      const lost = await act("complete_build", "build-serial-confirm", { replaceReplyStatus: 503 });
      const pending = admin.locator('[data-test="build-serial-pending"]');
      await pending.waitFor();
      await admin.reload();
      await pending.getByText(serial, { exact: true }).waitFor();
      assert.equal(completionWrites, 1);
      replay = await fixturePostReply(admin, "complete_build", () => admin.locator('[data-test="build-serial-retry"]').click());
      await order.locator('[data-status="picked"]').waitFor();
      assert.deepEqual(replay.body, lost.body);
      assert.equal(replay.data.device_serial, serial);
      assert.equal(replay.data.stock_entry, lost.data.stock_entry);
      check("real: a temporary tracked completion error recovers the original serial and native entry after reload",
        completionWrites === 2);
    } finally { admin.off("request", countCompletion); }

    const inspect = order.locator('[data-test="assembly-inspection-status"]');
    const hold = order.locator('[data-test="assembly-dispatch-block"]');
    const dispatch = () => act("dispatch_order", "order-dispatch");
    const denied = async () => {
      await assert.rejects(dispatch, { status: 409, code: "assembly_dispatch_inspection" });
      await hold.waitFor();
      assert.equal(await hold.innerText(), "Save a complete passing inspection before shipping this build.");
      assert.equal(await order.locator('[data-test="order-status"]').getAttribute("data-status"), "picked");
    };
    const trace = async () => {
      const query = new URLSearchParams({ company_id: company, product_id: product, kind: "serial", identifier: serial });
      const { status, message } = await admin.evaluate(async search => {
        const reply = await fetch(`/api/method/smartstock.api.v1.trace_inventory?${search}`, {
          headers: { Accept: "application/json" }, cache: "no-store",
        });
        return { status: reply.status, message: reply.ok ? (await reply.json()).message : null };
      }, query.toString());
      assert.equal(status, 200, "Expected the real fixture inventory trace");
      assert.equal(message.identifier, serial);
      return message;
    };
    const deliveryRows = rows => rows.filter(row => row.voucher_type === "Delivery Note");
    await denied();
    await order.locator('[data-test="assembly-dispatch-review"]').click();
    await inspect.getByText("No device inspection is recorded yet.", { exact: true }).waitFor();
    const record = inspect.locator('[data-test="assembly-inspection-record"]');
    const form = inspect.locator('[data-test="assembly-inspection-form"]');
    const label = form.locator('[data-test="assembly-inspection-serial"]');
    const save = () => act("record_assembly_inspection", "assembly-inspection-save");
    const fill = async failMemory => {
      const rows = await form.locator("[data-check]").all();
      assert.equal(rows.length, 7);
      for (const row of rows) {
        const name = await row.getAttribute("data-check");
        await row.locator('[data-test="assembly-inspection-result"]').selectOption(failMemory && name === "memory" ? "fail" : "pass");
        await row.locator('[data-test="assembly-inspection-evidence"]').fill(`FIXTURE-${failMemory ? "FIRST" : "RETEST"}-${name}`);
      }
    };
    await record.click();
    await label.fill(serial);
    await fill(true);
    const failed = await save();
    assert.equal(failed.data.passed, false);
    await inspect.getByText("The latest inspection failed.", { exact: true }).waitFor();
    await denied();
    const before = await trace();
    assert.equal(deliveryRows(before.movements).length, 0);
    const manufactured = before.movements.filter(row => row.voucher_type === "Stock Entry" && Number(row.quantity) > 0);
    assert.equal(manufactured.length, 1);
    assert.equal(manufactured[0].voucher_no, replay.data.stock_entry);
    assert.equal(Number(manufactured[0].quantity), 1);
    check("real: the browser cannot ship without a passing inspection and the serial ledger stays unchanged", true);

    await record.click();
    assert.equal(await label.inputValue(), serial);
    await fill(false);
    const passed = await save();
    assert.equal(passed.data.passed, true);
    assert.notEqual(passed.data.inspection_id, failed.data.inspection_id);
    await inspect.getByText("Label matches the ERPNext manufacturing entry.", { exact: true }).waitFor();
    const sent = (await dispatch()).data;
    await order.locator('[data-status="dispatched"]').waitFor();
    const after = await trace();
    const deliveries = deliveryRows(after.movements);
    assert.ok(sent.delivery_note);
    assert.equal(deliveries.length, 1);
    assert.equal(deliveries[0].voucher_no, sent.delivery_note);
    assert.equal(Number(deliveries[0].quantity), -1);
    check("real: a passing retest ships exactly the scanned unit on one ERPNext delivery note", true);
    const assembly = after.original_assembly;
    assert.deepEqual(assembly, before.original_assembly);
    assert.equal(assembly.work_order, started.work_order);
    assert.equal(assembly.stock_entry, replay.data.stock_entry);
    assert.deepEqual(assembly.components.map(({ item_code, quantity, serial_numbers, batch_numbers }) => ({
      item_code, quantity, serial_numbers, batch_numbers,
    })), [{ item_code: "SS-BROWSER-TRACKED-PART", quantity: "2", serial_numbers: [], batch_numbers: [] }]);
    check("real: the serial retains its original posted components without inventing labels for untracked parts", true);
    await admin.click('[data-test="nav-quotes"]');
    const buyer = "Fixture original serial service";
    await admin.fill('[data-test="quote-customer-name"]', buyer);
    await admin.fill('[data-test="quote-customer-address"]', "Synthetic address, Berlin");
    await admin.fill('[data-test="quote-customer-country"]', "DE");
    const customer = await fixturePostReply(admin, "create_sales_customer", () => admin.click('[data-test="quote-customer-save"]'));
    assert.equal(customer.body.company_id, company);
    await admin.click('[data-test="nav-repairs"]');
    const repair = admin.locator('[data-test="repairs"]');
    await repair.getByRole("combobox").first().selectOption({ label: buyer });
    await repair.getByLabel("Device and model", { exact: true }).fill("Fixture tracked unit");
    await repair.getByLabel("Serial number", { exact: true }).fill(serial);
    const privateNote = "Fixture intake detail not shown in Catalog";
    await repair.getByLabel("Condition on arrival", { exact: true }).fill(privateNote);
    const visit = await fixturePostReply(admin, "receive_repair", () => repair.locator('[data-test="repair-intake-submit"]').click());
    assert.equal(visit.body.company_id, company);
    await admin.click('[data-test="nav-catalog"]');
    await admin.click('[data-test="catalog-tab-trace"]');
    const catalogTrace = admin.locator('[data-test="inventory-trace"]');
    await catalogTrace.locator('[data-test="trace-product"]').selectOption(product);
    const identity = catalogTrace.locator('[data-test="trace-identifier"]');
    await identity.fill(serial);
    const find = catalogTrace.getByRole("button", { name: "Find movements", exact: true });
    const initialTrace = url => url.pathname.endsWith(".trace_inventory") &&
      url.searchParams.get("company_id") === company && url.searchParams.get("product_id") === product &&
      url.searchParams.get("identifier") === serial;
    const initialReads = [];
    const interruptInitial = async route => {
      assert.equal(route.request().method(), "GET");
      initialReads.push(route.request().url());
      if (initialReads.length === 1) return route.fulfill({ status: 503, json: {
        error: { code: "server", message: "Interrupted fixture trace read" },
      } });
      await route.continue();
    };
    await admin.route(initialTrace, interruptInitial);
    try {
      await find.click();
      const retry = catalogTrace.locator('[data-test="trace-retry-lookup"]');
      await retry.waitFor();
      assert.equal(await catalogTrace.locator('[data-test="trace-result"]').count(), 0);
      await retry.click();
      await catalogTrace.locator('[data-test="trace-result"]').filter({ hasText: serial }).waitFor();
      assert.equal(initialReads.length, 2);
      assert.equal(initialReads[0], initialReads[1]);
      const args = new URL(initialReads[1]).searchParams;
      assert.equal(args.get("kind"), "serial");
      assert.equal(args.get("page"), "1");
      assert.equal(await retry.count(), 0);
      check("real: retrying an interrupted first serial lookup keeps the exact item, serial and scope", true);
    } finally {
      await admin.unroute(initialTrace, interruptInitial);
    }
    const originalPanel = catalogTrace.locator('[data-test="trace-original-assembly"]');
    await originalPanel.getByRole("heading", { name: "Original assembly", exact: true }).waitFor();
    assert.match(await originalPanel.innerText(), /These may differ from the parts currently installed/);
    assert.ok((await originalPanel.innerText()).includes(replay.data.stock_entry));
    const parts = originalPanel.locator('[data-test="trace-original-component"]');
    assert.equal(await parts.count(), 1);
    await parts.getByText("No serial or batch recorded.", { exact: true }).waitFor();
    assert.match(await parts.innerText(), /SS-BROWSER-TRACKED-PART\s*×\s*2/);
    const visits = catalogTrace.locator('[data-test="trace-device-repairs"]');
    await visits.getByText(visit.data.display_code, { exact: true }).waitFor();
    assert.equal(await visits.locator('[data-test="trace-device-repair"]').count(), 1);
    const visitText = await visits.innerText();
    assert.match(visitText, /They do not confirm which parts were installed/);
    assert.ok(!visitText.includes(privateNote) && !visitText.includes(buyer));

    // Use the real read with a one-row page; interrupt only the first continuation.
    const nativeTraceRequest = url => url.pathname.endsWith(".trace_inventory")
      && url.searchParams.get("identifier") === serial;
    const reads = [];
    let firstMovement;
    let resumedMovement;
    await admin.route(nativeTraceRequest, async route => {
      const url = new URL(route.request().url());
      const page = Number(url.searchParams.get("page"));
      reads.push([page, url.searchParams.get("after_movement")]);
      if (reads.length === 2) return route.abort("failed");
      if (reads.length === 4) return route.fulfill({ status: 403, json: {
        error: { code: "permission_denied", message: "Simulated fixture permission refusal" },
      } });
      url.searchParams.set("page_size", "1");
      const response = await route.fetch({ url: url.href });
      if (response.ok()) {
        const { message } = await response.json();
        if (page === 1) firstMovement = message.movements[0];
        if (page === 2) resumedMovement = message.movements[0];
      }
      await route.fulfill({ response });
    });
    try {
      await find.click();
      const next = catalogTrace.getByRole("button", { name: "Next", exact: true });
      await next.waitFor();
      assert.ok(firstMovement?.movement_id);
      assert.match(firstMovement.posting_datetime, /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$/);
      await catalogTrace.locator(`time[datetime="${firstMovement.posting_datetime}"]`).waitFor();
      await next.click();
      const retry = catalogTrace.locator('[data-test="trace-retry-page"]');
      await retry.waitFor();
      assert.equal((await catalogTrace.locator('[data-test="trace-confirmed-page"]').textContent()).trim(), "Movement page 1");
      await retry.click();
      await catalogTrace.getByText("Movement page 2", { exact: true }).waitFor();
      assert.deepEqual(reads, [[1, null], [2, firstMovement.movement_id], [2, firstMovement.movement_id]]);
      assert.ok(resumedMovement && resumedMovement.movement_id !== firstMovement.movement_id);
      assert.equal(await catalogTrace.locator("li").getByText(resumedMovement.voucher_no, { exact: true }).count(), 1);
      check("real: inventory trace retries from the same native movement and shows the ERPNext posting time", true);

      await originalPanel.waitFor();
      await visits.waitFor();
      await catalogTrace.getByRole("button", { name: "Previous", exact: true }).click();
      await catalogTrace.getByRole("alert").waitFor();
      await originalPanel.waitFor({ state: "detached" });
      await visits.waitFor({ state: "detached" });
      assert.equal(await catalogTrace.locator('[data-test="trace-result"]').count(), 0);
      assert.equal(await retry.count(), 0);
      assert.equal((await catalogTrace.locator('[data-test="trace-confirmed-page"]').textContent()).trim(), "");
      await find.click();
      await originalPanel.waitFor();
      await visits.waitFor();
      assert.deepEqual(reads.slice(3), [[1, null], [1, null]]);
      check("real: a refused trace read clears history and requires a fresh ERPNext lookup", true);
    } finally {
      await admin.unroute(nativeTraceRequest);
    }
    await identity.fill("FIXTURE-OTHER-UNIT");
    await visits.waitFor({ state: "detached" });
    check("real: the exact manufactured serial shows only minimal service custody and hides it when the serial changes", true);
    await originalPanel.waitFor({ state: "detached" });
    await find.click();
    await catalogTrace.getByText("No matching movements.", { exact: true }).waitFor();
    assert.equal(await originalPanel.count(), 0);
    check("real: Catalog shows the posted parts for one device and clears them for an unmatched serial", true);
  } catch (error) {
    const details = [error.stderr, error.stdout].map(value => value?.toString().trim()).filter(Boolean).join("\n");
    console.log("real tracked release failed:", (details ? details.split("\n").slice(-6).join(" ") : String(error)).slice(0, 500));
    try { await admin.screenshot({ path: `${SHOTS}/real-tracked-release-failed.png`, fullPage: true }); } catch {}
    check("real: tracked assembly and inspection release", false);
  } finally {
    try { await ctx.close(); } finally { if (granted) setCompanyBFixtureMembership(false); }
  }
}

try {
  const blindFixture = (method, args) => {
    execSync(`../runtime/compose exec -T backend bench --site ${SITE} execute smartstock.fixtures.${method} --kwargs '${JSON.stringify(args)}'`,
      { stdio: "pipe", timeout: 60000 });
  };
  blindFixture("set_browser_blind_count_labels", { language: "ar" });
  try {
    blindFixture("seed_browser_recount_stock", {});
    await runBlindCountSmoke({
      context, stockObserver: page, base: BASE, check, shots: SHOTS,
      ageLease: (baseline, stage) => blindFixture("age_browser_blind_count_lease", { baseline_id: baseline, stage }),
      verifyEvidence: (baseline, attempt, recount) => blindFixture("verify_browser_blind_count_evidence", {
        baseline_id: baseline, attempt_id: attempt, recount_id: recount,
      }),
    });
  } finally {
    blindFixture("set_browser_blind_count_labels", { language: "en" });
  }
  const secondary = await smokeContext({ ignoreHTTPSErrors: true, viewport: { width: 390, height: 844 } });
  const defaultCounter = "both-receiver@smartstock.example.com";
  const primary = USER === defaultCounter ? context : await smokeContext({ ignoreHTTPSErrors: true });
  async function loginCounter(ctx, email) {
    const login = await ctx.newPage();
    try {
      await login.goto(BASE + "/smartstock");
      await login.fill('[data-test="usr"]', email);
      await login.fill('[data-test="pwd"]', PASSWORD);
      await login.click('[data-test="signin-submit"]');
      await login.locator('[data-test="nav-receiving"]').waitFor();
    } finally {
      await login.close();
    }
  }
  try {
    if (primary !== context) await loginCounter(primary, defaultCounter);
    await loginCounter(secondary, "single-receiver@smartstock.example.com");
    blindFixture("seed_browser_recount_stock", { scope: "handoff" });
    let handoffBaseline;
    await runBlindRecountHandoff({
      original: primary, assigned: secondary, stockObserver: page, base: BASE, check, shots: SHOTS,
      verifyEvidence: (baseline, attempt, recount) => {
        blindFixture("verify_browser_blind_count_evidence", {
          baseline_id: baseline, attempt_id: attempt, recount_id: recount, scope: "handoff",
        });
        handoffBaseline = baseline;
      },
    });
    const supervisor = await smokeContext({ ignoreHTTPSErrors: true, locale: "en-US", viewport: { width: 390, height: 844 } });
    try {
      await loginCounter(supervisor, "owner@smartstock.example.com");
      await runBlindReviewSmoke({
        supervisor, counter: secondary, stockObserver: page, base: BASE, check, shots: SHOTS,
        prepareZeroRehearsal: () => {
          assert.ok(handoffBaseline, "The synthetic recount must be verified before rehearsal");
          blindFixture("record_browser_zero_count_rehearsal", { baseline_id: handoffBaseline });
        },
      });
    } finally {
      await supervisor.close();
    }
  } finally {
    await secondary.close();
    if (primary !== context) await primary.close();
  }
} catch (error) {
  // Bench captures the Python diagnostic separately from the command wrapper.
  // Keep only the bounded exception/validation lines from the disposable fixture.
  const diagnostics = [error.stderr, error.stdout].flatMap(value => value?.toString().split(/\r?\n/) ?? [])
    .filter(line => /Error:|Exception:|count_[a-z_]+|Expected the (exact|original)/.test(line)).slice(-8);
  console.log("real blind count failed:", String(error).slice(0, 380), diagnostics.join(" | ").slice(0, 1400));
  check("real: blind count rehearsal", false);
}

// Exercise one approval readback on a different disposable order without changing invoice assertions above.
{
  const buyerContext = await smokeContext({ ignoreHTTPSErrors: true, serviceWorkers: "block", viewport: { width: 900, height: 1100 } });
  const ownerContext = await smokeContext({ ignoreHTTPSErrors: true, serviceWorkers: "block", viewport: { width: 900, height: 1100 } });
  try {
    const buyer = await buyerContext.newPage();
    await buyer.goto(BASE + "/smartstock");
    await buyer.fill('[data-test="usr"]', process.env.SMOKE_ADMIN ?? "administrator@smartstock.example.com");
    await buyer.fill('[data-test="pwd"]', PASSWORD);
    await buyer.click('[data-test="signin-submit"]');
    await buyer.click('[data-test="nav-catalog"]');
    await verifySupplierApprovalReadback({ ownerPage: await ownerContext.newPage(), buyer, base: BASE, password: PASSWORD, check });
  } catch (error) {
    console.log("supplier approval readback fixture failed:", String(error).slice(0, 400));
    check("real: supplier approval readback fixture", false);
  } finally {
    await Promise.all([buyerContext.close(), ownerContext.close()]);
  }
}

// A late fixture reply must not start the next stock confirmation after closing the panel.
{
  const isChange = url => url.pathname.endsWith(".change_delivery_line");
  let release;
  let routeInstalled = false;
  try {
    assert.match(SITE, /^fixture-[a-z0-9-]+-a\.smartstock\.localhost$/);
    const company = receiptScope.company_id;
    const sku = "a0000000-0000-4000-8f00-000000000005"; // seeded serialized repair item
    const shelf = "a0000000-0000-4000-8003-000000000002"; // fixture B-03
    await page.goto(`${BASE}/smartstock/#/${company}/receiving`);
    await page.reload();
    const shared = page.locator(".delivery");
    const summary = shared.locator("summary");
    await summary.waitFor();
    if ((await shared.getAttribute("open")) === null) await summary.click();
    await shared.locator('[data-test="delivery-shelf"]').selectOption(shelf);
    const [opened] = await Promise.all([
      page.waitForResponse(response => response.ok() && new URL(response.url()).pathname.endsWith(".delivery_lines")),
      shared.locator("button").first().click(),
    ]);
    const readURL = opened.url();
    const before = await readShelfLedger();
    const product = shared.locator('[data-test="delivery-product"]');
    const serials = shared.locator('[data-test="delivery-serials"]');
    const save = shared.locator('[data-test="delivery-save"]');
    const drafts = [];
    for (let i = 0; i < 2; i++) {
      await product.selectOption(sku);
      await serials.fill("SHARED-BATCH-" + randomUUID());
      const added = await fixturePostReply(page, "change_delivery_line", () => save.click());
      assert.equal(added.data.result, null);
      drafts.push(added.data);
      await shared.locator("article").nth(i).waitFor();
    }
    const held = new Promise(resolve => { release = resolve; });
    let pendingReply;
    const firstConfirmation = new Promise(resolve => { pendingReply = resolve; });
    let sent = 0;
    await page.route(isChange, async route => {
      const request = route.request().postDataJSON();
      if (request?.action !== "confirm") { await route.continue(); return; }
      sent++;
      try {
        const response = await route.fetch({ timeout: 20000 });
        const body = await response.json();
        pendingReply({ body, status: response.status(), id: request.id });
        await held;
        await route.fulfill({ response });
      } catch (error) {
        pendingReply({ error: String(error) });
        await route.abort().catch(() => {});
      }
    });
    routeInstalled = true;
    const confirmation = shared.locator('[data-test="delivery-confirm-mine"]');
    page.once("dialog", dialog => dialog.accept());
    await confirmation.click();
    const reply = await Promise.race([firstConfirmation, new Promise(resolve => {
      const timer = setTimeout(() => resolve({ error: "No fixture confirmation reply" }), 25000);
      timer.unref();
    })]);
    assert.equal(reply.status, 200, reply.error ?? reply.body?.error?.code);
    assert.equal(reply.body.message.id, reply.id);
    await summary.click();
    await confirmation.waitFor({ state: "detached" });
    release();
    await summary.click();
    const openAgain = shared.locator("button").nth(1);
    await shared.locator("input.code").fill(new URL(readURL).searchParams.get("delivery"));
    await openAgain.waitFor({ state: "visible" });
    await page.waitForFunction(() => !!document.querySelector(".delivery button") && !document.querySelector(".delivery button").disabled);
    const [reopened] = await Promise.all([
      page.waitForResponse(response => response.ok() && response.url() === readURL),
      openAgain.click(),
    ]);
    const { message } = await reopened.json();
    assert.equal(sent, 1);
    assert.equal(message.lines.length, 2);
    const recorded = message.lines.find(line => line.id === reply.id);
    const waiting = message.lines.find(line => line.id !== reply.id);
    assert.deepEqual(recorded.result, reply.body.message.result);
    assert.equal(waiting.result, null);
    assert.ok(drafts.some(line => line.id === waiting.id));
    const after = await readShelfLedger();
    assert.equal(after.total, before.total + 1);
    // Match the operation rather than ERPNext's temporary ledger-row name.
    assert.deepEqual(after.movements.filter(line => drafts.some(draft => draft.request.operation_ref === line.operation_ref))
      .map(line => [line.operation_ref, line.location_id, line.quantity, line.type]),
    [[recorded.request.operation_ref, shelf, "1", "receipt"]]);
    check("real: closing shared receiving during the first reply leaves the second line and its stock unposted", true);

    async function readShelfLedger() {
      const query = { company_id: company, product_id: sku, location_id: shelf, page_size: "100" };
      return page.evaluate(async filters => {
        const url = "/api/method/smartstock.api.v1.list_movements?" + new URLSearchParams(filters);
        const response = await fetch(url, { cache: "no-store" });
        if (!response.ok) throw new Error("Fixture ledger read failed: HTTP " + response.status);
        return (await response.json()).message;
      }, query);
    }
  } catch (error) {
    console.log("real shared receiving confirmation interruption failed:", String(error).slice(0, 450));
    check("real: closing shared receiving during the first reply leaves the second line and its stock unposted", false);
  } finally {
    release?.();
    if (routeInstalled) await page.unroute(isChange);
  }
}

// The manufacturing fixture releases one work order without starting or completing production.
{
  const ctx = await smokeContext({ ignoreHTTPSErrors: true, locale: "en-US", viewport: { width: 900, height: 1100 } });
  const admin = await ctx.newPage();
  try {
    assert.match(SITE, /^fixture-[a-z0-9-]+-a\.smartstock\.localhost$/);
    const command = ["exec", "-T", "backend", "bench", "--site", SITE, "execute",
      "smartstock.fixtures.seed_browser_assembly", "--args", '["planning"]'];
    const raw = execFileSync("../runtime/compose", command, { timeout: 60000, encoding: "utf8", stdio: "pipe" });
    const bom = raw.trim().split(/\r?\n/).at(-1)?.replace(/^"|"$/g, "");
    assert.match(bom ?? "", /^BOM-SS-BROWSER-PLAN-DEVICE-\d+$/);
    const company = receiptScope.company_id;
    await admin.goto(`${BASE}/smartstock/#/${company}/reports`);
    await admin.fill('[data-test="usr"]', "administrator@smartstock.example.com");
    await admin.fill('[data-test="pwd"]', PASSWORD);
    await admin.click('[data-test="signin-submit"]');
    await admin.click('[data-test="nav-reports"]');
    const plan = admin.locator('[data-test="manufacturing-plan"]');
    const dates = plan.locator('[data-test="planning-period-end"]');
    await dates.waitFor();
    await admin.waitForFunction(() => Boolean(document.querySelector('[data-test="planning-period-end"]')?.value));
    const siteDay = await dates.inputValue();
    const future = new Date(Date.parse(siteDay) + 86400000).toISOString().slice(0, 10);
    const bomQuery = plan.locator('[data-test="planning-bom-query"]');
    const bomSelect = plan.locator('[data-test="planning-bom"]');
    const bomsMethod = url => url.pathname.endsWith(".manufacturing_boms");
    const initialBomRead = url => bomsMethod(url) && !url.searchParams.has("search");
    let releaseBom;
    const oldBomGate = new Promise(resolve => { releaseBom = resolve; });
    let resolveOldBom;
    const oldBomResult = new Promise(resolve => { resolveOldBom = resolve; });
    let oldBomDeadline;
    const deferOldBom = async route => {
      try {
        const reply = await route.fetch({ timeout: 15000 });
        const body = await reply.json();
        resolveOldBom(reply.ok() ? body.message?.boms?.find(row => row.name === bom) : null);
        await oldBomGate;
        await route.fulfill({ response: reply });
      } catch {
        resolveOldBom(null);
        await route.abort().catch(() => {});
      }
    };
    await admin.route(initialBomRead, deferOldBom, { times: 1 });
    try {
      await plan.locator('[data-test="planning-schedule-open"]').click();
      const selected = await Promise.race([oldBomResult, new Promise(resolve => {
        oldBomDeadline = setTimeout(() => resolve(null), 18000);
      })]);
      assert.ok(selected?.item_name, "The original ERPNext query must contain the synthetic BOM.");
      const searchTerm = "assembled device";
      assert.ok(selected.item_name.toLowerCase().includes(searchTerm));
      await bomQuery.fill(searchTerm);
      releaseBom();
      await admin.waitForFunction(() => {
        const input = document.querySelector('[data-test="planning-bom-query"]');
        const button = input?.closest("form")?.querySelector("button");
        return button && !button.disabled;
      }, null, { timeout: 15000 });
      const ignored = await bomSelect.locator("option").count() === 1;
      const [fresh] = await Promise.all([
        admin.waitForResponse(response => bomsMethod(new URL(response.url())) &&
          response.request().method() === "GET", { timeout: 15000 }),
        bomQuery.press("Enter"),
      ]);
      assert.equal(new URL(fresh.url()).searchParams.get("search"), searchTerm);
      assert.ok(fresh.ok(), `Searched BOM read returned HTTP ${fresh.status()}`);
      assert.ok((await fresh.json()).message.boms.some(row => row.name === bom));
      await bomSelect.selectOption(bom);
      check("real: manufacturing planning ignores the older BOM response and uses the searched ERPNext option",
        ignored && await bomQuery.inputValue() === searchTerm && await bomSelect.inputValue() === bom);
    } finally {
      clearTimeout(oldBomDeadline);
      releaseBom();
      await admin.unroute(initialBomRead, deferOldBom);
    }
    await bomQuery.fill(bom);
    const [exactBom] = await Promise.all([
      admin.waitForResponse(response => {
        const url = new URL(response.url());
        return response.request().method() === "GET" && bomsMethod(url) && url.searchParams.get("search") === bom;
      }, { timeout: 15000 }),
      bomQuery.press("Enter"),
    ]);
    assert.ok(exactBom.ok(), `Exact BOM read returned HTTP ${exactBom.status()}`);
    assert.equal(new URL(exactBom.url()).searchParams.get("company_id"), company);
    assert.deepEqual((await exactBom.json()).message.boms.map(row => row.name), [bom]);
    await bomSelect.selectOption(bom);
    check("real: manufacturing planning finds the exact approved BOM number before releasing", await bomSelect.inputValue() === bom);

    const planned = future + "T09:00";
    await plan.locator('[data-test="planning-time"]').fill(planned);
    const buildQuantity = plan.locator('[data-test="planning-quantity"]');
    const releaseBuild = plan.locator('[data-test="planning-release"]');
    await buildQuantity.fill("١٫٥");
    assert(await releaseBuild.isDisabled());
    await buildQuantity.fill("١");
    const overview = url => url.pathname.endsWith(".manufacturing_overview");
    let releases = 0;
    const countRelease = request => { if (isFixturePost(request, "schedule_build")) releases++; };
    admin.on("request", countRelease);
    try {
      const released = await fixturePostReply(admin, "schedule_build",
        () => releaseBuild.click(), { failNextRead: "manufacturing_overview" });
      assert.equal(released.data.status, "released");
      assert.equal(released.body.bom, bom);
      assert.equal(released.body.planned_start, planned);
      assert.equal(released.body.quantity, 1);
      assert.deepEqual(Object.fromEntries(Object.keys(released.body).map(key => [key, released.data[key]])), released.body);
      const id = released.data.work_order;
      assert.ok(id);
      const retry = plan.locator('[data-test="planning-reload-released"]');
      await retry.waitFor();
      await plan.getByText(id, { exact: true }).waitFor();
      assert(await plan.locator('[data-test="planning-schedule-open"]').isDisabled());
      execFileSync("../runtime/compose", ["exec", "-T", "backend", "bench", "--site", SITE, "execute",
        "smartstock.fixtures.seed_browser_planning_capacity", "--args", JSON.stringify([id, future])],
      { timeout: 60000, encoding: "utf8", stdio: "pipe" });
      // The release was acknowledged before the planning read failed. Reload
      // the same operator tab, then read the saved work order without a POST.
      const planningReads = [];
      const observeRead = request => {
        if (request.method() === "GET" && overview(new URL(request.url()))) planningReads.push(request.url());
      };
      admin.on("request", observeRead);
      let recovered;
      try {
        await admin.reload({ waitUntil: "domcontentloaded", timeout: 30000 });
        const readback = plan.locator('[data-test="planning-release-readback"]');
        await readback.getByText(id, { exact: true }).waitFor({ timeout: 30000 });
        assert(await plan.locator('[data-test="planning-schedule-open"]').isDisabled());
        assert.equal(await plan.locator('[data-test="planning-pending"]').count(), 0);
        assert.equal(await plan.locator('[data-test="planning-period-start"]').inputValue(), future);
        assert.equal(await dates.inputValue(), future);
        assert.equal(planningReads.length, 0, "Reload must wait for an explicit planning read.");
        assert.equal(releases, 1, "Reload must not issue another work order.");
        await admin.route(overview, async route => {
          const response = await route.fetch();
          const envelope = await response.json();
          await route.fulfill({ response, json: { ...envelope, message: {
            ...envelope.message, period_start: "1900-01-01",
          } } });
        }, { times: 1 });
        const [wrongPlan] = await Promise.all([
          admin.waitForResponse(response => response.ok() && response.request().method() === "GET"
            && overview(new URL(response.url())), { timeout: 30000 }),
          retry.click(),
        ]);
        await plan.getByRole("alert").waitFor({ timeout: 30000 });
        const wrongPlanData = (await wrongPlan.json()).message;
        assert(wrongPlanData.work_orders.some(row => row.work_order === id), "Fixture must contain the same work order");
        assert.equal(wrongPlanData.period_start, "1900-01-01");
        assert(await readback.isVisible());
        assert(await plan.locator('[data-test="planning-schedule-open"]').isDisabled());
        assert.equal(releases, 1);
        [recovered] = await Promise.all([
          admin.waitForResponse(response => response.ok() && response.request().method() === "GET"
            && overview(new URL(response.url())), { timeout: 30000 }),
          retry.click(),
        ]);
        assert.deepEqual(planningReads, [wrongPlan.url(), wrongPlan.url()]);
      } finally {
        admin.off("request", observeRead);
      }
      const query = new URL(recovered.url()).searchParams;
      assert.equal(query.get("period_start"), future);
      assert.equal(query.get("period_end"), future);
      const { message } = await recovered.json();
      assert.deepEqual([message.company_id, message.period_start, message.period_end], [company, future, future]);
      check("real: a wrong-period planning reply cannot clear an acknowledged work order, and the retry stays read-only", true);
      const rows = message.work_orders.filter(row => row.sku === "SMOKE-PLAN-DEVICE");
      assert.deepEqual(rows.map(row => [row.work_order, Number(row.quantity), row.produced_quantity]), [[id, 1, "0"]]);
      check("real: Arabic keypad build release schedules exactly one unit on the planned date", true);
      await retry.waitFor({ state: "detached" });
      await plan.locator('button[aria-expanded="true"]').filter({ hasText: id }).waitFor();
      assert.equal(releases, 1);
      check("real: an acknowledged work order survives tab reload and reopens without a second release", true);
      const capacityByStation = new Map(message.capacity.map(slot => [slot.workstation, slot]));
      const nativeWarning = station => plan.locator('[data-test="planning-capacity-row"]')
        .filter({ hasText: station }).locator('[data-test="planning-capacity-warning"]');
      for (const [station, minutes, capacity] of [
        ["Synthetic overloaded station", "90", "60"],
        ["Synthetic zero-capacity station", "30", "0"],
        ["Synthetic full station", "60", "60"],
      ]) {
        const slot = capacityByStation.get(station);
        assert.deepEqual([slot?.date, slot?.scheduled_minutes, slot?.capacity_minutes], [future, minutes, capacity]);
      }
      assert.equal(await nativeWarning("Synthetic overloaded station").innerText(), "Scheduled work exceeds daily capacity.");
      assert.equal(await nativeWarning("Synthetic zero-capacity station").innerText(), "Work is scheduled with no daily capacity recorded.");
      assert.equal(await nativeWarning("Synthetic full station").count(), 0);
      assert.equal(releases, 1);
      check("real: manufacturing distinguishes overloaded and zero-capacity native workstation days without another release", true);


      try {
        // Keep the recovered native work order labelled with its exact dates if
        // reading a different period fails. The next request is read-only.
        const shown = plan.locator('[data-test="planning-applied-period"] bdi');
        assert.equal(await shown.innerText(), future + " – " + future);
        const nextDay = new Date(Date.parse(future) + 86400000).toISOString().slice(0, 10);
        const nextPeriod = url => overview(url) && url.searchParams.get("period_start") === nextDay
          && url.searchParams.get("period_end") === nextDay;
        await admin.route(nextPeriod, route => route.fulfill({ status: 503, json: {} }), { times: 1 });
        await dates.fill(nextDay);
        await plan.locator('[data-test="planning-period-start"]').fill(nextDay);
        const apply = plan.getByRole("button", { name: "Apply period", exact: true });
        const [failed] = await Promise.all([
          admin.waitForResponse(response => nextPeriod(new URL(response.url())) && response.status() === 503),
          apply.click(),
        ]);
        await plan.getByRole("alert").waitFor();
        assert.equal(failed.request().method(), "GET");
        assert.equal(new URL(failed.url()).searchParams.get("company_id"), query.get("company_id"));
        assert.equal(await shown.innerText(), future + " – " + future);
        assert((await plan.locator('button[aria-expanded="true"]').filter({ hasText: id }).isVisible()));
        const [newPeriod] = await Promise.all([
          admin.waitForResponse(response => nextPeriod(new URL(response.url())) && response.ok()),
          apply.click(),
        ]);
        assert.equal(newPeriod.request().method(), "GET");
        await shown.filter({ hasText: nextDay + " – " + nextDay }).waitFor();
        // A full reload removes the in-memory release banner. After changing
        // the applied period, the old work order must not be in this plan.
        assert.equal(await plan.getByText(id, { exact: true }).count(), 0, "The prior work order must not be shown in the new period.");
        assert.equal(await shown.innerText(), nextDay + " – " + nextDay);
        assert.equal(releases, 1);
        check("real: manufacturing results keep their last verified period until the new native read succeeds", true);
      } catch (error) {
        console.log("real manufacturing displayed period failed:", String(error).slice(0, 450));
        check("real: manufacturing results keep their last verified period until the new native read succeeds", false);
      }

      const setPlannerRole = role => execFileSync("../runtime/compose", [
        "exec", "-T", "backend", "bench", "--site", SITE, "execute",
        "smartstock.fixtures.set_browser_planning_role", "--args", JSON.stringify([role]),
      ], { timeout: 60000, encoding: "utf8", stdio: "pipe" });
      const apply = plan.getByRole("button", { name: "Apply period", exact: true });
      const work = plan.getByRole("button").filter({ hasText: id });
      const dayRead = response => {
        const url = new URL(response.url());
        return response.request().method() === "GET" && overview(url) && url.searchParams.get("company_id") === company
          && url.searchParams.get("period_start") === future && url.searchParams.get("period_end") === future;
      };
      await plan.locator('[data-test="planning-period-start"]').fill(future);
      await dates.fill(future);
      await Promise.all([admin.waitForResponse(r => dayRead(r) && r.ok(), { timeout: 15000 }), apply.click()]);
      await work.waitFor();
      await nativeWarning("Synthetic overloaded station").waitFor();
      try {
        setPlannerRole("Viewer");
        const [denied] = await Promise.all([
          admin.waitForResponse(r => dayRead(r) && r.status() === 403, { timeout: 15000 }), apply.click(),
        ]);
        assert.equal((await denied.json()).error.code, "permission_denied");
        await plan.getByRole("alert").waitFor();
        await work.waitFor({ state: "detached" });
        assert.equal(await plan.locator('[data-test="planning-capacity-row"]').count(), 0);
        assert.equal(await plan.locator('[data-test="planning-applied-period"]').count(), 0);
        assert(await plan.locator('[data-test="planning-schedule-open"]').isDisabled());
      } finally {
        setPlannerRole("Administrator");
      }
      assert.equal(await work.count(), 0, "Restoring the fixture role does not repopulate the report by itself.");
      const [restored] = await Promise.all([
        admin.waitForResponse(r => dayRead(r) && r.ok(), { timeout: 15000 }), apply.click(),
      ]);
      assert((await restored.json()).message.work_orders.some(row => row.work_order === id));
      await work.waitFor();
      await nativeWarning("Synthetic overloaded station").waitFor();
      assert.equal(releases, 1);
      check("real: withdrawing planning permission clears the report until a new authorized ERPNext read", true);
    } finally { admin.off("request", countRelease); }
  } catch (error) {
    console.log("real manufacturing plan readback failed:", String(error).slice(0, 450));
    check("real: an acknowledged work order survives tab reload and reopens with one explicit read and no second release", false);
  } finally { await ctx.close(); }
}

// Leave real, linked invoice evidence in the disposable source before backup.
// The earlier purchasing tests deliberately used reference-only invoices.
if (results.every(([, ok]) => ok)) {
  const financeContext = await smokeContext({ ignoreHTTPSErrors: true, viewport: { width: 900, height: 1100 } });
  let disableSupplierPayables;
  try {
    assert.match(SITE, /^fixture-[a-z0-9-]+-a\.smartstock\.localhost$/);
    const fixtureCompany = "a0000000-0000-4000-8000-000000000001";
    const finance = await financeContext.newPage();
    await finance.goto(`${BASE}/smartstock?company=${fixtureCompany}`);
    await finance.waitForSelector('[data-test="signin"]', { timeout: 45000 });
    await finance.fill('[data-test="usr"]', "administrator@smartstock.example.com");
    await finance.fill('[data-test="pwd"]', PASSWORD);
    await finance.click('[data-test="signin-submit"]');
    await finance.waitForURL(`**#/${fixtureCompany}/home`);
    await finance.click('[data-test="nav-finance"]');
    const daily = finance.locator('[data-test="daily-receipts"]');
    await daily.locator('[data-test="receipt-day"]').fill("2020-01-01");
    const [gross] = await Promise.all([
      finance.waitForResponse(response => new URL(response.url()).pathname.endsWith(".daily_receipts")),
      daily.locator("button[type=submit]").click(),
    ]);
    assert.equal(gross.status(), 200);
    assert.deepEqual((await gross.json()).message, { day: "2020-01-01", totals: [] });
    await daily.locator('[role="status"]').waitFor();
    check("real: an empty posting day has no invented cash or terminal receipts", true);
    await finance.click('[data-test="nav-finance"]');
    await finance.waitForURL(`**#/${fixtureCompany}/finance`);
    await finance.locator('[data-test="finance"]').waitFor();
    check("real: the supplier payables preview is absent before fixture opt-in",
      await finance.locator('[data-test="supplier-payables-rehearsal"]').count() === 0);
    const profitabilityDisabled = await finance.evaluate(async ({ company, order }) => {
      const query = new URLSearchParams({ company_id: company, order_id: order });
      const response = await fetch(`/api/method/smartstock.api.v1.order_profitability_rehearsal?${query}`, {
        credentials: "same-origin", cache: "no-store",
      });
      const payload = await response.json();
      return { status: response.status, code: payload.error?.code, hasProjection: payload.message != null,
        cache: response.headers.get("cache-control") ?? "" };
    }, { company: fixtureCompany, order: "a0000000-0000-4000-8000-000000000091" });
    check("real: profitability rehearsal is absent and the signed-in HTTPS route returns no data without opt-in",
      profitabilityDisabled.status === 404 && profitabilityDisabled.code === "order_cost_rehearsal_unavailable" &&
      !profitabilityDisabled.hasProjection && /no-store/i.test(profitabilityDisabled.cache) &&
      await finance.locator('[data-test="finance-profitability"]').count() === 0);
    const configureProfitability = mode => {
      try {
        return execFileSync("../runtime/compose", [
          "exec", "-T", "backend", "bench", "--site", SITE, "execute", "smartstock.fixtures.configure_browser_profitability_rehearsal",
          "--args", JSON.stringify([mode]),
        ], { encoding: "utf8", timeout: 90000 });
      } catch (error) {
        // The CI evidence must retain the cause, not raw Bench output or values from site configuration.
        const frames = [];
        const types = [];
        for (const line of (String(error.stderr ?? "") + "\n" + String(error.stdout ?? "")).split(/\r?\n/)) {
          const frame = line.match(/^\s*File "(?:[^"]*\/)?(smartstock|frappe|erpnext)\/([\w/.-]+\.py)", line (\d+), in ([\w<>]+)\s*$/);
          if (frame) frames.push(frame.slice(1).join(":"));
          const type = line.match(/^([A-Za-z_][\w.]*(?:Error|Exception|DoesNotExist))(?::|$)/);
          if (type) types.push(type[1]);
        }
        console.log("FAIL synthetic profitability Bench operation", JSON.stringify({
          mode, status: error.status ?? null, signal: error.signal ?? null,
          exceptionTypes: [...new Set(types)].slice(-6), frames: frames.slice(-14),
        }));
        throw error;
      }
    };
    const restartProfitabilityWorkers = async () => {
      execFileSync("../runtime/compose", ["restart", "backend"], { encoding: "utf8", timeout: 60000 });
      const expiry = Date.now() + 45000;
      do {
        try {
          if (await finance.evaluate(async () => {
            const reply = await fetch("/api/method/ping", { cache: "no-store", signal: AbortSignal.timeout(2500) });
            return reply.ok && (await reply.json()).message === "pong";
          })) return;
        } catch {
          // A restarting disposable worker may briefly return a gateway error.
        }
        await new Promise(resolve => setTimeout(resolve, 500));
      } while (Date.now() < expiry);
      throw new Error("The disposable ERPNext workers did not restart.");
    };
    try {
      const marker = "SMARTSTOCK_PROFITABILITY_HTTPS ";
      const seeded = configureProfitability("enable").split(/\r?\n/).find(line => line.startsWith(marker));
      assert.ok(seeded, "Expected an approved synthetic profitability order");
      const profile = JSON.parse(seeded.slice(marker.length));
      assert.equal(profile.company_id, fixtureCompany);
      assert.match(profile.order_id, /^[0-9a-f-]{36}$/);
      await restartProfitabilityWorkers();
      await finance.setViewportSize({ width: 375, height: 860 });
      const trace = [];
      const watchProfitability = request => {
        if (new URL(request.url()).pathname.endsWith(".order_profitability_rehearsal")) trace.push(request);
      };
      finance.on("request", watchProfitability);
      try {
        await finance.reload();
        const panel = finance.locator('[data-test="finance-profitability"]');
        await panel.waitFor();
        assert.equal(trace.length, 0);
        const received = finance.waitForResponse(reply => new URL(reply.url()).pathname.endsWith(".order_profitability_rehearsal"));
        await panel.locator('[data-test="profitability-read"]').click();
        const response = await received;
        assert.equal(response.status(), 200);
        assert.match(response.headers()["cache-control"] ?? "", /no-store/i);
        const snapshot = (await response.json()).message;
        assert.equal(snapshot.order_id, profile.order_id);
        assert.equal(snapshot.company_id, fixtureCompany);
        assert.equal(snapshot.rehearsal_only, true);
        assert.deepEqual(snapshot.missing_sources, []);
        assert.equal(trace.length, 1);
        assert.equal(trace[0].method(), "GET");
        assert.deepEqual([...new URL(trace[0].url()).searchParams], [["company_id", fixtureCompany], ["order_id", profile.order_id]]);
        const fields = [["net_revenue", 40], ["gross_profit", 20], ["net_carrier_cost", 14], ["contribution_after_freight", 6],
                        ["contribution_pct", 15]];
        for (const [key, amount] of fields) {
          assert.equal(Number(snapshot[key]), amount);
          const number = panel.locator(`[data-test="profitability-${key}"] bdi`);
          await number.waitFor();
          assert.equal(parseFloat(await number.innerText()), amount);
        }
        const fits = await panel.evaluate(element => element.scrollWidth <= element.clientWidth + 1 &&
          document.documentElement.scrollWidth <= window.innerWidth + 1);
        check("real: opted-in Finance reads verified same-order contribution on a narrow screen without posting", fits);

        await finance.evaluate(() => window.dispatchEvent(new PageTransitionEvent("pagehide", { persisted: true })));
        const cleared = panel.locator('[data-test="profitability-cleared"]');
        await cleared.waitFor();
        for (const [key] of fields) {
          assert.equal(await panel.locator(`[data-test="profitability-${key}"]`).count(), 0);
        }
        assert.equal(trace.length, 1, "The page lifecycle must not request the figures in the background.");
        const [fresh] = await Promise.all([
          finance.waitForResponse(reply =>
            new URL(reply.url()).pathname.endsWith(".order_profitability_rehearsal"), { timeout: 15000 }),
          panel.locator('[data-test="profitability-read"]').click(),
        ]);
        assert.equal(fresh.status(), 200);
        assert.match(fresh.headers()["cache-control"] ?? "", /no-store/i);
        const result = (await fresh.json()).message;
        assert.equal(result.company_id, fixtureCompany);
        assert.equal(result.order_id, profile.order_id);
        assert.equal(Number(result.contribution_after_freight), 6);
        await panel.locator('[data-test="profitability-contribution_after_freight"] bdi').waitFor();
        assert.equal(await cleared.count(), 0);
        assert.deepEqual(trace.map(request => request.method()), ["GET", "GET"]);
        check("real: Finance lifecycle clears native figures and only deliberate reading reloads them", true);
      } finally {
        finance.off("request", watchProfitability);
      }

      const readRehearsal = (page, order_id) => page.evaluate(async ({ company_id, order_id }) => {
        const query = new URLSearchParams({ company_id, order_id });
        const response = await fetch(`/api/method/smartstock.api.v1.order_profitability_rehearsal?${query}`, {
          cache: "no-store", credentials: "same-origin", signal: AbortSignal.timeout(10000),
        });
        const payload = await response.json();
        return { status: response.status, code: payload.error?.code, hasProjection: payload.message != null,
          cache: response.headers.get("cache-control") ?? "" };
      }, { company_id: fixtureCompany, order_id });
      const outsideOrder = "a0000000-0000-4000-8000-000000000092";
      assert.notEqual(profile.order_id, outsideOrder);
      const wrongOrder = await readRehearsal(finance, outsideOrder);
      check("real: an approved Finance reviewer gets no profitability projection for an unapproved order",
        wrongOrder.status === 404 && wrongOrder.code === "profitability_rehearsal_unavailable" &&
        !wrongOrder.hasProjection && /no-store/i.test(wrongOrder.cache));

      // The earlier round-trip owner transfer leaves this synthetic user as
      // Administrator, not Viewer. Scope the negative check to the actual role.
      const setProfitabilityViewer = mode => execFileSync("../runtime/compose", [
        "exec", "-T", "backend", "bench", "--site", SITE, "execute",
        "smartstock.fixtures.set_browser_profitability_viewer", "--args", JSON.stringify([mode]),
      ], { encoding: "utf8", timeout: 60000 });
      const viewerContext = await smokeContext({ ignoreHTTPSErrors: true });
      let enteredViewerRole = false;
      try {
        setProfitabilityViewer("enter");
        enteredViewerRole = true;
        const viewer = await viewerContext.newPage();
        const login = "viewer@smartstock.example.com";
        await viewer.goto(`${BASE}/smartstock?company=${fixtureCompany}`);
        await viewer.waitForSelector('[data-test="signin"]', { timeout: 45000 });
        await viewer.fill('[data-test="usr"]', login);
        await viewer.fill('[data-test="pwd"]', PASSWORD);
        await viewer.click('[data-test="signin-submit"]');
        await viewer.waitForURL(`**#/${fixtureCompany}/home`);
        const observed = await viewer.evaluate(async ({ company_id, login }) => {
          const response = await fetch(`/api/method/smartstock.api.v1.context?${new URLSearchParams({ company_id })}`, {
            cache: "no-store", credentials: "same-origin", signal: AbortSignal.timeout(10000),
          });
          const { message } = await response.json();
          return {
            status: response.status,
            correctActor: message?.user?.login === login,
            correctCompany: message?.company_id === company_id,
            viewerRole: message?.companies?.some(company => company.company_id === company_id && company.role === "Viewer") === true,
            invoiceCapabilityAbsent: Array.isArray(message?.capabilities) && !message.capabilities.includes("manage_invoices"),
            approvedOrderAbsent: !!message && !Object.hasOwn(message, "profitability_rehearsal_order_id"),
          };
        }, { company_id: fixtureCompany, login });
        assert.deepEqual(observed, {
          status: 200, correctActor: true, correctCompany: true, viewerRole: true,
          invoiceCapabilityAbsent: true, approvedOrderAbsent: true,
        });
        const denied = await readRehearsal(viewer, profile.order_id);
        assert.deepEqual({
          status: denied.status, correctCode: denied.code === "permission_denied",
          hasProjection: denied.hasProjection, noStore: /no-store/i.test(denied.cache),
        }, { status: 403, correctCode: true, hasProjection: false, noStore: true });
        check("real: a signed-in Viewer gets no profitability order or figures from an enabled fixture", true);
      } finally {
        try { await viewerContext.close(); }
        finally { if (enteredViewerRole) setProfitabilityViewer("restore"); }
      }
    } finally {
      configureProfitability("disable");
      await restartProfitabilityWorkers();
      await finance.setViewportSize({ width: 900, height: 1100 });
    }
    await finance.reload();
    await finance.locator('[data-test="finance"]').waitFor();
    const disabledAfter = await finance.evaluate(async company_id => {
      const response = await fetch(`/api/method/smartstock.api.v1.context?${new URLSearchParams({ company_id })}`, { cache: "no-store" });
      const body = await response.json();
      return response.ok && body.message?.company_id === company_id && !("profitability_rehearsal_order_id" in body.message);
    }, fixtureCompany);
    check("real: disabling the native profitability fixture removes the browser panel before restore",
      disabledAfter && await finance.locator('[data-test="finance-profitability"]').count() === 0);
    const optInRequired = await receivablesRehearsalHttp(finance, fixtureCompany);
    check("real: receivables rehearsal HTTPS stays disabled by default for signed-in Finance",
      optInRequired.status === 404 && optInRequired.code === "receivables_rehearsal_unavailable"
      && !optInRequired.hasProjection && /no-store/i.test(optInRequired.cache));
    const configureReceivablesFixture = mode => execFileSync("../runtime/compose", [
      "exec", "-T", "backend", "bench", "--site", SITE, "execute", "smartstock.fixtures.configure_browser_receivables_rehearsal",
      "--args", JSON.stringify([mode]),
    ], { encoding: "utf8", timeout: 60000 });
    let receivablesProof = "real: opted-in Finance reads exactly one authorized synthetic invoice through the receivables HTTPS route";
    try {
      const marker = "SMARTSTOCK_RECEIVABLES_HTTPS ";
      const seeded = configureReceivablesFixture("enable").split(/\r?\n/).find(line => line.startsWith(marker));
      assert.ok(seeded, "Expected a synthetic receivables invoice for the authorized HTTPS test");
      const sample = JSON.parse(seeded.slice(marker.length));
      const query = new URLSearchParams({ company_id: fixtureCompany, customer_id: sample.customer_id, as_of: sample.cutoff });
      // Frappe caches site_config for 60s per web worker. One enabled request is not
      // a readiness signal for the other workers that serve context and the panel.
      await new Promise(resolve => setTimeout(resolve, 62000));
      const expiry = Date.now() + 15000;
      let response;
      do {
        response = await finance.evaluate(async search => {
          const result = await fetch(`/api/method/smartstock.api.v1.customer_receivables_rehearsal?${search}`, {
            headers: { Accept: "application/json" }, cache: "no-store", signal: AbortSignal.timeout(10000),
          });
          return { status: result.status, cache: result.headers.get("cache-control"), payload: await result.json() };
        }, query.toString());
        if (response.status !== 404 || response.payload.error?.code !== "receivables_rehearsal_unavailable") break;
        await new Promise(resolve => setTimeout(resolve, 1500));
      } while (Date.now() < expiry);
      assert.equal(response.status, 200, `Receivables HTTPS read returned ${response.status}: ${response.payload.error?.code ?? "no error code"}`);
      assert.match(response.cache, /no-store/i);
      const snapshot = response.payload.message;
      assert.equal(snapshot.company_id, fixtureCompany);
      assert.equal(snapshot.customer_id, sample.customer_id);
      assert.equal(snapshot.as_of, sample.cutoff);
      assert.equal(sample.posted_on, sample.earlier);
      assert.equal(sample.due_on, sample.cutoff);
      assert.ok(sample.posted_on < sample.due_on);
      assert.deepEqual(snapshot.invoices.map(row => row.due_date), [sample.due_on]);
      assert.deepEqual(snapshot.unallocated_receipts, []);
      assert.deepEqual(snapshot.unallocated_credit_notes, []);
      assert.deepEqual(snapshot.invoices.map(row => [row.voucher, row.currency, Number(row.outstanding)]),
        [[sample.invoice, sample.currency, 80]]);
      check(receivablesProof, true);
      receivablesProof = "real: enabled Finance context advertises the rehearsal flag without carrying receivables data";
      const scopeFlag = await finance.evaluate(async company => {
        const response = await fetch(`/api/method/smartstock.api.v1.context?${new URLSearchParams({ company_id: company })}`, {
          headers: { Accept: "application/json" }, cache: "no-store",
        });
        const data = await response.json();
        return response.ok && data.message?.company_id === company && data.message.receivables_rehearsal === true
          && !("invoices" in data.message);
      }, fixtureCompany);
      assert.ok(scopeFlag, "The opted-in Finance context must expose only the rehearsal flag for the selected company.");
      check(receivablesProof, true);
      receivablesProof = "real: opted-in Finance panel shows the selected synthetic invoice at the site cutoff";
      await finance.reload();
      await finance.click('[data-test="nav-finance"]');
      const financeTrial = finance.locator('[data-test="finance-rehearsal"]');
      await financeTrial.waitFor();
      const customerSearch = "Synthetic HTTPS receivables";
      await financeTrial.locator('[data-test="receivables-rehearsal-search"]').fill(customerSearch);
      const [chosenOptions] = await Promise.all([
        finance.waitForResponse(result => {
          const url = new URL(result.url());
          return result.ok() && url.pathname.endsWith(".customer_receivables_rehearsal_options")
            && url.searchParams.get("company_id") === fixtureCompany && url.searchParams.get("search") === customerSearch;
        }),
        financeTrial.locator('[data-test="receivables-rehearsal-search-submit"]').click(),
      ]);
      const options = (await chosenOptions.json()).message;
      assert.deepEqual(Object.keys(options).sort(), ["business_date", "company_id", "customers", "has_more", "search"]);
      assert.equal(options.business_date, sample.cutoff);
      assert.equal(options.has_more, false);
      assert.equal(options.customers.length, 1);
      assert.equal(options.customers[0].customer_id, sample.customer_id);
      assert.deepEqual(Object.keys(options.customers[0]).sort(), ["customer_id", "display_name"]);
      await financeTrial.locator('[data-test="receivables-rehearsal-customer"]').selectOption(sample.customer_id);
      check("real: Finance search returns only the scoped synthetic customer label and no quote data", true);
      assert.equal(await financeTrial.locator('[data-test="receivables-rehearsal-date"]').inputValue(), sample.cutoff);
      await financeTrial.locator('[data-test="receivables-rehearsal-read"]').click();
      const shownInvoice = financeTrial.locator('[data-test="receivables-rehearsal-invoice"]');
      await shownInvoice.getByText(sample.invoice, { exact: true }).waitFor();
      const invoiceAmounts = async () => {
        const rendered = await shownInvoice.locator("dd bdi").allTextContents();
        return rendered.map(value => {
          const fields = value.trim().match(/^(\d+(?:\.\d+)?)\s+([A-Z]{3})$/);
          assert.ok(fields, `Expected one monetary amount and currency, got ${JSON.stringify(value)}`);
          return [Number(fields[1]), fields[2]];
        });
      };
      assert.equal(await shownInvoice.count(), 1);
      assert.deepEqual(await invoiceAmounts(), [80, 0, 0, 80].map(value => [value, sample.currency]));
      assert.equal(await financeTrial.locator('[data-test="receivables-rehearsal-credit"]').count(), 0);
      assert.equal(await financeTrial.locator('[data-test="receivables-rehearsal-receipt"]').count(), 0);
      check(receivablesProof, true);

      receivablesProof = "real: reopening the earlier Finance cutoff preserves the exact invoice amounts after a later receipt";
      const cutoffField = financeTrial.locator('[data-test="receivables-rehearsal-date"]');
      const readSnapshot = async date => {
        await cutoffField.fill(date);
        const [response] = await Promise.all([
          finance.waitForResponse(result => {
            const url = new URL(result.url());
            return url.pathname.endsWith(".customer_receivables_rehearsal")
              && url.searchParams.get("customer_id") === sample.customer_id && url.searchParams.get("as_of") === date;
          }),
          financeTrial.locator('[data-test="receivables-rehearsal-read"]').click(),
        ]);
        assert.ok(response.ok());
        await shownInvoice.getByText(sample.invoice, { exact: true }).waitFor();
        // The invoice was posted before its due date. It must be current on
        // both selected cutoffs, and the older posting date must not age it.
        const group = financeTrial.locator('[data-test="receivables-rehearsal-band"][data-band="current"]');
        assert.equal(await group.locator('[data-test="receivables-rehearsal-invoice"]').count(), 1);
        assert.equal(await group.getByText(sample.due_on, { exact: true }).count(), 1);
        assert.match(await group.locator('[data-test="receivables-rehearsal-days-overdue"]').innerText(), /\b0\b/);
        return invoiceAmounts();
      };
      const earlierBefore = await readSnapshot(sample.earlier);
      assert.deepEqual(earlierBefore, [80, 0, 0, 80].map(value => [value, sample.currency]));
      const advanceMarker = "SMARTSTOCK_RECEIVABLES_ADVANCE ";
      const posted = execFileSync("../runtime/compose", ["exec", "-T", "backend", "bench", "--site", SITE, "execute",
        "smartstock.fixtures.post_browser_receivables_fixture_payments", "--args", JSON.stringify([sample.invoice, sample.customer_id])],
        { encoding: "utf8", timeout: 60000 }).split(/\r?\n/).find(line => line.startsWith(advanceMarker));
      assert.ok(posted, "Expected the exact separately posted synthetic advance");
      const { advance } = JSON.parse(posted.slice(advanceMarker.length));
      assert.ok(typeof advance === "string" && advance);
      const today = await readSnapshot(sample.cutoff);
      assert.deepEqual(today, [80, 35, 0, 45].map(value => [value, sample.currency]));
      const earlierAfter = await readSnapshot(sample.earlier);
      assert.deepEqual(earlierAfter, earlierBefore);
      check(receivablesProof, true);
      check("real: receivables age uses the exact native due date instead of the earlier posting date", true);

      receivablesProof = "real: an unallocated customer advance appears separately without reducing the invoice or changing the earlier cutoff";
      const unapplied = financeTrial.locator('[data-test="receivables-rehearsal-receipt"]');
      assert.equal(await unapplied.count(), 0);
      assert.deepEqual(await readSnapshot(sample.cutoff), today);
      await unapplied.getByText(advance, { exact: true }).waitFor();
      assert.equal(await unapplied.count(), 1);
      const unused = (await unapplied.locator("bdi").nth(1).innerText()).trim().match(/^(\d+(?:\.\d+)?)\s+([A-Z]{3})$/);
      assert.ok(unused, "Expected the unused amount and original currency for the exact advance");
      const creditRows = financeTrial.locator('[data-test="receivables-rehearsal-credit"]');
      assert.deepEqual([Number(unused[1]), unused[2]], [25, sample.currency]);
      assert.equal(await creditRows.count(), 0);
      check(receivablesProof, true);

      receivablesProof = "real: unused credit keeps its own invoice reference and does not consume the independent advance or invoice balance";
      const creditMarker = "SMARTSTOCK_RECEIVABLES_CREDIT ";
      const credited = execFileSync("../runtime/compose", ["exec", "-T", "backend", "bench", "--site", SITE, "execute",
        "smartstock.fixtures.post_browser_receivables_fixture_credit", "--args", JSON.stringify([sample.invoice, sample.customer_id, advance])],
        { encoding: "utf8", timeout: 60000 }).split(/\r?\n/).find(line => line.startsWith(creditMarker));
      assert.ok(credited, "Expected the exact posted synthetic credit");
      const { credit } = JSON.parse(credited.slice(creditMarker.length));
      assert.ok(typeof credit === "string" && credit);
      assert.deepEqual(await readSnapshot(sample.cutoff), today);
      await creditRows.getByText(credit, { exact: true }).waitFor();
      assert.equal(await creditRows.count(), 1);
      const refs = (await creditRows.locator("bdi").allTextContents()).map(text => text.trim());
      const creditAmount = refs[1]?.match(/^(\d+(?:\.\d+)?)\s+([A-Z]{3})$/);
      assert.ok(creditAmount, "Expected the unused credit amount and original currency");
      assert.deepEqual([refs[0], Number(creditAmount[1]), creditAmount[2], refs[2]], [credit, 20, sample.currency, sample.invoice]);
      assert.equal(await unapplied.count(), 1);
      assert.deepEqual((await unapplied.locator("bdi").allTextContents()).map(text => text.trim()),
        [advance, unused[0]]);
      assert.deepEqual(await readSnapshot(sample.earlier), earlierBefore);
      assert.equal(await creditRows.count(), 0);
      assert.equal(await unapplied.count(), 0);
      check(receivablesProof, true);

      receivablesProof = "real: an unsupported receivable directs Finance to ERPNext without showing a partial snapshot";
      execFileSync("../runtime/compose", ["exec", "-T", "backend", "bench", "--site", SITE, "execute",
        "smartstock.fixtures.post_browser_receivables_fixture_review_entry", "--args", JSON.stringify([sample.invoice, sample.customer_id])],
        { encoding: "utf8", timeout: 60000 });
      await cutoffField.fill(sample.cutoff);
      const [reviewResponse] = await Promise.all([
        finance.waitForResponse(result => {
          const url = new URL(result.url());
          return url.pathname.endsWith(".customer_receivables_rehearsal")
            && url.searchParams.get("company_id") === fixtureCompany
            && url.searchParams.get("customer_id") === sample.customer_id && url.searchParams.get("as_of") === sample.cutoff;
        }),
        financeTrial.locator('[data-test="receivables-rehearsal-read"]').click(),
      ]);
      assert.equal(reviewResponse.status(), 409);
      assert.match(reviewResponse.headers()["cache-control"] ?? "", /no-store/i);
      const reviewBody = await reviewResponse.json();
      assert.equal(reviewBody.error?.code, "receivables_unverified");
      for (const field of ["invoices", "unallocated_receipts", "unallocated_credit_notes"]) {
        assert.ok(!Object.hasOwn(reviewBody, field) && !Object.hasOwn(reviewBody.message ?? {}, field));
      }
      const notice = financeTrial.locator('[data-test="receivables-rehearsal-error"]');
      await notice.waitFor();
      assert.match(await notice.innerText(), /ERPNext/);
      assert.equal(await financeTrial.locator('[data-test="receivables-rehearsal-result"]').count(), 0);
      assert.deepEqual(await readSnapshot(sample.earlier), earlierBefore);
      assert.equal(await notice.count(), 0);
      check(receivablesProof, true);
    } catch (error) {
      console.log("real receivables HTTPS fixture check failed:", String(error).slice(0, 350));
      check(receivablesProof, false);
    } finally {
      configureReceivablesFixture("disable");
    }
    await finance.click('[data-test="nav-catalog"]');
    await finance.click('[data-test="catalog-tab-suppliers"]');
    await finance.fill('[data-test="supplier-name"]', "Restore Check Supplier");
    const added = await fixturePostReply(finance, "add_supplier", () => finance.click('[data-test="supplier-add"]'));
    // Use a dedicated SKU so earlier receipts, quarantines, or blind-count holds cannot affect this rehearsal.
    const restoreSku = "RESTORE-BILL-LOT";
    await finance.click('[data-test="catalog-tab-add"]');
    await finance.fill('[data-test="product-sku"]', restoreSku);
    await finance.fill('[data-test="product-name"]', "Restore bill lot fixture");
    const created = await fixturePostReply(finance, "create_product", () => finance.click('[data-test="product-add"]'));
    assert.equal(created.data.sku, restoreSku);
    await finance.click('[data-test="catalog-tab-orders"]');
    await finance.selectOption('[data-test="order-supplier"]', { label: "Restore Check Supplier" });
    await finance.locator('[data-test="supplier-agreement-mode"]').check();
    await finance.fill('[data-test="supplier-draft-sku-search"]', restoreSku);
    await finance.selectOption('[data-test="order-product"]', { label: `${restoreSku} · Restore bill lot fixture` });
    await finance.fill('[data-test="order-qty"]', "2");
    await finance.fill('[data-test="supplier-agreement-rate"]', "5.00");
    const drafted = await fixturePostReply(finance, "create_supplier_order", () => finance.click('[data-test="order-add"]'));
    const row = finance.locator('[data-test="supplier-order"]').filter({ hasText: "Restore Check Supplier" });
    await row.locator('[data-test="order-shelf"]').selectOption({ label: "A-01" });
    await row.locator('[data-test="part-qty"]').fill("1");
    const part = await fixturePostReply(finance, "receive_supplier_order", () => row.locator('[data-test="order-receive-part"]').click());
    await row.locator('[data-test="order-shelf"]').selectOption({ label: "B-03" });
    await row.locator('[data-test="order-receive"]:enabled').waitFor();
    const remainder = await fixturePostReply(finance, "receive_supplier_order", () => row.locator('[data-test="order-receive"]').click());

    // Apply the fixture-only profile after the other scenarios and refresh every
    // live web worker. Frappe v16 caches site configuration per process; a
    // separate bench clear-cache process does not refresh the web workers.
    const compose = (...args) => execFileSync("../runtime/compose", args,
      { timeout: 60000, encoding: "utf8", stdio: "pipe" });
    const bench = (...args) => compose("exec", "-T", "backend", "bench", "--site", SITE, ...args);
    const output = bench("execute", "smartstock.restore_fixture.native_payables_profile", "--kwargs", JSON.stringify({ supplier_id: added.data.supplier_id }));
    const config = JSON.parse(output.trim().split(/\r?\n/).at(-1));
    assert.ok(config[fixtureCompany]?.suppliers?.[added.data.supplier_id]);
    bench("set-config", "-p", "--", "smartstock_supplier_payables", JSON.stringify(config));
    bench("set-config", "-p", "--", "smartstock_supplier_bill_lot_evidence", `{"${fixtureCompany}":True}`);
    const setSupplierPayablesRehearsal = enabled =>
      bench("set-config", "-p", "--", "smartstock_payables_cutoff_rehearsal", enabled ? `{"${fixtureCompany}":True}` : "{}");
    disableSupplierPayables = () => setSupplierPayablesRehearsal(false);
    setSupplierPayablesRehearsal(true);
    compose("restart", "backend");
    const deadline = Date.now() + 45000;
    let live = false;
    do {
      try {
        live = await finance.evaluate(async () => {
          const reply = await fetch("/api/method/ping", { cache: "no-store", signal: AbortSignal.timeout(2500) });
          return reply.ok && (await reply.json()).message === "pong";
        });
      } catch {
        // The gateway may temporarily return 502 while workers start.
      }
      if (!live) await new Promise(resolve => setTimeout(resolve, 500));
    } while (!live && Date.now() < deadline);
    assert.ok(live, "The disposable ERPNext web workers did not restart over HTTPS");
    const beforeBillingDay = await finance.evaluate(async companyId => {
      const searchParams = new URLSearchParams({ company_id: companyId, search: "Restore Check Supplier" });
      const response = await fetch(`/api/method/smartstock.api.v1.supplier_payables_rehearsal_options?${searchParams}`, {
        cache: "no-store", signal: AbortSignal.timeout(10000),
      });
      if (!response.ok) throw new Error("Cannot read the fixture site date before billing: " + response.status);
      return (await response.json()).message.business_date;
    }, fixtureCompany);
    assert.match(beforeBillingDay, /^\d{4}-\d{2}-\d{2}$/);

    await row.locator('[data-test="invoice-amount"]').fill("10");
    await row.locator('[data-test="invoice-ref"]').fill("RESTORE-NATIVE-LOT-1");
    const bill = await fixturePostReply(finance, "record_supplier_invoice", () => row.locator('[data-test="invoice-save"]').click());
    assert.equal(bill.data.order_id, drafted.data.order_id, "The invoice acknowledgement must identify this fixture order");
    assert.ok(bill.data.purchase_invoice, "The live request recorded a reference only; expected a native ERPNext purchase invoice");
    assert.ok(!bill.data.payment_entry, "The fixture must not record a supplier payment");
    await row.locator('[data-test="supplier-invoice-lot-open"]').click();
    const evidence = row.locator('[data-test="supplier-invoice-lot-row"]');
    await evidence.first().waitFor();
    const linked = await evidence.allInnerTexts();
    const deliveries = [part.data.receipt_stock_entry, remainder.data.receipt_stock_entry];
    check("real: the backup source contains two verified native invoice-to-receipt links, with no payment",
      linked.length === 2 && new Set(deliveries).size === 2 &&
      deliveries.every(entry => entry && linked.some(line => line.includes(entry) && line.includes("1 × 5 EUR"))));
    check("real: verified invoice links show the company SKU for both original receipt lines",
      (await evidence.locator('[data-test="supplier-invoice-lot-sku"]').allInnerTexts()).join("|") === `${restoreSku}|${restoreSku}`);
    const first = evidence.filter({ hasText: part.data.receipt_stock_entry });
    const second = evidence.filter({ hasText: remainder.data.receipt_stock_entry });
    const dates = await evidence.locator('[data-test="supplier-invoice-lot-date"]').allInnerTexts();
    check("real: two distinct invoice receipt links display their original shelves and ERPNext receipt dates",
      (await first.locator('[data-test="supplier-invoice-lot-shelf"]').allInnerTexts()).join() === "A-01" &&
      (await second.locator('[data-test="supplier-invoice-lot-shelf"]').allInnerTexts()).join() === "B-03" &&
      dates.length === 2 && dates.every(date => /^\d{4}-\d{2}-\d{2}$/.test(date)));
    const payables = await financeContext.newPage();
    const unexpectedWrites = [];
    const observePayables = request => {
      const { pathname } = new URL(request.url());
      if (pathname.startsWith("/api/") && !["GET", "HEAD"].includes(request.method())) {
        unexpectedWrites.push(pathname);
      }
    };
    payables.on("request", observePayables);
    let payableCheck = "real: fixture Finance shows the exact native purchase invoice over read-only HTTPS";
    try {
      await payables.goto(`${BASE}/smartstock?company=${fixtureCompany}#/${fixtureCompany}/finance`);
      const panel = payables.locator('[data-test="supplier-payables-rehearsal"]');
      await panel.waitFor();
      const supplierName = "Restore Check Supplier";
      await panel.locator('[data-test="payables-search"]').fill(supplierName);
      const [choiceResponse] = await Promise.all([
        payables.waitForResponse(response => {
          const url = new URL(response.url());
          return response.request().method() === "GET" && url.pathname.endsWith(".supplier_payables_rehearsal_options")
            && url.searchParams.get("company_id") === fixtureCompany && url.searchParams.get("search") === supplierName;
        }, { timeout: 15000 }),
        panel.locator('[data-test="payables-search-submit"]').click(),
      ]);
      assert.equal(choiceResponse.status(), 200);
      assert.match(choiceResponse.headers()["cache-control"] ?? "", /no-store/i);
      const { message: choice } = await choiceResponse.json();
      assert.deepEqual(choice.suppliers, [{ supplier_id: added.data.supplier_id, display_name: supplierName }]);
      const cutoff = panel.locator('[data-test="payables-cutoff"]');
      await panel.locator('[data-test="payables-supplier"]').selectOption(added.data.supplier_id);
      assert.match(choice.business_date, /^\d{4}-\d{2}-\d{2}$/);
      assert.equal(await cutoff.inputValue(), choice.business_date);
      const read = async date => {
        const [response] = await Promise.all([
          payables.waitForResponse(result => {
            const url = new URL(result.url());
            return result.request().method() === "GET" && url.pathname.endsWith(".supplier_payables_rehearsal")
              && url.searchParams.get("company_id") === fixtureCompany
              && url.searchParams.get("supplier_id") === added.data.supplier_id && url.searchParams.get("as_of") === date
              && url.searchParams.get("credit_view") === "1";
          }, { timeout: 15000 }),
          panel.locator('[data-test="payables-read"]').click(),
        ]);
        assert.equal(response.status(), 200);
        assert.match(response.headers()["cache-control"] ?? "", /no-store/i);
        const { message } = await response.json();
        assert.equal(message.as_of, date);
        return message;
      };
      const snapshot = await read(choice.business_date);
      assert.deepEqual(snapshot.invoices.map(row => [row.voucher, row.currency, Number(row.billed),
        Number(row.allocated_payments), Number(row.allocated_credits), Number(row.outstanding)]),
      [[bill.data.purchase_invoice, "EUR", 10, 0, 0, 10]]);
      assert.deepEqual(snapshot.unallocated_advances, []);
      assert.deepEqual(snapshot.unallocated_credit_notes, []);
      const shown = panel.locator('[data-test="payables-invoice"]');
      await shown.getByText(bill.data.purchase_invoice, { exact: true }).waitFor();
      assert.deepEqual((await shown.locator("dd bdi").allTextContents())
        .map(value => [Number(value.split(" ")[0]), value.split(" ")[1]]), [[10, "EUR"], [0, "EUR"], [0, "EUR"], [10, "EUR"]]);
      assert.equal(await panel.locator('[data-test="payables-advance"]').count(), 0);
      check(payableCheck, true);
      payableCheck = "real: supplier invoice age uses the ERPNext due date at the selected cutoff";
      const [nativeBill] = snapshot.invoices;
      const days = Math.max(0, (Date.parse(choice.business_date + "T00:00:00Z")
        - Date.parse(nativeBill.due_date + "T00:00:00Z")) / 86400000);
      assert.ok(Number.isInteger(days));
      const band = days === 0 ? "current" : days <= 30 ? "days1to30" : days <= 60 ? "days31to60"
        : days <= 90 ? "days61to90" : "daysOver90";
      const age = shown.locator('[data-test="payables-days-overdue"]');
      assert.equal(await age.getAttribute("data-days"), String(days));
      assert.match(await age.innerText(), new RegExp(`\\b${days}\\b`));
      assert.equal(await panel.locator(`[data-test="payables-band"][data-band="${band}"]`)
        .getByText(bill.data.purchase_invoice, { exact: true }).count(), 1);
      check(payableCheck, true);
      payableCheck = "real: an earlier supplier date excludes the later invoice without posting anything";
      // Anchor the earlier cutoff before posting this invoice. This remains
      // before the bill if the fixture crosses midnight during the test.
      const previousDay = new Date(Date.parse(beforeBillingDay + "T00:00:00Z") - 86400000).toISOString().slice(0, 10);
      await cutoff.fill(previousDay);
      const earlier = await read(previousDay);
      assert.deepEqual(earlier.invoices, []);
      assert.deepEqual(earlier.unallocated_advances, []);
      assert.deepEqual(earlier.unallocated_credit_notes, []);
      const result = panel.locator('[data-test="payables-result"]');
      await result.getByText(previousDay, { exact: true }).waitFor();
      assert.equal(await shown.count(), 0);
      assert.deepEqual(unexpectedWrites, []);
      check(payableCheck, true);

      payableCheck = "real: Finance shows the native unused supplier credit with its original invoice, without a write";
      const creditMark = "SMARTSTOCK_SUPPLIER_CREDIT ";
      const creditOutput = bench("execute", "smartstock.restore_fixture.post_browser_supplier_unused_credit",
        "--args", JSON.stringify([bill.data.purchase_invoice, added.data.supplier_id]));
      const recorded = creditOutput.split(/\r?\n/).find(line => line.startsWith(creditMark));
      assert.ok(recorded, "Expected exact synthetic supplier credit evidence");
      const credit = JSON.parse(recorded.slice(creditMark.length));
      assert.equal(credit.invoice, bill.data.purchase_invoice);
      assert.notEqual(credit.credit, credit.invoice);
      await cutoff.fill(choice.business_date);
      const withCredit = await read(choice.business_date);
      assert.deepEqual(withCredit.invoices, snapshot.invoices);
      assert.deepEqual(withCredit.unallocated_advances, snapshot.unallocated_advances);
      assert.deepEqual(withCredit.unallocated_credit_notes.map(note => [note.voucher, note.invoice, note.currency, Number(note.unused)]),
        [[credit.credit, credit.invoice, "EUR", 2]]);
      const openCredit = panel.locator('[data-test="payables-credit"]');
      await openCredit.getByText(credit.credit, { exact: true }).waitFor();
      await openCredit.getByText(credit.invoice, { exact: true }).waitFor();
      assert.deepEqual((await openCredit.locator("bdi").allTextContents()).slice(0, 2), [credit.credit, credit.invoice]);
      assert.match(await openCredit.innerText(), /2(?:[.]0+)? EUR/);
      assert.equal(await shown.getByText(credit.credit, { exact: true }).count(), 0);
      assert.deepEqual(unexpectedWrites, []);
      check(payableCheck, true);
      payableCheck = "real: reopening the earlier supplier date still excludes the later unused credit";
      await cutoff.fill(previousDay);
      const unchanged = await read(previousDay);
      assert.deepEqual(unchanged, earlier);
      await result.getByText(previousDay, { exact: true }).waitFor();
      assert.equal(await openCredit.count(), 0);
      assert.deepEqual(unexpectedWrites, []);
      check(payableCheck, true);
    } catch (error) {
      console.log("real supplier payables HTTPS fixture failed:", String(error).slice(0, 500));
      check(payableCheck, false);
    } finally {
      payables.off("request", observePayables);
      await payables.close();
      disableSupplierPayables();
      disableSupplierPayables = undefined;
    }
    // Preserve the original order and its two billed receipts for the restore verification.
    // Use an independent, unpaid supplier order to exercise the linked return credit.
    await finance.selectOption('[data-test="order-supplier"]', { label: "Restore Check Supplier" });
    await finance.locator('[data-test="supplier-agreement-mode"]').check();
    await finance.fill('[data-test="supplier-draft-sku-search"]', restoreSku);
    await finance.selectOption('[data-test="order-product"]', { label: `${restoreSku} · Restore bill lot fixture` });
    await finance.fill('[data-test="order-qty"]', "1");
    await finance.fill('[data-test="supplier-agreement-rate"]', "5.00");
    const returnDraft = await fixturePostReply(finance, "create_supplier_order",
      () => finance.click('[data-test="order-add"]'));
    assert.notEqual(returnDraft.data.order_id, drafted.data.order_id);
    await finance.locator('[data-test="supplier-draft-saved"]').waitFor();
    // Use the existing read-only exact order endpoint. Other background list reads
    // can still be finishing from the previous fixture invoice and do not prove this draft.
    const acceptedDraft = await finance.evaluate(async ({ companyId, orderId }) => {
      const url = new URL("/api/method/smartstock.api.v1.list_supplier_orders", window.location.origin);
      url.searchParams.set("company_id", companyId);
      url.searchParams.set("order_id", orderId);
      const response = await fetch(url, { cache: "no-store", signal: AbortSignal.timeout(15000) });
      if (!response.ok) throw new Error("Exact fixture supplier draft read failed: " + response.status);
      return (await response.json()).message.orders;
    }, { companyId: fixtureCompany, orderId: returnDraft.data.order_id });
    assert.deepEqual(acceptedDraft.map(order => [order.order_id, order.status]), [[returnDraft.data.order_id, "draft"]]);
    // Reopen Catalog from the persisted draft so the old invoice's list response
    // can no longer replace this view while Playwright selects the shelf.
    await finance.reload();
    await finance.click('[data-test="catalog-tab-orders"]');
    await finance.fill('[data-test="supplier-order-search"]', returnDraft.data.order_id);
    const returnRow = finance.locator('[data-test="supplier-order"]').filter({ hasText: "Restore Check Supplier" });
    const returnShelf = returnRow.locator('[data-test="order-shelf"]');
    const firstShelf = returnShelf.locator("option").filter({ hasText: /^A-01$/ });
    await firstShelf.waitFor({ state: "attached" });
    const firstShelfId = await firstShelf.getAttribute("value");
    assert.equal(firstShelfId, part.body.location_id, "The new draft must show the same fixture shelf used earlier");
    await returnShelf.selectOption(firstShelfId);
    const receiveReturn = returnRow.locator('[data-test="order-receive"]:enabled');
    await receiveReturn.waitFor();
    const receipt = await fixturePostReply(finance, "receive_supplier_order", () => receiveReturn.click());
    assert.equal(receipt.body.order_id, returnDraft.data.order_id);
    assert.equal(receipt.body.location_id, firstShelfId);
    await returnRow.locator('[data-test="invoice-amount"]').fill("٥٫٠٠");
    await returnRow.locator('[data-test="invoice-ref"]').fill("NATIVE-RETURN-BILL-1");
    let billPosts = 0;
    const observeBill = request => { if (isFixturePost(request, "record_supplier_invoice")) ++billPosts; };
    finance.on("request", observeBill);
    let returnBill;
    try {
      returnBill = await fixturePostReply(finance, "record_supplier_invoice",
        () => returnRow.locator('[data-test="invoice-save"]').click(), { replaceReplyStatus: 503 });
      assert.ok(returnBill.data.purchase_invoice && !returnBill.data.payment_entry);
      const heldBill = finance.locator('[data-test="supplier-bill-pending"]');
      await heldBill.getByText(returnDraft.data.order_id, { exact: true }).waitFor();
      const [billLookup] = await Promise.all([
        finance.waitForResponse(response => {
          const url = new URL(response.url());
          return response.request().method() === "GET" && response.ok() && url.pathname.endsWith(".list_supplier_orders")
            && url.searchParams.get("company_id") === fixtureCompany && url.searchParams.get("order_id") === returnDraft.data.order_id;
        }),
        heldBill.locator('[data-test="supplier-bill-check"]').click(),
      ]);
      const { message: checkedBill } = await billLookup.json();
      const confirmed = finance.locator('[data-test="supplier-bill-confirmed"]');
      await confirmed.getByText(returnBill.data.purchase_invoice, { exact: true }).waitFor();
      await heldBill.waitFor({ state: "detached" });
      await returnRow.locator('[data-test="order-invoice"]').filter({ hasText: "NATIVE-RETURN-BILL-1" }).waitFor();
      check("real: a supplier bill after a temporary server error recovers its original ERPNext invoice without another bill or payment",
        returnBill.body.amount === "5.00" && billPosts === 1 && checkedBill.orders.length === 1 && checkedBill.orders[0].purchase_invoice === returnBill.data.purchase_invoice
          && checkedBill.orders[0].invoice_reference === "NATIVE-RETURN-BILL-1" && !checkedBill.orders[0].payment_entry);
    } finally { finance.off("request", observeBill); }
    await returnRow.locator('[data-test="order-return"]').click();
    const confirmReturn = returnRow.locator('[data-test="supplier-return-confirm"]');
    await confirmReturn.waitFor();
    let returnPosts = 0;
    finance.on("request", request => { if (isFixturePost(request, "reverse_supplier_order")) ++returnPosts; });
    const originalReturn = await fixturePostReply(finance, "reverse_supplier_order", () => confirmReturn.click(), { replaceReplyStatus: 503 });
    assert.ok(originalReturn.data.return_stock_entry && originalReturn.data.purchase_credit);
    assert.equal(originalReturn.data.purchase_invoice, returnBill.data.purchase_invoice);
    assert.notEqual(originalReturn.data.purchase_credit, returnBill.data.purchase_invoice);
    const hold = finance.locator('[data-test="supplier-return-hold"]');
    await hold.getByText(returnDraft.data.order_id, { exact: true }).waitFor();
    await finance.reload();
    await finance.click('[data-test="catalog-tab-orders"]');
    await hold.getByText(returnDraft.data.order_id, { exact: true }).waitFor();
    await hold.locator('[data-test="supplier-return-check"]').click();
    const returned = finance.locator('[data-test="supplier-return-recovered"]');
    await returned.getByText(originalReturn.data.return_stock_entry, { exact: true }).waitFor();
    await returned.getByText(originalReturn.data.purchase_credit, { exact: true }).waitFor();
    await hold.waitFor({ state: "detached" });
    assert.equal(returnPosts, 1);
    assert.ok(!(await returned.innerText()).includes("supplier credit not verified"));
    check("real: supplier return after a temporary server error recovers the original stock issue and linked native credit", true);

    // A separate, newly received order keeps the two backup evidence orders and
    // the return rehearsal unchanged. The fixture Cash account is only a ledger.
    await finance.selectOption('[data-test="order-supplier"]', { label: "Restore Check Supplier" });
    await finance.locator('[data-test="supplier-agreement-mode"]').check();
    await finance.fill('[data-test="supplier-draft-sku-search"]', restoreSku);
    await finance.selectOption('[data-test="order-product"]', { label: restoreSku + " · Restore bill lot fixture" });
    await finance.fill('[data-test="order-qty"]', "1");
    await finance.fill('[data-test="supplier-agreement-rate"]', "5.00");
    const paidDraft = await fixturePostReply(finance, "create_supplier_order", () => finance.click('[data-test="order-add"]'));
    await finance.locator('[data-test="supplier-draft-saved"]').waitFor();
    await finance.reload();
    await finance.click('[data-test="catalog-tab-orders"]');
    await finance.fill('[data-test="supplier-order-search"]', paidDraft.data.order_id);
    const paidRow = finance.locator('[data-test="supplier-order"]').filter({ hasText: "Restore Check Supplier" });
    await paidRow.locator('[data-test="order-shelf"]').selectOption(part.body.location_id);
    const paidReceipt = await fixturePostReply(finance, "receive_supplier_order", () => paidRow.locator('[data-test="order-receive"]').click());
    assert.equal(paidReceipt.body.order_id, paidDraft.data.order_id);
    await paidRow.locator('[data-test="invoice-amount"]').fill("5.00");
    await paidRow.locator('[data-test="invoice-ref"]').fill("NATIVE-PAYMENT-BILL-1");
    const paymentBill = await fixturePostReply(finance, "record_supplier_invoice", () => paidRow.locator('[data-test="invoice-save"]').click());
    assert.ok(paymentBill.data.purchase_invoice && !paymentBill.data.payment_entry);

    // Simulate the explicit pre-post refusal; this intercepted request must not reach ERPNext.
    const refuseDraft = url => url.pathname.endsWith(".record_supplier_payment");
    await finance.route(refuseDraft, route => route.fulfill({
      status: 409, json: { error: { code: "supplier_payment_draft_mismatch" } },
    }), { times: 1 });
    await paidRow.locator('[data-test="supplier-payment-amount"]').fill("١٫٢٥");
    await paidRow.locator('[data-test="supplier-payment-reference"]').fill("FIXTURE-REFUSED-PAYMENT");
    await paidRow.locator('[data-test="supplier-payment-submit"]').click();
    const draftAlert = finance.locator('[data-test="catalog-error"]');
    await draftAlert.getByText(/This attempt posted no payment/).waitFor();
    check("real: an explicit supplier payment draft refusal is explained without a pending or confirmed entry",
      await finance.locator('[data-test="supplier-payment-pending"],[data-test="supplier-payment-confirmed"]').count() === 0 &&
      await paidRow.locator('[data-test="supplier-payment-submit"]').isEnabled() &&
      (await paidRow.locator('[data-test="supplier-outstanding"]').innerText()).includes("5"));

    let paymentPosts = 0;
    const observePayments = request => { if (isFixturePost(request, "record_supplier_payment")) ++paymentPosts; };
    finance.on("request", observePayments);
    try {
      await paidRow.locator('[data-test="supplier-payment-amount"]').fill("١٫٢٥");
      await paidRow.locator('[data-test="supplier-payment-reference"]').fill("FIXTURE-PAYMENT-1");
      const payment = await fixturePostReply(finance, "record_supplier_payment",
        () => paidRow.locator('[data-test="supplier-payment-submit"]').click(), { replaceReplyStatus: 503 });
      const holdPayment = finance.locator('[data-test="supplier-payment-pending"]');
      await holdPayment.getByText(paymentBill.data.purchase_invoice, { exact: true }).waitFor();
      assert(await paidRow.locator('[data-test="order-return"]').isDisabled());
      const [paymentRead] = await Promise.all([
        finance.waitForResponse(response => {
          const url = new URL(response.url());
          return response.ok() && response.request().method() === "GET" && url.pathname.endsWith(".list_supplier_orders")
            && url.searchParams.get("company_id") === fixtureCompany && url.searchParams.get("order_id") === paidDraft.data.order_id;
        }),
        holdPayment.locator('[data-test="supplier-payment-check"]').click(),
      ]);
      const { message: paymentEvidence } = await paymentRead.json();
      await finance.locator('[data-test="supplier-payment-confirmed"]').getByText(payment.data.payment_entry, { exact: true }).waitFor();
      await holdPayment.waitFor({ state: "detached" });
      check("real: a supplier payment after a temporary server error recovers the original exact allocation without another write",
        payment.body.amount === "1.25" && payment.body.expected_invoice === paymentBill.data.purchase_invoice &&
          paymentPosts === 1 && paymentEvidence.orders.length === 1
          && paymentEvidence.orders[0].purchase_invoice === paymentBill.data.purchase_invoice
          && paymentEvidence.orders[0].payments.length === 1
          && paymentEvidence.orders[0].payments[0].payment_entry === payment.data.payment_entry
          && Number(paymentEvidence.orders[0].outstanding_amount) === 3.75);
    } finally { finance.off("request", observePayments); }
  } catch (error) {
    console.log("native backup evidence fixture failed:", String(error).slice(0, 1500));
    check("real: native supplier evidence for backup", false);
  } finally {
    try {
      disableSupplierPayables?.();
    } finally {
      await financeContext.close();
    }
  }
}

// Post one separately scoped synthetic line at the end, so earlier fixture evidence is unchanged.
if (results.every(([, ok]) => ok)) {
  const receiver = await context.newPage();
  let sent = 0, simulated = false, interceptedReads = 0;
  let substituteMovement = false, wrongMovementDelivered = false;
  const wrongMovementId = "fixture-unrelated-movement";
  try {
    assert.match(SITE, /^fixture-[a-z0-9-]+-a\.smartstock\.localhost$/);
    const company = receiptScope.company_id;
    await receiver.goto(`${BASE}/smartstock/#/${company}/receiving`);
    await receiver.bringToFront();
    await receiver.locator('[data-test="locale"]').selectOption("en");
    const shared = receiver.locator(".delivery");
    await shared.locator("summary").click();
    const shelf = shared.locator('[data-test="delivery-shelf"]');
    await shelf.selectOption(receiptScope.location_id);
    await shared.locator("button").first().click();
    await shared.locator('[data-test="delivery-product"]').selectOption(receiptScope.product_id);
    const draft = await fixturePostReply(receiver, "change_delivery_line",
      () => shared.locator('[data-test="delivery-save"]').click());
    assert.equal(draft.body.action, "add");
    assert.equal(draft.data.result, null);
    const confirm = shared.locator('[data-test="delivery-confirm-mine"]');
    await receiver.waitForFunction(() => {
      const button = document.querySelector('[data-test="delivery-confirm-mine"]');
      return button && !button.disabled;
    });
    const listRead = url => url.origin === new URL(BASE).origin && url.pathname.endsWith(".delivery_lines") &&
      url.searchParams.get("company_id") === company && url.searchParams.get("warehouse") === draft.body.warehouse &&
      url.searchParams.get("delivery") === draft.body.delivery;
    const countConfirm = request => {
      if (isFixturePost(request, "change_delivery_line") && request.postDataJSON().action === "confirm") sent++;
    };
    const delayedPosted = async route => {
      interceptedReads++;
      if (sent !== 1 || (simulated && !substituteMovement) || route.request().method() !== "GET") return route.continue();
      const wrongMovementRead = substituteMovement;
      substituteMovement = false;
      const actual = await route.fetch();
      assert.ok(actual.ok());
      const body = await actual.json();
      const line = body.message.lines.find(row => row.id === draft.data.id);
      assert.ok(line?.result?.movement_id, "The fixture ERPNext posting must already be recorded.");
      if (wrongMovementRead) {
        assert.notEqual(line.result.movement_id, wrongMovementId);
        line.result.movement_id = wrongMovementId;
        wrongMovementDelivered = true;
      } else {
        line.result = null;
        line.revision = draft.data.revision;
        simulated = true;
      }
      await route.fulfill({ response: actual, json: body });
    };
    receiver.on("request", countConfirm);
    await receiver.route(listRead, delayedPosted);
    try {
      receiver.once("dialog", dialog => dialog.accept());
      const [posting, staleReply] = await Promise.all([
        fixturePostReply(receiver, "change_delivery_line", () => confirm.click()),
        receiver.waitForResponse(response => response.ok() && listRead(new URL(response.url())) &&
          response.request().method() === "GET" && simulated),
      ]);
      assert.equal(posting.body.action, "confirm");
      const postedId = posting.data.result.movement_id;
      const operation = posting.data.request.operation_ref;
      assert.ok(postedId && operation);
      const stale = (await staleReply.json()).message.lines.find(row => row.id === draft.data.id);
      assert.equal(stale?.result, null, "The first read after confirmation must actually carry the fixture's stale draft.");
      assert.equal(stale?.revision, draft.data.revision);
      const notice = shared.locator('[data-test="delivery-saved-readback"]');
      const reference = shared.locator('[data-test="delivery-receipt-reference"]');
      assert.equal(await reference.count(), 0);
      await notice.waitFor();
      assert.match(await notice.innerText(), /Stock confirmation was acknowledged/);
      assert(await shared.locator('[data-test="delivery-save"]').isDisabled());
      assert(await confirm.isDisabled());
      assert.equal(sent, 1);

      substituteMovement = true;
      const [mismatched] = await Promise.all([
        receiver.waitForResponse(response => response.ok() && listRead(new URL(response.url())) && wrongMovementDelivered),
        notice.locator('[data-test="delivery-saved-read-retry"]').click(),
      ]);
      const mismatchedLine = (await mismatched.json()).message.lines.find(row => row.id === draft.data.id);
      assert.equal(mismatchedLine?.result?.movement_id, wrongMovementId);
      assert.equal(mismatchedLine?.revision, posting.data.revision);
      await notice.waitFor();
      assert(await confirm.isDisabled());
      assert(await shared.locator('[data-test="delivery-save"]').isDisabled());
      check("real: shared Receiving does not unlock for a different stock movement on the exact line",
        wrongMovementDelivered && sent === 1 && await reference.count() === 0);

      const [fresh] = await Promise.all([
        receiver.waitForResponse(response => response.ok() && listRead(new URL(response.url()))),
        notice.locator('[data-test="delivery-saved-read-retry"]').click(),
      ]);
      const { message } = await fresh.json();
      await notice.waitFor({ state: "detached" });
      const line = message.lines.find(row => row.id === draft.data.id);
      const recorded = await receiver.evaluate(async ({ company_id, warehouse_id, operation_ref }) => {
        const query = new URLSearchParams({ company_id, warehouse_id, operation_ref });
        const response = await fetch("/api/method/smartstock.api.v1.receipt_result?" + query, { cache: "no-store" });
        return { status: response.status, data: (await response.json()).message };
      }, { company_id: company, warehouse_id: posting.data.request.warehouse_id, operation_ref: operation });
      check("real: shared Receiving shows the actual ERPNext receipt reference after readback",
        await reference.count() === 1 && await reference.textContent() === postedId &&
        await reference.getAttribute("dir") === "ltr" && sent === 1);
      check("real: an acknowledged shared stock posting stays locked until the exact native receipt is read back",
        simulated && sent === 1 && await confirm.isDisabled() && line?.result?.movement_id === postedId &&
        recorded.status === 200 && recorded.data.status === "recorded" && recorded.data.receipt.movement_id === postedId);
    } finally {
      receiver.off("request", countConfirm);
      await receiver.unroute(listRead, delayedPosted);
    }
  } catch (error) {
    const locale = await receiver.locator("html").getAttribute("lang").catch(() => null);
    console.log("shared posted-readback fixture failed:", { sent, simulated, wrongMovementDelivered, interceptedReads, locale }, String(error).slice(0, 450));
    check("real: an acknowledged shared stock posting stays locked until the exact native receipt is read back", false);
  } finally {
    await receiver.close();
  }
}

// Lose only the acknowledgement after an actual posting on a separate disposable delivery.
if (results.every(([, ok]) => ok)) {
  const receiver = await context.newPage();
  const proof = "real: a temporary shared stock confirmation error only reads the recorded native receipt and leaves other lines unsent";
  let sent = 0, stale = false;
  try {
    assert.match(SITE, /^fixture-[a-z0-9-]+-a\.smartstock\.localhost$/);
    const company = receiptScope.company_id;
    await receiver.goto(`${BASE}/smartstock/#/${company}/receiving`);
    await receiver.bringToFront();
    await receiver.locator('[data-test="locale"]').selectOption("en");
    const shared = receiver.locator(".delivery");
    await shared.locator("summary").click();
    await shared.locator('[data-test="delivery-shelf"]').selectOption(receiptScope.location_id);
    await shared.locator("button").first().click();
    const save = shared.locator('[data-test="delivery-save"]');
    const add = async () => {
      await shared.locator('[data-test="delivery-product"]').selectOption(receiptScope.product_id);
      return fixturePostReply(receiver, "change_delivery_line", () => save.click());
    };
    const draft = await add();
    const next = await add();
    assert.notEqual(draft.data.id, next.data.id);
    const confirm = shared.locator('[data-test="delivery-confirm-mine"]');
    await confirm.getByText(/\(2\)/).waitFor();
    const listRead = url => url.origin === new URL(BASE).origin && url.pathname.endsWith(".delivery_lines") &&
      url.searchParams.get("company_id") === company && url.searchParams.get("warehouse") === draft.body.warehouse &&
      url.searchParams.get("delivery") === draft.body.delivery;
    const countConfirm = request => {
      if (isFixturePost(request, "change_delivery_line") && request.postDataJSON().action === "confirm") sent++;
    };
    const returnStale = async route => {
      if (sent !== 1 || stale) return route.continue();
      const actual = await route.fetch();
      assert.ok(actual.ok());
      const body = await actual.json();
      const line = body.message.lines.find(row => row.id === draft.data.id);
      assert.ok(line?.result?.movement_id);
      line.result = null;
      line.revision = draft.data.revision;
      stale = true;
      await route.fulfill({ response: actual, json: body });
    };
    receiver.on("request", countConfirm);
    await receiver.route(listRead, returnStale);
    try {
      receiver.once("dialog", dialog => dialog.accept());
      const [committed, staleReply] = await Promise.all([
        fixturePostReply(receiver, "change_delivery_line", () => confirm.click(), { replaceReplyStatus: 503 }),
        receiver.waitForResponse(response => response.ok() && listRead(new URL(response.url())) && stale),
      ]);
      assert.equal(committed.body.id, draft.data.id);
      const staleRows = (await staleReply.json()).message.lines;
      assert(staleRows.every(line => line.result === null), "Both lines must still appear unposted in the deliberately stale read.");
      const notice = shared.locator('[data-test="delivery-saved-readback"]');
      const reference = shared.locator('[data-test="delivery-receipt-reference"]');
      await notice.waitFor();
      assert.match(await notice.innerText(), /couldn't verify the stock confirmation/);
      const locked = await confirm.isDisabled() && await save.isDisabled() && await reference.count() === 0 && sent === 1;
      const pendingRef = notice.locator('[data-test="delivery-uncertain-reference"]');
      const correctPendingRef = await pendingRef.textContent() === committed.data.request.operation_ref &&
        await pendingRef.getAttribute("dir") === "ltr" &&
        committed.data.request.operation_ref === draft.data.request.operation_ref;
      const [refreshed] = await Promise.all([
        receiver.waitForResponse(response => response.ok() && listRead(new URL(response.url()))),
        notice.locator('[data-test="delivery-saved-read-retry"]').click(),
      ]);
      await reference.waitFor();
      await notice.waitFor({ state: "detached" });
      const rows = (await refreshed.json()).message.lines;
      const first = rows.find(row => row.id === draft.data.id);
      const untouched = rows.find(row => row.id === next.data.id);
      check("real: shared Receiving shows only the unresolved operation reference until the receipt is read back",
        correctPendingRef && await pendingRef.count() === 0 && sent === 1);
      check(proof, locked && rows.length === 2 && !!first?.result?.movement_id &&
        first.result.movement_id === committed.data.result.movement_id && untouched?.result === null &&
        untouched.revision === next.data.revision && sent === 1 && await reference.count() === 1 &&
        await reference.textContent() === first.result.movement_id && (await confirm.textContent()).includes("(1)"));

      // A separately authenticated and explicitly assigned fixture supervisor does not reuse the receiver's session.
      const approver = await smokeContext({ ignoreHTTPSErrors: true, locale: "en-US" });
      const supervising = await smokeContext({ ignoreHTTPSErrors: true, locale: "ar", viewport: { width: 390, height: 844 } });
      let revoke;
      let handoffPassed = false;
      const handoffProof = "real: the separate receiving supervisor matches one exact movement without posting its identical twin";
      try {
        const login = async (ctx, user) => {
          const candidate = await ctx.newPage();
          await candidate.goto(BASE + "/smartstock");
          await candidate.fill('[data-test="usr"]', user);
          await candidate.fill('[data-test="pwd"]', PASSWORD);
          await candidate.click('[data-test="signin-submit"]');
          await candidate.locator('[data-test="dashboard"]').waitFor();
          return candidate;
        };
        const owner = await login(approver, "owner@smartstock.example.com");
        const supervisorUser = USER === "single-receiver@smartstock.example.com"
          ? "both-receiver@smartstock.example.com" : "single-receiver@smartstock.example.com";
        revoke = await fixtureReceivingSupervisor(owner, company, supervisorUser, draft.body.warehouse);
        const supervisorPage = await login(supervising, supervisorUser);
        handoffPassed = await checkSupervisorReceiptHandoff(supervisorPage, {
          base: BASE, company, warehouse: draft.body.warehouse, shelf: receiptScope.location_id,
          delivery: draft.body.delivery, operation: committed.data.request.operation_ref,
          movement: committed.data.result.movement_id, twin: next.data.request.operation_ref,
        }) && sent === 1;
      } catch (error) {
        console.log("separate receiving supervisor fixture failed:", String(error).slice(0, 500));
      } finally {
        try { await revoke?.(); }
        catch (error) {
          handoffPassed = false;
          console.log("receiving supervisor fixture cleanup failed:", String(error).slice(0, 500));
        } finally { await Promise.all([supervising.close(), approver.close()]); }
      }
      check(handoffProof, handoffPassed);
    } finally {
      receiver.off("request", countConfirm);
      await receiver.unroute(listRead, returnStale);
    }
  } catch (error) {
    console.log("uncertain shared receipt fixture failed:", { sent, stale }, String(error).slice(0, 500));
    check(proof, false);
  } finally {
    await receiver.close();
  }
}

// Reconnect without writing any stock: both queued changes are still shared drafts.
if (results.every(([, ok]) => ok)) {
  const proof = "real: reconnecting two offline receiving drafts waits for both without confirming stock";
  const isolated = await smokeContext({ ignoreHTTPSErrors: true, locale: "en-US",
    viewport: { width: 900, height: 1100 }, storageState: await context.storageState() });
  const receiver = await isolated.newPage();
  let writes = 0, stale = false, wrongReference = false, substituteReference = false;
  try {
    assert.match(SITE, /^fixture-[a-z0-9-]+-a\.smartstock\.localhost$/);
    const company = receiptScope.company_id;
    await receiver.goto(`${BASE}/smartstock/#/${company}/receiving`);
    await receiver.bringToFront();
    await receiver.locator('[data-test="locale"]').selectOption("en");
    const shared = receiver.locator(".delivery");
    await shared.locator("summary").click();
    await Promise.all([
      receiver.waitForResponse(response => response.ok() && new URL(response.url()).pathname.endsWith(".receiving_draft_key")),
      shared.locator('[data-test="delivery-shelf"]').selectOption(receiptScope.location_id),
    ]);
    const [opened] = await Promise.all([
      receiver.waitForResponse(response => response.ok() && new URL(response.url()).pathname.endsWith(".delivery_lines")),
      shared.locator("button").first().click(),
    ]);
    const destination = new URL(opened.url());
    const sameDelivery = url => url.origin === destination.origin && url.pathname === destination.pathname &&
      url.searchParams.get("company_id") === company && url.searchParams.get("warehouse") === destination.searchParams.get("warehouse") &&
      url.searchParams.get("delivery") === destination.searchParams.get("delivery");
    const queued = shared.locator('[data-test="queued-scans"]');
    const save = shared.locator('[data-test="delivery-save"]');
    await isolated.setOffline(true);
    for (let count = 1; count <= 2; count++) {
      await shared.locator('[data-test="delivery-product"]').selectOption(receiptScope.product_id);
      await save.click();
      await queued.locator("article").nth(count-1).waitFor();
    }

    const observedCommands = [];
    const countWrites = request => {
      if (isFixturePost(request, "change_delivery_line")) {
        writes++;
        observedCommands.push(request.postDataJSON().action);
      }
    };
    const returnPartialList = async route => {
      if (writes !== 2 || (stale && !substituteReference)) return route.continue();
      const response = await route.fetch();
      assert.ok(response.ok());
      const body = await response.json();
      assert.equal(body.message.lines.length, 2);
      assert(body.message.lines.every(line => line.result === null));
      if (substituteReference) {
        substituteReference = false;
        wrongReference = true;
        body.message.lines[1].request.operation_ref = "fixture-unrelated-draft-reference";
      } else {
        body.message.lines = body.message.lines.slice(0, 1);
        stale = true;
      }
      await route.fulfill({ response, json: body });
    };
    receiver.on("request", countWrites);
    await receiver.route(sameDelivery, returnPartialList);
    try {
      const [partial] = await Promise.all([
        receiver.waitForResponse(response => response.ok() && sameDelivery(new URL(response.url())) && stale),
        isolated.setOffline(false),
      ]);
      assert.equal((await partial.json()).message.lines.length, 1);
      await queued.waitFor({state:"hidden"});
      const notice = shared.locator('[data-test="delivery-saved-readback"]');
      const confirm = shared.locator('[data-test="delivery-confirm-mine"]');
      await notice.waitFor();
      assert.match(await notice.innerText(), /The line change was saved/);
      const locked = await confirm.isDisabled() && await save.isDisabled();
      substituteReference = true;
      await Promise.all([
        receiver.waitForResponse(response => response.ok() && sameDelivery(new URL(response.url())) && wrongReference),
        notice.locator('[data-test="delivery-saved-read-retry"]').click(),
      ]);
      await notice.waitFor();
      check("real: the offline draft guard rejects an unrelated reference on the otherwise matching line",
        wrongReference && writes === 2 && await confirm.isDisabled());
      const [fresh] = await Promise.all([
        receiver.waitForResponse(response => response.ok() && sameDelivery(new URL(response.url()))),
        notice.locator('[data-test="delivery-saved-read-retry"]').click(),
      ]);
      const { lines } = (await fresh.json()).message;
      await shared.locator("article").nth(1).waitFor();
      await notice.waitFor({state:"detached"});
      check(proof, locked && await confirm.isEnabled() && writes === 2 &&
        observedCommands.join(",") === "add,add" && lines.length === 2 &&
        lines.every(line => line.result === null && line.request.product_id === receiptScope.product_id));
    } finally {
      receiver.off("request", countWrites);
      await receiver.unroute(sameDelivery, returnPartialList);
    }
  } catch (error) {
    console.log("offline shared readback fixture failed:", { writes, stale, wrongReference }, String(error).slice(0, 500));
    check(proof, false);
  } finally {
    await isolated.close();
  }
}

await browser.close();
dns.lookup = lookup;
const failed = results.filter(([, ok]) => !ok);
console.log(`${results.length - failed.length}/${results.length} real-backend checks passed`);
if (failed.length) process.exit(1);
