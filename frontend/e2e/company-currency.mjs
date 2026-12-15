import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { chromium } from "playwright-core";

const api = process.env.SMARTSTOCK_API;
async function scenario(user, reset = false) {
  const response = await fetch(api + "/mock/scenario", {method:"POST", body:JSON.stringify({user, reset})});
  assert.ok(response.ok);
}
async function call(method, data, write = false) {
  const url = api + "/api/method/smartstock.api.v1." + method;
  const response = write
    ? await fetch(url, {method:"POST", body:JSON.stringify(data)})
    : await fetch(url + "?" + new URLSearchParams(data));
  assert.ok(response.ok, method);
  return (await response.json()).message;
}

await scenario("dualAdmin", true);
const {companies} = await call("context", {});
assert.equal(companies.length, 2);
for (const [index, {company_id}] of companies.entries()) {
  const currency = ["ILS", "USD"][index];
  const {stock} = await call("operations_summary", {company_id});
  assert.equal(stock.currency, currency);
  assert.equal((await call("pc_workspace", {company_id})).base, currency);
  const {customer_id} = await call("create_sales_customer", {company_id, display_name:currency}, true);
  const intake = {company_id, customer_id, operation_reference:randomUUID(), device:"Desktop", serial_number:currency};
  const ticket = await call("receive_repair", intake, true);
  assert.equal(ticket.currency, currency);
  assert.equal(ticket.parts_cost, "0.00");
  assert.equal(ticket.labor_cost, "0.00");
  assert.equal(ticket.display_code, "MNT-0001");
  const {products} = await call("search_order_products", {company_id, currency});
  await call("create_direct_order", {company_id, customer_id, currency, operation_reference:randomUUID(),
    source:"store", lines:[{product_id:products[0].product_id, quantity:1, unit_price:100, discount_percent:0}]}, true);
  const billed = await call("issue_repair_invoice", {company_id, repair_id:ticket.repair_id, fee:"50"}, true);
  assert.equal(billed.currency, currency);
  await call("set_portal_access", {company_id, customer_id, user:"viewer@smartstock.example.com", active:true}, true);
}
await scenario("viewer");
const browser = await chromium.launch({executablePath:process.env.CHROME ?? "/usr/bin/google-chrome", args:["--no-sandbox"]});
try {
  for (const locale of ["ar","en"]) {
    const page = await browser.newPage({locale});
    let networkChanged = false;
    page.on("requestfailed", request => {
      if (request.failure()?.errorText === "net::ERR_NETWORK_CHANGED") networkChanged = true;
    });
    await page.goto(process.env.BASE + "#/customer-portal");
    if (networkChanged) await page.reload();
    await page.getByText("MNT-0001", {exact:true}).waitFor({timeout:8000});
    await page.getByText(/^SO-\d{4}-0001$/).waitFor({timeout:8000});
    assert.doesNotMatch(await page.locator("main").innerText(), /[a-f0-9]{8}-[a-f0-9]{4}-/i);
    await page.close();
  }
  console.log("PASS ILS and USD stock, repairs, PC builder and bilingual portal tickets");
} finally {
  await browser.close();
}
