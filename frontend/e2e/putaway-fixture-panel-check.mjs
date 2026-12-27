import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { chromium } from "playwright-core";

const host = "fixture-putaway-preview-ci-a.smartstock.localhost";
const harnessPath = "/__smartstock_fixture__/putaway-preview";
const line = "49d5763c-4c48-428e-ac84-b0e319e55d80";
const trackedProduct = "a0000000-0000-4000-8002-000000000099";
const ordinaryProduct = "a0000000-0000-4000-8002-000000000001";
const firstShelf = "a0000000-0000-4000-8003-000000000001";
const secondShelf = "a0000000-0000-4000-8003-000000000002";
const build = (dir) => readFileSync(`${dir}/putaway-fixture-panel.js`, "utf8");

export async function checkPanel(page, origin, bundleDir, { actor, language, available, tracked = false, counts = false }) {
  const home = new URL(harnessPath, origin);
  if (home.protocol !== "https:" || home.hostname !== host || !["receiver", "viewer"].includes(actor) ||
      !["ar", "en"].includes(language)) throw new Error("Dedicated fixture panel required.");
  const bundle = build(bundleDir);
  await page.setViewportSize(language === "ar" ? { width: 390, height: 844 } : { width: 1280, height: 800 });
  await page.route(url => url.origin === home.origin && url.pathname === harnessPath + ".js",
    route => route.fulfill({ contentType: "application/javascript", body: bundle }));
  await page.route(url => url.origin === home.origin && url.pathname === harnessPath,
    route => route.fulfill({ contentType: "text/html", body: `<!doctype html>
      <meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
      <style>
        body{margin:0;padding:1rem;color:#17212f;background:#fff;font:1rem system-ui,sans-serif}
        main{max-width:38rem;margin:auto}h1{font-size:1.25rem}
        section{margin-block:1rem}button,input,select{font:inherit;max-inline-size:100%;min-block-size:2.75rem}
        input,select{display:block;box-sizing:border-box}select{inline-size:100%}
        dl{display:grid;gap:.75rem}dd{margin-inline-start:0;font-weight:600}
        @media(min-width:640px){dl{grid-template-columns:repeat(2,minmax(0,1fr))}}
      </style>
      <div id="putaway-fixture-panel"></div><script src="${harnessPath}.js"></script>` }));
  home.search = new URLSearchParams({ actor, language, product: counts ? "tracked-counts" : tracked ? "tracked" : "ordinary" });
  await page.goto(home.href);
  const byTest = key => page.locator(`[data-test="${key}"]`);
  if (counts) {
    assert.equal(await page.locator("html").getAttribute("dir"), language === "ar" ? "rtl" : "ltr");
    assert.equal(await byTest("tracked-fixture-counts").count(), 0);
    await byTest("tracked-fixture-load").click();
    if (!available) {
      await byTest("tracked-fixture-unavailable").waitFor();
      assert.equal(await byTest("tracked-fixture-counts").count(), 0);
      return;
    }
    await byTest("tracked-fixture-counts").waitFor();
    const firstKey = "dcc02175-19db-40d7-b9e3-230b0d77676c";
    const countsMethod = "/api/method/smartstock.api.v1.tracked_receiving_counts_fixture";
    const firstCountsRequest = url => url.origin === home.origin && url.pathname === countsMethod &&
      url.searchParams.get("review_key") === firstKey;
    const failFirstRefresh = route => route.fulfill({ status: 503, json: { error: { code: "fixture_temporary_failure" } } });
    await page.route(firstCountsRequest, failFirstRefresh, { times: 1 });
    await byTest("tracked-fixture-load").click();
    await byTest("tracked-fixture-unavailable").waitFor();
    assert.equal(await byTest("tracked-fixture-counts").count(), 0, "Failed refresh must hide the previous counts.");
    const replayRead = page.waitForRequest(request => request.method() === "GET" && firstCountsRequest(new URL(request.url())));
    await byTest("tracked-fixture-load").click();
    await replayRead;
    await byTest("tracked-fixture-counts").waitFor();
    assert.equal(await byTest("tracked-fixture-unavailable").count(), 0);
    console.log("PASS tracked phone refresh failure clears counts and stays on the same order for retry");
    assert.match(await byTest("tracked-fixture-remaining_on_order").innerText(), /^(3|٣)$/);
    assert.match(await byTest("tracked-fixture-physically_missing").innerText(), /^(2|٢)$/);
    assert.match(await byTest("tracked-fixture-unidentified_on_hold").innerText(), /^(1|١)$/);
    assert.match(await byTest("tracked-fixture-identified_unposted").innerText(), /^(0|٠)$/);
    await page.evaluate(({ countsMethod, firstKey }) => {
      const originalFetch = window.fetch;
      let release;
      const gate = new Promise(resolve => { release = resolve; });
      const probe = { waiting: false, aborted: false, returned: false, release, restore: () => { window.fetch = originalFetch; } };
      window.__trackedFixtureLateRead = probe;
      window.fetch = async (input, init) => {
        const url = new URL(input, location.origin);
        const response = await originalFetch(input, init);
        if (url.origin !== location.origin || url.pathname !== countsMethod ||
            url.searchParams.get("review_key") !== firstKey) return response;
        const json = response.json.bind(response);
        response.json = async () => {
          const payload = await json();
          probe.waiting = true;
          init.signal.addEventListener("abort", () => { probe.aborted = true; }, { once: true });
          await gate;
          probe.returned = true;
          return payload;
        };
        return response;
      };
    }, { countsMethod, firstKey });
    const assertSecondCounts = async () => {
      for (const key of ["remaining_on_order", "physically_missing", "unidentified_on_hold", "identified_unposted"]) {
        assert.match(await byTest(`tracked-fixture-${key}`).innerText(), /^(0|٠)$/);
      }
    };
    try {
      await byTest("tracked-fixture-load").click();
      await page.waitForFunction(() => window.__trackedFixtureLateRead.waiting);
      await byTest("tracked-fixture-order").selectOption("second");
      await byTest("tracked-fixture-counts").waitFor({ state: "detached" });
      assert.equal(await page.evaluate(() => window.__trackedFixtureLateRead.aborted), true);
      await byTest("tracked-fixture-load").click();
      await byTest("tracked-fixture-counts").waitFor();
      await assertSecondCounts();
      await page.evaluate(async () => {
        window.__trackedFixtureLateRead.release();
        await new Promise(resolve => setTimeout(resolve, 0));
      });
      assert.equal(await page.evaluate(() => window.__trackedFixtureLateRead.returned), true);
      assert.equal(await byTest("tracked-fixture-order").inputValue(), "second");
      assert.equal(await byTest("tracked-fixture-unavailable").count(), 0);
      await assertSecondCounts();
      console.log("PASS tracked phone ignores a late previous-order response after switching");
    } finally {
      await page.evaluate(() => {
        const probe = window.__trackedFixtureLateRead;
        probe.release();
        probe.restore();
        delete window.__trackedFixtureLateRead;
      });
    }
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    assert.equal(await page.locator('form, button[type="submit"]').count(), 0);
    return;
  }
  await byTest("putaway-source-refresh").click();
  assert.equal(await page.locator("html").getAttribute("dir"), language === "ar" ? "rtl" : "ltr");
  assert.equal(await page.locator("html").getAttribute("lang"), language);
  await page.getByRole("heading", { level: 1, name: language === "ar"
    ? "معاينة التسكين التجريبية، للقراءة فقط" : "Put-away rehearsal, read only" }).waitFor();
  if (tracked && available) {
    const warning = byTest("putaway-source-identity-review");
    await warning.waitFor();
    assert.match(await warning.innerText(), language === "ar" ? /الرقم التسلسلي.*رقم الدفعة/ : /serial or batch number/);
    assert.equal(await byTest("putaway-source-line").count(), 0);
    assert.equal(await byTest("putaway-preview").count(), 0);
    assert.equal(await byTest("putaway-source-unavailable").count(), 0);
    return;
  }
  if (!available) {
    await byTest("putaway-source-unavailable").waitFor();
    assert.equal(await byTest("putaway-source-line").count(), 0);
    assert.equal(await byTest("putaway-preview").count(), 0);
    return;
  }

  const picker = byTest("putaway-source-line");
  await picker.waitFor();
  assert.equal(await picker.inputValue(), "");
  assert.equal(await byTest("putaway-panel").count(), 0);
  await picker.selectOption(line);
  await byTest("putaway-refresh").click();
  await byTest("putaway-held").waitFor();
  const two = language === "ar" ? /^(2|٢)$/ : /^2$/;
  for (const key of ["held", "shelf", "receipt-remaining"]) assert.match(await byTest(`putaway-${key}`).innerText(), two);
  assert.equal(await byTest("putaway-shelf-code").innerText(), "A-01");
  await byTest("putaway-preview-quantity").fill(language === "ar" ? "٢" : "2");
  await byTest("putaway-projection").waitFor();
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
  assert.match(await byTest("putaway-after-held").innerText(), /^(0|٠)$/);
  assert.match(await byTest("putaway-after-shelf").innerText(), /^(4|٤)$/);
  const destination = byTest("putaway-fixture-shelf");
  assert.equal(await destination.inputValue(), firstShelf);
  await destination.selectOption(secondShelf);
  await picker.waitFor({ state: "hidden" });
  assert.equal(await byTest("putaway-panel").count(), 0);
  assert.equal(await byTest("putaway-projection").count(), 0);
  await byTest("putaway-source-refresh").click();
  await picker.waitFor();
  assert.equal(await picker.inputValue(), "");
  await picker.selectOption(line);
  await byTest("putaway-refresh").click();
  await byTest("putaway-held").waitFor();
  assert.equal(await byTest("putaway-shelf-code").innerText(), "B-03");
  assert.match(await byTest("putaway-shelf").innerText(), /^(0|٠)$/);
  assert.match(await byTest("putaway-receipt-remaining").innerText(), two);
  assert.equal(await byTest("putaway-preview-quantity").inputValue(), "");
  await byTest("putaway-preview-quantity").fill(language === "ar" ? "٢" : "2");
  await byTest("putaway-projection").waitFor();
  assert.match(await byTest("putaway-after-shelf").innerText(), two);
  await picker.selectOption("");
  assert.equal(await byTest("putaway-panel").count(), 0);
  assert.equal(await byTest("putaway-projection").count(), 0);
  assert.equal(await page.locator('form, button[type="submit"]').count(), 0);
}

