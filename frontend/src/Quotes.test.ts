import { createApp, h, nextTick } from "vue";
import { afterEach, expect, it, vi } from "vitest";
import { api, ApiError, type Product } from "./api";
import Quotes from "./Quotes.vue";
import { t } from "./i18n";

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
    draft.querySelector<HTMLButtonElement>('[data-test="quote-line-remove"]')!.click();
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

it("keeps a stale price-list draft unsaved and only reloads the exact list on request", async () => {
  const original = { price_list_id: "one", title: "Spring", revision: "a", prices: { sku: "15.50" } };
  const latest = { ...original, revision: "b", prices: { sku: "17.50" } };
  const sales = vi.spyOn(api, "sales").mockResolvedValue({ business_date: "2026-12-14",
    customers: [], price_lists: [original], quotes: [] });
  vi.spyOn(api, "catalog").mockResolvedValue({ products: [], total: 0 });
  const read = vi.spyOn(api, "salesPriceList").mockResolvedValue(latest);
  const save = vi.spyOn(api, "saveSalesPriceList").mockRejectedValueOnce(new ApiError("idempotency_conflict", 409, "Changed"));
  const root = document.createElement("div");
  const app = createApp({ render: () => h(Quotes, { companyId: "company" }) });
  app.mount(root);
  const flush = async () => {
    for (let i = 0; i < 6; ++i) await Promise.resolve();
    await nextTick();
  };
  const button = (key: string) => root.querySelector<HTMLButtonElement>(`[data-test="${key}"]`)!;
  try {
    await flush();
    Array.from(root.querySelectorAll("button")).find(b => b.textContent?.trim() === "Spring")!.click();
    await flush();
    const name = root.querySelector<HTMLInputElement>('[data-test="quote-price-list-name"]')!;
    name.value = "Draft name";
    name.dispatchEvent(new Event("input"));
    await flush();
    button("quote-price-list-save").click();
    await flush();
    expect(save).toHaveBeenCalledWith(expect.objectContaining({ price_list_id: "one", expected_revision: "a", title: "Draft name" }));
    expect(name.value).toBe("Draft name");
    expect(button("quote-price-list-save").disabled).toBe(true);
    expect(read).not.toHaveBeenCalled();
    button("price-list-reload").click();
    await flush();
    expect(read).toHaveBeenCalledExactlyOnceWith("company", "one");
    expect(sales).toHaveBeenCalledTimes(1);
    expect(root.querySelector('[data-test="quote-price-lines"]')?.textContent).toContain("17.50");
    expect(name.value).toBe("Spring");
  } finally { app.unmount(); }
});

it("keeps 200 overrides editable but blocks a 201st distinct SKU until a slot is freed", async () => {
  const products: Product[] = Array.from({ length: 201 }, (_, i) =>
    ({ product_id: "p-" + i, sku: "SKU-" + i, name: "Fixture " + i, active: true, unit_code: "pcs" }));
  const firstTwoHundred = Object.fromEntries(products.slice(0, 200).map(p => [p.product_id, "10.00"]));
  const priceList = { price_list_id: "one", title: "Full list", revision: "a", prices: firstTwoHundred };
  vi.spyOn(api, "sales").mockResolvedValue({ business_date: "2026-12-14", customers: [], price_lists: [priceList], quotes: [] });
  vi.spyOn(api, "catalog").mockResolvedValue({ products, total: products.length });
  const save = vi.spyOn(api, "saveSalesPriceList").mockImplementation(async body => ({ ...priceList, prices: body.prices }));
  const root = document.createElement("div");
  const app = createApp({ render: () => h(Quotes, { companyId: "company" }) });
  app.mount(root);
  const flush = async () => {
    for (let i = 0; i < 6; ++i) await Promise.resolve();
    await nextTick();
  };
  try {
    await flush();
    Array.from(root.querySelectorAll("button")).find(b => b.textContent?.trim() === "Full list")!.click();
    await flush();
    const select = root.querySelector<HTMLSelectElement>('[data-test="quote-price-product"]')!;
    const amount = root.querySelector<HTMLInputElement>('[data-test="quote-price-value"]')!;
    const set = root.querySelector<HTMLButtonElement>('[data-test="quote-price-add"]')!;
    const count = root.querySelector('[data-test="quote-price-count"]')!;
    const lines = root.querySelector('[data-test="quote-price-lines"]')!;
    const pick = async (id: string) => {
      select.value = id;
      select.dispatchEvent(new Event("change"));
      amount.value = "١٧٫٥٠";
      amount.dispatchEvent(new Event("input"));
      await flush();
    };
    await pick("p-200");
    expect(set.disabled).toBe(true);
    expect(count.textContent).toBe(t("priceListCount", { count: 200, limit: 200 }));
    await pick("p-1");
    expect(set.disabled).toBe(false);
    set.click();
    await flush();
    expect(lines.children[1].textContent).toContain("17.50");
    expect(lines.children).toHaveLength(200);
    lines.children[0].querySelector("button")!.click();
    await flush();
    expect(count.textContent).toBe(t("priceListCount", { count: 199, limit: 200 }));
    await pick("p-200");
    expect(set.disabled).toBe(false);
    set.click();
    await flush();
    root.querySelector<HTMLButtonElement>('[data-test="quote-price-list-save"]')!.click();
    await flush();
    expect(save).toHaveBeenCalledTimes(1);
    const sent = save.mock.calls[0][0].prices;
    expect(Object.keys(sent)).toHaveLength(200);
    expect(sent).toMatchObject({ "p-1": "17.50", "p-200": "17.50" });
    expect(sent).not.toHaveProperty("p-0");
  } finally { app.unmount(); }
});

