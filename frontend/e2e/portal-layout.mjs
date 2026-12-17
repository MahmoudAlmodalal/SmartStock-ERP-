// Run via e2e/run.sh against a disposable local fixture.
import assert from "node:assert/strict";
import { chromium } from "playwright-core";

const widths = [320, 360, 390, 768, 1024, 1280, 1440, 1920];
const api = new URL(process.env.SMARTSTOCK_API);
const base = new URL(process.env.BASE);
assert.equal(api.hostname, "127.0.0.1");
assert.equal(base.hostname, "127.0.0.1");
async function post(path, data) {
  const response = await fetch(new URL(path, api), { method: "POST", body: JSON.stringify(data) });
  assert.ok(response.ok, path + " " + response.status);
  return response.json();
}
const company_id = "a0000000-0000-4000-8000-000000000001";
const fixture = (name, data) => post("/api/method/smartstock.api.v1." + name, { company_id, ...data });
await post("/mock/scenario", { reset: true, user: "admin" });
const { message: { customer_id } } = await fixture("create_sales_customer", { display_name: "Sample customer", destination_country: "PS" });
await fixture("set_portal_access", { customer_id, active: true, user: "viewer@smartstock.example.com" });
await post("/mock/scenario", { user: "viewer" });

async function check(page, stage) {
  for (const width of widths) {
    await page.setViewportSize({ width, height: 844 });
    const issues = await page.locator(".portal").evaluate(async portal => {
      await document.fonts.ready;
      const failures = [];
      const root = document.documentElement;
      if (root.scrollWidth > root.clientWidth) failures.push("page width " + root.scrollWidth);
      for (const element of portal.querySelectorAll("button, input, select, [role=status], [role=alert]")) {
        const rect = element.getBoundingClientRect();
        if (rect.left < -1 || rect.right > root.clientWidth + 1) failures.push(element.tagName + " outside page");
        if (element.matches("button") && element.scrollWidth > element.clientWidth + 1) failures.push("button clipped");
        if (element.matches("input") && rect.width < 100) failures.push("search collapsed");
      }
      return failures;
    });
    assert.deepEqual(issues, [], stage + " at " + width);
  }
}

const browser = await chromium.launch({ executablePath: process.env.CHROME || "/usr/bin/google-chrome" });
try {
  for (const locale of ["en", "ar", "de"]) {
    const page = await browser.newPage({ locale });
    page.setDefaultTimeout(10000);
    const held = Promise.withResolvers();
    await page.route(base.origin + "/**", async route => route.fulfill({ response: await route.fetch() }));
    await page.route(url => url.pathname.endsWith(".portal_accounts"), async route => {
      await held.promise;
      await route.fulfill({ status: 503, json: {} });
    }, { times: 1 });
    try {
      await page.goto(base.href + "#/customer-portal");
      await page.getByRole("status").waitFor();
      assert.equal(await page.locator("html").getAttribute("lang"), locale);
      assert.equal(await page.locator("html").getAttribute("dir"), locale === "ar" ? "rtl" : "ltr");
      await check(page, locale + " F0023");
    } finally { held.resolve(); }
    const retry = page.getByRole("alert").getByRole("button");
    await retry.waitFor();
    await check(page, locale + " F0024");
    await retry.click();
    await page.locator("#ordersTitle").waitFor();
    const empty = await page.getByRole("status").innerText();
    await check(page, locale + " linked account");
    const search = page.getByRole("searchbox");
    await search.fill("unknown");
    const response = page.waitForResponse(r => r.url().includes(".portal_orders") && r.url().includes("unknown"));
    await search.press("Enter");
    assert.ok((await response).ok());
    await page.locator("#ordersTitle").waitFor();
    assert.notEqual(await page.getByRole("status").innerText(), empty);
    await check(page, locale + " S0005");
    await page.close();
    console.log("PASS portal loading, retry, empty and no match", locale, widths.length, "widths");
  }
} finally {
  await browser.close();
}