async function offlineCheck() {
  const origin = `https://${host}`, companyId = "a0000000-0000-4000-8000-000000000001";
  const sku = "SYNTHETIC-PC-UNIT", viewer = "single-receiver@smartstock.example.com";
  const browser = await chromium.launch({ executablePath: process.env.CHROME, args: ["--no-sandbox"] });
  try {
    for (const test of [{ actor: "receiver", language: "ar", available: true },
                        { actor: "receiver", language: "en", available: true },
                        { actor: "viewer", language: "en", available: false, tracked: true },
                        { actor: "receiver", language: "ar", available: true, tracked: true },
                        { actor: "receiver", language: "ar", available: true, counts: true },
                        { actor: "viewer", language: "en", available: false, counts: true }]) {
      const context = await browser.newContext({ serviceWorkers: "block",
        viewport: test.language === "ar" ? { width: 390, height: 844 } : { width: 1280, height: 800 } });
      context.setDefaultTimeout(5000);
      try {
        const page = await context.newPage();
        const violations = [];
        await page.route("**/*", route => {
          const url = new URL(route.request().url());
          const params = url.searchParams;
          if (test.counts && url.origin === origin && route.request().method() === "GET" &&
              url.pathname.endsWith(".tracked_receiving_counts_fixture") && params.get("company_id") === companyId &&
              params.get("warehouse_id") === "a0000000-0000-4000-8001-000000000001" && params.size === 3) {
            if (!test.available) return route.fulfill({ status: 403, json: { error: { code: "permission_denied" } } });
            const key = params.get("review_key");
            const first = key === "dcc02175-19db-40d7-b9e3-230b0d77676c";
            if (!first && key !== "b615fbf4-44ae-403a-a894-bf74efc87ee2") throw new Error("Unexpected review key.");
            return route.fulfill({ json: { message: { remaining_on_order: first ? 3 : 0, physically_missing: first ? 2 : 0,
              unidentified_on_hold: first ? 1 : 0, identified_unposted: 0 } } });
          }
          if (url.origin !== origin || route.request().method() !== "GET" || !url.pathname.startsWith("/api/method/smartstock.api.v1.") ||
              params.get("company_id") !== companyId || params.get("product_id") !== (test.tracked ? trackedProduct : ordinaryProduct) ||
              ![firstShelf, secondShelf].includes(params.get("location_id"))) {
            violations.push(url.pathname);
            return route.abort();
          }
          if (!test.available) return route.fulfill({ status: 403, json: { error: { code: "permission_denied" } } });
          if (test.tracked) return route.fulfill({ status: 409, json: { error: { code: "putaway_identity_review_required" } } });
          const base = { companyId, warehouseId: params.get("warehouse_id"), locationId: params.get("location_id"), viewerKey: viewer };
          const productId = params.get("product_id");
          if (url.pathname.endsWith(".putaway_fixture_source_choices")) return route.fulfill({ json: {
            message: { ...base, choices: [{ receiptLineKey: line, productId, sku }] },
          } });
          if (url.pathname.endsWith(".putaway_fixture_quantity_preview") &&
              params.get("source_key") === line && /^[0-9a-f-]{36}$/.test(params.get("review_key") ?? "")) {
            return route.fulfill({ json: { message: {
              ...base, productId, receiptLineKey: line, reviewKey: params.get("review_key"), sku, warehouseName: "Synthetic",
              shelfCode: base.locationId === firstShelf ? "A-01" : "B-03", heldQuantity: 2, receiptRemaining: 2,
              shelfAvailable: base.locationId === firstShelf ? 2 : 0,
            } } });
          }
          violations.push(url.pathname);
          return route.abort();
        });
        await checkPanel(page, origin, process.env.PUTAWAY_FIXTURE_PANEL_OUT, test);
        assert.deepEqual(violations, []);
      } finally { await context.close(); }
    }
    console.log("PASS local fixture-panel browser: Arabic and English, tracked refresh error and explicit same-order retry, refused reader and no writes");
  } finally { await browser.close(); }
}

if (process.env.PUTAWAY_FIXTURE_PANEL_LOCAL_CHECK === "1") await offlineCheck();
