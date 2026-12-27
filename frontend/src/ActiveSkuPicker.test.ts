import { createApp, h, nextTick, ref } from "vue";
import { afterEach, describe, expect, it, vi } from "vitest";
import ActiveSkuPicker, { type SkuSelection } from "./ActiveSkuPicker.vue";
import { api, type Product } from "./api";
import { t } from "./i18n";

const excludedProduct: Product = { product_id: "a", sku: "SKU-A", name: "Existing part", active: true, unit_code: "pcs" };
const otherProduct: Product = { ...excludedProduct, product_id: "b", sku: "SKU-B", name: "Other part" };
async function flush() {
  for (let i = 0; i < 6; i++) await Promise.resolve();
  await nextTick();
}
function setup(initial: SkuSelection | null = null, excludedIds: string[] = [], selectExactBarcode = false) {
  const root = document.createElement("div");
  const barcodeSelected = vi.fn();
  const barcodeRejected = vi.fn();
  const barcodePending = vi.fn();
  const selection = ref(initial);
  const excluded = ref(excludedIds);
  const app = createApp({ setup: () => () => h(ActiveSkuPicker, {
    companyId: "company", products: [excludedProduct, otherProduct], excludedIds: excluded.value,
    searchTest: "fixture", selectTest: "fixture-select", inputClass: "", buttonClass: "", modelValue: selection.value,
    selectExactBarcode, onBarcodeSelected: barcodeSelected, onBarcodeRejected: barcodeRejected, onBarcodePending: barcodePending,
    "onUpdate:modelValue": value => { selection.value = value; },
  }) });
  app.mount(root);
  return { root, app, selection, excluded, barcodeSelected, barcodeRejected, barcodePending };
}
async function search(root: HTMLElement, value: string) {
  const field = root.querySelector<HTMLInputElement>('input[type="search"]')!;
  field.value = value;
  field.dispatchEvent(new Event("input"));
  field.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter" }));
  await flush();
}
const key = (id: string) => `[data-test="fixture-search-${id}"]`;
const options = (root: HTMLElement) => Array.from(root.querySelectorAll("option"), option => option.value);

