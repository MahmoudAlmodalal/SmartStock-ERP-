import assert from "node:assert/strict";
import { fixturePostReply } from "./count-recovery.mjs";

const COMPANY = "a0000000-0000-4000-8000-000000000001";
const LOCATION = "a0000000-0000-4000-8003-000000000001";
const HANDOFF_LOCATION = "a0000000-0000-4000-8003-000000000002";
const OTHER_LOCATION = "a0000000-0000-4000-8003-000000000003";
const NORTH = "المستودع الشمالي";
const SOUTH = "المستودع الجنوبي";
const PRODUCT = "a0000000-0000-4000-8002-000000000001";
const field = (name) => '[data-test="blind-count-' + name + '"]';
const methodPath = "/api/method/smartstock.api.v1.";
const uuid = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i;

const inventory = (observer, location = LOCATION) => observer.evaluate(async ({ company_id, location_id, product_id, methodPath }) => {
  const params = new URLSearchParams({ company_id, location_id, product_id, page_size: "100" });
  const read = async method => {
    const response = await fetch(methodPath + method + "?" + params, { credentials: "same-origin", cache: "no-store" });
    if (!response.ok) throw new Error("Fixture comparison failed: HTTP " + response.status);
    return (await response.json()).message;
  };
  const [balances, movements] = await Promise.all([read("list_balances"), read("list_movements")]);
  return { balances: balances.balances, movements: movements.movements, total: movements.total };
}, { company_id: COMPANY, location_id: location, product_id: PRODUCT, methodPath });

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
    const recountReadsBefore = reads.filter(name => name === "blind_recount_status").length;
    const postsBeforeReturn = posts.length;
    await page.evaluate(() => window.dispatchEvent(new Event("pagehide")));
    await recount("observed").waitFor({ state: "detached" });
    await recount("save").waitFor({ state: "detached" });
    const returned = page.waitForResponse(response =>
      response.request().method() === "GET" && new URL(response.url()).pathname === methodPath + "blind_recount_status");
    await page.evaluate(() => {
      window.dispatchEvent(new Event("pageshow"));
      document.dispatchEvent(new Event("visibilitychange"));
    });
    const fresh = await returned;
    assert.equal(fresh.status(), 200);
    const freshScope = new URL(fresh.url()).searchParams;
    assert.equal(freshScope.get("company_id"), COMPANY);
    assert.equal(freshScope.get("baseline_id"), opened.data.baseline_id);
    await recount("observed").waitFor();
    assert.equal(await recount("observed").inputValue(), "٢");
    assert.equal(reads.filter(name => name === "blind_recount_status").length, recountReadsBefore + 1);
    assert.equal(posts.length, postsBeforeReturn);
    check("real: the Arabic phone rechecks the same blind recount on return and keeps the unsent observation", true);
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

export async function runBlindRecountHandoff({ original, assigned, stockObserver, base, check, shots, verifyEvidence }) {
  const before = await inventory(stockObserver, HANDOFF_LOCATION);
  const first = await original.newPage();
  const next = await assigned.newPage();
  const target = base + "/smartstock#/" + COMPANY + "/blindCount";
  const chosen = { company_id: COMPANY, location_id: HANDOFF_LOCATION, product_id: PRODUCT };
  const reads = [];
  next.on("request", request => {
    const path = new URL(request.url()).pathname;
    if (path.startsWith(methodPath) && request.method() === "GET") reads.push(path.slice(methodPath.length));
  });
  async function preview(page) {
    await page.goto(target);
    await page.locator(field("workspace")).waitFor();
    await page.locator(field("shelf")).selectOption(HANDOFF_LOCATION);
    await page.locator(field("product")).selectOption(PRODUCT);
    await page.locator(field("preview")).click();
    await page.locator(field("scope")).waitFor();
    assert.match(await page.locator(field("scope-shelf")).innerText(), /B-03/);
  }
  try {
    await preview(first);
    const opened = await fixturePostReply(first, "start_blind_count", () => first.click(field("start")));
    assert.deepEqual(Object.keys(opened.data).sort(), ["baseline_id", "state"]);
    await first.fill(field("observed"), "0");
    const counted = await fixturePostReply(first, "save_first_blind_count", () => first.click(field("save")));
    await first.locator(field("recorded")).waitFor();
    await first.close();

    await preview(next);
    assert.equal(await next.locator(field("recorded")).count(), 0);
    // The second worker is assigned only to North; the A-01 in South is not accessible.
    const unauthorized = await next.evaluate(async ({ params, path }) => {
      const response = await fetch(path + "find_blind_recount?" + new URLSearchParams(params), { credentials: "same-origin" });
      return { status: response.status, code: (await response.json()).error?.code };
    }, { params: { ...chosen, location_id: OTHER_LOCATION }, path: methodPath });
    assert.deepEqual(unauthorized, { status: 403, code: "permission_denied" });

    const found = next.waitForResponse(r => new URL(r.url()).pathname === methodPath + "find_blind_recount");
    await next.click(field("find-recount"));
    const response = await found;
    const result = (await response.json()).message;
    assert.equal(response.status(), 200);
    assert.deepEqual(Object.keys(result).sort(), ["baseline_id", "scope", "state"]);
    assert.equal(result.baseline_id, opened.data.baseline_id);
    assert.equal(result.scope.location_id, HANDOFF_LOCATION);
    assert.equal(result.scope.product_id, PRODUCT);
    const recount = name => next.locator('[data-test="blind-recount-' + name + '"]');
    await recount("begin").click();
    const input = recount("observed");
    assert.equal(await input.inputValue(), "");
    check("real: a different assigned worker finds the exact blind recount while an unassigned shelf is denied", true);

    await input.fill("2");
    await next.reload();
    assert.equal(await input.inputValue(), "2");
    const saved = await fixturePostReply(next, "save_blind_recount", () => recount("save").click(), { loseReply: true });
    assert.equal(saved.body.baseline_id, opened.data.baseline_id);
    assert.equal(saved.body.quantity, 2);
    await recount("retry").waitFor();
    assert.equal(await next.locator(field("leave-handoff")).count(), 0);
    await next.reload();
    const replayed = await fixturePostReply(next, "save_blind_recount", () => recount("retry").click());
    assert.deepEqual(replayed, saved);
    await recount("recorded").waitFor();
    verifyEvidence(opened.data.baseline_id, counted.data.attempt_id, saved.data.attempt_id);
    assert.deepEqual(await inventory(stockObserver, HANDOFF_LOCATION), before);
    assert.deepEqual(reads.filter(name => /^(list_balances|list_movements|list_counts|list_shelf_contents)$/.test(name)), []);
    check("real: the second worker recovers their recount once and leaves the inventory unchanged", true);
    await next.screenshot({ path: shots + "/real-blind-count-handoff.png", fullPage: true });
  } catch (error) {
    try { await next.screenshot({ path: shots + "/real-blind-count-handoff-failed.png", fullPage: true }); } catch {}
    throw error;
  } finally {
    await Promise.all([first.close(), next.close()]);
  }
}

