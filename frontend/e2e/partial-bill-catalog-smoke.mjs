import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { chromium } from "playwright-core";

const scenario = process.env.PARTIAL_CATALOG_CASE ?? "review";
assert.ok(["review", "native-preview", "multi-rate-preview"].includes(scenario));
const combined = scenario === "multi-rate-preview";
const nativePreview = scenario !== "review";
const subtotal = combined ? "64.00" : "40.00";
const grandTotal = combined ? "70.40" : "44.00";
const site = nativePreview ? "fixture-partial-bill-preview-ci-a.smartstock.localhost" : "fixture-partial-bill-ui-ci-a.smartstock.localhost";
const company = "a0000000-0000-4000-8000-000000000001";
const method = "/api/method/smartstock.api.v1.review_partial_supplier_bills";
const previewMethod = "/api/method/smartstock.api.v1.preview_partial_supplier_bill";
const previewReference = "BROWSER-NATIVE-PREVIEW-ONLY";
const { PARTIAL_CATALOG_PORT: port, PARTIAL_CATALOG_ORDER: order, PARTIAL_CATALOG_PASSWORD_FILE: passwordFile } = process.env;
assert.match(port ?? "", /^[0-9]{1,5}$/);
assert.ok(Number(port) >= 1 && Number(port) <= 65535);
assert.match(order ?? "", /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i);
assert.ok(passwordFile);
const password = readFileSync(passwordFile, "utf8").trim();
assert.ok(/^[0-9a-f]{64}$/.test(password), "Expected the disposable site fixture password format.");
const home = new URL(`https://${site}:${port}/smartstock?company=${company}#/${company}/catalog`);
const browser = await chromium.launch({
  executablePath: process.env.CHROME ?? "/usr/bin/google-chrome",
  args: ["--no-sandbox", `--host-resolver-rules=MAP ${site} 127.0.0.1`],
});