it("isolates a price list save from the selected list on the current quote", async () => {
  const trade = { price_list_id: "trade", title: "Trade", revision: "a", prices: { sku: "15.50" } };
  const retail = { ...trade, price_list_id: "retail", title: "Retail", prices: { sku: "25.00" } };
  vi.spyOn(api, "sales").mockResolvedValue({ business_date: "2026-12-14", customers: [], price_lists: [trade, retail], quotes: [] });
  vi.spyOn(api, "catalog").mockResolvedValue({ products: [], total: 0 });
  let finish!: (value: typeof retail) => void;
  const save = vi.spyOn(api, "saveSalesPriceList").mockImplementation(() => new Promise(resolve => { finish = resolve; }));
  const root = document.createElement("div");
  const app = createApp({ render: () => h(Quotes, { companyId: "company" }) });
  app.mount(root);
  const flush = async () => {
    for (let i = 0; i < 6; ++i) await Promise.resolve();
    await nextTick();
  };
  try {
    await flush();
    const selected = root.querySelector<HTMLSelectElement>('[data-test="quote-select-price-list"]')!;
    selected.value = "trade";
    selected.dispatchEvent(new Event("change"));
    Array.from(root.querySelectorAll("button")).find(b => b.textContent?.trim() === "Retail")!.click();
    await flush();
    const input = root.querySelector<HTMLInputElement>('[data-test="quote-price-list-name"]')!;
    input.value = "Retail revised";
    input.dispatchEvent(new Event("input"));
    await flush();
    root.querySelector<HTMLButtonElement>('[data-test="quote-price-list-save"]')!.click();
    await flush();
    expect(save).toHaveBeenCalledWith(expect.objectContaining({ price_list_id: "retail", title: "Retail revised" }));
    expect(root.querySelector('[data-test="quote-price-fieldset"]')?.hasAttribute("disabled")).toBe(true);
    expect(input.matches(":disabled")).toBe(true);
    expect(selected.value).toBe("trade");
    finish({ ...retail, title: "Retail revised", revision: "b" });
    await flush();
    expect(input.matches(":disabled")).toBe(false);
    expect(selected.value).toBe("trade");
    expect(input.value).toBe("Retail revised");
  } finally { app.unmount(); }
});

it.each([true, false])("checks an interrupted price-list edit without resending (match %s)", async (matches) => {
  const original = { price_list_id: "one", title: "Original", revision: "a", prices: { sku: "15.50" } };
  const latest = { ...original, revision: "b", title: matches ? "New title" : "Changed elsewhere" };
  vi.spyOn(api, "sales").mockResolvedValue({ business_date: "2026-12-14", customers: [], price_lists: [original], quotes: [] });
  vi.spyOn(api, "catalog").mockResolvedValue({ products: [], total: 0 });
  const read = vi.spyOn(api, "salesPriceList").mockRejectedValueOnce(new ApiError("network", 0, "offline")).mockResolvedValueOnce(latest);
  const save = vi.spyOn(api, "saveSalesPriceList").mockRejectedValueOnce(new ApiError("unknown", 503, "Gateway response unavailable"));
  const root = document.createElement("div");
  const app = createApp({ render: () => h(Quotes, { companyId: "company" }) });
  app.mount(root);
  const flush = async () => { for (let i = 0; i < 6; ++i) await Promise.resolve(); await nextTick(); };
  const button = (key: string) => root.querySelector<HTMLButtonElement>(`[data-test="${key}"]`)!;
  try {
    await flush();
    Array.from(root.querySelectorAll("button")).find(b => b.textContent?.trim() === "Original")!.click();
    await flush();
    const input = root.querySelector<HTMLInputElement>('[data-test="quote-price-list-name"]')!;
    input.value = "New title";
    input.dispatchEvent(new Event("input"));
    await flush();
    button("quote-price-list-save").click();
    await flush();
    expect(button("quote-price-list-save").disabled).toBe(true);
    expect(input.matches(":disabled")).toBe(true);
    button("price-list-check-save").click();
    await flush();
    expect(input.matches(":disabled")).toBe(true);
    button("price-list-check-save").click();
    await flush();
    expect(read).toHaveBeenNthCalledWith(2, "company", "one");
    expect(save).toHaveBeenCalledTimes(1);
    expect(root.querySelector('[data-test="price-list-save-pending"]')).toBeNull();
    expect(!!root.querySelector('[data-test="price-list-conflict"]')).toBe(!matches);
    if (!matches) expect(root.querySelector('[data-test="price-list-conflict"]')?.textContent).toBe(t("priceListReadMismatch"));
    expect(input.value).toBe("New title");
  } finally { app.unmount(); }
});

