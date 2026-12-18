import { createApp, nextTick, type App } from "vue";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "./api";
import QuickOrder from "./QuickOrder.vue";
import { applyLocale } from "./i18n";

describe("quick order localized entry", () => {
  let app: App;
  let root: HTMLDivElement;
  afterEach(() => {
    app?.unmount();
    root?.remove();
    vi.restoreAllMocks();
    applyLocale("de");
  });

  it("accepts a German decimal price and Arabic discount digits", async () => {
    applyLocale("de");
    vi.spyOn(api, "currencies").mockResolvedValue({
      base_currency: "EUR", sales_currency: "EUR", purchase_currency: "EUR",
      currencies: ["EUR"], rate: "1",
    });
    vi.spyOn(api, "quickProducts").mockResolvedValue({
      rate: "1",
      products: [{ product_id: "ram", sku: "RAM-001", name: "Memory", unit_price: "20.00",
        shelves: [{ warehouse: "North", code: "A-01", available: 5 }] }],
    });
    const save = vi.spyOn(api, "directOrder").mockResolvedValue({
      display_code: "Q-1", order_id: "order", status: "waiting",
      sales_order: "SO-1", shortages: [],
    } as Awaited<ReturnType<typeof api.directOrder>>);
    root = document.createElement("div");
    document.body.appendChild(root);
    app = createApp(QuickOrder, { companyId: "company", blocked: false });
    app.mount(root);
    const flush = async () => { await nextTick(); await Promise.resolve(); await nextTick(); };
    await flush();

    const set = async (selector: string, value: string) => {
      const input = root.querySelector<HTMLInputElement>(selector)!;
      input.value = value;
      input.dispatchEvent(new Event("input"));
      await flush();
      return input;
    };
    await set('[data-test="quick-name"]', "Buyer");
    await set('[data-test="quick-phone"]', "+49123456789");
    await set('[data-test="quick-sku"]', "RAM");
    // The product search is debounced.
    await vi.waitFor(() => expect(root.querySelector('[data-test="quick-add"]')).not.toBeNull());
    root.querySelector<HTMLButtonElement>('[data-test="quick-add"]')!.click();
    await flush();

    const price = await set('[data-test="quick-price"]', "12,50");
    const discount = await set('[data-test="quick-discount"]', "١٠");
    expect(price.getAttribute("aria-invalid")).toBe("false");
    expect(discount.getAttribute("aria-invalid")).toBe("false");
    expect(root.textContent).toContain("11,25 EUR");

    const submit = root.querySelector<HTMLButtonElement>('[data-test="quick-save"]')!;
    expect(submit.disabled).toBe(false);
    root.querySelector("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();
    expect(save).toHaveBeenCalledWith(expect.objectContaining({
      lines: [{ product_id: "ram", quantity: 1, unit_price: 12.5, discount_percent: 10 }],
    }));
  });

  it("blocks saving an ambiguous grouped price instead of guessing", async () => {
    applyLocale("de");
    vi.spyOn(api, "currencies").mockResolvedValue({
      base_currency: "EUR", sales_currency: "EUR", purchase_currency: "EUR",
      currencies: ["EUR"], rate: "1",
    });
    vi.spyOn(api, "quickProducts").mockResolvedValue({
      rate: "1",
      products: [{ product_id: "ram", sku: "RAM-001", name: "Memory", unit_price: "20.00",
        shelves: [{ warehouse: "North", code: "A-01", available: 5 }] }],
    });
    root = document.createElement("div");
    document.body.appendChild(root);
    app = createApp(QuickOrder, { companyId: "company", blocked: false });
    app.mount(root);
    await nextTick();
    const sku = root.querySelector<HTMLInputElement>('[data-test="quick-sku"]')!;
    sku.value = "RAM";
    sku.dispatchEvent(new Event("input"));
    await vi.waitFor(() => expect(root.querySelector('[data-test="quick-add"]')).not.toBeNull());
    root.querySelector<HTMLButtonElement>('[data-test="quick-add"]')!.click();
    await nextTick();
    const price = root.querySelector<HTMLInputElement>('[data-test="quick-price"]')!;
    price.value = "1,000";
    price.dispatchEvent(new Event("input"));
    await nextTick();
    expect(price.getAttribute("aria-invalid")).toBe("true");
    expect(root.querySelector<HTMLButtonElement>('[data-test="quick-save"]')!.disabled).toBe(true);
  });
});
