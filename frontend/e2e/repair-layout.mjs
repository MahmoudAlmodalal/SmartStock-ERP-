// Run from frontend with node e2e/repair-layout.mjs [chromium|firefox|webkit].
// Only the disposable local fixture receives writes. No running site is needed.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { randomUUID } from "node:crypto";
import { chromium, firefox, webkit } from "playwright-core";
import { createServer } from "vite";

const engine = process.argv[2] ?? "chromium";
const browserType = { chromium, firefox, webkit }[engine];
assert.ok(browserType, "Expected chromium, firefox or webkit");
const company_id = "a0000000-0000-4000-8000-000000000001";
const widths = [320, 360, 390, 768, 1024, 1280, 1440, 1920];
const failures = [];
let checks = 0;

async function seed(api) {
  async function post(method, data) {
    const response = await fetch(api + "/api/method/smartstock.api.v1." + method, {
      method: "POST", body: JSON.stringify({ company_id, ...data }),
    });
    assert.ok(response.ok, method + " " + response.status);
    return (await response.json()).message;
  }
  const scenario = await fetch(api + "/mock/scenario", {
    method: "POST", body: JSON.stringify({ reset: true, user: "admin" }),
  });
  assert.ok(scenario.ok);
  const { customer_id } = await post("create_sales_customer", { display_name: "Quote buyer", destination_country: "PS" });
  async function intake(device, serial_number, status) {
    const { repair_id } = await post("receive_repair", {
      customer_id, device, serial_number, intake_condition: "Fixture condition notes", operation_reference: randomUUID(),
    });
    if (status) await post("update_repair", { repair_id, status, diagnosis: "Checked power safely; did not replace parts." });
    return repair_id;
  }
  return { intake, post };
}

async function layouts(page, state) {
  for (const locale of ["en", "ar", "de"]) {
    await page.locator('[data-test="locale"]').selectOption(locale);
    for (const width of widths) {
      await page.setViewportSize({ width, height: width < 768 ? 844 : width === 768 ? 1024 : 900 });
      const result = await page.evaluate(async () => {
        await document.fonts.ready;
        const root = document.documentElement;
        const panel = document.querySelector('[data-test="repairs"]');
        const issues = [];
        if (root.scrollWidth > root.clientWidth) issues.push("page width " + root.scrollWidth);
        for (const element of panel.querySelectorAll("button, input, textarea, select, fieldset, .stage")) {
          if (!element.offsetWidth) continue;
          const box = element.getBoundingClientRect();
          const outside = box.left < -1 || box.right > root.clientWidth + 1;
          const clipped = element.matches("button, .stage") && element.scrollWidth > element.clientWidth + 1;
          if (outside || clipped) issues.push((element.dataset.test || element.textContent.trim().slice(0, 25)) +
            " " + element.scrollWidth + "/" + element.clientWidth);
        }
        return { issues, lang: root.lang, dir: root.dir };
      });
      assert.equal(result.lang, locale);
      assert.equal(result.dir, locale === "ar" ? "rtl" : "ltr");
      if (process.env.SHOTS && state === "B0202" && [390, 768, 1440].includes(width)) {
        await page.screenshot({ path: `${process.env.SHOTS}/repairs-${engine}-${locale}-${width}.png`, fullPage: true });
      }
      if (result.issues.length) failures.push([state, locale, width, ...result.issues].join(" | "));
      checks++;
    }
  }
}