it("reloads an interrupted price-list save using only the opaque list reference", async () => {
  const saved = { price_list_id: "one", title: "Saved exact list", revision: "b", prices: { sku: "17.50" } };
  vi.spyOn(api, "sales").mockResolvedValue({ business_date: "2026-12-14", customers: [], price_lists: [saved], quotes: [] });
  vi.spyOn(api, "catalog").mockResolvedValue({ products: [], total: 0 });
  const read = vi.spyOn(api, "salesPriceList").mockResolvedValue(saved);
  const save = vi.spyOn(api, "saveSalesPriceList").mockRejectedValueOnce(new ApiError("network", 0, "reply lost"));
  const root = document.createElement("div");
  const view = () => createApp({ render: () => h(Quotes, { companyId: "company", userLogin: "operator" }) });
  let app = view();
  app.mount(root);
  const flush = async () => { for (let i = 0; i < 6; ++i) await Promise.resolve(); await nextTick(); };
  const key = "smartstock:pending-price-list:" + JSON.stringify(["company", "operator"]);
  try {
    await flush();
    Array.from(root.querySelectorAll("button")).find(b => b.textContent?.trim() === saved.title)!.click();
    await flush();
    const input = root.querySelector<HTMLInputElement>('[data-test="quote-price-list-name"]')!;
    input.value = "Not kept in browser storage";
    input.dispatchEvent(new Event("input"));
    await flush();
    root.querySelector<HTMLButtonElement>('[data-test="quote-price-list-save"]')!.click();
    await flush();
    expect(sessionStorage.getItem(key)).toBe("one");
    expect(read).not.toHaveBeenCalled();
    app.unmount();
    app = view();
    app.mount(root);
    await flush();
    expect(root.querySelector('[data-test="price-list-save-pending"]')).not.toBeNull();
    expect(root.querySelector<HTMLInputElement>('[data-test="quote-price-list-name"]')?.value).toBe("");
    root.querySelector<HTMLButtonElement>('[data-test="price-list-check-save"]')!.click();
    await flush();
    expect(read).toHaveBeenCalledExactlyOnceWith("company", "one");
    expect(save).toHaveBeenCalledTimes(1);
    expect(sessionStorage.getItem(key)).toBeNull();
    expect(root.querySelector('[data-test="price-list-save-review"]')).not.toBeNull();
    expect(root.querySelector('[data-test="quote-price-lines"]')?.textContent).toContain("17.50");
  } finally { app.unmount(); }
});

it("lets the operator discard only the local reference after an exact unavailable-list read", async () => {
  const removed = { price_list_id: "one", title: "Unavailable", revision: "a", prices: { sku: "15.50" } };
  const other = { ...removed, price_list_id: "two", title: "Still available" };
  vi.spyOn(api, "sales").mockResolvedValue({ business_date: "2026-12-14", customers: [], price_lists: [removed, other], quotes: [] });
  vi.spyOn(api, "catalog").mockResolvedValue({ products: [], total: 0 });
  const exactRead = vi.spyOn(api, "salesPriceList").mockRejectedValueOnce(new ApiError("permission_denied", 403, "Denied"))
    .mockRejectedValueOnce(new ApiError("quote_not_found", 404, "Missing"));
  const save = vi.spyOn(api, "saveSalesPriceList");
  const key = "smartstock:pending-price-list:" + JSON.stringify(["company", "operator"]);
  sessionStorage.setItem(key, "one");
  const root = document.createElement("div");
  const app = createApp({ render: () => h(Quotes, { companyId: "company", userLogin: "operator" }) });
  app.mount(root);
  const flush = async () => { for (let i = 0; i < 6; ++i) await Promise.resolve(); await nextTick(); };
  const pick = () => root.querySelector<HTMLSelectElement>('[data-test="quote-select-price-list"]')!;
  const button = (which: string) => root.querySelector<HTMLButtonElement>(`[data-test="${which}"]`)!;
  try {
    await flush();
    pick().value = "one";
    pick().dispatchEvent(new Event("change"));
    button("price-list-check-save").click();
    await flush();
    expect(button("price-list-discard-unavailable")).toBeNull();
    expect(sessionStorage.getItem(key)).toBe("one");
    button("price-list-check-save").click();
    await flush();
    expect(exactRead).toHaveBeenNthCalledWith(2, "company", "one");
    expect(pick().value).toBe("one");
    expect(root.querySelector('[data-test="quote-list-unavailable"]')).not.toBeNull();
    expect(button("quote-create").disabled).toBe(true);
    expect(sessionStorage.getItem(key)).toBe("one");
    button("price-list-discard-unavailable").click();
    await flush();
    expect(sessionStorage.getItem(key)).toBeNull();
    expect(save).not.toHaveBeenCalled();
    expect(Array.from(pick().options).map(option => option.value)).toEqual(["one", "", "two"]);
  } finally { app.unmount(); }
});

