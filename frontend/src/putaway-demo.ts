/** Developer-only static sample. Never imported by the operator application. */
import { createApp, h, ref } from "vue";
import PutawayPreviewPanel from "./PutawayPreviewPanel.vue";
import { applyLocale, LOCALES, locale, type Locale } from "./i18n";
import type { PutawayScope } from "./putaway-preview-state";

const copy = {
  ar: ["معاينة النقل داخل المستودع", "بيانات تجريبية فقط. لا اتصال بالنظام ولا تغيير للمخزون.", "اللغة", "سند الاستلام"],
  en: ["Warehouse put-away preview", "Sample data only. No server connection or stock changes.", "Language", "Receipt"],
  de: ["Vorschau für die Einlagerung", "Nur Beispieldaten. Keine Serververbindung oder Bestandsänderung.", "Sprache", "Wareneingangsbeleg"],
} as const;
const fixture = {
  "demo-a": { warehouseId: "sample-north", warehouseName: "North sample warehouse", heldQuantity: 4, receiptRemaining: 2, shelfAvailable: 1, sku: "DEMO-SSD-1", shelfCode: "A-01" },
  "demo-b": { warehouseId: "sample-north", warehouseName: "North sample warehouse", heldQuantity: 3, receiptRemaining: 1, shelfAvailable: 0, sku: "DEMO-CABLE-2", shelfCode: "A-02" },
  "demo-c": { warehouseId: "sample-south", warehouseName: "South sample warehouse", heldQuantity: 4, receiptRemaining: 0, shelfAvailable: 1, sku: "DEMO-SSD-1", shelfCode: "A-01" },
} as const;
type Sample = keyof typeof fixture;

if (import.meta.env.DEV) {
  applyLocale("ar");
  const receipt = ref<Sample>("demo-a");
  const read = async (scope: PutawayScope, signal: AbortSignal) => {
    signal.throwIfAborted();
    if (scope.receiptLineKey !== "demo-a" && scope.receiptLineKey !== "demo-b" && scope.receiptLineKey !== "demo-c") throw new Error("No sample");
    return { ...scope, ...fixture[scope.receiptLineKey] };
  };
  createApp({
    setup: () => () => {
      const labels = copy[locale.value];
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
          value: receipt.value, onChange: (e: Event) => {
            const value = (e.target as HTMLSelectElement).value;
            if (value === "demo-a" || value === "demo-b" || value === "demo-c") receipt.value = value;
          },
        }, [h("option", { value: "demo-a" }, "A"), h("option", { value: "demo-b" }, "B"), h("option", { value: "demo-c" }, "C")])]),
        h(PutawayPreviewPanel, {
          selection: { companyId: "sample", warehouseId: fixture[receipt.value].warehouseId,
            locationId: fixture[receipt.value].warehouseId + ":" + fixture[receipt.value].shelfCode,
            productId: fixture[receipt.value].sku, viewerKey: "sample-operator", receiptLineKey: receipt.value },
          read,
        }),
      ];
    },
  }).mount("#demo");
}
