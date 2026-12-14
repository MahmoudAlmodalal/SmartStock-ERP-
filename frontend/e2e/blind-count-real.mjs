import assert from "node:assert/strict";
import { fixturePostReply } from "./count-recovery.mjs";

const COMPANY = "a0000000-0000-4000-8000-000000000001";
const LOCATION = "a0000000-0000-4000-8003-000000000001";
const OTHER_LOCATION = "a0000000-0000-4000-8003-000000000003";
const NORTH = "المستودع الشمالي";
const SOUTH = "المستودع الجنوبي";
const PRODUCT = "a0000000-0000-4000-8002-000000000001";
const field = (name) => '[data-test="blind-count-' + name + '"]';
const methodPath = "/api/method/smartstock.api.v1.";
const uuid = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i;

const inventory = (observer) => observer.evaluate(async ({ company_id, location_id, product_id, methodPath }) => {
  const params = new URLSearchParams({ company_id, location_id, product_id, page_size: "100" });
  const read = async method => {
    const response = await fetch(methodPath + method + "?" + params, { credentials: "same-origin", cache: "no-store" });
    if (!response.ok) throw new Error("Fixture comparison failed: HTTP " + response.status);
    return (await response.json()).message;
  };
  const [balances, movements] = await Promise.all([read("list_balances"), read("list_movements")]);
  return { balances: balances.balances, movements: movements.movements, total: movements.total };
}, { company_id: COMPANY, location_id: LOCATION, product_id: PRODUCT, methodPath });