async function session(login, expectedRole) {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, locale: "en-US",
    ignoreHTTPSErrors: true, serviceWorkers: "block" });
  context.setDefaultTimeout(15000);
  await context.addInitScript(() => localStorage.setItem("smartstock:locale", "en"));
  let loginRequests = 0;
  const previewRequests = [];
  const blocked = [];
  await context.route("**/*", route => {
    const request = route.request(), url = new URL(request.url());
    if (url.origin === home.origin && (request.method() === "GET" || request.method() === "HEAD")) return route.continue();
    if (url.origin === home.origin && request.method() === "POST" && url.pathname === "/api/method/login" && loginRequests === 0) {
      loginRequests++;
      return route.continue();
    }
    if (nativePreview && url.origin === home.origin && request.method() === "POST" && url.pathname === previewMethod
      && !url.search && previewRequests.length === 0) {
      const body = request.postDataJSON();
      if (body.company_id === company && body.order_id === order && body.reference === previewReference
        && Array.isArray(body.lines) && body.lines.length === (combined ? 2 : 1)
        && body.lines.every(line => typeof line.receipt_line_id === "string")
        && body.lines.map(line => line.quantity).sort().join(",") === (combined ? "2,4" : "4")) {
        previewRequests.push(body);
        return route.continue();
      }
    }
    blocked.push(request.method());
    return route.abort("blockedbyclient");
  });
  const page = await context.newPage();
  const start = new URL(home);
  if (expectedRole !== "Administrator") start.hash = `#/${company}/stock`;
  await page.goto(start.href);
  await page.locator('[data-test="usr"]').fill(login);
  await page.locator('[data-test="pwd"]').fill(password);
  await page.locator('[data-test="signin-submit"]').click();
  if (expectedRole === "Administrator") await page.click('[data-test="catalog-tab-orders"]');
  await page.locator(expectedRole === "Administrator" ? '[data-test="supplier-order-search"]' : '[data-test="stock-filter"]').waitFor();
  const ctx = await page.evaluate(async companyId => {
    const response = await fetch("/api/method/smartstock.api.v1.context?" + new URLSearchParams({ company_id: companyId }), { cache: "no-store" });
    return (await response.json()).message;
  }, company);
  assert.equal(loginRequests, 1);
  assert.equal(ctx.user.login, login);
  assert.equal(ctx.company_id, company);
  assert.equal(ctx.companies.find(r => r.company_id === company)?.role, expectedRole);
  return { context, page, blocked, previewRequests };
}
async function checkNativePreview(finance, viewer, panel, reviewResponse) {
  const { message: review } = await reviewResponse.json();
  assert.equal(review.native_preview_available, true);
  assert.equal(review.invoices.length, 1);
  assert.equal(review.invoices[0].reference, "BROWSER-PREVIEW-PREVIOUS-BILL");
  const lot = review.receipt_lines.find(row => row.received_quantity === 6);
  assert.ok(lot);
  const later = review.receipt_lines.find(row => row.received_quantity === 2);
  assert.equal(review.receipt_lines.length, combined ? 2 : 1);
  assert.deepEqual([lot.billed_quantity, lot.unbilled_quantity], [2, 4]);
  if (combined) assert.deepEqual([later.billed_quantity, later.unbilled_quantity], [0, 2]);
  const field = panel.locator('[data-test="partial-bill-reviewed-lot"]').filter({ hasText: lot.stock_entry })
    .locator('[data-test="partial-bill-native-qty"]');
  await field.waitFor();
  if (combined) await panel.locator('[data-test="partial-bill-reviewed-lot"]').filter({ hasText: later.stock_entry })
    .locator('[data-test="partial-bill-native-qty"]').fill("٢");
  await panel.locator('[data-test="partial-bill-native-reference"]').fill(previewReference);
  const previewButton = panel.locator('[data-test="partial-bill-native-preview"]');
  await field.fill("5");
  await previewButton.click();
  await panel.getByRole("alert").waitFor();
  assert.equal(finance.previewRequests.length, 0);
  await field.fill("٤");
  const [response] = await Promise.all([
    finance.page.waitForResponse(r => new URL(r.url()).origin === home.origin && new URL(r.url()).pathname === previewMethod
      && r.request().method() === "POST"),
    previewButton.click(),
  ]);
  assert.equal(response.status(), 200);
  const { message: preview } = await response.json();
  assert.equal(preview.posted, false);
  assert.equal(preview.receipt_subtotal, subtotal);
  assert.equal(preview.native_grand_total, grandTotal);
  assert.equal("confirmation" in preview, false);
  const selected = [{ receipt_line_id: lot.receipt_line_id, quantity: 4 }];
  if (combined) selected.push({ receipt_line_id: later.receipt_line_id, quantity: 2 });
  assert.equal(finance.previewRequests.length, 1);
  const request = finance.previewRequests[0];
  assert.deepEqual({ ...request, lines: [...request.lines].sort((a, b) => a.quantity - b.quantity) },
    { company_id: company, order_id: order, reference: previewReference, lines: selected.sort((a, b) => a.quantity - b.quantity) });
  const output = panel.locator('[data-test="partial-bill-native-result"]');
  await output.waitFor();
  const displayed = output.locator('[data-test="partial-bill-native-result-line"]');
  assert.equal(await displayed.count(), combined ? 2 : 1);
  const details = await displayed.filter({ hasText: lot.stock_entry }).innerText();
  assert.ok(details.includes(lot.stock_entry), "The verified receipt movement must remain identifiable.");
  assert.ok(details.includes("SYNTH-NATIVE-BILL-PREVIEW"), "The selected item SKU must be visible.");
  assert.match(details, /Quantity:\s*4(?![0-9])/);
  assert.match(details, /Original unit rate:\s*10(?:\.0+)? EUR/);
  assert.match(details, /Line subtotal:\s*40\.00 EUR/);
  assert.doesNotMatch(details, /44\.00 EUR/);
  if (combined) {
    const laterDetails = await displayed.filter({ hasText: later.stock_entry }).innerText();
    assert.ok(laterDetails.includes("SYNTH-NATIVE-BILL-PREVIEW"));
    assert.match(laterDetails, /Quantity:\s*2(?![0-9])/);
    assert.match(laterDetails, /Original unit rate:\s*12(?:\.0+)? EUR/);
    assert.match(laterDetails, /Line subtotal:\s*24\.00 EUR/);
    assert.doesNotMatch(laterDetails, /70\.40 EUR/);
  }
  const totalText = (await output.innerText()).replace(/\s+/g, " ");
  assert.ok(totalText.includes(`Subtotal before tax and charges: ${subtotal} EUR`));
  assert.ok(totalText.includes(`ERPNext estimated total including tax: ${grandTotal} EUR`));
  assert.equal(await finance.page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);

  assert.equal(await viewer.page.locator('[data-test="partial-bill-native-controls"]').count(), 0);
  const denied = await viewer.page.evaluate(async ({ previewMethod, body }) => {
    const reply = await fetch(previewMethod, { method: "POST", cache: "no-store", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-Frappe-CSRF-Token": window.csrf_token || "" },
      body: JSON.stringify(body) });
    const data = await reply.json();
    return { status: reply.status, code: data.error?.code, total: data.message?.native_grand_total ?? null };
  }, { previewMethod, body: finance.previewRequests[0] });
  assert.deepEqual(denied, { status: 403, code: "permission_denied", total: null });
  assert.equal(viewer.previewRequests.length, 1);
  assert.deepEqual([...finance.blocked, ...viewer.blocked], []);
  console.log("PASS dedicated Catalog shows exact native preview total only for authorized fixture Finance");
  console.log("PASS native Catalog preview shows exact receipt SKU quantity original rate and subtotal separately from tax");
  if (combined) console.log("PASS browser shows two exact receipt lines at different original rates and the EUR 70.40 native estimate");
}

