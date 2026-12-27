import assert from "node:assert/strict";
import { chromium } from "playwright-core";

const browser = await chromium.launch({executablePath:process.env.CHROME ?? "/usr/bin/google-chrome",args:["--no-sandbox"]});
const page = await browser.newPage({locale:"ar",viewport:{width:1440,height:940}});
page.setDefaultTimeout(12000);
const test = key => page.locator(`[data-test="${key}"]`);
async function checkLabel(button, title, value) {
  // Capture the print document before Chromium can close the dialog.
  await page.evaluate(() => {
    const append = document.body.append;
    document.body.append = function (...nodes) {
      append.apply(this, nodes);
      const frame = nodes.find(node => node instanceof HTMLIFrameElement);
      if (frame) {
        this.append = append;
        frame.contentWindow.print = () => frame.dataset.printed = "true";
      }
    };
  });
  await button.click();
  const label = page.frameLocator(`iframe[title="${value}"][data-printed]`);
  await label.locator("svg path").first().waitFor();
  assert.equal(await label.locator("div").innerText(), title);
  assert.equal(await label.locator("strong").innerText(), value);
  const html = await label.locator("html").evaluate(el => el.outerHTML);
  const preview = await browser.newPage();
  await preview.setContent(html);
  const pdf = await preview.pdf({ preferCSSPageSize: true });
  const pages = [...pdf.toString("latin1").matchAll(/\/MediaBox\s*\[0 0 ([\d.]+) ([\d.]+)\]/g)];
  assert.equal(pages.length, 1);
  assert.ok(Math.abs(Number(pages[0][1]) * 25.4 / 72 - 50) < 0.5);
  assert.ok(Math.abs(Number(pages[0][2]) * 25.4 / 72 - 30) < 0.5);
  await preview.close();
  await page.locator(`iframe[title="${value}"]`).evaluate(el => el.contentWindow.dispatchEvent(new Event("afterprint")));
}
async function login(user,reset=false) {
  const res = await fetch(process.env.SMARTSTOCK_API+"/mock/scenario",{method:"POST",body:JSON.stringify({user,reset})});
  assert.ok(res.ok);
  await page.goto(process.env.BASE);
  await page.reload();
  await test("dashboard").waitFor();
}
try {
  await login("admin",true);
  const company_id = "a0000000-0000-4000-8000-000000000001";
  const setup = await fetch(process.env.SMARTSTOCK_API+"/api/method/smartstock.api.v1.create_product",{
    method:"POST", body:JSON.stringify({company_id,sku:"GPU-001",name:"Graphics",tracking:"serial",unit_code:"pcs"})});
  const gpu = (await setup.json()).message;
  await login("single");
  await test("nav-receiving").click();
  await test("product").selectOption(gpu.product_id);
  await test("shelf-search").fill("A-01");
  await page.getByRole("radio").first().check();
  await test("quantity").fill("2");
  await test("receipt-serials").fill("GPU-S1\nGPU-S2");
  await test("price-mode").selectOption("cost");
  await test("unit-cost").fill("300");
  await page.locator("fieldset:has([data-test=unit-cost]) > p bdi").filter({hasText:/^300\.00 /}).waitFor();
  await test("review").click();
  await test("confirm").click();
  await test("done").waitFor();
  await checkLabel(test("done").locator("button").filter({hasText:"GPU-S1"}), "GPU-001", "GPU-S1");
  const shared = page.locator("details.delivery");
  await shared.locator("summary").click();
  await shared.locator("select").first().selectOption({index:1});
  await shared.locator("button").first().click();
  const draft = shared.locator("form:has(select)");
  await draft.locator("select").selectOption(gpu.product_id);
  await draft.locator("[data-test=delivery-quantity]").fill("2");
  await draft.locator("textarea").fill("NEXT-1\nnext-1");
  assert.ok(await draft.locator("button.primary").isDisabled());
  await draft.locator("textarea").fill("NEXT-1\nNEXT-2");
  assert.ok(await draft.locator("button.primary").isEnabled());
  console.log("PASS Arabic serialized receipt with unit cost");
  await login("admin");
  await test("nav-orders").click();
  const panel = test("pc-builder");
  await test("tab-pcTitle").click();
  await panel.locator("form select").first().selectOption("buyer");
  await panel.locator("form select").last().selectOption("desktop");
  await panel.locator("form button").click();
  await panel.getByText("950 ILS", {exact:true}).waitFor();
  for (const sku of ["GPU-001","RAM-001","RAM-001"]) {
    await test("pc-search").fill(sku);
    await panel.getByRole("button").filter({hasText:sku}).click();
  }
  const release = page.waitForRequest(r=>r.url().endsWith(".assemble_order"));
  await test("pc-release").click();
  assert.deepEqual((await release).postDataJSON().components.map(c=>c.quantity),[1,2]);
  const inside = key => panel.locator(`[data-test="${key}"]`);
  const opened = page.context().waitForEvent("page");
  await inside("pc-print").click();
  const sheet = await opened;
  assert.match(await sheet.locator("body").innerText(), /A-01/);
  await sheet.close();
  await inside("build-scans").fill("GPU-S1");
  await inside("build-pick").click();
  await inside("build-fault").click();
  await inside("build-part").selectOption("GPU-001");
  await inside("build-serial").selectOption("GPU-S1");
  await inside("build-reason").fill("فشل الاختبار");
  await inside("build-quarantine").click();
  await inside("build-paused").waitFor();
  assert.match(await panel.innerText(),/GPU-S2/);
  await inside("build-replacement").fill("GPU-S2");
  await inside("build-resume").click();
  await panel.getByText("GPU-S2 · GPU-001 × 1", {exact:true}).waitFor();
  await checkLabel(inside("print-label").filter({hasText:"GPU-S2"}), "GPU-001", "GPU-S2");
  await panel.locator("form input[placeholder]").fill("PC-S1");
  await panel.locator("form:has(input[placeholder]) button").click();
  await checkLabel(inside("print-label").filter({hasText:"PC-S1"}), "PC-001", "PC-S1");
  await test("tab-ordersTitle").click();
  await test("order-dispatch").click();
  const issued = page.waitForResponse(r => r.url().endsWith(".issue_invoice"));
  await test("invoice-issue").click();
  const invoice = (await (await issued).json()).message;
  assert.deepEqual(invoice.lines, [{item_code:"PC-001", quantity:1, rate:"950.00", amount:"950.00"}]);
  assert.equal(invoice.total, "950.00");
  assert.equal(invoice.currency, "ILS");
  const saved = await fetch(process.env.SMARTSTOCK_API + "/api/method/smartstock.api.v1.get_invoice?" +
    new URLSearchParams({company_id, order_id:invoice.order_id}));
  assert.deepEqual((await saved.json()).message, invoice);
  await test("invoice-sync").waitFor();
  await test("orders-list").locator(":scope > details > summary").click();
  await test("warranty").locator("input").fill("GPU-S2");
  await test("warranty").locator("button").click();
  await test("warranty").getByText(/ACC-SINV/).waitFor();
  assert.match(await test("warranty").innerText(),/PC-S1/);
  console.log("PASS custom PC, DOA replacement, dispatch, invoice and Arabic warranty lookup");
  await test("nav-warehouse").click();
  const rmas = test("supplier-rmas");
  await rmas.getByText("في العزل").waitFor();
  assert.match(await rmas.innerText(), /GPU-S1/);
  await rmas.getByText("تحويل لمرتجع مورد (RMA)").click();
  await rmas.getByText("أُرسل للمورد").waitFor();
  await rmas.getByText("إشعار دائن").click();
  await rmas.getByRole("status").filter({hasText:"إشعار دائن"}).waitFor();
  await page.reload();
  await rmas.getByRole("status").filter({hasText:"إشعار دائن"}).waitFor();
  assert.match(await rmas.innerText(), /PR-MOCK-001/);
  const shelf = test("warehouse-shelf").first();
  await checkLabel(shelf.locator('[data-test="print-label"]'), await shelf.locator("header > span").nth(1).innerText().then(s => s.split(" · ")[0]), await test("warehouse-shelf-code").first().innerText());
  console.log("PASS supplier RMA and single-page 50 x 30 mm labels");
} finally {
  await browser.close();
}