it("requires explicit review before replacing the pricing source of a populated draft", async () => {
  const item: Product = { product_id: "sku", sku: "SKU", name: "Fixture product", active: true, unit_code: "pcs" };
  const priceList = { price_list_id: "one", title: "Fixture list", revision: "a", prices: { sku: "15.50" } };
  vi.spyOn(api, "sales").mockResolvedValue({ business_date: "2026-12-14",
    customers: [{ customer_id: "buyer", display_name: "Buyer", destination_country: "DE" }],
    price_lists: [priceList], quotes: [] });
  vi.spyOn(api, "catalog").mockResolvedValue({ products: [item], total: 1 });
  const root = document.createElement("div");
  const app = createApp({ render: () => h(Quotes, { companyId: "company" }) });
  app.mount(root);
  const flush = async () => { for (let i = 0; i < 6; ++i) await Promise.resolve(); await nextTick(); };
  const button = (key: string) => root.querySelector<HTMLButtonElement>(`[data-test="${key}"]`)!;
  const select = (key: string, value: string) => {
    const control = root.querySelector<HTMLSelectElement>(`[data-test="${key}"]`)!;
    control.value = value;
    control.dispatchEvent(new Event("change"));
    return control;
  };
  try {
    await flush();
    select("quote-select-customer", "buyer");
    select("quote-product", "sku");
    await flush();
    button("quote-line-add").click();
    await flush();
    expect(button("quote-create").disabled).toBe(false);
    expect(root.querySelector('[data-test="quote-line-price-source"]')?.textContent?.trim()).toBe(t("quoteCatalogPrice"));
    const source = select("quote-select-price-list", "one");
    await flush();
    expect(source.value).toBe("");
    expect(button("quote-create").disabled).toBe(true);
    button("quote-source-cancel").click();
    await flush();
    expect(source.value).toBe("");
    expect(button("quote-create").disabled).toBe(false);
    select("quote-select-price-list", "one");
    await flush();
    button("quote-source-confirm").click();
    await flush();
    expect(source.value).toBe("one");
    expect(button("quote-create").disabled).toBe(false);
    expect(root.querySelector('[data-test="quote-draft-lines"]')?.textContent).toContain("SKU × 1");
    expect(root.querySelector('[data-test="quote-line-price-source"]')?.textContent?.trim()).toBe(t("quoteLineListPrice"));
    button("quote-line-edit").click();
    await flush();
    const edited = root.querySelector<HTMLInputElement>('[data-test="quote-line-edit-units"]')!;
    edited.value = "٢٫٥";
    edited.dispatchEvent(new Event("input"));
    await flush();
    expect(button("quote-line-apply").disabled).toBe(true);
    expect(button("quote-create").disabled).toBe(true);
    edited.value = "٣";
    edited.dispatchEvent(new Event("input"));
    await flush();
    button("quote-line-apply").click();
    await flush();
    expect(root.querySelector('[data-test="quote-draft-lines"]')?.textContent).toContain("SKU × 3");
    expect(source.value).toBe("one");
  } finally { app.unmount(); }
});

it("describes a missing selling price as a quote issue and keeps the selected line", async () => {
  const item: Product = { product_id: "sku", sku: "SKU-001", name: "Fixture product", active: true, unit_code: "pcs" };
  vi.spyOn(api, "sales").mockResolvedValue({ business_date: "2026-12-14",
    customers: [{ customer_id: "buyer", display_name: "Buyer", destination_country: "DE" }], price_lists: [], quotes: [] });
  vi.spyOn(api, "catalog").mockResolvedValue({ products: [item], total: 1 });
  const post = vi.spyOn(api, "createSalesQuote").mockRejectedValueOnce(new ApiError("invoice_rate_missing", 409, "Missing price", { sku: item.sku }));
  const root = document.createElement("div");
  const app = createApp({ render: () => h(Quotes, { companyId: "company" }) });
  app.mount(root);
  const flush = async () => { for (let i = 0; i < 6; ++i) await Promise.resolve(); await nextTick(); };
  const button = (key: string) => root.querySelector<HTMLButtonElement>(`[data-test="${key}"]`)!;
  const choose = (key: string, value: string) => {
    const select = root.querySelector<HTMLSelectElement>(`[data-test="${key}"]`)!;
    select.value = value;
    select.dispatchEvent(new Event("change"));
  };
  try {
    await flush();
    choose("quote-select-customer", "buyer");
    choose("quote-product", "sku");
    await flush();
    button("quote-line-add").click();
    await flush();
    button("quote-create").click();
    await flush();
    expect(post).toHaveBeenCalledTimes(1);
    expect(root.querySelector('[data-test="quote-missing-sales-price"]')?.textContent?.trim()).toBe(t("quoteMissingSalesPriceSku", { sku: item.sku }));
    expect(root.querySelector('[data-test="quote-draft-lines"]')?.textContent).toContain("SKU-001 × 1");
    expect(root.querySelector('[data-test="quote-pending"]')).toBeNull();
  } finally { app.unmount(); }
});

