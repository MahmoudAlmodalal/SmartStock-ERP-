import { createApp, h, nextTick, ref, type App } from "vue";
import { afterEach, describe, expect, it } from "vitest";
import PutawayPreview from "./PutawayPreview.vue";
import { applyLocale, type Locale } from "./i18n";

const scope = { companyId: "company", warehouseId: "warehouse", locationId: "shelf", productId: "product", viewerKey: "viewer", receiptLineKey: "line", reviewKey: "v1" };
const snapshot = { ...scope, heldQuantity: 4, receiptRemaining: 4, shelfAvailable: 2, sku: "SSD-01", shelfCode: "A-01", warehouseName: "North sample warehouse" };
let app: App | undefined;
let host: HTMLDivElement;
function mount(code: Locale = "en") {
  applyLocale(code);
  const selected = ref({ ...scope });
  const evidence = ref({ ...snapshot });
  const quantity = ref<number | null>(2);
  host = document.createElement("div");
  document.body.append(host);
  app = createApp({ render: () => h(PutawayPreview, { scope: selected.value, snapshot: evidence.value, quantity: quantity.value }) });
  app.mount(host);
  return { selected, evidence, quantity };
}
function el(name: string) { return host.querySelector('[data-test="putaway-' + name + '"]'); }
afterEach(() => { app?.unmount(); host?.remove(); applyLocale("de"); });

describe("read-only put-away preview", () => {
  it("keeps current and projected counts separate, with no movement action", () => {
    mount();
    expect(el("held")?.textContent).toBe("4");
    expect(el("shelf")?.textContent).toBe("2");
    expect(el("after-held")?.textContent).toBe("2");
    expect(el("after-shelf")?.textContent).toBe("4");
    expect(el("warehouse")?.textContent).toBe("North sample warehouse");
    expect(el("shelf-code")?.textContent).toBe("A-01");
    expect(host.textContent).toContain("No stock is moved");
    expect(host.querySelector("button,form,a")).toBeNull();
  });

  it("hides the entire previous preview when the company, warehouse, shelf, product, receipt, actor or preview request changes", async () => {
    const { selected } = mount();
    for (const key of Object.keys(scope) as (keyof typeof scope)[]) {
      selected.value = { ...scope, [key]: "other" };
      await nextTick();
      expect(el("scope-unavailable")).not.toBeNull();
      expect(el("sku")).toBeNull();
      expect(el("projection")).toBeNull();
    }
  });

  it("refuses projections from invalid quantities or negative evidence without showing a proposed move", async () => {
    const { evidence, quantity } = mount();
    for (const invalid of [0, -2, 1.5, 5, Number.NaN, Number.MAX_SAFE_INTEGER + 1]) {
      quantity.value = invalid;
      await nextTick();
      expect(el("quantity-unavailable")?.getAttribute("role")).toBe("status");
      expect(el("projection")).toBeNull();
    }
    quantity.value = 2;
    evidence.value = { ...snapshot, heldQuantity: -1 };
    await nextTick();
    expect(el("scope-unavailable")).not.toBeNull();
    expect(el("held")).toBeNull();
    evidence.value = { ...snapshot, warehouseName: "" };
    await nextTick();
    expect(el("destination")).toBeNull();
    expect(el("scope-unavailable")).not.toBeNull();
  });

  it("limits the proposal by the selected receipt as well as the total stock on the bench", async () => {
    const { evidence, quantity } = mount();
    evidence.value = { ...snapshot, receiptRemaining: 1 };
    await nextTick();
    expect(el("held")?.textContent).toBe("4");
    expect(el("movable")?.textContent).toBe("1");
    expect(el("projection")).toBeNull();
    expect(el("quantity-unavailable")?.textContent).toContain("Units still movable from this receipt line: 1");
    quantity.value = 1;
    await nextTick();
    expect(el("after-held")?.textContent).toBe("3");
    expect(el("after-shelf")?.textContent).toBe("3");
    evidence.value = { ...snapshot, heldQuantity: 1 };
    quantity.value = 2;
    await nextTick();
    expect(el("quantity-unavailable")?.textContent).toContain("Units available on the bench: 1");
    expect(el("projection")).toBeNull();
    evidence.value = { ...snapshot, heldQuantity: 0 };
    quantity.value = null;
    await nextTick();
    expect(el("movable")?.textContent).toBe("0");
    expect(el("bench-empty")?.textContent).toContain("No units from the bench");
    expect(el("receipt-complete")).toBeNull();
    expect(el("projection")).toBeNull();
  });

  it("explains why bench stock is not movable from a completed receipt line", async () => {
    const { evidence, quantity } = mount();
    evidence.value = { ...snapshot, receiptRemaining: 0 };
    quantity.value = null;
    await nextTick();
    expect(el("held")?.textContent).toBe("4");
    expect(el("receipt-remaining")?.textContent).toBe("0");
    expect(el("movable")?.textContent).toBe("0");
    expect(el("receipt-complete")?.textContent).toContain("another receipt line");
    quantity.value = 1;
    await nextTick();
    expect(el("projection")).toBeNull();
    expect(el("receipt-complete")?.getAttribute("role")).toBe("status");
  });

  it("labels the preview in Arabic and isolates SKU direction", () => {
    mount("ar");
    expect(document.documentElement.dir).toBe("rtl");
    expect(host.textContent).toContain("معاينة النقل إلى الرف");
    expect(host.textContent).toContain("المتبقي في سطر الاستلام هذا");
    expect(el("sku")?.tagName).toBe("BDI");
  });
});
