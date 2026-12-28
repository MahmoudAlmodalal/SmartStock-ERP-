// Run on the disposable register fixture after register-real.mjs.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { chromium } from "playwright-core";

const company = "a0000000-0000-4000-8000-000000000001";
const site = process.env.SITE;
assert.match(site ?? "", /^fixture-(ci|pos-[a-z0-9-]+)-a\.smartstock\.localhost$/);
const compose = (...args) => execFileSync("../runtime/compose", args, { encoding: "utf8", timeout: 90000 });
const read = (doctype,filters,fields) => JSON.parse(compose("exec","-T","backend","bench","--site",site,"execute",
  "frappe.get_all","--kwargs",JSON.stringify({doctype,filters,fields})).trim().split("\n").at(-1));
const port = compose("port", "gateway", "443").trim().split(":").at(-1);
assert.match(port, /^\d{1,5}$/);
const password = readFileSync(process.env.PASSWORD_FILE, "utf8").trim();
assert.match(password, /^[a-f0-9]{64}$/);
const origin = "https://" + site + ":" + port;
const login = "single-receiver@smartstock.example.com";
const user = "viewer@smartstock.example.com";
const admin = "administrator@smartstock.example.com";
const events = () => read("SmartStock POS Event", {company, register_id:"RC-1"},["name","event_kind"]);
const before = events();
assert.equal(before.length, 3);
const browser = await chromium.launch({executablePath: process.env.CHROME ?? "/usr/bin/google-chrome",
  args:["--no-sandbox", "--host-resolver-rules=MAP " + site + " 127.0.0.1"]});
const test = (page, key) => page.locator('[data-test="'+key+'"]');
const endpoint = (page, name) => page.waitForResponse(r=>new URL(r.url()).pathname.endsWith("."+name));
async function session(name,view) {
  const ctx = await browser.newContext({ignoreHTTPSErrors:true,locale:"en-US",serviceWorkers:"block"});
  ctx.setDefaultTimeout(18000);
  await ctx.route("**/*", route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
  const page = await ctx.newPage();
  await page.goto(origin + (view === "portal" ? "/smartstock-portal" : "/smartstock?company="+company+"#/"+company+"/"+view));
  await test(page,"usr").fill(name);
  await test(page,"pwd").fill(password);
  await test(page,"signin-submit").click();
  return page;
}
try {
  const manager = await session(admin,"members");
  const role = manager.locator('[data-test="member"][data-user="'+login+'"] [data-test="role"]');
  assert.equal(await role.inputValue(), "Cashier");
  const cashier = await session(login, "pos");
  await test(cashier,"pos-float").fill("55");
  async function change(value) {
    const [reply] = await Promise.all([endpoint(manager,"update_member"),role.selectOption(value)]);
    assert.equal(reply.status(),200);
  }
  try {
    await change("Viewer");
    const [rejected] = await Promise.all([endpoint(cashier,"open_pos_shift"),test(cashier,"pos-open").click()]);
    assert.equal(rejected.status(),403);
    assert.equal((await rejected.json()).error.code,"permission_denied");
    assert.deepEqual(events().map(e => e.name).sort(), before.map(e => e.name).sort());
    console.log("PASS E2E-018 revoked register permission blocked shift opening, unchanged three native POS events");
  } finally {
    await change("Cashier");
  }
  await test(manager,"nav-quotes").click();
  const contacts = test(manager,"portal-contacts");
  await contacts.getByRole("combobox").selectOption({label:"POS rehearsal"});
  const current = contacts.locator("li").filter({hasText:user});
  await contacts.locator('input[type=email]').fill(user);
  const [grant] = await Promise.all([endpoint(manager,"set_portal_access"),
      contacts.locator("button").filter({hasText:"Grant portal access"}).first().click()]);
  assert.equal(grant.status(),200);
  const granted = (await grant.json()).message.grant_id;
  let revoked=false;
  const revoke = async () => {
    const [reply] = await Promise.all([endpoint(manager,"set_portal_access"),
      current.getByRole("button",{name:"Revoke access",exact:true}).click()]);
    assert.equal(reply.status(),200);
    assert.equal((await reply.json()).message.active,false);
    revoked = true;
  };
  try {
    const portal = await session(user,"portal");
    const button = test(portal,"portal-order").getByRole("button",{name:"Download invoice",exact:true});
    const [allowed] = await Promise.all([endpoint(portal,"portal_document"),button.click()]);
    assert.equal(allowed.status(),200);
    assert.ok((await allowed.json()).message.pdf_base64.startsWith("JVBER"));
    await revoke();
    const [denied] = await Promise.all([endpoint(portal,"portal_document"),button.click()]);
    assert.equal(denied.status(),404);
    const body = await denied.json();
    assert.equal(body.error.code,"portal_not_found");
    assert.ok(!body.message?.pdf_base64);
    await test(portal, "portal-order").waitFor({state:"detached"});
    assert.equal(await portal.getByText("POS rehearsal", {exact:false}).count(), 0);
    const native = read("SmartStock Portal Access",{company,user,name:granted},["active"]);
    assert.deepEqual(native,[{active:0}]);
    console.log("PASS E2E-027 invoice accessible only before grant revocation, stale orders removed, native grant inactive");
  } finally {
    if (!revoked) await revoke();
  }
} finally {
  await browser.close();
}