it("names the exact staged SKU when the product is no longer available", async () => {
  const item: Product = { product_id: "sku", sku: "SKU-001", name: "Fixture product", active: true, unit_code: "pcs" };
  const other = { ...item, product_id: "other", sku: "SKU-002" };
  vi.spyOn(api, "sales").mockResolvedValue({ business_date: "2026-12-14",
    customers: [{ customer_id: "buyer", display_name: "Buyer", destination_country: "DE" }], price_lists: [], quotes: [] });
  vi.spyOn(api, "catalog").mockResolvedValue({ products: [item, other], total: 2 });
  const post = vi.spyOn(api, "createSalesQuote").mockRejectedValueOnce(new ApiError("validation_error", 400, "Unavailable", { lines: "Use active company products.", product_id: item.product_id }));
  const root = document.createElement("div");
  const app = createApp({ render: () => h(Quotes, { companyId: "company" }) });
  document.body.append(root);
  app.mount(root);
  const flush = async () => { for (let i = 0; i < 6; ++i) await Promise.resolve(); await nextTick(); };
  const button = (key: string) => root.querySelector<HTMLButtonElement>(`[data-test="${key}"]`)!;
  const choose = (key: string, value: string) => {
    const select = root.querySelector<HTMLSelectElement>(`[data-test="${key}"]`)!;
    select.value = value;
    select.dispatchEvent(new Event("change"));
  };
  try {
    await flush();
    choose("quote-select-customer", "buyer");
    choose("quote-product", "other");
    await flush();
    button("quote-line-add").click();
    await flush();
    choose("quote-product", "sku");
    await flush();
    button("quote-line-add").click();
    await flush();
    button("quote-create").click();
    await flush();
    expect(post).toHaveBeenCalledTimes(1);
    expect(root.querySelector('[data-test="quote-unavailable-draft-sku"]')?.textContent?.trim()).toBe(t("quoteUnavailableDraftSku", { sku: item.sku }));
    expect(root.querySelector('[data-test="quote-draft-lines"]')?.textContent).toContain("SKU-001 × 1");
    expect(root.querySelector('[data-test="quote-pending"]')).toBeNull();
    const marked = root.querySelector<HTMLElement>('[data-test="quote-line-unavailable"]')!;
    expect(marked.textContent).toContain("SKU-001");
    expect(marked.textContent).not.toContain("SKU-002");
    expect(marked.textContent).toContain(t("quoteUnavailableLine"));
    expect(document.activeElement).toBe(marked);
    expect(root.querySelector('[data-test="quote-draft-lines"]')?.textContent).toContain("SKU-002 × 1");
    marked.querySelector<HTMLButtonElement>('[data-test="quote-line-remove"]')!.click();
    await flush();
    expect(root.querySelector('[data-test="quote-unavailable-draft-sku"]')).toBeNull();
    expect(root.querySelector('[data-test="quote-line-unavailable"]')).toBeNull();
    expect(root.querySelector('[data-test="quote-draft-lines"]')?.textContent).toContain("SKU-002 × 1");
    expect(post).toHaveBeenCalledTimes(1);
  } finally { app.unmount(); root.remove(); }
});

