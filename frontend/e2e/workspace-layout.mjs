// Exercise the initial state of all staff routes on an isolated ERPNext fixture.
// Use the same environment as real-smoke.mjs after its fixture setup.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { chromium } from "playwright-core";

const { SITE, PORT, PASSWORD_FILE } = process.env;
assert.match(SITE ?? "", /^fixture-[a-z0-9][a-z0-9-]{0,39}-a\.smartstock\.localhost$/);
assert.match(PORT ?? "", /^\d{1,5}$/);
const base = `https://${SITE}:${PORT}/smartstock?company=a0000000-0000-4000-8000-000000000001`;
const widths = [320, 360, 390, 768, 1024, 1280, 1440, 1920];
const screens = {
  administrator: {
    home: "dashboard", catalog: "catalog", orders: "orders", quotes: "sales-quotes",
    repairs: "repairs", finance: "daily-receipts", reports: "reports", members: "members",
  },
  "both-receiver": { receiving: "product", stock: "report-download", warehouse: "warehouse", blindCount: "blind-count-workspace" },
};
const browser = await chromium.launch({
  executablePath: process.env.CHROME ?? "/usr/bin/google-chrome",
  args: [`--host-resolver-rules=MAP ${SITE} 127.0.0.1`],
});
const issues = [];
let checked = 0;
try {
  for (const [user, routes] of Object.entries(screens)) {
    const page = await browser.newPage({ ignoreHTTPSErrors: true, serviceWorkers: "block", locale: "de" });
    page.setDefaultTimeout(20000);
    page.on("pageerror", error => issues.push("Client error on " + new URL(page.url()).hash.split("/").pop() + ": " + error.name));
    const test = name => page.locator('[data-test="' + name + '"]');
    await page.goto(base);
    await test("usr").fill(user + "@smartstock.example.com");
    await test("pwd").fill(readFileSync(PASSWORD_FILE, "utf8").trim());
    await test("signin-submit").click();
    await test("dashboard").waitFor();
    for (const [route, ready] of Object.entries(routes)) {
      await page.setViewportSize({ width: 1440, height: 900 });
      await test("nav-" + route).click();
      await test(ready).first().waitFor();
      await page.waitForLoadState("networkidle");
      for (const locale of ["de", "en", "ar"]) {
        await page.setViewportSize({ width: 1440, height: 900 });
        await test("locale").selectOption(locale);
        assert.equal(await page.locator("html").getAttribute("dir"), locale === "ar" ? "rtl" : "ltr");
        for (const width of widths) {
          await page.setViewportSize({ width, height: 850 });
          const result = await page.evaluate(async () => {
            await document.fonts.ready;
            await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
            const scrolled = el => {
              for (let p = el.parentElement; p && p !== document.body; p = p.parentElement)
                if (["auto", "scroll"].includes(getComputedStyle(p).overflowX) && p.scrollWidth > p.clientWidth) return true;
              return false;
            };
            const failures = [];
            if (document.documentElement.scrollWidth > innerWidth + 1) failures.push("page " + document.documentElement.scrollWidth);
            for (const el of document.querySelectorAll("main button, main input, main select, main textarea, dialog[open]")) {
              const rect = el.getBoundingClientRect();
              if (rect.width < 2 || rect.height < 2 || scrolled(el)) continue;
              const id = el.dataset.test || el.closest("[data-test]")?.dataset.test || el.tagName;
              if (rect.left < -1 || rect.right > innerWidth + 1) failures.push(id + " outside viewport");
              if (el.tagName === "BUTTON" && el.scrollWidth > el.clientWidth + 2) failures.push(id + " clipped");
            }
            return [...new Set(failures)];
          });
          if (result.length) issues.push([route, locale, width, result]);
          checked++;
        }
      }
      console.log("Checked", route, checked, "cumulative cases", issues.length, "issues");
    }
    await page.close();
  }
} finally {
  await browser.close();
}
console.log(JSON.stringify(issues));
assert.equal(checked, 288);
assert.equal(issues.length, 0);