export async function runBlindCountSmoke({ context, stockObserver, base, check, shots, verifyEvidence, ageLease }) {
  const before = await inventory(stockObserver);
  const page = await context.newPage();
  const reads = [];
  const posts = [];
  page.on("request", (request) => {
    const path = new URL(request.url()).pathname;
    if (!path.startsWith(methodPath)) return;
    if (request.method() === "GET") reads.push(path.slice(methodPath.length));
    if (request.method() === "POST") posts.push(path.slice(methodPath.length));
  });
  try {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(base + "/smartstock#/" + COMPANY + "/blindCount");
    await page.locator(field("workspace")).waitFor();
    await page.locator('[data-test="locale"]').selectOption("ar");
    await page.locator('html[lang="ar"][dir="rtl"]').waitFor({ state: "attached" });
    const shelf = page.locator(field("shelf"));
    await shelf.selectOption(LOCATION);
    const shownShelves = await shelf.locator("option").evaluateAll(options => options.map(option => [option.value, option.textContent]));
    assert.match(shownShelves.find(([id]) => id === LOCATION)?.[1] ?? "", new RegExp(NORTH + ".*A-01"));
    assert.match(shownShelves.find(([id]) => id === OTHER_LOCATION)?.[1] ?? "", new RegExp(SOUTH + ".*A-01"));
    await page.locator(field("product")).selectOption(PRODUCT);
    const previewReply = page.waitForResponse(r => new URL(r.url()).pathname === methodPath + "preview_blind_count_scope");
    await page.locator(field("preview")).click();
    const preview = await previewReply;
    assert.equal(preview.status(), 200);
    const scope = (await preview.json()).message;
    assert.deepEqual(Object.keys(scope).sort(), ["location_code", "location_id", "location_label", "product_id", "sku", "unit_code", "warehouse_id", "warehouse_name"]);
    assert.equal(scope.location_id, LOCATION);
    assert.equal(scope.product_id, PRODUCT);
    assert.equal(scope.sku, "RAM-001");
    assert.equal(scope.warehouse_name, NORTH);
    await page.locator(field("scope")).waitFor();
    assert.equal(await page.locator(field("scope-warehouse") + " bdi").innerText(), NORTH);
    assert.equal(await page.locator(field("scope-sku") + " bdi").innerText(), "RAM-001");
    check("real: the blind route opens the exact shelf and SKU without returning the stock balance", true);

    const opened = await fixturePostReply(page, "start_blind_count", () => page.click(field("start")), { loseReply: true });
    assert.deepEqual(Object.keys(opened.data).sort(), ["baseline_id", "state"]);
    assert.match(opened.data.baseline_id, uuid);
    await page.locator(field("retry-start")).waitFor();
    await page.reload();
    const reopened = await fixturePostReply(page, "start_blind_count", () => page.click(field("retry-start")));
    assert.deepEqual(reopened.body, opened.body);
    assert.equal(reopened.data.baseline_id, opened.data.baseline_id);
    await page.locator('html[lang="ar"][dir="rtl"]').waitFor({ state: "attached" });
    const recovery = page.locator(field("recovery-scope"));
    const code = recovery.locator(field("scope-sku") + " bdi");
    await recovery.waitFor();
    assert.equal(await recovery.locator(field("scope-warehouse") + " bdi").innerText(), NORTH);
    assert.equal(await code.innerText(), "RAM-001");
    assert.equal(await code.evaluate(element => getComputedStyle(element).direction), "ltr");
    assert.ok(await recovery.evaluate(element => element.scrollWidth <= element.clientWidth));
    check("real: the Arabic mobile workspace distinguishes same-code warehouses and preserves the isolated SKU after reload", true);
    check("real: reload recovers the exact blind-count start after the browser loses its response", true);

    const count = page.locator(field("observed"));
    await count.fill("٠");
    const state = (value) => page.locator(field("state") + '[data-state="' + value + '"]');
    ageLease(opened.data.baseline_id, "warn");
    for (let attempt = 0; attempt < 2; attempt += 1) {
      await page.reload();
      await state("idle_warning").waitFor();
      assert.equal(await count.inputValue(), "٠");
    }
    assert.ok(!posts.includes("resume_blind_count"));
    check("real: reopening after eleven idle minutes warns without renewing the blind-count lease", true);

    ageLease(opened.data.baseline_id, "expire");
    await page.reload();
    await state("expired").waitFor();
    assert.equal(await page.locator(field("save")).count(), 0);
    assert.ok(!posts.includes("save_first_blind_count"));
    const resumed = await fixturePostReply(page, "resume_blind_count", () => page.click(field("resume")));
    assert.deepEqual(resumed.body, { company_id: COMPANY, baseline_id: opened.data.baseline_id });
    assert.deepEqual(resumed.data, { state: "active" });
    await count.waitFor();
    assert.equal(await count.inputValue(), "٠");
    assert.equal(posts.filter(name => name === "resume_blind_count").length, 1);
    check("real: an expired lease requires explicit revalidation and retains the unsent count", true);

    const saved = await fixturePostReply(page, "save_first_blind_count", () => page.click(field("save")), { loseReply: true });
    assert.deepEqual(Object.keys(saved.data), ["attempt_id"]);
    assert.match(saved.data.attempt_id, uuid);
    assert.equal(saved.body.quantity, 0);
    assert.equal(saved.body.baseline_id, opened.data.baseline_id);
    await page.locator(field("retry-save")).waitFor();
    await page.reload();
    const retried = await fixturePostReply(page, "save_first_blind_count", () => page.click(field("retry-save")));
    assert.deepEqual(retried, saved);
    await page.locator(field("recorded")).waitFor();
    assert.equal(await page.locator(field("observed")).count(), 0);
    check("real: an unsent zero survives reload and an acknowledged save replay records it exactly once", true);

    const recount = (name) => page.locator('[data-test="blind-recount-' + name + '"]');
    await recount("begin").waitFor();
    await recount("begin").click();
    await recount("observed").waitFor();
    assert.equal(await recount("observed").inputValue(), "");
    assert.equal(await page.locator(field("observed")).count(), 0);
    const workspace = page.locator('[data-test="blind-recount"]');
    assert.equal(await workspace.locator("input").count(), 1);
    check("real: the mandatory recount opens a blank field and does not reveal the first observation", true);

    await recount("observed").fill("٢");
    const recounted = await fixturePostReply(page, "save_blind_recount", () => recount("save").click(), { loseReply: true });
    assert.deepEqual(Object.keys(recounted.data), ["attempt_id"]);
    assert.match(recounted.data.attempt_id, uuid);
    assert.equal(recounted.body.baseline_id, opened.data.baseline_id);
    assert.equal(recounted.body.quantity, 2);
    assert.notEqual(recounted.data.attempt_id, saved.data.attempt_id);
    assert.notEqual(recounted.body.operation_reference, saved.body.operation_reference);
    await recount("retry").waitFor();
    assert.equal(await page.locator(field("clear")).count(), 0);
    await page.reload();
    const recountReplay = await fixturePostReply(page, "save_blind_recount", () => recount("retry").click());
    assert.deepEqual(recountReplay, recounted);
    await recount("recorded").waitFor();
    verifyEvidence(opened.data.baseline_id, saved.data.attempt_id, recounted.data.attempt_id);
    check("real: replayed blind recount records once and leaves a disagreement pending investigation", true);

    assert.ok(reads.includes("blind_count_status"));
    assert.ok(reads.includes("blind_recount_status"));
    assert.deepEqual(reads.filter(name => /^(list_balances|list_movements|list_counts|list_shelf_contents)$/.test(name)), []);
    assert.deepEqual(await inventory(stockObserver), before);
    check("real: the blind screen never requested stock totals and did not change the stock ledger", true);
    await page.screenshot({ path: shots + "/real-blind-count-recorded.png", fullPage: true });
  } catch (error) {
    try { await page.screenshot({ path: shots + "/real-blind-count-failed.png", fullPage: true }); } catch {}
    throw error;
  } finally {
    await page.close();
  }
}
