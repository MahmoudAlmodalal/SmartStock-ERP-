/** Developer-only static sample. Never imported by the operator application. */
import { createApp, h, ref } from "vue";
import PutawayPreviewPanel from "./PutawayPreviewPanel.vue";
import { applyLocale, LOCALES, locale, type Locale } from "./i18n";
import type { PutawayScope, PutawaySourceScope } from "./putaway-preview-state";

const copy = {
  ar: ["معاينة النقل داخل المستودع", "بيانات تجريبية فقط. لا اتصال بالنظام ولا تغيير للمخزون.", "اللغة", "سند الاستلام", "سطر الصنف"],
  en: ["Warehouse put-away preview", "Sample data only. No server connection or stock changes.", "Language", "Receipt", "Product line"],
  de: ["Vorschau für die Einlagerung", "Nur Beispieldaten. Keine Serververbindung oder Bestandsänderung.", "Sprache", "Wareneingangsbeleg", "Artikelposition"],
} as const;
const fixture = {
  "demo-a": { warehouseId: "sample-north", warehouseName: "North sample warehouse", heldQuantity: 4, receiptRemaining: 2, shelfAvailable: 1, sku: "DEMO-SSD-1", shelfCode: "A-01" },
  "demo-a-line-2": { warehouseId: "sample-north", warehouseName: "North sample warehouse", heldQuantity: 3, receiptRemaining: 3, shelfAvailable: 0, sku: "DEMO-ADAPTER-4", shelfCode: "A-01" },
  "demo-b": { warehouseId: "sample-north", warehouseName: "North sample warehouse", heldQuantity: 3, receiptRemaining: 1, shelfAvailable: 0, sku: "DEMO-CABLE-2", shelfCode: "A-02" },
  "demo-c": { warehouseId: "sample-south", warehouseName: "South sample warehouse", heldQuantity: 4, receiptRemaining: 0, shelfAvailable: 1, sku: "DEMO-SSD-1", shelfCode: "A-01" },
} as const;
const receipts = {
  "demo-a": { label: "A", lines: ["demo-a", "demo-a-line-2"] },
  "demo-b": { label: "B", lines: ["demo-b"] },
  "demo-c": { label: "C", lines: ["demo-c"] },
} as const satisfies Record<string, { label: string; lines: readonly (keyof typeof fixture)[] }>;
type Receipt = keyof typeof receipts;
type Line = keyof typeof fixture;
const isReceipt = (value: string): value is Receipt => Object.hasOwn(receipts, value);
const isLine = (value: string): value is Line => Object.hasOwn(fixture, value);

const trackedCopy = {
  ar: {
    title: "معاينة استلام القطع المتتبّعة", order: "أمر الشراء التجريبي",
    primary: "الطلب الأول", secondary: "الطلب الثاني لنفس الصنف", stage: "مرحلة التحقق",
    initial: "قبل التحقق من الرقم غير المقروء", identified: "بعد التحقق وقبل التسجيل", verified: "بعد تسجيل القطعة",
    posted: "مسجّلة على الطلب", open: "متبقية على الطلب", missing: "لم تصل فعليًا",
    unidentified: "وصلت ورقمها غير مقروء", unposted: "هويتها مؤكدة ولم تُسجَّل",
    note: "القطعة ذات الرقم غير المقروء تبقى معزولة وغير متاحة للبيع.",
  },
  en: {
    title: "Tracked receiving preview", order: "Sample purchase order",
    primary: "First order", secondary: "Second order for the same product", stage: "Review stage",
    initial: "Before verifying the unreadable serial", identified: "Identity verified, before recording",
    verified: "After recording the unit",
    posted: "Recorded against the order", open: "Still open on the order", missing: "Did not arrive",
    unidentified: "Arrived with an unreadable serial", unposted: "Identity verified, not yet recorded",
    note: "Keep the unit with the unreadable serial aside and unavailable for sale.",
  },
  de: {
    title: "Vorschau für den Wareneingang mit Seriennummern", order: "Beispielbestellung",
    primary: "Erste Bestellung", secondary: "Zweite Bestellung für denselben Artikel", stage: "Prüfstatus",
    initial: "Vor Prüfung der unlesbaren Seriennummer", identified: "Identität geprüft, vor der Buchung",
    verified: "Nach Buchung des Stücks",
    posted: "Auf die Bestellung gebucht", open: "In der Bestellung noch offen", missing: "Nicht geliefert",
    unidentified: "Geliefert, Seriennummer unlesbar", unposted: "Identität geprüft, noch nicht gebucht",
    note: "Das Stück mit unlesbarer Seriennummer getrennt lagern und nicht zum Verkauf freigeben.",
  },
} as const;

