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
function setup(initial: SkuSelection | null = null, excludedIds: string[] = []) {
  const root = document.createElement("div");
  const selection = ref(initial);
  const excluded = ref(excludedIds);
  const app = createApp({ setup: () => () => h(ActiveSkuPicker, {
    companyId: "company", products: [excludedProduct, otherProduct], excludedIds: excluded.value,
    searchTest: "fixture", selectTest: "fixture-select", inputClass: "", buttonClass: "", modelValue: selection.value,
    "onUpdate:modelValue": value => { selection.value = value; },
  }) });
  app.mount(root);
  return { root, app, selection, excluded };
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
