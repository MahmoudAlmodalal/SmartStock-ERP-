import assert from "node:assert/strict";
import { chromium } from "playwright-core";

const fixture = process.env.SMARTSTOCK_DIRECT_FIXTURE === "1";
const args=["--no-sandbox"];
if (fixture) {
  const site=new URL(process.env.BASE);
  assert.ok(process.env.SMARTSTOCK_FIXTURE_PASSWORD);
  assert.ok(site.hostname.endsWith(".smartstock.localhost") || /^192\.168\.\d+\.\d+$/.test(site.hostname));
  args.push("--unsafely-treat-insecure-origin-as-secure="+site.origin);
}
const browser = await chromium.launch({executablePath: process.env.CHROME || "/usr/bin/google-chrome", args});
try {
  for (const width of [1440,390]) {
    const page = await browser.newPage({locale:"ar",viewport:{width,height:900}});
    page.setDefaultTimeout(10000);
    page.on("pageerror", err=>console.error(err));
    if(fixture){
      const response=await page.request.post(new URL("/api/method/login",process.env.BASE).href,{
        form:{usr:"administrator@smartstock.example.com",pwd:process.env.SMARTSTOCK_FIXTURE_PASSWORD}
      });
      assert.equal(response.status(),200);
      page.on("response",r=>{if(r.status()>=400)console.error(r.status(),new URL(r.url()).pathname)});
    } else {
      const scenario = await fetch(process.env.SMARTSTOCK_API+"/mock/scenario",{method:"POST",body:JSON.stringify({reset:true,user:"admin"})});
      assert.ok(scenario.ok);
    }
    const test = id=>page.locator('[data-test="'+id+'"]');
    await page.goto(process.env.BASE);
    await test("nav-orders").waitFor({state:"attached"});
    const start=performance.now();
    await test("nav-orders").evaluate(el=>el.click());
    await test("orders-list").waitFor();
    assert.ok(!(await test("quick-order").isVisible()));
    await test("tab-newDirect").click();
    await test("quick-name").fill("أحمد علي "+width);
    await test("quick-phone").fill("059"+String(Date.now()).slice(-7));
    await test("quick-currency").selectOption(width===390?"USD":"ILS");
    await test("quick-sku").fill("RAM-001");
    await test("quick-add").waitFor();
    assert.match(await test("quick-add").innerText(),/A-01/);
    await test("quick-sku").press("Enter");
    await test("quick-price").fill("100");
    assert.equal(await page.evaluate(()=>document.documentElement.dir),"rtl");
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    const created=page.waitForResponse(r=>r.url().endsWith(".create_direct_order"));
    await test("quick-save").click();
    const response=await created;
    assert.equal(response.status(),200);
    const {message:order}=await response.json();
    assert.equal(order.status,"confirmed");
    assert.ok(order.sales_order);
    await test("order-saved").waitFor();
    assert.match(await test("order-saved").innerText(),/حجز المخزون/);
    assert.match(order.display_code, /^SO-\d{4}-\d{4,}$/);
    assert.ok((await test("order-saved").innerText()).includes(order.display_code));
    const row=test("order").first();
    const action=id=>row.locator('[data-test="'+id+'"]');
    await action("order-pick").waitFor({state:"attached"});
    const duration=(performance.now()-start)/1000;
    console.log(width,"px",duration,"seconds");
    assert.ok(duration<30);
    if(fixture){
      await action("order-pick").click();
      await action("order-dispatch").click();
      const issued=page.waitForResponse(r=>r.url().endsWith(".issue_invoice"));
      await action("invoice-issue").click();
      const invoiceResponse=await issued;
      assert.equal(invoiceResponse.status(),200);
      const {message:invoice}=await invoiceResponse.json();
      assert.equal(invoice.currency,width===390?"USD":"ILS");
      assert.equal(Number(invoice.total),100);
      console.log("Posted",invoice.total,invoice.currency,"=",invoice.base_total,invoice.base_currency);
    }
    await test("nav-finance").evaluate(el=>el.click());
    await test("provider").waitFor();
    await test("datev-start").fill("01/12/2025");
    await test("datev-end").fill("31/12/2026");
    await test("datev-create").click();
    await test("reconciliation").first().waitFor();
    if(fixture){
      if(width===390){
        await page.locator('select[aria-label="CSV / XLSX"]').selectOption("xlsx");
        await test("datev-create").click();
        await test("reconciliation").first().waitFor();
      }
      await test("datev-create").click();
      const file=page.waitForEvent("download");
      await test("datev-download").first().click();
      assert.ok((await file).suggestedFilename().endsWith(width===390?".xlsx":".csv"));
    }
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await page.close();
  }
} finally { await browser.close() }
