// Native fixture proof of the Arabic phone preview; no application writes are allowed.
import { chromium } from "playwright-core";
import { readFileSync } from "node:fs";

const FIXTURE = /^fixture-perf-[a-z0-9](?:[a-z0-9-]{0,32}[a-z0-9])?-a\.smartstock\.localhost$/;
const COMPANY = "a0000000-0000-4000-8000-000000000001";
const ORDER = "BENCH-ASSIGNED-MOBILE";
const SKU = "BENCH-PILOT-00001";
const ADMIN = "administrator@smartstock.example.com";
const WORKER = "single-receiver@smartstock.example.com";
const VIEWER = "viewer@smartstock.example.com";

let stage = "configuration";
async function run() {
  const { PILOT_FIXTURE_SITE: host, PILOT_FIXTURE_PORT: port, PILOT_FIXTURE_PASSWORD_FILE: passwordFile } = process.env;
  if (!FIXTURE.test(host ?? "") || !/^[0-9]{1,5}$/.test(port ?? "") || Number(port) < 1
      || Number(port) > 65535 || !passwordFile) throw new Error("Invalid disposable fixture.");
  const password = readFileSync(passwordFile, "utf8").trim();
  if (!/^[0-9a-f]{64}$/.test(password)) throw new Error("Expected a synthetic fixture password.");
  const url = new URL(`https://${host}:${port}/smartstock?company=${COMPANY}#/${COMPANY}/stock`);
  stage = "browser";
  const browser = await chromium.launch({
    executablePath: process.env.CHROME ?? "/usr/bin/google-chrome",
    args: ["--no-sandbox", `--host-resolver-rules=MAP ${host} 127.0.0.1`],
  });

  async function signedIn(login, expectedRole) {
    const context = await browser.newContext({
      viewport: { width: 390, height: 844 }, locale: "ar", ignoreHTTPSErrors: true, serviceWorkers: "block",
    });
    context.setDefaultTimeout(15000);
    await context.addInitScript(() => localStorage.setItem("smartstock:locale", "ar"));
    let loginRequests = 0;
    await context.route("**/*", route => {
      const resource = new URL(route.request().url());
      const method = route.request().method();
      if (resource.origin !== url.origin) return route.abort("blockedbyclient");
      if (method === "GET" || method === "HEAD") return route.continue();
      if (method === "POST" && resource.pathname === "/api/method/login" && loginRequests === 0) {
        loginRequests++;
        return route.continue();
      }
      return route.abort("blockedbyclient");
    });
    const page = await context.newPage();
    await page.goto(url.href);
    await page.locator('[data-test="usr"]').fill(login);
    await page.locator('[data-test="pwd"]').fill(password);
    await page.locator('[data-test="signin-submit"]').click();
    await page.locator('[data-test="stock-filter"]').waitFor();
    const reply = await page.evaluate(async company => {
      const r = await fetch(`/api/method/smartstock.api.v1.context?company_id=${company}`, { cache: "no-store" });
      return r.ok ? (await r.json()).message : null;
    }, COMPANY);
    if (loginRequests !== 1 || reply?.user?.login !== login || reply.company_id !== COMPANY
        || !reply.companies.some(row => row.company_id === COMPANY && row.role === expectedRole)) {
      throw new Error("Unexpected fixture role.");
    }
    return { page, hasPreview: reply.assigned_pick_preview === true };
  }

  try {
    stage = "admin_fixture_lookup";
    const { page: admin } = await signedIn(ADMIN, "Administrator");
    const orderId = await admin.evaluate(async ({ company, reference }) => {
      const params = new URLSearchParams({ company_id: company, search: reference });
      const r = await fetch(`/api/method/smartstock.api.v1.list_orders?${params}`, { cache: "no-store" });
      const rows = r.ok ? (await r.json()).message.orders : [];
      const found = rows.filter(row => row.external_order_id === reference
        && row.seller_account === "Synthetic Mobile Preview" && row.status === "confirmed");
      return found.length === 1 ? found[0].order_id : null;
    }, { company: COMPANY, reference: ORDER });
    if (!/^[0-9a-f-]{36}$/i.test(orderId ?? "")) throw new Error("Expected a reserved fixture order.");

    stage = "assigned_phone_preview";
    const { page: worker, hasPreview } = await signedIn(WORKER, "Warehouse Employee");
    if (!hasPreview || await worker.locator("html").getAttribute("dir") !== "rtl") throw new Error("Expected assigned Arabic preview.");
    const panel = worker.locator('[data-test="assigned-pick-preview"]');
    await panel.waitFor();
    const reply = worker.waitForResponse(response => new URL(response.url()).pathname.endsWith(".assigned_pick_preview")
      && response.request().method() === "GET").catch(() => null);
    await panel.locator('[data-test="assigned-pick-reference"]').fill(orderId);
    await panel.locator('[data-test="assigned-pick-open"]').click();
    const response = await reply;
    const result = response?.ok() ? (await response.json()).message : null;
    const [reserved] = result?.lines ?? [];
    if (result?.order_id !== orderId || result.lines.length !== 1 || reserved?.sku !== SKU
        || reserved.shelf !== "B-03" || reserved.quantity !== 1 || Object.keys(reserved).length !== 3) {
      throw new Error("Unexpected fixture preview payload.");
    }
    const line = panel.locator('[data-test="assigned-pick-line"]');
    await line.getByText(SKU, { exact: true }).waitFor();
    await line.getByText("B-03", { exact: true }).waitFor();
    if (await panel.locator("button").count() !== 1 || await worker.locator('[data-test="nav-orders"]').count()) {
      throw new Error("Unexpected write action or order-management navigation.");
    }

    stage = "viewer_denied";
    const { page: viewer, hasPreview: visibleToViewer } = await signedIn(VIEWER, "Viewer");
    if (visibleToViewer || await viewer.locator('[data-test="assigned-pick-preview"]').count()) {
      throw new Error("Read-only viewer must not see assigned preview.");
    }
    const denied = await viewer.evaluate(async ({ company, id }) => {
      const r = await fetch("/api/method/smartstock.api.v1.assigned_pick_preview?"
        + new URLSearchParams({ company_id: company, order_id: id }), { cache: "no-store" });
      return r.status;
    }, { company: COMPANY, id: orderId });
    if (denied !== 403) throw new Error("Viewer's fixture preview request was not refused.");
    console.log("PASS assigned Arabic phone preview: exact SKU and shelf, ordinary viewer denied, no business writes");
  } finally {
    await browser.close();
  }
}

run().catch(() => {
  console.error(`Assigned fixture mobile preview failed at ${stage}.`);
  process.exitCode = 1;
});
