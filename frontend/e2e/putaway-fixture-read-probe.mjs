// Dedicated synthetic HTTPS probe: credentials and raw company data stay out of logs.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { chromium } from "playwright-core";
import { checkPanel } from "./putaway-fixture-panel-check.mjs";

const SITE = "fixture-putaway-preview-ci-a.smartstock.localhost";
const company_id = "a0000000-0000-4000-8000-000000000001";
const warehouse_id = "a0000000-0000-4000-8001-000000000001";
const location_id = "a0000000-0000-4000-8003-000000000001";
const product_id = "a0000000-0000-4000-8002-000000000001";
const tracked_product = "a0000000-0000-4000-8002-000000000099";
const source_key = "49d5763c-4c48-428e-ac84-b0e319e55d80";
const review_key = "11ebb023-5e10-4da3-bd67-f82ff682e040";
const employee = "single-receiver@smartstock.example.com";
const viewer = "viewer@smartstock.example.com";
const scope = { company_id, warehouse_id, location_id, product_id };
const method = "putaway_fixture_source_choices";
const safeCodes = new Set(["permission_denied", "validation_error", "putaway_route_unavailable",
  "putaway_preview_unavailable", "putaway_identity_review_required"]);
function expectedStatus(result, expected, check) {
  if (result.status === expected) return;
  const code = safeCodes.has(result.error) ? result.error : "not_reported";
  console.error(`Put-away fixture check "${check}": HTTP ${result.status}, expected ${expected} (${code}).`);
  throw new Error("Unexpected fixture response status.");
}

