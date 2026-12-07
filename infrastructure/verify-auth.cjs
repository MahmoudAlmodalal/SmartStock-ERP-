// Run from the repository root against the selected local Compose project.
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const { randomUUID, randomBytes, X509Certificate, createHash } = require("node:crypto");
const { readFileSync } = require("node:fs");
const { chromium } = require("playwright");

const port = execFileSync("docker", ["compose", "port", "gateway", "443"], { encoding: "utf8" }).trim();
assert.match(port, /^127\.0\.0\.1:\d+$/);
const origin = "https://smartstock.localhost:" + port.split(":")[1];
const cert = new X509Certificate(readFileSync(".local/tls/smartstock.localhost.crt"));
const pin = createHash("sha256").update(cert.publicKey.export({ type: "spki", format: "der" })).digest("base64");
const email = `"browser-${randomUUID()}"@example.invalid`;
const password = randomBytes(32).toString("base64url");

function account(command, input) {
  execFileSync("docker", ["compose", "exec", "-T", "backend", "python", "manage.py", "shell", "-c",
    "import json, sys\nfrom accounts.models import User\n" + command], { input: JSON.stringify(input) });
}

async function verify() {
  const browser = await chromium.launch({ args: [`--ignore-certificate-errors-spki-list=${pin}`] });
  try {
    account("User.objects.create_user(**json.load(sys.stdin))", { email, password });
    try {
      for (const [lang, submit, logout] of [["de", "Anmelden", "Abmelden"], ["en", "Sign in", "Sign out"]]) {
        const context = await browser.newContext();
        const page = await context.newPage();
        const suffix = lang === "de" ? "" : "?lang=en";
        await page.goto(origin + "/app" + suffix);
        await page.waitForURL(origin + "/login" + suffix);
        const button = page.getByRole("button", { name: submit, exact: true });
        await button.click();
        await page.getByText(lang === "de" ? "Geben Sie eine gültige E-Mail-Adresse ein." : "Enter a valid email address.").waitFor();
        await page.getByLabel(lang === "de" ? "E-Mail" : "Email", { exact: true }).fill(email);
        await page.getByLabel(lang === "de" ? "Passwort" : "Password", { exact: true }).fill(password);
        await button.click();
        await page.waitForURL(origin + "/app" + suffix);
        await page.getByText(email, { exact: true }).waitFor();
        await page.reload();
        await page.getByText(email, { exact: true }).waitFor();
        assert.ok((await context.cookies(origin)).some(c => c.name === "sessionid" && c.domain === "smartstock.localhost"));
        assert.ok(!(await context.cookies(origin.replace("smartstock.localhost", "localhost"))).some(c => c.name === "sessionid"));
        await page.route("**/api/v1/auth/me/", route => route.abort());
        await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
        await page.getByRole("main").getByRole("alert").waitFor();
        assert.equal(await page.getByText(email, { exact: true }).count(), 0);
        await page.unroute("**/api/v1/auth/me/");
        await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
        await page.getByText(email, { exact: true }).waitFor();
        assert.equal(await page.getByRole("main").getByRole("alert").count(), 0);
        // Leave an older protected history entry to revisit after logout.
        await page.goto(origin + "/app" + suffix + (suffix ? "&" : "?") + "history=1");
        await page.getByRole("button", { name: logout }).click();
        await page.waitForURL(origin + "/login" + suffix);
        await page.goBack();
        await button.waitFor();
        assert.equal(new URL(page.url()).pathname, "/login");
        assert.equal(await page.getByText(email, { exact: true }).count(), 0);
        await context.close();
      }
      const page = await browser.newPage();
      await page.goto(origin);
      const limited = await page.evaluate(async () => {
        for (let i = 0; i < 20; i++) {
          const response = await fetch("/api/v1/auth/login/", { method: "POST" });
          if (response.status === 429) return [await response.json(), response.headers.get("Retry-After"), response.headers.get("Cache-Control")];
        }
      });
      assert.deepEqual(limited, [{ error: { code: "rate_limited" } }, "60", "no-store"]);
      console.log("German and English HTTPS session flows, back navigation and gateway rate limit passed.");
    } finally {
      account("User.objects.get(email=json.load(sys.stdin)).delete()", email);
    }
  } finally {
    await browser.close();
  }
}

verify().catch(error => { console.error(error.message); process.exitCode = 1; });
