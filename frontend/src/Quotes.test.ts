import { createApp, h, nextTick } from "vue";
import { afterEach, expect, it, vi } from "vitest";
import { api, type Product } from "./api";
import Quotes from "./Quotes.vue";

afterEach(() => vi.restoreAllMocks());

it("stages a searched active SKU once and makes it selectable again when removed", async () => {
  const first: Product = { product_id: "first", sku: "SKU-001", name: "First", active: true, unit_code: "pcs" };
  const offPage: Product = { ...first, product_id: "off-page", sku: "SKU-101", name: "Search result" };
  const archived: Product = { ...offPage, product_id: "archived", sku: "SKU-101-OLD", active: false };
  vi.spyOn(api, "sales").mockResolvedValue({ customers: [], price_lists: [], quotes: [] });
  const catalog = vi.spyOn(api, "catalog").mockImplementation(async (_company, query) =>
    query ? { products: [offPage, archived], total: 2 } : { products: [first], total: 101 });
  const root = document.createElement("div");
  const app = createApp({ render: () => h(Quotes, { companyId: "company" }) });
  app.mount(root);
  const flush = async () => {
    for (let i = 0; i < 6; ++i) await Promise.resolve();
    await nextTick();
  };
  try {
    await flush();
    const search = root.querySelector<HTMLInputElement>('[data-test="quote-sku-search"]')!;
    const picker = root.querySelector<HTMLSelectElement>('[data-test="quote-product"]')!;
    const add = root.querySelector<HTMLButtonElement>('[data-test="quote-line-add"]')!;
    const quantity = root.querySelector<HTMLInputElement>('[data-test="quote-quantity"]')!;
    const options = () => Array.from(picker.options, option => option.value);
    expect(options()).toEqual(["", "first"]);
    search.value = "SKU-101";
    search.dispatchEvent(new Event("input"));
    search.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter" }));
    await flush();
    expect(catalog).toHaveBeenCalledWith("company", "SKU-101", 1);
    expect(options()).toEqual(["", "off-page"]);
    picker.value = "off-page";
    picker.dispatchEvent(new Event("change"));
    quantity.value = "1.5";
    quantity.dispatchEvent(new Event("input"));
    await nextTick();
    expect(add.disabled).toBe(true);
    quantity.value = "3";
    quantity.dispatchEvent(new Event("input"));
    await nextTick();
    add.click();
    await nextTick();
    const draft = root.querySelector('[data-test="quote-draft-lines"]')!;
    expect(draft.textContent).toContain("SKU-101 × 3");
    expect(options()).toEqual([""]);
    expect(add.disabled).toBe(true);
    draft.querySelector("button")!.click();
    await nextTick();
    expect(options()).toEqual(["", "off-page"]);
  } finally {
    app.unmount();
  }
});
