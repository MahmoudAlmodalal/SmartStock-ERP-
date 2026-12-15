import { describe, expect, it } from "vitest";
import ar from "./locales/ar";
import de from "./locales/de";
import en from "./locales/en";
import { applyLocale, displayDate, unitLabel, pickLocale, translate } from "./i18n";

function keys(tree: object, prefix = ""): string[] {
  return Object.entries(tree).flatMap(([k, v]) =>
    typeof v === "object" ? keys(v, `${prefix}${k}.`) : [`${prefix}${k}`],
  );
}

describe("locales", () => {
  it("defaults to German and follows the browser or a stored choice", () => {
    expect(pickLocale(null, [])).toBe("de");
    expect(pickLocale(null, ["fr-FR", "ar-SA"])).toBe("ar");
    expect(pickLocale(null, ["en-US"])).toBe("en");
    expect(pickLocale("en", ["ar"])).toBe("en");
    expect(pickLocale("xx", ["fr"])).toBe("de");
  });
  it("has the same keys in every language", () => {
    expect(keys(de).sort()).toEqual(keys(en).sort());
    expect(keys(ar).sort()).toEqual(keys(en).sort());
  });
  it("sets lang and dir", () => {
    applyLocale("ar");
    expect([document.documentElement.lang, document.documentElement.dir]).toEqual(["ar", "rtl"]);
    applyLocale("de");
    expect([document.documentElement.lang, document.documentElement.dir]).toEqual(["de", "ltr"]);
  });
  it("formats Arabic dates and unit labels without changing unknown units", () => {
    applyLocale("ar");
    expect(displayDate("2026-03-08")).toBe("08/03/2026");
    expect(unitLabel("pcs")).toBe("قطعة");
    expect(unitLabel("kg")).toBe("kg");
    expect(translate("ar", "syncRetry")).toBe("إعادة الإرسال");
    applyLocale("de");
    expect(displayDate("2026-03-08")).toBe("2026-03-08");
  });
  it("fills placeholders", () => {
    expect(translate("en", "reviewLine", { quantity: 10, unit: "pcs", sku: "RAM-001", warehouse: "North", shelf: "A-01" }))
      .toBe("Receive 10 pcs of RAM-001 at North, shelf A-01.");
  });
});
