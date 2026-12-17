// Open the extracted English gallery without network access. Run after screen_audit.py.
import assert from "node:assert/strict";
import { chromium } from "../frontend/node_modules/playwright-core/index.mjs";

const url = new URL("../output/market-readiness/archive/index.html", import.meta.url);
const browser = await chromium.launch({ executablePath: process.env.CHROME || "/usr/bin/google-chrome" });
try {
  const page = await browser.newPage({ offline: true });
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto(url.href);
  assert.match(await page.locator("#total").textContent(), /of 721 capture sets$/);
  const files = new Set();
  do {
    const links = await page.locator("#cards article").evaluateAll((cards) =>
      cards.flatMap((card) => [...card.querySelectorAll("a")].map((a) => a.getAttribute("href"))),
    );
    for (const link of links) files.add(link);
    if (await page.locator("#next").isDisabled()) break;
    await page.locator("#next").click();
  } while (files.size < 2163);
  assert.equal(files.size, 2163);
  const decoded = await page.evaluate(async (paths) => {
    let decoded = 0;
    for (const path of paths) {
      const image = new Image();
      image.src = path;
      await image.decode();
      decoded++;
    }
    return decoded;
  }, [...files]);
  await page.locator("#query").fill("B0202");
  await page.getByRole("button", { name: "Compare B0202" }).click();
  for (const [device, width] of [["Desktop", 1585], ["Tablet", 825], ["Mobile", 742]]) {
    await page.getByRole("button", { name: device }).click();
    const image = await page.locator("#shot").evaluate(async (img) => {
      await img.decode();
      return { width: img.naturalWidth, path: img.getAttribute("src") };
    });
    assert.equal(image.width, width);
    assert.equal(image.path, `screens/repairs/B0202-${device.toLowerCase()}.jpg`);
  }
  assert.deepEqual(errors, []);
  console.log(`Offline gallery: 721 cards, ${decoded} decoded images, B0202 comparison passed.`);
} finally {
  await browser.close();
}
