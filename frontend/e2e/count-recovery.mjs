import assert from "node:assert/strict";

export function isFixturePost(request, method) {
  return request.method() === "POST" && new URL(request.url()).pathname.endsWith("smartstock.api.v1." + method);
}
export const isCountPost = (request) => isFixturePost(request, "count_stock");

// Read one fixture acknowledgement inside the browser before optionally hiding
// it from the app. Each wait has a deadline, even when a response never arrives.
export async function fixturePostReply(page, method, click, { loseReply = false, failNextRead = "", replaceReplyStatus = 0 } = {}) {
  await page.evaluate(({ method, lose, nextRead, replaceStatus }) => {
    const fetchNormally = window.fetch.bind(window);
    delete window.__fixturePostReply;
    window.fetch = async (url, options) => {
      const target = new URL(url, window.location.href).pathname;
      if (options?.method !== "POST" || !target.endsWith("smartstock.api.v1." + method)) {
        return fetchNormally(url, options);
      }
      window.fetch = fetchNormally;
      try {
        const response = await fetchNormally(url, options);
        const reply = await response.clone().json();
        window.__fixturePostReply = {
          status: response.status, body: JSON.parse(options.body), data: reply.message, code: reply.error?.code,
        };
        if (lose && response.ok) throw new TypeError("Fixture: acknowledgement lost after commit");
        if (replaceStatus && response.ok) {
          return new Response(JSON.stringify({ error: { code: "server", message: "Fixture: upstream acknowledgement unavailable." } }),
            { status: replaceStatus, headers: { "Content-Type": "application/json" } });
        }
        if (nextRead && response.ok) {
          // Arm the failure only once this write is acknowledged. An unrelated list
          // request from an earlier action must not consume the failure.
          window.fetch = async (readUrl, readOptions) => {
            const readTarget = new URL(readUrl, window.location.href).pathname;
            if ((readOptions?.method ?? "GET") === "GET" && readTarget.endsWith("smartstock.api.v1." + nextRead)) {
              window.fetch = fetchNormally;
              throw new TypeError("Fixture: follow-up read failed after commit");
            }
            return fetchNormally(readUrl, readOptions);
          };
        }
        return response;
      } catch (error) {
        window.__fixturePostReply ??= { failure: String(error) };
        throw error;
      }
    };
  }, { method, lose: loseReply, nextRead: failNextRead, replaceStatus: replaceReplyStatus });
  await click();
  const handle = await page.waitForFunction(() => window.__fixturePostReply, null, { timeout: 45000 });
  const reply = await handle.jsonValue();
  if (!reply.data || reply.status < 200 || reply.status >= 300) {
    throw Object.assign(new Error(`Fixture ${method} request failed: ${reply.failure ?? "HTTP " + reply.status}`),
      { status: reply.status, code: reply.code });
  }
  return { body: reply.body, data: reply.data };
}

export async function countReply(page, selector, options) {
  const reply = await fixturePostReply(page, "count_stock", () => page.click(selector, { timeout: 30000 }), options);
  if (!reply.data.count_id) throw new Error("Fixture count did not return a count ID");
  return { body: reply.body, count: reply.data };
}

async function scopedReceipt(page, company_id, warehouse_id, operation_ref) {
  return page.evaluate(async scope => {
    const response = await fetch("/api/method/smartstock.api.v1.receipt_result?" + new URLSearchParams(scope),
      { cache: "no-store" });
    if (!response.ok) throw new Error(`Fixture receipt read returned HTTP ${response.status}`);
    return (await response.json()).message;
  }, { company_id, warehouse_id, operation_ref });
}