export async function runBlindReviewSmoke({ supervisor, counter, stockObserver, base, check, shots, prepareZeroRehearsal }) {
  const before = await inventory(stockObserver, HANDOFF_LOCATION);
  const expected = Number(before.balances[0]?.total_quantity ?? 0);
  assert.ok(Number.isInteger(expected) && expected >= 5);
  const page = await supervisor.newPage();
  const deniedPage = await counter.newPage();
  const target = base + "/smartstock#/" + COMPANY + "/blindCount";
  const chosen = { company_id: COMPANY, location_id: HANDOFF_LOCATION, product_id: PRODUCT };
  const review = (on, name) => on.locator('[data-test="blind-review-' + name + '"]');
  const calls = [];
  page.on("request", (request) => {
    const path = new URL(request.url()).pathname;
    if (path.startsWith(methodPath)) calls.push([request.method(), path.slice(methodPath.length)]);
  });

  async function select(pageForScope) {
    await pageForScope.goto(target);
    await pageForScope.locator(field("workspace")).waitFor();
    await pageForScope.locator(field("shelf")).selectOption(HANDOFF_LOCATION);
    await pageForScope.locator(field("product")).selectOption(PRODUCT);
    await pageForScope.locator(field("preview")).click();
    await pageForScope.locator(field("scope")).waitFor();
  }

  try {
    await select(deniedPage);
    assert.equal(await review(deniedPage, "open").count(), 0);
    const denied = await deniedPage.evaluate(async ({ params, path }) => {
      const response = await fetch(path + "find_blind_count_review?" + new URLSearchParams(params), { credentials: "same-origin" });
      const result = await response.json();
      return { status: response.status, code: result.error?.code, hasProof: result.message?.expected_quantity !== undefined,
        hasReservations: result.message?.reservation_context !== undefined };
    }, { params: chosen, path: methodPath });
    assert.deepEqual(denied, { status: 403, code: "permission_denied", hasProof: false, hasReservations: false });
    await deniedPage.close();
    check("real: a counting account cannot open the independent review or read its evidence directly", true);

    await select(page);
    await review(page, "open").waitFor();
    assert.equal(await review(page, "evidence").count(), 0);
    assert.ok(!calls.some(([, method]) => method === "find_blind_count_review"));
    const matched = page.waitForResponse(r => new URL(r.url()).pathname === methodPath + "find_blind_count_review");
    await review(page, "open").click();
    const response = await matched;
    assert.equal(response.status(), 200);
    const result = (await response.json()).message;
    assert.deepEqual(Object.keys(result).sort(), ["expected_quantity", "first_quantity", "recount_quantity", "reservation_context", "scope", "state"]);
    assert.equal(result.state, "investigation_required");
    assert.equal(result.scope.location_id, HANDOFF_LOCATION);
    assert.equal(result.scope.product_id, PRODUCT);
    assert.deepEqual([result.expected_quantity, result.first_quantity, result.recount_quantity], [expected, 0, 2]);
    await review(page, "evidence").waitFor();
    const numbers = await review(page, "evidence").locator("dd").allTextContents();
    assert.deepEqual(numbers, [new Intl.NumberFormat("en").format(expected), "0", "2"]);
    check("real: the independent supervisor explicitly opens the exact current scope and sees only paired evidence", true);
    const reserved = Number(before.balances[0].reserved_quantity);
    assert.ok(Number.isInteger(reserved) && reserved >= 0);
    assert.deepEqual(result.reservation_context, { reserved_quantity: reserved });
    await review(page, "reservations").waitFor();
    assert.deepEqual(await review(page, "reservations").locator("dd").allTextContents(),
      [new Intl.NumberFormat("en").format(reserved)]);
    await page.getByText("Conflicting counts: shortfall pending a verified count.", { exact: true }).waitFor();
    assert.equal(await review(page, "rehearsal").count(), 0);
    check("real: the reviewer sees exact shelf reservations without a shortfall estimate while counts disagree", true);
    await page.screenshot({ path: shots + "/real-blind-count-review.png", fullPage: true });

    const countReviewReads = () => calls.filter(([verb, method]) => verb === "GET" && method === "find_blind_count_review").length;
    assert.equal(countReviewReads(), 1);
    await page.evaluate(() => {
      window.dispatchEvent(new Event("pagehide"));
    });
    await review(page, "evidence").waitFor({ state: "detached" });
    await review(page, "reservations").waitFor({ state: "detached" });
    await page.evaluate(() => {
      window.dispatchEvent(new Event("pageshow"));
    });
    assert.equal(await review(page, "result").count(), 0);
    assert.equal(countReviewReads(), 1);
    const reopened = page.waitForResponse(r => new URL(r.url()).pathname === methodPath + "find_blind_count_review");
    await review(page, "open").click();
    assert.equal((await reopened).status(), 200);
    await review(page, "evidence").waitFor();
    assert.equal(countReviewReads(), 2);
    assert.deepEqual(await review(page, "evidence").locator("dd").allTextContents(), numbers);
    assert.deepEqual(await inventory(stockObserver, HANDOFF_LOCATION), before);
    check("real: leaving the review hides evidence until the supervisor chooses a fresh ERPNext read", true);

    await page.locator(field("shelf")).selectOption(LOCATION);
    await review(page, "evidence").waitFor({ state: "detached" });
    await review(page, "reservations").waitFor({ state: "detached" });
    await page.locator(field("preview")).click();
    await page.locator(field("scope")).waitFor();
    await review(page, "open").waitFor();
    assert.equal(await review(page, "evidence").count(), 0);
    assert.deepEqual(calls.filter(([verb, method]) => verb === "POST"
      || /^(list_balances|list_movements|list_counts|list_shelf_contents)$/.test(method)), []);
    assert.deepEqual(await inventory(stockObserver, HANDOFF_LOCATION), before);
    check("real: switching shelves hides prior reviewer evidence without loading stock totals or changing inventory", true);

    prepareZeroRehearsal();
    const beforeZeroRead = await inventory(stockObserver, HANDOFF_LOCATION);
    await select(page);
    assert.equal(await review(page, "rehearsal").count(), 0);
    const zeroRead = page.waitForResponse(r => new URL(r.url()).pathname === methodPath + "find_blind_count_review");
    await review(page, "open").click();
    const zeroResponse = await zeroRead;
    assert.equal(zeroResponse.status(), 200);
    const zero = (await zeroResponse.json()).message;
    assert.deepEqual(Object.keys(zero).sort(),
      ["expected_quantity", "first_quantity", "recount_quantity", "reservation_context", "scope", "state", "zero_adjustment_rehearsed"]);
    assert.equal(zero.state, "independent_review");
    assert.equal(zero.zero_adjustment_rehearsed, true);
    const expectedFresh = Number(beforeZeroRead.balances[0].total_quantity);
    assert.equal(expectedFresh, expected + 1);
    assert.deepEqual([zero.expected_quantity, zero.first_quantity, zero.recount_quantity], [expectedFresh, expectedFresh, expectedFresh]);
    await review(page, "rehearsal").getByText("Zero-adjustment rehearsal recorded. No stock was posted and the case was not released.", { exact: true }).waitFor();
    assert.deepEqual(await inventory(stockObserver, HANDOFF_LOCATION), beforeZeroRead);
    assert.ok(!calls.some(([verb]) => verb === "POST"));
    check("real: the exact current zero rehearsal is visible read-only and does not release or change stock", true);
  } catch (error) {
    try { await page.screenshot({ path: shots + "/real-blind-count-review-failed.png", fullPage: true }); } catch {}
    throw error;
  } finally {
    await Promise.all([page.close(), deniedPage.close()]);
  }
}
