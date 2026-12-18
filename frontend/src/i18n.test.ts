import { describe, expect, it } from "vitest";
import ar from "./locales/ar";
import de from "./locales/de";
import en from "./locales/en";
import { applyLocale, displayDate, displaySiteTime, formatMoney, localizeAmount, siteTimezone, unitLabel, pickLocale, translate } from "./i18n";

function keys(tree: object, prefix = ""): string[] {
  return Object.entries(tree).flatMap(([k, v]) =>
    typeof v === "object" ? keys(v, `${prefix}${k}.`) : [`${prefix}${k}`],
  );
}

describe("locales", () => {
  it("shows Berlin site time for absolute instants and preserves local invitation and audit dates", () => {
    applyLocale("de");
    siteTimezone.value = "Europe/Berlin";
    try {
      expect(displaySiteTime("2026-01-01T11:30:00Z")).toBe(displaySiteTime("2026-01-01 12:30:00"));
      expect(displaySiteTime("2026-07-01T10:30:00Z")).toBe(displaySiteTime("2026-07-01 12:30:00"));
      expect(displaySiteTime("2026-12-31T23:30:00Z")).toBe(displaySiteTime("2027-01-01 00:30:00"));
      expect(displaySiteTime("2026-10-25T00:30:00Z")).toBe(displaySiteTime("2026-10-25T01:30:00Z"));
    } finally {
      siteTimezone.value = "UTC";
    }
  });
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
  it("preserves interpolation names across languages", () => {
    function placeholders(tree: object) {
      const names: Record<string, string[]> = {};
      for (const path of keys(tree)) {
        const text = path.split(".").reduce<any>((node, key) => node[key], tree);
        const parameters = text.match(/\{\w+\}/g);
        if (parameters) names[path] = [...new Set<string>(parameters)].sort();
      }
      return names;
    }
    expect(placeholders(de)).toEqual(placeholders(en));
    expect(placeholders(ar)).toEqual(placeholders(en));
  });
  it.each(["de", "en", "ar"] as const)("uses receipt terminology only for a receipt in %s", (language) => {
    const receipt = /receipt|Wareneingang|الاستلام/i;
    expect(translate(language, "errors.receipt_unconfirmed")).toMatch(receipt);
    for (const code of ["network", "server", "operation_unconfirmed", "change_unconfirmed"]) {
      const message = translate(language, "errors." + code);
      expect(message).not.toMatch(receipt);
      expect(message).not.toContain("errors.");
    }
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

  it("has no empty or untranslated values beyond brand names and cognates", () => {
    const values = (tree: object) => keys(tree).map(path =>
      path.split(".").reduce<any>((node, key) => node[key], tree) as string);
    for (const tree of [de, en, ar]) {
      expect(values(tree).filter(value => !value.trim())).toEqual([]);
    }
    // Identical German/English is only acceptable for brands, codes and
    // words that are spelled the same in German.
    const cognates = new Set(["appName", "whatsapp", "instagram", "colSku",
      "themeSystem", "memberStatus", "roleAdministrator", "productName", "productBarcode"]);
    const identical = (tree: object) => keys(en).filter(path => {
      const read = (source: object) => path.split(".").reduce<any>((node, key) => node[key], source);
      return read(tree) === read(en) && !cognates.has(path);
    });
    expect(identical(de)).toEqual([]);
    expect(identical(ar)).toEqual([]);
  });
  it("formats money and exact amounts per locale", () => {
    applyLocale("de");
    expect(formatMoney(1234.5)).toBe("1.234,50");
    expect(localizeAmount("99999999999999.99")).toBe("99999999999999,99");
    applyLocale("en");
    expect(formatMoney(1234.5)).toBe("1,234.50");
    expect(localizeAmount("1234.50")).toBe("1234.50");
    applyLocale("ar");
    expect(formatMoney(1234.5)).toBe("1,234.50");
    applyLocale("de");
  });
  it("persists a language change without touching other stored work", () => {
    const stored = new Map([["smartstock:company", "company-a"]]);
    const storage = {
      getItem: (key: string) => stored.get(key) ?? null,
      setItem: (key: string, value: string) => { stored.set(key, value); },
    } as Storage;
    applyLocale("ar", document, storage);
    expect(stored.get("smartstock:locale")).toBe("ar");
    expect(stored.get("smartstock:company")).toBe("company-a");
    expect(document.documentElement.dir).toBe("rtl");
    applyLocale("de", document, storage);
    expect(document.documentElement.dir).toBe("ltr");
  });
});
