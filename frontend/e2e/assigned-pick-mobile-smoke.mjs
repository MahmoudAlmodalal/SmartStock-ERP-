// Native fixture proof of the Arabic phone preview. Only login and, when
// explicitly enabled, one supervisor cache-only reference issuance are allowed.
import { chromium } from "playwright-core";
import { readFileSync } from "node:fs";

const FIXTURE = /^fixture-perf-[a-z0-9](?:[a-z0-9-]{0,32}[a-z0-9])?-a\.smartstock\.localhost$/;
const COMPANY = "a0000000-0000-4000-8000-000000000001";
const ORDER = "BENCH-ASSIGNED-MOBILE";
const SKU = "BENCH-PILOT-00001";
const ADMIN = "administrator@smartstock.example.com";
const WORKER = "single-receiver@smartstock.example.com";
const VIEWER = "viewer@smartstock.example.com";
const ISSUE = "/api/method/smartstock.api.v1.issue_assigned_pick_reference";
const READ_REFERENCE = "/api/method/smartstock.api.v1.assigned_pick_by_reference";
const handoff = process.env.PILOT_ASSIGNED_REFERENCE_HANDOFF === "true";
const supervisorUi = process.env.PILOT_ASSIGNED_SUPERVISOR_UI === "true";
const returnCheck = process.env.PILOT_ASSIGNED_RETURN_CHECK === "true";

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
    let issueRequests = 0;
    let pausedReferenceRead;
    function pauseReferenceRead(reference) {
      if (login !== WORKER || pausedReferenceRead) throw new Error("Unexpected reference pause.");
      let release;
      const gate = new Promise(resolve => { release = resolve; });
      const pause = { reference, gate };
      pausedReferenceRead = pause;
      return () => {
        if (pausedReferenceRead === pause) pausedReferenceRead = undefined;
        release();
      };
    }
    await context.route("**/*", route => {
      const resource = new URL(route.request().url());
      const method = route.request().method();
      if (resource.origin !== url.origin) return route.abort("blockedbyclient");
      if (method === "GET" || method === "HEAD") {
        const pause = pausedReferenceRead;
        if (pause && method === "GET" && resource.pathname === READ_REFERENCE
            && resource.searchParams.get("company_id") === COMPANY
            && resource.searchParams.get("reference") === pause.reference) {
          pausedReferenceRead = undefined;
          return pause.gate.then(() => route.continue());
        }
        return route.continue();
      }
      if (method === "POST" && resource.pathname === "/api/method/login" && loginRequests === 0) {
        loginRequests++;
        return route.continue();
      }
      if (handoff && login === ADMIN && method === "POST" && resource.pathname === ISSUE && issueRequests === 0) {
        issueRequests++;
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
    return { context, page, issueCount: () => issueRequests, hasPreview: reply.assigned_pick_preview === true,
      canIssue: reply.assigned_pick_reference_issuance === true, pauseReferenceRead };
  }

  try {
    stage = "admin_fixture_lookup";
    const { context: adminContext, page: admin, issueCount, canIssue } = await signedIn(ADMIN, "Administrator");
    const orderId = await admin.evaluate(async ({ company, reference }) => {
      const params = new URLSearchParams({ company_id: company, search: reference });
      const r = await fetch(`/api/method/smartstock.api.v1.list_orders?${params}`, { cache: "no-store" });
      const rows = r.ok ? (await r.json()).message.orders : [];
      const found = rows.filter(row => row.external_order_id === reference
        && row.seller_account === "Synthetic Mobile Preview" && row.status === "confirmed");
      return found.length === 1 ? found[0].order_id : null;
    }, { company: COMPANY, reference: ORDER });
    if (!/^[0-9a-f-]{36}$/i.test(orderId ?? "")) throw new Error("Expected a reserved fixture order.");

    let shortCode = null;
    if (handoff) {
      stage = "supervisor_issues_reference";
      let issued;
      if (supervisorUi) {
        if (!canIssue) throw new Error("The supervisor must see the fixture issuance control.");
        await admin.locator('[data-test="nav-orders"]').click();
        const row = admin.locator('[data-test="order"]').filter({ has: admin.getByText(ORDER, { exact: true }) });
        await row.locator('[data-test="order-picklist"]').click();
        const control = row.locator('[data-test="assigned-pick-handoff"]');
        await control.waitFor();
        const beforeIssue = await admin.evaluate(() => Date.now());
        await admin.clock.setFixedTime(beforeIssue);
        const pending = admin.waitForResponse(r => new URL(r.url()).pathname === ISSUE && r.request().method() === "POST");
        await control.locator('[data-test="assigned-pick-issue"]').click();
        const r = await pending;
        issued = r.ok() ? (await r.json()).message : null;
        if (!issued || r.request().postDataJSON()?.order_id !== orderId) throw new Error("No code returned for the selected order.");
        await control.locator('[data-test="assigned-pick-issued-code"]').filter({ hasText: issued.reference }).waitFor();
        stage = "supervisor_reads_expiry_on_return";
        await control.getByText(/^الوقت المتبقي: (?:15|١٥|۱۵) دقيقة\.$/).waitFor();
        await admin.clock.setFixedTime(beforeIssue + 7 * 60_000);
        await admin.evaluate(() => window.dispatchEvent(new Event("pageshow")));
        await control.getByText(/^الوقت المتبقي: [8٨۸] دقيقة\.$/).waitFor();
        await admin.clock.setFixedTime(beforeIssue + 900_001);
        await admin.evaluate(() => window.dispatchEvent(new Event("pageshow")));
        await control.locator('[data-test="assigned-pick-issued-code"]').waitFor({ state: "detached" });
        await control.locator('[data-test="assigned-pick-handoff-feedback"]').getByText(/^انتهت صلاحية الرمز/).waitFor();
        if (issueCount() !== 1 || await control.locator('[data-test="assigned-pick-issue"]').isDisabled()) {
          throw new Error("The supervisor clock must not renew the fixture code automatically.");
        }
        console.log("PASS assigned fixture supervisor UI: Arabic clock updates on return and hides the expired code without reissuing");
      } else {
        issued = await admin.evaluate(async ({ path, company, id }) => {
          const r = await fetch(path, {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-Frappe-CSRF-Token": window.csrf_token ?? "" },
            body: JSON.stringify({ company_id: company, order_id: id }),
          });
          return r.ok ? (await r.json()).message : null;
        }, { path: ISSUE, company: COMPANY, id: orderId });
      }
      if (issueCount() !== 1 || !/^(?:[A-Z2-7]{4}-){3}[A-Z2-7]$/.test(issued?.reference ?? "")
          || issued.expires_in !== 900 || Object.keys(issued).sort().join(",") !== "expires_in,reference") {
        throw new Error("Expected a short-lived opaque fixture code.");
      }
      shortCode = issued.reference;
      await adminContext.close();
    }

    stage = "assigned_phone_preview";
    const { page: worker, hasPreview, canIssue: workerCanIssue, pauseReferenceRead } = await signedIn(WORKER, "Warehouse Employee");
    if (!hasPreview || workerCanIssue || await worker.locator("html").getAttribute("dir") !== "rtl") throw new Error("Expected assigned Arabic preview only.");
    const panel = worker.locator('[data-test="assigned-pick-preview"]');
    await panel.waitFor();
    const readPath = handoff ? READ_REFERENCE : "/api/method/smartstock.api.v1.assigned_pick_preview";
    const reply = worker.waitForResponse(response => new URL(response.url()).pathname === readPath
      && response.request().method() === "GET").catch(() => null);
    const field = panel.locator('[data-test="assigned-pick-reference"]');
    await field.fill(shortCode ?? orderId);
    await panel.locator('[data-test="assigned-pick-open"]').click();
    const response = await reply;
    const result = response?.ok() ? (await response.json()).message : null;
    const [reserved] = result?.lines ?? [];
    const exactReference = handoff
      ? result?.reference === shortCode && Object.keys(result).sort().join(",") === "lines,reference"
        && !response.url().includes(orderId)
      : result?.order_id === orderId;
    if (!exactReference || result.lines.length !== 1 || reserved?.sku !== SKU
        || reserved.shelf !== "B-03" || reserved.quantity !== 1 || Object.keys(reserved).length !== 3) {
      throw new Error("Unexpected fixture preview payload.");
    }
    const line = panel.locator('[data-test="assigned-pick-line"]');
    await line.getByText(SKU, { exact: true }).waitFor();
    await line.getByText("B-03", { exact: true }).waitFor();
    if (!/[:：]\s*[1١۱]$/.test((await line.locator("span").last().innerText()).trim())) {
      throw new Error("Expected the reserved quantity in the Arabic panel.");
    }
    if (await panel.locator("button").count() !== 1 || await worker.locator('[data-test="nav-orders"]').count()) {
      throw new Error("Unexpected write action or order-management navigation.");
    }
    if (handoff && returnCheck) {
      stage = "return_rechecks_existing_code";
      await worker.evaluate(() => window.dispatchEvent(new Event("pagehide")));
      await line.waitFor({ state: "hidden" });
      let returnReads = 0;
      const countRead = req => {
        if (req.method() === "GET" && new URL(req.url()).pathname === READ_REFERENCE) returnReads++;
      };
      worker.on("request", countRead);
      // Hold the read in the existing fixture guard so each request is continued only once.
      const releaseRead = pauseReferenceRead(shortCode);
      const pending = worker.waitForResponse(r => new URL(r.url()).pathname === READ_REFERENCE && r.request().method() === "GET");
      const status = panel.locator('[data-test="assigned-pick-read-status"][role="status"]');
      try {
        await worker.evaluate(() => {
          window.dispatchEvent(new Event("pageshow"));
          document.dispatchEvent(new Event("visibilitychange"));
        });
        await status.getByText("جارٍ التحقق من رفوف التجهيز…", { exact: true }).waitFor();
        if (await line.count() || !await panel.locator('[data-test="assigned-pick-open"]').isDisabled()) {
          throw new Error("A pending recheck must show progress without showing stale shelves or accepting another read.");
        }
      } finally {
        releaseRead();
      }
      const rechecked = await pending;
      await line.getByText(SKU, { exact: true }).waitFor();
      if (!rechecked.ok() || returnReads !== 1 || await field.inputValue() !== shortCode
          || (await status.textContent()).trim()) {
        throw new Error("Returning to the active page must recheck the same code once.");
      }
      worker.off("request", countRead);
      console.log("PASS assigned fixture preview: Arabic waiting feedback with hidden shelves, one same-code read on return");
    }
    if (handoff) {
      stage = "unknown_reference_clears_preview";
      const unknown = (shortCode[0] === "A" ? "B" : "A") + shortCode.slice(1);
      const missing = worker.waitForResponse(r => new URL(r.url()).pathname === READ_REFERENCE);
      await field.fill(unknown);
      await panel.locator('[data-test="assigned-pick-open"]').click();
      if ((await missing).status() !== 404) throw new Error("An unissued code was not refused.");
      await panel.locator('[data-test="assigned-pick-error"][role="alert"]').waitFor();
      if (await line.count()) throw new Error("An invalid code left the old pick list visible.");
    }

    stage = "viewer_denied";
    const { page: viewer, hasPreview: visibleToViewer, canIssue: viewerCanIssue } = await signedIn(VIEWER, "Viewer");
    if (visibleToViewer || viewerCanIssue || await viewer.locator('[data-test="assigned-pick-preview"]').count()) {
      throw new Error("Read-only viewer must not see assigned preview.");
    }
    const denied = await viewer.evaluate(async ({ company, path, field, value }) => {
      const r = await fetch(path + "?" + new URLSearchParams({ company_id: company, [field]: value }), { cache: "no-store" });
      return r.status;
    }, { company: COMPANY, path: readPath, field: handoff ? "reference" : "order_id", value: shortCode ?? orderId });
    if (denied !== 403) throw new Error("Viewer's fixture preview request was not refused.");
    if (supervisorUi && handoff) console.log("PASS assigned fixture supervisor UI: selected order code issued without posting stock or dispatch");
    console.log(handoff
      ? "PASS assigned Arabic phone handoff: supervisor code only, exact SKU and shelf, unknown code and viewer denied, no stock or order writes"
      : "PASS assigned Arabic phone preview: exact SKU and shelf, ordinary viewer denied, no business writes");
  } finally {
    await browser.close();
  }
}

run().catch(() => {
  console.error(`Assigned fixture mobile preview failed at ${stage}.`);
  process.exitCode = 1;
});