describe("product search exclusions", () => {
  afterEach(() => vi.restoreAllMocks());

  it("explains matching excluded products without clearing a different selected product", async () => {
    const catalog = vi.spyOn(api, "catalog")
      .mockResolvedValueOnce({ products: [excludedProduct], total: 1 })
      .mockResolvedValueOnce({ products: [], total: 0 });
    const { root, app, selection } = setup(otherProduct, ["a"]);
    try {
      await search(root, "SKU-A");
      expect(root.querySelector(key("not-selectable"))?.textContent).toBe(t("skuSearchNotSelectable"));
      expect(root.querySelector(key("empty"))).toBeNull();
      expect(options(root)).toEqual(["", "b"]);
      expect(selection.value?.product_id).toBe("b");
      expect(catalog).toHaveBeenLastCalledWith("company", "SKU-A", 1);
      await search(root, "missing");
      expect(root.querySelector(key("empty"))?.textContent).toBe(t("catalogSearchEmpty"));
      expect(root.querySelector(key("not-selectable"))).toBeNull();
    } finally { app.unmount(); }
  });

  it("drops a selection if it becomes excluded and does not offer it again", async () => {
    const { root, app, selection, excluded } = setup(excludedProduct);
    try {
      expect(options(root)).toEqual(["", "a", "b"]);
      excluded.value = ["a"];
      await flush();
      expect(options(root)).toEqual(["", "b"]);
      expect(selection.value).toBeNull();
    } finally { app.unmount(); }
  });

  it("finds an exact scan beyond the first 100 substring matches", async () => {
    const barcode = "000918273645";
    const catalog = vi.spyOn(api, "catalog").mockResolvedValue({
      products: Array.from({ length: 100 }, (_, index) => ({ ...otherProduct, sku: barcode + index })),
      total: 101,
    });
    const exact = vi.spyOn(api, "products").mockResolvedValue({ products: [{ ...otherProduct, barcode }], total: 1 });
    const { root, app, selection } = setup(null, [], true);
    try {
      await search(root, barcode);
      expect(exact).toHaveBeenCalledWith("company", barcode, true);
      expect(catalog).not.toHaveBeenCalled();
      expect(selection.value?.product_id).toBe("b");
    } finally { app.unmount(); }
  });

  it("selects only an exact active barcode after Enter in opt-in receiving mode", async () => {
    const active = { ...otherProduct, barcode: "000918273645" };
    const inactive = { ...excludedProduct, barcode: "000918273645", active: false };
    const products = vi.spyOn(api, "products").mockResolvedValue({ products: [active, inactive], total: 2 });
    const { root, app, selection, barcodeSelected, barcodeRejected } = setup(excludedProduct, [], true);
    try {
      await search(root, "918273645");
      expect(selection.value).toBeNull();
      expect(barcodeRejected).toHaveBeenCalledTimes(1);
      expect(barcodeSelected).not.toHaveBeenCalled();
      expect(root.querySelector('[data-test="fixture-barcode-unmatched"]')).toBeTruthy();
      await search(root, "000918273645");
      expect(products).toHaveBeenLastCalledWith("company", "000918273645", true);
      expect(selection.value?.product_id).toBe("b");
      expect(barcodeSelected).toHaveBeenCalledTimes(1);
      expect(root.querySelector('[data-test="fixture-barcode-unmatched"]')).toBeNull();
      expect(root.querySelector('[data-test="fixture-barcode-selected"]')?.textContent).toContain("SKU-B");
      await search(root, "000918273645");
      expect(barcodeSelected).toHaveBeenCalledTimes(1);
    } finally { app.unmount(); }
  });

  it("guards the old selection during a barcode read and retries the exact scan after interruption", async () => {
    const active = { ...otherProduct, barcode: "000918273645" };
    let reject!: (error: Error) => void;
    const response = new Promise<{ products: Product[]; total: number }>((resolve, no) => { reject = no; });
    const products = vi.spyOn(api, "products")
      .mockReturnValueOnce(response)
      .mockResolvedValueOnce({ products: [active], total: 1 });
    const { root, app, selection, barcodeRejected, barcodePending } = setup(excludedProduct, [], true);
    try {
      await search(root, "000918273645");
      expect(barcodePending).toHaveBeenLastCalledWith(true);
      expect(root.querySelector<HTMLSelectElement>("select")?.disabled).toBe(true);
      reject(new Error("synthetic interruption"));
      await flush();
      expect(selection.value).toBeNull();
      expect(barcodeRejected).toHaveBeenCalledTimes(1);
      expect(barcodePending).toHaveBeenLastCalledWith(false);
      root.querySelector<HTMLButtonElement>(key("retry"))?.click();
      await flush();
      expect(products).toHaveBeenCalledTimes(2);
      expect(products).toHaveBeenLastCalledWith("company", "000918273645", true);
      expect(selection.value?.product_id).toBe("b");
    } finally { app.unmount(); }
  });

  it("does not auto-select exact barcodes in other SKU pickers", async () => {
    vi.spyOn(api, "catalog").mockResolvedValue({ products: [{ ...otherProduct, barcode: "000918273645" }], total: 1 });
    const { root, app, selection, barcodeSelected } = setup();
    try {
      await search(root, "000918273645");
      expect(selection.value).toBeNull();
      expect(barcodeSelected).not.toHaveBeenCalled();
    } finally { app.unmount(); }
  });

  it("asks for a narrower search if a later page could have selectable products", async () => {
    vi.spyOn(api, "catalog").mockResolvedValue({ products: [excludedProduct], total: 2 });
    const { root, app } = setup(null, ["a"]);
    try {
      await search(root, "SKU");
      expect(root.textContent).toContain(t("catalogSearchRefine"));
      expect(root.querySelector(key("not-selectable"))).toBeNull();
      expect(options(root)).toEqual([""]);
    } finally { app.unmount(); }
  });
});