export async function fixtureReceivingSupervisor(owner, company_id, user, warehouse) {
  const configure = async enabled => owner.evaluate(async scope => {
    const response = await fetch("/api/method/smartstock.api.v1.receiving_supervisors", {
      method: "POST", headers: { "Content-Type": "application/json", "X-Frappe-CSRF-Token": window.csrf_token ?? "" },
      body: JSON.stringify(scope),
    });
    if (!response.ok) throw new Error(`Fixture supervisor setup returned HTTP ${response.status}`);
    return (await response.json()).message.assignments;
  }, enabled === undefined ? { company_id, user } : { company_id, user, warehouse, enabled });
  const original = (await configure()).find(row => row.warehouse === warehouse);
  assert.ok(original, "The fixture supervisor must already be assigned to the receiving warehouse.");
  if (original.enabled) return async () => {};
  const updated = await configure(1);
  assert.equal(updated.find(row => row.warehouse === warehouse)?.enabled, true);
  return async () => {
    const restored = await configure(0);
    assert.equal(restored.find(row => row.warehouse === warehouse)?.enabled, false);
  };
}

export async function checkSupervisorReceiptHandoff(page, { base, company, warehouse, shelf, delivery, operation, movement, twin }) {
  await page.goto(base + "/smartstock/#/" + company + "/receiving");
  await page.bringToFront();
  await page.selectOption('[data-test="locale"]', "ar");
  const shared = page.locator(".delivery");
  await shared.locator("summary").click();
  await shared.locator('[data-test="delivery-shelf"]').selectOption(shelf);
  await shared.locator('[data-test="delivery-code"]').fill(delivery);
  await shared.locator('[data-test="delivery-open"]').click();
  const lookup = shared.locator('[data-test="delivery-supervisor-check"]');
  await lookup.locator("summary").click();
  let writes = 0;
  const record = request => {
    if (request.method() === "POST" && new URL(request.url()).pathname.startsWith("/api/method/smartstock.api.v1.")) writes++;
  };
  page.on("request", record);
  try {
    const field = lookup.locator('[data-test="delivery-supervisor-reference"]');
    const check = lookup.locator('[data-test="delivery-supervisor-submit"]');
    const found = lookup.locator('[data-test="delivery-supervisor-movement"]');
    assert.equal(await page.locator("html").getAttribute("dir"), "rtl");
    await field.fill(operation.toUpperCase());
    await check.click();
    await found.waitFor();
    assert.equal(await found.textContent(), movement);
    assert.equal(await found.getAttribute("dir"), "ltr");
    assert.equal(await field.inputValue(), operation.toUpperCase());
    const bounds = await found.boundingBox();
    const viewport = page.viewportSize();
    assert(bounds && viewport && bounds.x >= 0 && bounds.x + bounds.width <= viewport.width,
      "The exact movement should stay readable inside the Arabic viewport.");

    const scopeRead = url => url.origin === new URL(base).origin && url.pathname.endsWith(".delivery_lines") &&
      url.searchParams.get("company_id") === company && url.searchParams.get("warehouse") === warehouse &&
      url.searchParams.get("delivery") === delivery;
    const wrongMovement = async route => {
      const response = await route.fetch();
      assert.ok(response.ok());
      const payload = await response.json();
      const line = payload.message.lines.find(row => row.request.operation_ref === operation);
      assert.equal(line?.result?.movement_id, movement);
      line.result.movement_id = "fixture-mismatched-supervisor-movement";
      await route.fulfill({ response, json: payload });
    };
    await page.route(scopeRead, wrongMovement, { times: 1 });
    await lookup.locator('[data-test="delivery-supervisor-unresolved"]').waitFor();
    assert.equal(await found.count(), 0, "A new inconsistent delivery read must clear the checked result.");
    console.log("verified supervisor receipt clears when the next delivery read names a different movement");
    assert.equal(await field.inputValue(), operation.toUpperCase());
    await check.click();
    await found.waitFor();
    assert.equal(await found.textContent(), movement, "An explicit read can recover the original checked movement.");
    await field.fill(twin);
    await found.waitFor({ state: "detached" });
    await check.click();
    await lookup.locator('[data-test="delivery-supervisor-unresolved"]').waitFor();
    assert.equal(await found.count(), 0);

    const isolated = await scopedReceipt(page, company, warehouse, operation);
    assert.equal(isolated.status, "unconfirmed", "The standalone result must not widen beyond the original actor.");
    assert.equal(writes, 0, "Checking a supervisor handoff never sends a write.");
    return true;
  } finally { page.off("request", record); }
}
