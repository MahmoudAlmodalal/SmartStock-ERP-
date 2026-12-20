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

if (import.meta.env.DEV) {
  applyLocale("ar");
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