it("keeps the exact structured 503 quote request across reopen until replay", async () => {
  const item: Product = { product_id: "sku", sku: "SKU-001", name: "Fixture product", active: true, unit_code: "pcs" };
  vi.spyOn(api, "sales").mockResolvedValue({ business_date: "2026-12-14",
    customers: [{ customer_id: "buyer", display_name: "Buyer", destination_country: "DE" }], price_lists: [], quotes: [] });
  vi.spyOn(api, "catalog").mockResolvedValue({ products: [item], total: 1 });
  const post = vi.spyOn(api, "createSalesQuote").mockRejectedValueOnce(new ApiError("unknown", 503, "Gateway response unavailable"))
    .mockResolvedValueOnce({ quote_id: "QUOTE-FIXTURE", customer_id: "buyer", price_list_id: null, valid_until: "2026-12-20",
      currency: "EUR", order_id: null, total: "10", lines: [{ product_id: "sku", sku: item.sku, quantity: 1, unit_price: "10" }] });
  const root = document.createElement("div");
  const mount = () => {
    const app = createApp({ render: () => h(Quotes, { companyId: "company", userLogin: "fixture" }) });
    app.mount(root);
    return app;
  };
  let app = mount();
  const flush = async () => { for (let i = 0; i < 10; ++i) await Promise.resolve(); await nextTick(); };
  const button = (key: string) => root.querySelector<HTMLButtonElement>(`[data-test="${key}"]`)!;
  const choose = (key: string, value: string) => {
    const select = root.querySelector<HTMLSelectElement>(`[data-test="${key}"]`)!;
    select.value = value;
    select.dispatchEvent(new Event("change"));
  };
  try {
    await flush();
    choose("quote-select-customer", "buyer");
    choose("quote-product", "sku");
    await flush();
    button("quote-line-add").click();
    await flush();
    button("quote-create").click();
    await flush();
    expect(post).toHaveBeenCalledTimes(1);
    expect(root.querySelector('[data-test="quote-pending"]')?.textContent).toContain("SKU-001 × 1");
    expect(button("quote-create")).toBeNull();

    app.unmount();
    app = mount();
    await flush();
    expect(post).toHaveBeenCalledTimes(1);
    expect(root.querySelector('[data-test="quote-pending"]')).not.toBeNull();
    button("quote-retry").click();
    await flush();
    expect(post).toHaveBeenCalledTimes(2);
    expect(post.mock.calls[1]?.[0]).toEqual(post.mock.calls[0]?.[0]);
    expect(root.querySelector('[data-test="quote-pending"]')).toBeNull();
    expect(root.textContent).toContain("QUOTE-FIXTURE");
  } finally { app.unmount(); }
});

it.each(["sales", "catalog"] as const)(
  "keeps a saved quote recoverable when the %s list read fails after reload", async failedRead => {
    const key = "smartstock:pending-quote:company:buyer-user";
    const request = { company_id: "company", customer_id: "buyer", valid_until: "2027-01-16",
      operation_ref: "fixture-quote-reference", lines: [{ product_id: "product", quantity: 2 }] };
    const raw = JSON.stringify({ request, draft: [{ product_id: "product", sku: "RAM-FIXTURE", quantity: 2 }] });
    sessionStorage.setItem(key, raw);
    const listing = { business_date: "2027-01-15", customers: [], price_lists: [], quotes: [] };
    const products = { products: [], total: 0 };
    const sales = vi.spyOn(api, "sales").mockResolvedValue(listing);
    const catalog = vi.spyOn(api, "catalog").mockResolvedValue(products);
    const interruption = new ApiError("server", 503, "Temporary fixture list error");
    if (failedRead === "sales") sales.mockRejectedValueOnce(interruption);
    else catalog.mockRejectedValueOnce(interruption);
    vi.spyOn(api, "preference").mockResolvedValue({ revision: 0, value: {} });
    const submit = vi.spyOn(api, "createSalesQuote").mockResolvedValue({
      quote_id: "QUOTE-FIXTURE", customer_id: "buyer", price_list_id: null, valid_until: "2027-01-16",
      currency: "EUR", order_id: null, total: "20.00", lines: [
        { product_id: "product", sku: "RAM-FIXTURE", quantity: 2, unit_price: "10.00" },
      ],
    });
    const root = document.createElement("div");
    const app = createApp(Quotes, { companyId: "company", userLogin: "buyer-user" });
    const flush = async () => { for (let i = 0; i < 10; ++i) await Promise.resolve(); await nextTick(); };
    const find = <T extends HTMLElement = HTMLElement>(id: string) => root.querySelector<T>(`[data-test="${id}"]`);
    app.mount(root);
    try {
      await flush();
      expect(find("quote-recovery-waiting")?.textContent).toContain("RAM-FIXTURE × 2");
      expect(find("quote-retry")).toBeNull();
      expect(find("quote-create")).toBeNull();
      expect(sessionStorage.getItem(key)).toBe(raw);
      expect(submit).not.toHaveBeenCalled();
      find<HTMLButtonElement>("quote-lists-retry")!.click();
      await flush();
      expect(find("quote-pending")?.textContent).toContain("RAM-FIXTURE × 2");
      expect(sales).toHaveBeenCalledTimes(2);
      expect(catalog).toHaveBeenCalledTimes(2);
      expect(submit).not.toHaveBeenCalled();
      find<HTMLButtonElement>("quote-retry")!.click();
      await flush();
      expect(submit).toHaveBeenCalledExactlyOnceWith(request);
      expect(sessionStorage.getItem(key)).toBeNull();
      expect(find("quote-result")?.textContent).toContain("QUOTE-FIXTURE");
    } finally {
      app.unmount();
    }
  },
);

