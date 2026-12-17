import assert from "node:assert/strict";
import { chromium } from "playwright-core";

const browser = await chromium.launch({ executablePath: process.env.CHROME || "/usr/bin/google-chrome" });
const widths = [1440, 320, 360, 390, 768, 1024, 1280, 1920];

// E0029 and E0030 fit the page yet overflow the form and squeeze fields to a single letter.
async function checkLayout(page, stage) {
  for (const width of widths) {
    await page.setViewportSize({ width, height: 900 });
    const failures = await page.locator("[data-test=quick-order]").evaluate(async (form) => {
      await document.fonts.ready;
      const issues = [];
      const card = form.getBoundingClientRect();
      if (document.documentElement.scrollWidth > innerWidth) issues.push("page width");
      for (const item of form.querySelectorAll("input, select, button, label, strong")) {
        const rect = item.getBoundingClientRect();
        const key = item.dataset.test || item.tagName;
        if (rect.left < card.left || rect.right > card.right) issues.push(key + " outside form");
        if (item.matches("input, select") && rect.width < 90) issues.push(key + " collapsed");
        if (item.matches("button") && item.scrollWidth > item.clientWidth + 1) issues.push(key + " clipped");
      }
      return issues;
    });
    assert.deepEqual(failures, [], `${stage} at ${width}px: ${failures.join(", ")}`);
    if (process.env.SHOTS && [390, 768, 1440].includes(width)) {
      await page.screenshot({ path: `${process.env.SHOTS}/quick-${stage}-${width}.png`, fullPage: true });
    }
  }
}

try {
  for (const locale of ["en", "de", "ar"]) {
    const scenario = await fetch(process.env.SMARTSTOCK_API + "/mock/scenario", {
      method: "POST", body: JSON.stringify({ reset: true, user: "admin" }),
    });
    assert.ok(scenario.ok);
    const page = await browser.newPage({ locale, viewport: { width: 1440, height: 900 } });
    page.setDefaultTimeout(10000);
    page.on("pageerror", (error) => console.error(error));
    const test = (name) => page.locator(`[data-test="${name}"]`);
    await page.goto(process.env.BASE);
    await test("nav-orders").click();
    await test("tab-newDirect").click();
    assert.equal(await page.locator("html").getAttribute("lang"), locale);
    await test("quick-sku").fill("RAM-001");
    await test("quick-add").waitFor();
    await checkLayout(page, locale + "-E0029");
    await test("quick-sku").press("Enter");
    await test("quick-price").fill("45");
    await checkLayout(page, locale + "-E0030");
    await page.close();
    console.log("PASS direct order search and priced line", locale, widths.length, "widths");
  }
} finally {
  await browser.close();
}
