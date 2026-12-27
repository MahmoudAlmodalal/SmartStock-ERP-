import assert from "node:assert/strict";
import { chromium } from "playwright-core";

const browser = await chromium.launch({ executablePath: process.env.CHROME ?? "/usr/bin/google-chrome", args: ["--no-sandbox"] });
const page = await browser.newPage({ locale: "ar", viewport: { width: 1440, height: 940 } });
page.setDefaultTimeout(30000);
page.on("pageerror", err => console.error(err));
const test = name => page.locator(`[data-test="${name}"]`);
const click = name => test(name).click();
async function scenario(body) {
  const response = await fetch(process.env.SMARTSTOCK_API + "/mock/scenario", { method:"POST", body:JSON.stringify(body) });
  assert.ok(response.ok);
}
async function view(name, ready) {
  await page.setViewportSize({ width:1440, height:940 });
  await click("nav-" + name);
  await page.locator(ready).first().waitFor();
}
async function layouts(name) {
  for (const width of [1440, 1024, 390]) {
    await page.setViewportSize({ width, height:940 });
    await page.evaluate(() => document.fonts.ready);
    await page.screenshot({ path: `${process.env.SHOTS ?? "/downloads"}/rtl-${name}-${width}.png`, fullPage:true });
    const problems = await page.evaluate(() => {
      const issues = [];
      if (document.documentElement.scrollWidth > innerWidth) issues.push("page overflow");
      for (const el of document.querySelectorAll("main th, main button, [data-test=shelf-summary] > span, [data-column=quantity], [data-test=shelf-product] bdi")) {
        if (!el.offsetWidth) continue;
        if (el.scrollWidth > el.clientWidth + 1) issues.push("clipped " + el.textContent);
        const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
        for (let node; (node = walker.nextNode());) {
          for (const word of node.data.matchAll(/[\p{Script=Arabic}]+|RAM-001/gu)) {
            const range = document.createRange();
            range.setStart(node, word.index);
            range.setEnd(node, word.index + word[0].length);
            if (new Set(Array.from(range.getClientRects(), r => Math.round(r.top))).size > 1) issues.push(word[0]);
          }
        }
      }
      return issues;
    });
    assert.deepEqual(problems, [], name + " " + width + " " + problems.join(", "));
    if (name === "receiving") {
      const actor = test("movement").locator('[data-column="actor"]');
      assert.equal(await actor.innerText(), "single-receiver@smartstock.example.com");
      assert.ok(await actor.evaluate(cell => {
        const table = cell.closest("table");
        return table.scrollWidth <= table.parentElement.clientWidth + 1 && cell.scrollWidth <= cell.clientWidth + 1;
      }), "receiving history fits the panel at " + width);
    }
    if (name === "warehouse") {
      assert.equal(await test("shelf-product").first().isVisible(), width < 640);
      assert.equal(await test("warehouse-item").first().isVisible(), width >= 640);
      if (width < 640) {
        const card = test("shelf-product").first();
        assert.equal(await card.locator("bdi").innerText(), "RAM-001");
        assert.deepEqual(await card.locator("dt").allTextContents(), ["المتاح","المحجوز","الموجود"]);
        assert.ok(await test("warehouse-shelf").evaluateAll(rows => rows.every(r => r.scrollWidth <= r.clientWidth)));
      }
    }
    console.log("PASS RTL",name,width);
  }
}