it("does not display the saved quote or offer a list retry when access is explicitly refused", async () => {
  const key = "smartstock:pending-quote:company:buyer-user";
  const raw = JSON.stringify({ request: { company_id: "company", operation_ref: "retained", lines: [] },
    draft: [{ product_id: "product", sku: "RAM-FIXTURE", quantity: 2 }] });
  sessionStorage.setItem(key, raw);
  vi.spyOn(api, "sales").mockRejectedValue(new ApiError("permission_denied", 403, "Access refused"));
  vi.spyOn(api, "catalog").mockResolvedValue({ products: [], total: 0 });
  vi.spyOn(api, "preference").mockResolvedValue({ revision: 0, value: {} });
  const submit = vi.spyOn(api, "createSalesQuote");
  const root = document.createElement("div");
  const app = createApp(Quotes, { companyId: "company", userLogin: "buyer-user" });
  app.mount(root);
  try {
    for (let i = 0; i < 10; ++i) await Promise.resolve();
    await nextTick();
    expect(root.querySelector('[role="alert"]')?.textContent).toContain(t("errors.permission_denied"));
    expect(root.querySelector('[data-test="quote-lists-retry"]')).toBeNull();
    expect(root.textContent).not.toContain("RAM-FIXTURE");
    expect(sessionStorage.getItem(key)).toBe(raw);
    expect(submit).not.toHaveBeenCalled();
  } finally {
    app.unmount();
  }
});