function mountTrackedDemo() {
  const otherOrder = ref(false);
  const stage = ref<"initial" | "identified" | "verified">("initial");
  createApp({
    setup: () => () => {
      const labels = trackedCopy[locale.value];
      const format = new Intl.NumberFormat(locale.value);
      const posted = otherOrder.value ? 1 : stage.value === "verified" ? 8 : 7;
      const physicallyPresent = otherOrder.value ? 1 : 8;
      const ordered = otherOrder.value ? 1 : 10;
      const identified = otherOrder.value ? 1 : stage.value === "initial" ? 7 : 8;
      const unidentified = physicallyPresent - identified;
      const counts = [
        ["posted", labels.posted, posted], ["open", labels.open, ordered - posted],
        ["missing", labels.missing, ordered - physicallyPresent],
        ["unidentified", labels.unidentified, unidentified], ["unposted", labels.unposted, identified - posted],
      ] as const;
      return [
        h("h1", labels.title),
        h("p", { role: "note" }, copy[locale.value][1]),
        h("label", [copy[locale.value][2], h("select", {
          "data-test": "tracked-demo-language", value: locale.value,
          onChange: (event: Event) => {
            const value = (event.target as HTMLSelectElement).value as Locale;
            if (LOCALES.some(item => item.code === value)) applyLocale(value);
          },
        }, LOCALES.map(entry => h("option", { value: entry.code }, entry.label)))]),
        h("label", [labels.order, h("select", {
          "data-test": "tracked-demo-order", value: otherOrder.value ? "second" : "first",
          onChange: (event: Event) => { otherOrder.value = (event.target as HTMLSelectElement).value === "second"; },
        }, [h("option", { value: "first" }, labels.primary), h("option", { value: "second" }, labels.secondary)])]),
        otherOrder.value ? null : h("label", [labels.stage, h("select", {
          "data-test": "tracked-demo-stage", value: stage.value,
          onChange: (event: Event) => {
            const value = (event.target as HTMLSelectElement).value;
            if (value === "initial" || value === "identified" || value === "verified") stage.value = value;
          },
        }, [h("option", { value: "initial" }, labels.initial), h("option", { value: "identified" }, labels.identified),
            h("option", { value: "verified" }, labels.verified)])]),
        h("section", { "aria-label": labels.title, "aria-live": "polite" }, [
          h("dl", counts.flatMap(([key, label, count]) => [
            h("dt", { key: key + "-label" }, label),
            h("dd", { key, "data-test": "tracked-demo-" + key }, format.format(count)),
          ])),
          unidentified ? h("p", { "data-test": "tracked-demo-hold" }, labels.note) : null,
        ]),
      ];
    },
  }).mount("#demo");
}

if (import.meta.env.DEV) {
  applyLocale("ar");
  if (new URLSearchParams(location.search).has("tracked")) mountTrackedDemo();
  else mountPutawayDemo();
}

function mountPutawayDemo() {
  const selected = ref<{ receipt: Receipt; line: Line }>({ receipt: "demo-a", line: "demo-a" });
  const showScopedPicker = new URLSearchParams(location.search).has("sources");
  const scopedFixtures = new Map(Object.entries({
    ...fixture,
    "sample-other-ssd-receipt": { ...fixture["demo-a"], receiptRemaining: 1 },
  }));
  const read = async (scope: PutawayScope, signal: AbortSignal) => {
    signal.throwIfAborted();
    const match = scopedFixtures.get(scope.receiptLineKey);
    if (!match || (!showScopedPicker && !isLine(scope.receiptLineKey)) ||
        match.warehouseId !== scope.warehouseId || match.sku !== scope.productId ||
        `${match.warehouseId}:${match.shelfCode}` !== scope.locationId) throw new Error("No sample");
    return { ...scope, ...match };
  };
  const readSources = async (scope: PutawaySourceScope, signal: AbortSignal) => {
    signal.throwIfAborted();
    return { companyId: scope.companyId, warehouseId: scope.warehouseId, locationId: scope.locationId,
      viewerKey: scope.viewerKey, choices: [...scopedFixtures].filter(([, row]) => row.warehouseId === scope.warehouseId &&
        row.sku === scope.productId && `${row.warehouseId}:${row.shelfCode}` === scope.locationId)
        .map(([receiptLineKey, row]) => ({ receiptLineKey, productId: scope.productId, sku: row.sku })),
    };
  };
  createApp({
    setup: () => () => {
      const labels = copy[locale.value];
      const { receipt, line } = selected.value;
      const current = fixture[line];
      const options: readonly Line[] = receipts[receipt].lines;
      const scope = { companyId: "sample", warehouseId: current.warehouseId,
        locationId: current.warehouseId + ":" + current.shelfCode, productId: current.sku, viewerKey: "sample-operator",
      };
      return [
        h("h1", labels[0]),
        h("p", { role: "note" }, labels[1]),
        h("label", [labels[2], h("select", {
          value: locale.value, onChange: (e: Event) => {
            const value = (e.target as HTMLSelectElement).value as Locale;
            if (LOCALES.some(item => item.code === value)) applyLocale(value);
          },
        }, LOCALES.map(entry => h("option", { value: entry.code }, entry.label)))]),
        h("label", [labels[3], h("select", {
          "data-test": "putaway-demo-receipt",
          value: receipt, onChange: (e: Event) => {
            const value = (e.target as HTMLSelectElement).value;
            if (isReceipt(value)) selected.value = { receipt: value, line: receipts[value].lines[0] };
          },
        }, Object.entries(receipts).map(([value, row]) => h("option", { value }, row.label)))]),
        h("label", [labels[4], h("select", {
          "data-test": "putaway-demo-line",
          value: line, onChange: (e: Event) => {
            const value = (e.target as HTMLSelectElement).value;
            const activeReceipt = selected.value.receipt;
            const activeLines: readonly Line[] = receipts[activeReceipt].lines;
            if (isLine(value) && activeLines.includes(value)) selected.value = { receipt: activeReceipt, line: value };
          },
        }, options.map(value => h("option", { value }, fixture[value].sku)))]),
        h(PutawayPreviewPanel, {
          selection: showScopedPicker ? null : { ...scope, receiptLineKey: line },
          sourceScope: showScopedPicker ? scope : undefined,
          readSources: showScopedPicker ? readSources : undefined,
          read,
        }),
      ];
    },
  }).mount("#demo");
}