try {
  const finance = await session("administrator@smartstock.example.com", "Administrator");
  const viewer = await session("viewer@smartstock.example.com", "Viewer");
  try {
    const exactRead = r => {
      const url = new URL(r.url());
      return url.origin === home.origin && url.pathname === method && r.request().method() === "GET"
        && url.searchParams.get("company_id") === company && url.searchParams.get("order_id") === order;
    };
    await finance.page.locator('[data-test="supplier-order-search"]').fill(order);
    const [read] = await Promise.all([
      finance.page.waitForResponse(exactRead),
      finance.page.locator('[data-test="partial-bill-review-open"]').click(),
    ]);
    assert.equal(read.status(), 200);
    const panel = finance.page.locator('[data-test="partial-bill-review"]');
    if (nativePreview) {
      await checkNativePreview(finance, viewer, panel, read);
    } else {
      await checkExistingBills(finance, viewer, panel);
    }
  } finally {
    await Promise.all([finance.context.close(), viewer.context.close()]);
  }
} finally {
  await browser.close();
}

async function checkExistingBills(finance, viewer, panel) {
  const bills = panel.locator('[data-test="partial-bill-reviewed-invoice"]');
  await bills.nth(1).waitFor();
  assert.equal(await bills.count(), 2);
  assert.match(await bills.nth(0).innerText(), /BROWSER-FIXTURE-BILL-A.*Outstanding 400\.00 EUR/s);
  assert.match(await bills.nth(1).innerText(), /BROWSER-FIXTURE-BILL-B.*Outstanding 440\.00 EUR/s);
  const lots = panel.locator('[data-test="partial-bill-reviewed-lot"]');
  assert.equal(await lots.count(), 2);
  const labels = await lots.allInnerTexts();
  assert.ok(labels.some(label => label.includes("Received 6 · Billed 6 · Still unbilled 0")));
  assert.ok(labels.some(label => label.includes("Received 4 · Billed 4 · Still unbilled 0")));
  assert.equal(await panel.locator('form, [data-test="supplier-payment-submit"]').count(), 0);
  assert.equal(await finance.page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);

  assert.equal(await viewer.page.locator('[data-test="partial-bill-review-open"]').count(), 0);
  const denied = await viewer.page.evaluate(async ({ method, company, order }) => {
    const reply = await fetch(method + "?" + new URLSearchParams({ company_id: company, order_id: order }), { cache: "no-store" });
    const data = await reply.json();
    return { status: reply.status, code: data.error?.code, hasBills: !!data.message?.invoices };
  }, { method, company, order });
  assert.deepEqual(denied, { status: 403, code: "permission_denied", hasBills: false });
  assert.deepEqual([...finance.blocked, ...viewer.blocked], []);
  console.log("PASS actual Catalog displays two native partial bill balances by authorized GET and denies a viewer");
}
