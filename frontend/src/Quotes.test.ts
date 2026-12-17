import { createApp, h, nextTick } from "vue";
import { afterEach, expect, it, vi } from "vitest";
import { api, ApiError, type Product } from "./api";
import Quotes from "./Quotes.vue";

afterEach(() => { vi.restoreAllMocks(); sessionStorage.clear(); });

it("stages a searched active SKU once and makes it selectable again when removed", async () => {
  const first: Product = { product_id: "first", sku: "SKU-001", name: "First", active: true, unit_code: "pcs" };
  const offPage: Product = { ...first, product_id: "off-page", sku: "SKU-101", name: "Search result" };
  const archived: Product = { ...offPage, product_id: "archived", sku: "SKU-101-OLD", active: false };
  vi.spyOn(api, "sales").mockResolvedValue({ business_date: "2026-12-14", customers: [], price_lists: [], quotes: [] });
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
    for (const invalid of ["١٫٥", "٠", "١٬٠٠٠", "١٠٠٠٠٠٠"]) {
      quantity.value = invalid;
      quantity.dispatchEvent(new Event("input"));
      await nextTick();
      expect(add.disabled).toBe(true);
      expect(quantity.value).toBe(invalid);
    }
    quantity.value = "۳";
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

it("uses the site's expiry date and recovers a midnight rejection without resubmitting", async () => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-12-13T22:30:00Z"));
  const customer = { customer_id: "buyer", display_name: "Buyer", destination_country: "DE" };
  const catalog: Product = { product_id: "first", sku: "SKU-001", name: "First", active: true, unit_code: "pcs" };
  const sales = { business_date: "2026-12-14", customers: [customer], price_lists: [], quotes: [] };
  const load = vi.spyOn(api, "sales").mockResolvedValueOnce(sales)
    .mockResolvedValueOnce({ ...sales, business_date: "2026-12-15" });
  vi.spyOn(api, "catalog").mockResolvedValue({ products: [catalog], total: 1 });
  const submit = vi.spyOn(api, "createSalesQuote")
    .mockRejectedValueOnce(new ApiError("validation_error", 400, "Invalid date", { valid_until: "Use today or a future date." }))
    .mockResolvedValueOnce({ quote_id: "quote", customer_id: "buyer", price_list_id: null, valid_until: "2026-12-20",
      currency: "EUR", order_id: null, total: "15.50", lines: [{ product_id: "first", sku: "SKU-001", quantity: 1, unit_price: "15.50" }] });
  const root = document.createElement("div");
  const app = createApp({ render: () => h(Quotes, { companyId: "company" }) });
  app.mount(root);
  const flush = async () => {
    for (let i = 0; i < 12; ++i) await Promise.resolve();
    await nextTick();
  };
  const el = <T extends HTMLElement>(test: string) => root.querySelector<T>(`[data-test="${test}"]`)!;
  const set = (input: HTMLInputElement | HTMLSelectElement, value: string) => {
    input.value = value;
    input.dispatchEvent(new Event(input instanceof HTMLSelectElement ? "change" : "input"));
  };
  try {
    await flush();
    const expiry = el<HTMLInputElement>("quote-valid-until");
    expect([expiry.min, expiry.value]).toEqual(["2026-12-14", "2026-12-14"]);
    set(el<HTMLSelectElement>("quote-select-customer"), "buyer");
    set(el<HTMLSelectElement>("quote-product"), "first");
    await nextTick();
    el<HTMLButtonElement>("quote-line-add").click();
    await nextTick();
    const save = el<HTMLButtonElement>("quote-create");
    set(expiry, "2026-12-13");
    await nextTick();
    expect(save.disabled).toBe(true);
    set(expiry, "2026-12-14");
    await nextTick();
    save.click();
    await flush();
    expect(load).toHaveBeenCalledTimes(2);
    expect(submit).toHaveBeenCalledTimes(1);
    const refreshedExpiry = el<HTMLInputElement>("quote-valid-until");
    expect([refreshedExpiry.min, refreshedExpiry.value]).toEqual(["2026-12-15", "2026-12-15"]);
    expect(el("quote-draft-lines").textContent).toContain("SKU-001 × 1");
    set(refreshedExpiry, "2026-12-20");
    await nextTick();
    el<HTMLButtonElement>("quote-create").click();
    await flush();
    expect(submit.mock.calls.map(([body]) => body.valid_until)).toEqual(["2026-12-14", "2026-12-20"]);
    expect(el("quote-result").textContent).toContain("2026-12-20");
  } finally {
    app.unmount();
    vi.useRealTimers();
  }
});

it("marks archived rates and saves only after the user removes the archived entry", async () => {
  const list = {
    price_list_id: "trade", title: "Trade", prices: { old: "15.50", active: "8.00" },
    product_skus: { old: "SKU-ARCHIVED", active: "SKU-ACTIVE" }, archived_product_ids: ["old"],
  };
  vi.spyOn(api, "sales").mockResolvedValue({ business_date: "2026-12-14", customers: [], price_lists: [list], quotes: [] });
  vi.spyOn(api, "catalog").mockResolvedValue({ products: [], total: 0 });
  const save = vi.spyOn(api, "saveSalesPriceList").mockResolvedValue({
    ...list, prices: { active: "8.00" }, product_skus: { active: "SKU-ACTIVE" }, archived_product_ids: [],
  });
  const root = document.createElement("div");
  const app = createApp({ render: () => h(Quotes, { companyId: "company" }) });
  app.mount(root);
  const flush = async () => {
    for (let i = 0; i < 10; ++i) await Promise.resolve();
    await nextTick();
  };
  try {
    await flush();
    Array.from(root.querySelectorAll("button")).find(button => button.textContent?.trim() === "Trade")!.click();
    await nextTick();
    const button = root.querySelector<HTMLButtonElement>('[data-test="quote-price-list-save"]')!;
    const archived = root.querySelector('[data-test="quote-price-archived"]')!.closest("li")!;
    expect(archived.textContent).toContain("SKU-ARCHIVED · 15.50");
    expect(root.querySelector('[data-test="quote-price-archived-help"]')).not.toBeNull();
    expect(button.disabled).toBe(true);
    expect(save).not.toHaveBeenCalled();
    archived.querySelector("button")!.click();
    await nextTick();
    expect(root.querySelector('[data-test="quote-price-archived-help"]')).toBeNull();
    expect(button.disabled).toBe(false);
    expect(save).not.toHaveBeenCalled();
    button.click();
    await flush();
    expect(save).toHaveBeenCalledExactlyOnceWith({
      company_id: "company", price_list_id: "trade", title: "Trade", prices: { active: "8.00" },
    });
  } finally {
    app.unmount();
  }
});