try {
  await scenario({ reset:true, user:"single" });
  await page.goto(process.env.BASE);
  await test("dashboard").waitFor();
  assert.equal(await page.locator("html").getAttribute("dir"), "rtl");
  await view("receiving", '[data-test="product"]');
  await test("product").selectOption({ index:1 });
  assert.equal(await test("unit").innerText(), "قطعة");
  await test("shelf-search").fill("A-01");
  await page.getByRole("radio").first().check();
  await test("quantity").fill("10");
  await click("review");
  await click("confirm");
  await test("done").waitFor();
  await page.reload();
  await test("movement").waitFor();
  assert.match(await page.locator('[data-column="quantity"]').first().innerText(), /^[\u061c\u200e\u200f]?\+(10|١٠)$/);
  await layouts("receiving");
  await view("warehouse", '[data-test="warehouse-shelf"]');
  await layouts("warehouse");

  await scenario({ user:"admin" });
  await page.setViewportSize({width:1440,height:940});
  await page.goto(process.env.BASE);
  await page.reload();
  await view("catalog", '[data-test="catalog-search"]');
  await layouts("catalog");
  await test("catalog-tab-products").press("ArrowLeft");
  assert.equal(await test("catalog-tab-add").getAttribute("aria-selected"), "true");
  await test("catalog-tab-add").press("End");
  await test("inventory-trace").waitFor();
  assert.equal(await page.getByRole("tabpanel").count(), 1);
  assert.equal(await test("product-add").count(), 0);
  assert.ok(await test("catalog-tab-trace").evaluate(el => el.getBoundingClientRect().left >= 0));
  await test("catalog-tab-trace").press("Home");
  await test("catalog-search").waitFor();
  await view("members","main th");
  await layouts("members");
  await view("repairs",'[data-test="repair-search-submit"]');
  await layouts("repairs");
  await view("reports",'[data-test="report-start"]');
  await test("report-start").fill("31/02/2026");
  assert.equal(await test("report-start").evaluate(el => el.validity.valid), false);
  await test("report-start").fill("01/12/2026");
  await test("report-end").fill("31/12/2026");
  const request = page.waitForRequest(r => r.url().includes("operations_summary") && r.url().includes("period_start"));
  await click("report-apply");
  assert.equal(new URL((await request).url()).searchParams.get("period_start"), "2026-12-01");
  await view("orders",'[data-test="tab-sellerFiles"]');
  await layouts("orders-list");
  assert.ok((await test("orders-search").boundingBox()).width > 240);
  await click("tab-newDirect");
  await layouts("quick-order");
  await page.setViewportSize({width:1440,height:940});
  await click("tab-sellerFiles");
  await test("import-seller").fill("Seller A");
  await test("import-marketplace").fill("DE");
  await test("import-picker").setInputFiles({name:"orders.tsv",mimeType:"text/plain",
    buffer:Buffer.from("order-id\torder-item-id\tpurchase-date\tsku\tquantity-purchased\nRTL-1\ti1\t2026-12-01\tRAM-001\t1")});
  await page.getByText("orders.tsv",{exact:true}).waitFor();
  await click("import-run");
  await click("tab-ordersTitle");
  await click("order-more");
  const more = test("order-more");
  const menu = page.locator('[id="' + await more.getAttribute("aria-controls") + '"]');
  await menu.waitFor();
  const filters = await test("orders-status").locator("xpath=ancestor::form").boundingBox();
  assert.ok((await menu.boundingBox()).y >= filters.y + filters.height);
  await page.keyboard.press("Escape");
  assert.equal(await more.getAttribute("aria-expanded"), "false");
  for (const action of ["order-confirm","order-pick","order-dispatch","invoice-issue"]) {
    await test(action).waitFor();
    assert.equal(await test("order-actions").locator(':scope > button:visible:not([data-test="whatsapp-share"])').count(),1);
    await click(action);
  }
  await test("invoice-sync").waitFor();
  assert.equal(await test("order-actions").locator("button:visible").count(),2);
  await scenario({ rejectNextTransfer:"closed_period" });
  await click("transfer-retry");
  await test("transfer-failure").waitFor();
  assert.equal(await test("invoice-sync").innerText(),"فشل الإرسال للمحاسبة");
  assert.ok(await test("invoice-sync").evaluate(badge => {
    const [red, green, blue] = getComputedStyle(badge).backgroundColor.match(/\d+/g).map(Number);
    return red > green && red > blue;
  }), "the rejection badge has a red background");
  assert.equal(await test("transfer-retry").innerText(),"إعادة الإرسال");
  await click("transfer-refresh");
  for (let n=0;n<2;n++) {
    await click("order-documents");
    await click("invoice-show");
    await test("invoice-panel").waitFor({state:n ? "visible":"hidden"});
  }
  assert.equal(await test("transfer-failure").innerText(),"الفترة المحاسبية للفاتورة مغلقة.");
  await layouts("invoice");
  await click("order-documents");
  await page.keyboard.press("Escape");
  assert.ok(await test("order-documents").evaluate(el => el === document.activeElement));
  await click("transfer-retry");
  await test("invoice-external").waitFor();
  assert.equal(await test("transfer-failure").count(),0);
  assert.equal(await test("invoice-sync").innerText(),"تم الإرسال للمحاسبة");
  console.log("PASS Arabic dates, upload, order actions and accounting rejection recovery");
} finally {
  await browser.close();
}