async function exercise(browser, base, { intake, post }) {
  const page = await browser.newPage({ locale: "en" });
  page.setDefaultTimeout(15000);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  // Keep fixture traffic on Playwright's loopback connection during Docker network changes.
  await page.route(new URL(base).origin + "/**", async route => {
    await route.fulfill({ response: await route.fetch() });
  });
  const test = name => page.locator('[data-test="' + name + '"]');
  const rows = test("repair-row").getByRole("button");
  const detail = test("repair-detail");
  const repairList = url => url.pathname.endsWith(".list_repairs");
  await page.goto(base + "#/" + company_id + "/repairs");
  await test("repair-intake-submit").waitFor();
  async function refreshRows() {
    const refreshed = page.waitForResponse(r => repairList(new URL(r.url())));
    await test("repairs").getByRole("searchbox").press("Enter");
    const response = await refreshed;
    assert.ok(response.ok());
    const { message: { repairs } } = await response.json();
    await test("repairs").locator('button[aria-pressed]:enabled').first().waitFor();
    assert.equal(await rows.count(), repairs.length);
    assert.ok((await rows.first().textContent()).includes(repairs[0].serial_number));
  }
  // The archived overflow has nine distinct combinations of longest row and status.
  async function checkRow(id, repair_id, status) {
    if (status) await post("update_repair", { repair_id, status, diagnosis: "Checked power safely; did not replace parts." });
    await refreshRows();
    await layouts(page, id);
  }
  const terminal = await intake("Workshop terminal", "TERMINAL-001");
  await checkRow("B0174");
  await checkRow("B0175", terminal, "in_repair");
  await checkRow("B0184", terminal, "ready");
  await checkRow("B0185", terminal, "returned");
  await post("issue_repair_invoice", { repair_id: terminal, fee: "29.00" });
  await intake("Fixture recovery device", "INTAKE-ACK-LOST");
  await checkRow("B0192");
  const recovery = await intake("Fixture recovery device", "INTAKE-REQUEST-LOST");
  // Same diagnosis-only variation as receiving.mjs, populated like gallery B0202.
  await page.route(repairList, async route => {
    const response = await route.fetch();
    const payload = await response.json();
    payload.message.diagnosis_only = true;
    await route.fulfill({ response, json: payload });
  });
  await checkRow("B0198");
  await checkRow("B0201", recovery, "in_repair");
  await post("update_repair", { repair_id: recovery, status: "ready" });
  await refreshRows();
  await test("locale").selectOption("en");
  await test("repair-diagnosis-only").waitFor();
  const restricted = rows.filter({ hasText: "INTAKE-REQUEST-LOST" });
  await restricted.press("Enter");
  await detail.getByRole("button", { name: "Hand device back" }).waitFor();
  assert.equal(await restricted.getAttribute("aria-pressed"), "true");
  assert.equal(await rows.count(), 3);
  await layouts(page, "B0202");

  await checkRow("B0203", recovery, "returned");
  await rows.filter({ hasText: "TERMINAL-001" }).click();
  await test("repair-invoice-print").waitFor();
  await layouts(page, "invoice");

  await page.unroute(repairList);
  const serial = "S".repeat(80);
  await intake("Werkstatt جهاز " + "X".repeat(110), serial, "in_repair");
  await refreshRows();
  await rows.filter({ hasText: serial }).click();
  await test("repair-part-product").waitFor();
  await layouts(page, "long serial and part form");
  assert.deepEqual(errors, []);
}

const fixture = spawn(process.execPath, ["mock/server.mjs"], {
  env: { ...process.env, SMARTSTOCK_MOCK_PORT: "0" }, stdio: ["ignore", "pipe", "inherit"],
});
let server, browser;
try {
  const [line] = await once(fixture.stdout, "data", { signal: AbortSignal.timeout(10000) });
  const port = String(line).match(/smartstock mock API on (\d+)/)?.[1];
  assert.ok(port);
  const api = "http://127.0.0.1:" + port;
  const records = await seed(api);
  process.env.SMARTSTOCK_API = api;
  server = await createServer({
    // Vite 6 treats port 0 as its default. Start away from it and take the next free port.
    server: { host: "127.0.0.1", port: 18153, strictPort: false },
    logLevel: "error",
  });
  await server.listen();
  const executablePath = engine === "chromium" ? process.env.CHROME ?? "/usr/bin/google-chrome" : undefined;
  browser = await browserType.launch({ executablePath });
  await exercise(browser, server.resolvedUrls.local[0], records);
  console.log(engine, browser.version(), checks, "repair layout checks,", failures.length, "failures");
  if (failures.length) {
    console.error(failures.join("\n"));
    process.exitCode = 1;
  }
} finally {
  fixture.kill();
  await browser?.close();
  await server?.close();
}
