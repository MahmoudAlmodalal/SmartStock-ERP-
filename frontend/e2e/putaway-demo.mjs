// Review the developer-only fixture with Chromium, independently of the ERPNext mock API.
import assert from "node:assert/strict";
import { chromium } from "playwright-core";

const base = new URL(process.env.BASE ?? "http://127.0.0.1:5173/smartstock/");
assert.equal(base.hostname, "127.0.0.1", "Put-away fixture smoke runs only on a loopback Vite server");
const browser = await chromium.launch({
  executablePath: process.env.CHROME || "/usr/bin/chromium",
  headless: true,
  args: ["--no-sandbox", "--disable-dev-shm-usage"],
});

try {
  const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
  page.setDefaultTimeout(10000);
  const outbound = [];
  page.on("request", request => {
    const url = new URL(request.url());
    if (url.origin !== base.origin || url.pathname.includes("/api/") || request.method() !== "GET") outbound.push(request.method());
  });
  assert.equal((await page.goto(new URL("putaway-demo.html", base).href))?.status(), 200);
  const el = name => page.locator('[data-test="putaway-' + name + '"]');
  const refresh = () => el("refresh").click();
  await refresh();
  await el("preview-quantity").fill("٢");
  assert.match(await el("after-held").textContent(), /^[2٢]$/);
  assert.equal(await el("warehouse").textContent(), "North sample warehouse");
  assert.equal(await el("shelf-code").textContent(), "A-01");
  assert.match(await el("after-shelf").textContent(), /^[3٣]$/);
  assert.equal(await page.locator("html").getAttribute("dir"), "rtl");
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
  await page.locator("select").first().selectOption("en");
  assert.equal(await page.locator("html").getAttribute("dir"), "ltr");
  assert.equal(await el("preview-quantity").inputValue(), "٢");
  assert.equal(await el("after-shelf").textContent(), "3");

  const receipt = el("demo-receipt");
  const line = el("demo-line");
  await line.selectOption("demo-a-line-2");
  await el("preview").waitFor({ state: "detached" });
  assert.equal(await receipt.inputValue(), "demo-a");
  await refresh();
  assert.equal(await el("preview-quantity").inputValue(), "");
  assert.equal(await el("sku").textContent(), "DEMO-ADAPTER-4");
  assert.equal(await el("shelf-code").textContent(), "A-01");
  assert.equal(await el("receipt-remaining").textContent(), "3");
  assert.equal(await el("projection").count(), 0);
  await line.selectOption("demo-a");
  await refresh();
  assert.equal(await el("sku").textContent(), "DEMO-SSD-1");
  assert.equal(await el("receipt-remaining").textContent(), "2");
  assert.equal(await el("preview-quantity").inputValue(), "");
  console.log("PASS developer put-away preview: two product lines in one receipt keep independent quantities");

  await receipt.selectOption("demo-b");
  assert.equal(await line.inputValue(), "demo-b");
  await el("preview").waitFor({ state: "detached" });
  await refresh();
  assert.equal(await el("preview-quantity").inputValue(), "");
  assert.equal(await el("movable").textContent(), "1");
  await el("preview-quantity").fill("2");
  assert.match(await el("quantity-unavailable").textContent(), /Units still movable from this receipt line: 1/);
  assert.equal(await el("projection").count(), 0);
  await receipt.selectOption("demo-c");
  await el("destination").waitFor({ state: "detached" });
  await refresh();
  assert.equal(await el("warehouse").textContent(), "South sample warehouse");
  assert.equal(await el("shelf-code").textContent(), "A-01");
  assert.equal(await el("held").textContent(), "4");
  assert.equal(await el("receipt-remaining").textContent(), "0");
  assert.match(await el("receipt-complete").textContent(), /another receipt/);
  await el("preview-quantity").fill("1");
  assert.equal(await el("projection").count(), 0);
  await page.locator("select").first().selectOption("ar");
  assert.equal(await page.locator("html").getAttribute("dir"), "rtl");
  assert.match(await el("receipt-complete").textContent(), /سند استلام آخر/);
  assert.equal(await page.locator('form,button[type="submit"]').count(), 0);
  assert.deepEqual(outbound, []);
  console.log("PASS developer put-away preview: mobile RTL, receipt reset and no API or write");

  assert.equal((await page.goto(new URL("putaway-demo.html?sources", base).href))?.status(), 200);
  await el("source-refresh").click();
  const choices = el("source-line");
  await choices.waitFor();
  assert.equal(await choices.inputValue(), "");
  assert.deepEqual(await choices.locator("option").evaluateAll(rows => rows.map(row => row.value)),
    ["", "demo-a", "sample-other-ssd-receipt"]);
  assert.equal(await el("refresh").count(), 0);
  await choices.selectOption("sample-other-ssd-receipt");
  await refresh();
  assert.match(await el("receipt-remaining").textContent(), /^[1١]$/);
  assert.equal(await page.locator("html").getAttribute("dir"), "rtl");
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
  await el("demo-receipt").selectOption("demo-c");
  await el("preview").waitFor({ state: "detached" });
  assert.equal(await choices.count(), 0, "Changing warehouse must discard the old receipt choices.");
  await el("source-refresh").click();
  await choices.waitFor();
  assert.deepEqual(await choices.locator("option").evaluateAll(rows => rows.map(row => row.value)), ["", "demo-c"]);
  assert.equal(await choices.inputValue(), "");
  await choices.selectOption("demo-c");
  await page.locator("select").first().selectOption("en");
  await refresh();
  assert.equal(await el("warehouse").textContent(), "South sample warehouse");
  assert.equal(await el("receipt-remaining").textContent(), "0");
  assert.equal(await el("projection").count(), 0);
  assert.equal(await page.locator('form,button[type="submit"]').count(), 0);
  assert.deepEqual(outbound, []);
  console.log("PASS developer put-away source picker: identical SKUs stay distinct and changing scope clears choices without API or write");
  assert.equal((await page.goto(new URL("putaway-demo.html?tracked", base).href))?.status(), 200);
  const tracked = name => page.locator('[data-test="tracked-demo-' + name + '"]');
  const counts = async () => Promise.all(["posted", "open", "missing", "unidentified", "unposted"].map(
    name => tracked(name).textContent(),
  ));
  assert.equal(await page.locator("html").getAttribute("dir"), "rtl");
  assert.match(await tracked("hold").textContent(), /غير متاحة للبيع/);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
  await tracked("language").selectOption("en");
  assert.deepEqual(await counts(), ["7", "3", "2", "1", "0"]);
  await tracked("order").selectOption("second");
  assert.deepEqual(await counts(), ["1", "0", "0", "0", "0"]);
  assert.equal(await tracked("stage").count(), 0);
  await tracked("order").selectOption("first");
  assert.deepEqual(await counts(), ["7", "3", "2", "1", "0"]);
  await tracked("stage").selectOption("identified");
  assert.deepEqual(await counts(), ["7", "3", "2", "0", "1"]);
  await tracked("stage").selectOption("verified");
  assert.deepEqual(await counts(), ["8", "2", "2", "0", "0"]);
  assert.equal(await tracked("hold").count(), 0);
  await tracked("language").selectOption("de");
  assert.equal(await page.locator("html").getAttribute("lang"), "de");
  assert.equal(await page.locator("html").getAttribute("dir"), "ltr");
  assert.equal(await page.getByText("Nicht geliefert", { exact: true }).count(), 1);
  assert.deepEqual(await counts(), ["8", "2", "2", "0", "0"]);
  assert.equal(await page.locator('form,button[type="submit"]').count(), 0);
  assert.deepEqual(outbound, []);
  console.log("PASS developer tracked receiving preview: Arabic phone, separate orders, German labels and no API or write");
} finally {
  await browser.close();
}
