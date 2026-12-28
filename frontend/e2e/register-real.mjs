// Synthetic invoiced-order collection. The backend fixture and browser use only localhost.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { promises as dns } from "node:dns";
import { chromium } from "playwright-core";

const company = "a0000000-0000-4000-8000-000000000001";
const site = process.env.SITE;
assert.match(site ?? "", /^fixture-(ci|pos-[a-z0-9-]+)-a\.smartstock\.localhost$/);
const lookup = dns.lookup;
dns.lookup = (host, ...args) => lookup(host === site ? "127.0.0.1" : host, ...args);
const compose = (...args) => execFileSync("../runtime/compose", args, { encoding: "utf8", timeout: 90000 });
const bench = (...args) => compose("exec", "-T", "backend", "bench", "--site", site, ...args).trim();
const port = compose("port", "gateway", "443").trim().split(":").at(-1);
assert.match(port, /^\d{1,5}$/);
const password = readFileSync(process.env.PASSWORD_FILE, "utf8").trim();
assert.match(password, /^[a-f0-9]{64}$/);
const url = new URL(`https://${site}:${port}/smartstock?company=${company}#/${company}/pos`);
const browser = await chromium.launch({
  executablePath: process.env.CHROME ?? "/usr/bin/google-chrome",
  args: ["--no-sandbox", `--host-resolver-rules=MAP ${site} 127.0.0.1`],
});

const test = (page, name) => page.locator('[data-test="' + name + '"]');
async function session(login, locale) {
  const context = await browser.newContext({ locale, ignoreHTTPSErrors: true, serviceWorkers: "block" });
  context.setDefaultTimeout(20000);
  await context.route("**/*", route => {
    const target = new URL(route.request().url());
    if (target.origin !== url.origin) return route.abort("blockedbyclient");
    return route.continue();
  });
  const page = await context.newPage();
  await page.goto(url.href);
  await test(page, "usr").fill(login);
  await test(page, "pwd").fill(password);
  await test(page, "signin-submit").click();
  await test(page, "nav-pos").waitFor({ state: "attached" });
  await page.goto(url.href);
  await test(page, "pos").waitFor();
  return page;
}

try {
  const fixture = JSON.parse(bench("execute", "smartstock.pos_browser_fixture.prepare").split("\n").at(-1));
  for (const name of ["smartstock_pos_registers", "smartstock_pos_supervisors", "smartstock_receivables"])
    bench("set-config", "-p", name, JSON.stringify(fixture[name]));
  compose("restart", "backend");
  execFileSync("curl", ["--fail", "--silent", "--insecure", "--retry", "20", "--retry-all-errors",
    "--retry-delay", "1", "--resolve", site + ":" + port + ":127.0.0.1", url.origin + "/smartstock"]);
  const cashier = await session("single-receiver@smartstock.example.com", "de");
  const field = name => test(cashier, "pos-" + name);
  await field("float").fill("200");
  await field("open").click();
  await field("order").fill(fixture.order_id);
  await field("find").click();
  await field("cash").fill("680");
  await field("card").fill("320");
  await field("terminal").fill("REG-TEST-001");
  await field("confirm").check();
  let attempts = 0;
  cashier.on("request", request => {
    if (request.url().endsWith(".complete_checkout")) attempts++;
  });
  // Let ERPNext commit, then drop just the browser response.
  await cashier.route("**/api/method/smartstock.api.v1.complete_checkout", async route => {
    const response = await route.fetch({ maxRedirects: 0 });
    assert.equal(response.status(), 200);
    await route.abort("failed");
  }, { times: 1 });
  await field("pay").click();
  await field("refresh").click();
  await field("print").waitFor();
  assert.equal(attempts, 1);
  await field("count").fill("870");
  await field("terminal-total").fill("320");
  await field("close").click();
  await field("review").waitFor();
  assert.equal(await field("variances").count(), 0);
  const reviewer = await session("administrator@smartstock.example.com", "ar");
  await test(reviewer, "pos-variances").click();
  await test(reviewer, "pos-resolution").fill("Confirmed short count. FIN-42.");
  await test(reviewer, "pos-resolve").click();
  await test(reviewer, "pos-resolution-done").waitFor();
  await cashier.reload();
  await field("print").waitFor();
  assert.equal(await field("review").count(), 0);
  const result = JSON.parse(bench("execute", "smartstock.pos_browser_fixture.verify", "--kwargs",
    JSON.stringify({ order_id: fixture.order_id })).split("\n").at(-1));
  assert.deepEqual(result, { cash: 680, card: 320, difference: -10, reviews: 1, outstanding: 0 });
  console.log("PASS E2E-009/010 billed mixed tender, lost response, independent closing review and ERPNext readback");
} finally {
  await browser.close();
}