export async function probe() {
  const mode = process.env.PUTAWAY_PREVIEW_MODE;
  const port = Number(process.env.PUTAWAY_FIXTURE_PORT);
  if (!["off", "on", "tracked-off", "tracked-on"].includes(mode) || process.env.PUTAWAY_FIXTURE_SITE !== SITE ||
      !Number.isSafeInteger(port) || port < 1 || port > 65535 || !process.env.PUTAWAY_FIXTURE_PASSWORD_FILE) {
    throw new Error("Dedicated fixture settings are required.");
  }
  const password = readFileSync(process.env.PUTAWAY_FIXTURE_PASSWORD_FILE, "utf8").trim();
  if (!/^[0-9a-f]{64}$/.test(password)) throw new Error("Expected generated fixture credentials.");
  const panelDir = process.env.PUTAWAY_FIXTURE_PANEL_OUT;
  const home = new URL(`https://${SITE}:${port}/smartstock`);
  const browser = await chromium.launch({
    executablePath: process.env.CHROME ?? "/usr/bin/google-chrome",
    args: ["--no-sandbox", `--host-resolver-rules=MAP ${SITE} 127.0.0.1`],
  });
  async function withSession(actor, run) {
    const session = await browser.newContext({ ignoreHTTPSErrors: true, serviceWorkers: "block", locale: "en-US" });
    session.setDefaultTimeout(15000);
    let logins = 0, blockedWrites = 0;
    try {
      await session.route("**/*", route => {
        const target = new URL(route.request().url());
        const verb = route.request().method();
        if (target.origin !== home.origin) return route.abort("blockedbyclient");
        if (verb === "GET" || verb === "HEAD") return route.continue();
        if (verb === "POST" && target.pathname === "/api/method/login" && logins === 0) {
          logins++;
          return route.continue();
        }
        blockedWrites++;
        return route.abort("blockedbyclient");
      });
      const page = await session.newPage();
      await page.goto(home.href);
      await page.locator('[data-test="usr"]').fill(actor);
      await page.locator('[data-test="pwd"]').fill(password);
      await page.locator('[data-test="signin-submit"]').click();
      await page.locator('[data-test="dashboard"]').waitFor();
      const read = (name, args) => page.evaluate(async ({ name, args }) => {
        const response = await fetch(`/api/method/smartstock.api.v1.${name}?` + new URLSearchParams(args),
          { cache: "no-store", headers: { Accept: "application/json" } });
        const body = await response.json();
        return { status: response.status, data: body.message, error: body.error?.code };
      }, { name, args });
      await run(read, page);
      assert.equal(logins, 1);
      assert.equal(blockedWrites, 0, "The browser must request no write after login.");
    } finally { await session.close(); }
  }
  try {
    if (mode === "tracked-off" || mode === "tracked-on") {
      const endpoint = "tracked_receiving_counts_fixture";
      const first = { company_id, warehouse_id, review_key: "dcc02175-19db-40d7-b9e3-230b0d77676c" };
      const second = { ...first, review_key: "b615fbf4-44ae-403a-a894-bf74efc87ee2" };
      await withSession(employee, async (read, page) => {
        const outcome = await read(endpoint, first);
        if (mode === "tracked-off") {
          expectedStatus(outcome, 403, "tracked counts disabled before explicit opt-in");
          assert.equal(outcome.error, "permission_denied");
          assert(outcome.data == null, "Disabled tracked reading returned data.");
          if (panelDir) await checkPanel(page, home.origin, panelDir, { actor: "receiver", language: "en", available: false, counts: true });
          return;
        }
        expectedStatus(outcome, 200, "assigned receiver tracked counts");
        assert.deepEqual(outcome.data, { remaining_on_order: 3, physically_missing: 2,
          unidentified_on_hold: 1, identified_unposted: 0 });
        const separate = await read(endpoint, second);
        expectedStatus(separate, 200, "second native order with the same SKU");
        assert.deepEqual(separate.data, { remaining_on_order: 0, physically_missing: 0,
          unidentified_on_hold: 0, identified_unposted: 0 });
        const unknown = await read(endpoint, { ...first, review_key });
        expectedStatus(unknown, 409, "unknown tracked evidence key");
        assert(unknown.data == null, "An unknown key returned data.");
        const unassigned = await read(endpoint, { ...first, warehouse_id: "a0000000-0000-4000-8001-000000000002" });
        expectedStatus(unassigned, 403, "unassigned warehouse cannot read tracked counts");
        assert(unassigned.data == null, "An unassigned warehouse returned data.");
        if (panelDir) await checkPanel(page, home.origin, panelDir, { actor: "receiver", language: "ar", available: true, counts: true });
      });
      if (mode === "tracked-on") {
        await withSession(viewer, async (read, page) => {
          const denied = await read(endpoint, first);
          expectedStatus(denied, 403, "viewer cannot read tracked counts");
          assert(denied.data == null, "A viewer received tracked counts.");
          if (panelDir) await checkPanel(page, home.origin, panelDir, { actor: "viewer", language: "en", available: false, counts: true });
        });
        console.log("PASS tracked receiving HTTPS fixture: two separate orders, counts only, assigned receiver only");
        if (panelDir) console.log("PASS tracked receiving HTTPS panel: Arabic phone, separate orders and English access refusal");
      } else {
        console.log("PASS tracked receiving HTTPS fixture is off before explicit opt-in");
      }
      return;
    }
    if (mode === "off") {
      await withSession(employee, async (read, page) => {
        for (const denied of [await read(method, scope),
          await read("putaway_fixture_quantity_preview", { ...scope, source_key, review_key })]) {
          assert.equal(denied.status, 403);
          assert.equal(denied.error, "permission_denied");
          assert(denied.data == null, "A disabled fixture read must not return evidence.");
        }
        if (panelDir) await checkPanel(page, home.origin, panelDir, { actor: "receiver", language: "en", available: false });
      });
      console.log("PASS put-away HTTPS rehearsal is off before explicit fixture opt-in");
      return;
    }
    await withSession(employee, async (read, page) => {
      const listed = await read(method, scope);
      expectedStatus(listed, 200, "assigned receiver listing");
      assert.equal(listed.data.viewerKey, employee);
      assert.deepEqual(Object.keys(listed.data).sort(), ["choices", "companyId", "locationId", "viewerKey", "warehouseId"]);
      const choices = listed.data.choices;
      assert.equal(choices.length, 1);
      assert.deepEqual(Object.keys(choices[0]).sort(), ["productId", "receiptLineKey", "sku"]);
      assert.equal(choices[0].productId, product_id);
      assert.equal(choices[0].receiptLineKey, source_key);
      const preview = await read("putaway_fixture_quantity_preview", { ...scope, source_key, review_key });
      expectedStatus(preview, 200, "assigned receiver quantity read");
      assert.equal(preview.data.viewerKey, employee);
      assert.equal(preview.data.receiptLineKey, source_key);
      assert.equal(preview.data.reviewKey, review_key);
      assert.equal(preview.data.heldQuantity, 2);
      assert.equal(preview.data.receiptRemaining, 2);
      assert.equal(preview.data.shelfAvailable, 2);
      assert.equal(preview.data.shelfCode, "A-01");
      // One exact receipt keeps its own remaining quantity when a different
      // allowed destination is requested. Each shelf has its own available stock.
      const sameWarehouseShelf = "a0000000-0000-4000-8003-000000000002";
      const alternate = await read("putaway_fixture_quantity_preview",
        { ...scope, location_id: sameWarehouseShelf, source_key, review_key });
      expectedStatus(alternate, 200, "alternate shelf in assigned warehouse");
      assert.equal(alternate.data.locationId, sameWarehouseShelf);
      assert.equal(alternate.data.receiptLineKey, source_key);
      assert.equal(alternate.data.shelfCode, "B-03");
      assert.equal(alternate.data.heldQuantity, 2);
      assert.equal(alternate.data.receiptRemaining, 2);
      assert.equal(alternate.data.shelfAvailable, 0);
      // Keep the authorized warehouse in the request but supply a real shelf
      // belonging to a different warehouse. No preview may survive the mismatch.
      const crossedShelf = await read("putaway_fixture_quantity_preview",
        { ...scope, location_id: "a0000000-0000-4000-8003-000000000003", source_key, review_key });
      expectedStatus(crossedShelf, 409, "shelf outside selected warehouse");
      assert.equal(crossedShelf.error, "putaway_route_unavailable");
      assert(crossedShelf.data == null, "A refused preview must not return evidence.");
      const unassigned = await read(method, { ...scope, warehouse_id: "a0000000-0000-4000-8001-000000000002" });
      expectedStatus(unassigned, 403, "unassigned warehouse refusal");
      assert(unassigned.data == null, "A refused preview must not return evidence.");
      const crossed = await read("putaway_fixture_quantity_preview", { ...scope, source_key: review_key, review_key });
      expectedStatus(crossed, 409, "mismatched source refusal");
      assert(crossed.data == null, "A refused preview must not return evidence.");
      const trackedScope = { ...scope, product_id: tracked_product };
      const tracked = await read(method, trackedScope);
      expectedStatus(tracked, 409, "tracked product needs its own review");
      assert.equal(tracked.error, "putaway_identity_review_required");
      assert(tracked.data == null, "A tracked product must not return a quantity-only source.");
      const trackedQuantity = await read("putaway_fixture_quantity_preview", { ...trackedScope, source_key, review_key });
      expectedStatus(trackedQuantity, 409, "tracked product cannot reuse an ordinary receipt");
      assert.equal(trackedQuantity.error, "putaway_identity_review_required");
      assert(trackedQuantity.data == null, "A tracked product must not return quantity-only evidence.");
      if (panelDir) {
        await checkPanel(page, home.origin, panelDir, { actor: "receiver", language: "ar", available: true });
        await checkPanel(page, home.origin, panelDir, { actor: "receiver", language: "ar", available: true, tracked: true });
      }
    });
    await withSession(viewer, async (read, page) => {
      const denied = await read(method, scope);
      expectedStatus(denied, 403, "read-only viewer refusal");
      assert(denied.data == null, "A refused preview must not return evidence.");
      if (panelDir) await checkPanel(page, home.origin, panelDir, { actor: "viewer", language: "en", available: false, tracked: true });
    });
    console.log("PASS put-away HTTPS fixture: exact receipt line and counts, assigned receiver only, no business writes");
    if (panelDir) console.log("PASS fixture-only put-away panel: Arabic mobile clears shelf projection and explains tracked-stock review; English disabled and viewer refusal");
  } finally { await browser.close(); }
}

probe().catch(() => {
  console.error("Dedicated put-away fixture HTTPS proof failed.");
  process.exitCode = 1;
});