it.each(["wrong quote ID", "wrong company"])(
  "withholds actions after an exact quote lookup returns %s", async mismatch => {
    const quote = { quote_id: "a0000000-0000-4000-8000-000000000001", customer_id: "buyer", price_list_id: null,
      valid_until: "2027-01-16", currency: "EUR", order_id: null, total: "31.00",
      lines: [{ product_id: "product", sku: "RAM-FIXTURE", quantity: 2, unit_price: "15.50" }] };
    const recent = { ...quote, quote_id: "a0000000-0000-4000-8000-000000000002" };
    vi.spyOn(api, "sales").mockResolvedValue({ business_date: "2027-01-15", customers: [], price_lists: [], quotes: [recent] });
    vi.spyOn(api, "catalog").mockResolvedValue({ products: [], total: 0 });
    vi.spyOn(api, "preference").mockResolvedValue({ revision: 0, value: {} });
    const convert = vi.spyOn(api, "convertSalesQuote");
    const envelope = { company_id: "company", ...quote };
    const wrong = mismatch === "wrong company" ? { ...envelope, company_id: "other-company" } :
      { ...envelope, quote_id: recent.quote_id };
    const response = (message: unknown) => ({ ok: true, status: 200, json: async () => ({ message }) });
    vi.spyOn(api, "currencies").mockResolvedValue({ base_currency: "EUR", purchase_currency: "EUR", sales_currency: "EUR", currencies: ["EUR"] });
    const read = vi.fn().mockResolvedValueOnce(response(wrong)).mockResolvedValueOnce(response(envelope));
    vi.stubGlobal("fetch", read);
    const root = document.createElement("div");
    const app = createApp(Quotes, { companyId: "company" });
    const flush = async () => { for (let i = 0; i < 10; ++i) await Promise.resolve(); await nextTick(); };
    const find = <T extends HTMLElement = HTMLElement>(id: string) => root.querySelector<T>(`[data-test="${id}"]`);
    app.mount(root);
    try {
      await flush();
      expect(find("quote-result")?.textContent).toContain(recent.quote_id);
      const input = find<HTMLInputElement>("quote-lookup-reference")!;
      input.value = quote.quote_id.toUpperCase();
      input.dispatchEvent(new Event("input"));
      find<HTMLButtonElement>("quote-lookup-submit")!.closest("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
      await flush();
      expect(read).toHaveBeenCalledTimes(1);
      expect(find("quote-result")).toBeNull();
      expect(find("quote-convert")).toBeNull();
      expect(input.value).toBe(quote.quote_id.toUpperCase());
      expect(root.querySelector('[role="alert"]')).not.toBeNull();
      find<HTMLButtonElement>("quote-lookup-submit")!.closest("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
      await flush();
      expect(find("quote-result")?.textContent).toContain(quote.quote_id);
      expect(root.querySelectorAll('[data-test="quote-result"]')).toHaveLength(1);
      expect(root.querySelector('[role="alert"]')).toBeNull();
      expect(read).toHaveBeenCalledTimes(2);
      for (const [url, options] of read.mock.calls) {
        const params = new URL(url, "https://fixture.invalid").searchParams;
        expect(Object.fromEntries(params)).toEqual({ company_id: "company", quote_id: quote.quote_id });
        expect(options).toMatchObject({ method: "GET", cache: "no-store", body: undefined });
      }
      expect(convert).not.toHaveBeenCalled();
    } finally {
      vi.unstubAllGlobals();
      app.unmount();
    }
  },
);

it("reads the original quote after a lost conversion reply, without issuing another conversion", async () => {
  const original = { quote_id: "quote-fixture", customer_id: "buyer", price_list_id: null,
    valid_until: "2027-01-16", currency: "EUR", order_id: null, total: "31.00",
    lines: [{ product_id: "product", sku: "RAM-FIXTURE", quantity: 2, unit_price: "15.50" }] };
  vi.spyOn(api, "sales").mockResolvedValue({ business_date: "2027-01-15", customers: [], price_lists: [], quotes: [original] });
  vi.spyOn(api, "catalog").mockResolvedValue({ products: [], total: 0 });
  vi.spyOn(api, "preference").mockResolvedValue({ revision: 0, value: {} });
  const convert = vi.spyOn(api, "convertSalesQuote").mockRejectedValue(new ApiError("server", 503, "lost response"));
  const read = vi.spyOn(api, "getSalesQuote")
    .mockRejectedValueOnce(new ApiError("server", 503, "quote read interrupted"))
    .mockResolvedValueOnce({ ...original, order_id: "order-fixture" });
  const root = document.createElement("div");
  let app = createApp(Quotes, { companyId: "company", userLogin: "fixture-user" });
  app.mount(root);
  const flush = async () => { for (let i = 0; i < 10; ++i) await Promise.resolve(); await nextTick(); };
  const find = <T extends HTMLElement = HTMLElement>(id: string) => root.querySelector<T>(`[data-test="${id}"]`);
  try {
    await flush();
    find<HTMLButtonElement>("quote-convert")!.click();
    await flush();
    expect(convert).toHaveBeenCalledExactlyOnceWith({ company_id: "company", quote_id: original.quote_id });
    expect(read).toHaveBeenCalledExactlyOnceWith("company", original.quote_id);
    expect(find("quote-convert")).toBeNull();
    expect(find("quote-converted")).toBeNull();
    const stored = Object.keys(sessionStorage).filter(key => key.startsWith("smartstock:pending-quote-conversion:"));
    expect(stored).toEqual(['smartstock:pending-quote-conversion:["company","fixture-user"]:quote-fixture']);
    expect(sessionStorage.getItem(stored[0])).toBe("1");
    app.unmount();
    app = createApp(Quotes, { companyId: "company", userLogin: "fixture-user" });
    app.mount(root);
    await flush();
    expect(read).toHaveBeenCalledTimes(1);
    expect(convert).toHaveBeenCalledTimes(1);
    expect(find("quote-convert")).toBeNull();
    find<HTMLButtonElement>("quote-conversion-readback")!.click();
    await flush();
    expect(read.mock.calls).toEqual([["company", original.quote_id], ["company", original.quote_id]]);
    expect(convert).toHaveBeenCalledTimes(1);
    expect(find("quote-conversion-readback")).toBeNull();
    expect(sessionStorage.getItem(stored[0])).toBeNull();
    expect(find("quote-converted")?.textContent).toBe(t("quoteOpenOrders"));
  } finally {
    app.unmount();
  }
});

it("does not convert when this tab cannot retain the recovery reference", async () => {
  const quote = { quote_id: "quote-fixture", customer_id: "buyer", price_list_id: null,
    valid_until: "2027-01-16", currency: "EUR", order_id: null, total: "31.00", lines: [] };
  vi.spyOn(api, "sales").mockResolvedValue({ business_date: "2027-01-15", customers: [], price_lists: [], quotes: [quote] });
  vi.spyOn(api, "catalog").mockResolvedValue({ products: [], total: 0 });
  vi.spyOn(api, "preference").mockResolvedValue({ revision: 0, value: {} });
  const convert = vi.spyOn(api, "convertSalesQuote");
  const set = Storage.prototype.setItem;
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(function (this: Storage, key, value) {
    if (this === sessionStorage && key.startsWith("smartstock:pending-quote-conversion:")) {
      throw new Error("Fixture policy blocks conversion recovery storage");
    }
    return set.call(this, key, value);
  });
  const root = document.createElement("div");
  const app = createApp(Quotes, { companyId: "company", userLogin: "fixture-user" });
  app.mount(root);
  try {
    for (let i = 0; i < 10; ++i) await Promise.resolve();
    await nextTick();
    root.querySelector<HTMLButtonElement>('[data-test="quote-convert"]')!.click();
    await nextTick();
    expect(convert).not.toHaveBeenCalled();
    expect(root.querySelector('[data-test="quote-conversion-storage-error"]')?.textContent).toBe(t("quoteConversionRecoveryStorage"));
  } finally { app.unmount(); }
});
