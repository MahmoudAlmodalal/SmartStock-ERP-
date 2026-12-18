import { createApp, h, nextTick, ref } from "vue";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, type Product, type ReorderRule, type Supplier } from "./api";
import Replenishment from "./Replenishment.vue";
import { locale, t } from "./i18n";

const rule = (incoming: number): ReorderRule => ({
  product_id: "A", sku: "A", supplier_id: "supplier", supplier: "Fixture",
  minimum: 8, target: 12, lead_days: 3, available: "3", incoming, suggested: 9 - incoming,
});
const flush = async () => {
  for (let i = 0; i < 10; ++i) await Promise.resolve();
  await nextTick();
};
function setup(products: Product[] = [], suppliers: Supplier[] = [], highlight?: string) {
  const revision = ref(0);
  const root = document.createElement("div");
  const app = createApp({ setup: () => () => h(Replenishment, {
    companyId: "company", userLogin: "admin", coverageRevision: revision.value, products, suppliers, highlight, input: "", button: "",
  }) });
  app.mount(root);
  const toggle = () => root.querySelector<HTMLButtonElement>("button")!.click();
  const coverage = () => root.querySelector('[data-test="replenishment-coverage"]')?.textContent;
  const reload = async () => { ++revision.value; await flush(); };
  return { app, root, toggle, coverage, reload };
}

describe("replenishment coverage", () => {
  beforeEach(() => { locale.value = "en"; });
  afterEach(() => { locale.value = "de"; vi.restoreAllMocks(); });

  it("opens the rule targeted by a low-stock notification", async () => {
    vi.spyOn(api, "reorderRules").mockResolvedValue({ rules: [rule(0)] });
    const { app, root } = setup([], [], "A");
    try {
      await flush();
      expect(root.querySelector(".highlighted button")?.textContent).toBe("A");
    } finally {
      app.unmount();
    }
  });

  it("saves thresholds for a searched SKU outside the page and reopens its rule", async () => {
    const offPage: Product = { product_id: "B", sku: "SKU-101", name: "Relay", active: true, unit_code: "pcs" };
    const baseline = { ...offPage, product_id: "A", sku: "SKU-1" };
    const supplier: Supplier = { supplier_id: "supplier", name: "Fixture", email: "", active: true };
    const saved = { ...rule(0), product_id: "B", sku: "SKU-101", minimum: 10, target: 22, lead_days: 5 };
    const catalog = vi.spyOn(api, "catalog").mockImplementation(async (_company, query) =>
      query === "101" ? { products: [offPage], total: 1 } : { products: [], total: 0 });
    vi.spyOn(api, "reorderRules").mockResolvedValueOnce({ rules: [] }).mockResolvedValue({ rules: [saved] });
    const write = vi.spyOn(api, "setReorderRule").mockResolvedValue({ product_id: "B" });
    const panel = setup([baseline], [supplier]);
    try {
      panel.toggle();
      await flush();
      const picker = panel.root.querySelector<HTMLSelectElement>('[data-test="reorder-product"]')!;
      const search = panel.root.querySelector<HTMLInputElement>('[data-test="reorder-sku-search"]')!;
      const set = (el: HTMLInputElement | HTMLSelectElement, value: string) => {
        el.value = value;
        el.dispatchEvent(new Event(el instanceof HTMLSelectElement ? "change" : "input"));
      };
      const lookup = async (query: string) => {
        set(search, query);
        search.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter" }));
        await flush();
      };
      expect(Array.from(picker.options, option => option.value)).toEqual(["", "A"]);
      await lookup("101");
      expect(catalog).toHaveBeenCalledWith("company", "101", 1);
      set(picker, "B");
      await flush();
      set(panel.root.querySelectorAll("select")[1], "supplier");
      const fields = Array.from(panel.root.querySelectorAll<HTMLInputElement>('[data-test="reorder-minimum"], [data-test="reorder-target"], [data-test="reorder-lead"]'));
      const submit = () => panel.root.querySelector("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
      for (const values of [["١٠", "١٠", "٥"], ["١٠", "٢٢٫٥", "٥"], ["١٠", "٢٢", "٣٦٦"], ["", "٢٢", "٥"]]) {
        values.forEach((value, i) => set(fields[i], value));
        await flush();
        expect(panel.root.querySelector<HTMLButtonElement>('[data-test="reorder-save"]')?.disabled).toBe(true);
        submit();
        expect(write).not.toHaveBeenCalled();
      }
      ["١٠", "۲۲", "٥"].forEach((value, i) => set(fields[i], value));
      await lookup("missing");
      expect(picker.value).toBe("B");
      expect(fields.map(field => field.value)).toEqual(["١٠", "۲۲", "٥"]);
      submit();
      await flush();
      expect(write).toHaveBeenCalledExactlyOnceWith({
        company_id: "company", product_id: "B", supplier_id: "supplier", minimum: 10, target: 22, lead_days: 5,
      });
      set(picker, "");
      await flush();
      Array.from(panel.root.querySelectorAll("button")).find(button => button.textContent?.trim() === "SKU-101")!.click();
      await flush();
      expect(picker.value).toBe("B");
      expect(fields.map(field => field.value)).toEqual(["10", "22", "5"]);
    } finally {
      panel.app.unmount();
    }
  });

  it("ignores an older coverage reply after the supplier order changes", async () => {
    let resolve!: (value: { rules: ReorderRule[] }) => void;
    const earlier = new Promise<{ rules: ReorderRule[] }>(callback => { resolve = callback; });
    vi.spyOn(api, "reorderRules").mockReturnValueOnce(earlier).mockResolvedValue({ rules: [rule(3)] });
    const panel = setup();
    try {
      panel.toggle();
      await panel.reload();
      expect(panel.coverage()).toContain("Incoming: 3");
      resolve({ rules: [rule(0)] });
      await flush();
      expect(panel.coverage()).toContain("Incoming: 3");
    } finally {
      panel.app.unmount();
    }
  });

  it("preserves edited thresholds but blocks save and removal until current rules can be read", async () => {
    const product: Product = { product_id: "A", sku: "A", name: "Fixture", active: true, unit_code: "pcs" };
    const supplier: Supplier = { supplier_id: "supplier", name: "Fixture", email: "", active: true };
    let rejectRefresh!: (error: ApiError) => void;
    const refresh = new Promise<{ rules: ReorderRule[] }>((_resolve, reject) => { rejectRefresh = reject; });
    vi.spyOn(api, "reorderRules").mockResolvedValueOnce({ rules: [rule(0)] })
      .mockReturnValueOnce(refresh).mockResolvedValue({ rules: [rule(3)] });
    const save = vi.spyOn(api, "setReorderRule").mockResolvedValue({ product_id: "A" });
    const panel = setup([product], [supplier]);
    try {
      panel.toggle();
      await flush();
      [...panel.root.querySelectorAll("button")].find(b => b.textContent?.trim() === "A")!.click();
      await flush();
      const minimum = panel.root.querySelector<HTMLInputElement>('[data-test="reorder-minimum"]')!;
      minimum.value = "9";
      minimum.dispatchEvent(new Event("input"));
      await flush();
      const submit = () => panel.root.querySelector("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
      const remove = () => [...panel.root.querySelectorAll("fieldset button")].find(button => button.textContent?.trim() === "Remove replenishment rule")!;
      await panel.reload();
      expect(panel.root.querySelector("fieldset")?.disabled).toBe(true);
      submit();
      remove().dispatchEvent(new Event("click"));
      rejectRefresh(new ApiError("network", 0, "offline"));
      await flush();
      expect(panel.root.querySelector("fieldset")?.disabled).toBe(true);
      submit();
      remove().dispatchEvent(new Event("click"));
      expect(save).not.toHaveBeenCalled();
      panel.root.querySelector<HTMLButtonElement>('[data-test="replenishment-retry"]')!.click();
      await flush();
      expect(panel.root.querySelector("fieldset")?.disabled).toBe(false);
      expect(minimum.value).toBe("9");
      expect(save).not.toHaveBeenCalled();
      submit();
      await flush();
      expect(save).toHaveBeenCalledExactlyOnceWith({
        company_id: "company", product_id: "A", supplier_id: "supplier", minimum: 9, target: 12, lead_days: 3,
      });
    } finally {
      panel.app.unmount();
    }
  });

  it("clears a removed rule's old settings after a read-only retry of an acknowledged change", async () => {
    const product: Product = { product_id: "A", sku: "A", name: "Fixture", active: true, unit_code: "pcs" };
    const supplier: Supplier = { supplier_id: "supplier", name: "Fixture", email: "", active: true };
    const read = vi.spyOn(api, "reorderRules").mockResolvedValueOnce({ rules: [rule(0)] })
      .mockRejectedValueOnce(new ApiError("network", 0, "offline after removal")).mockResolvedValueOnce({ rules: [] });
    const save = vi.spyOn(api, "setReorderRule").mockResolvedValue({ product_id: "A" });
    const panel = setup([product], [supplier]);
    try {
      panel.toggle();
      await flush();
      const button = (label: string) => [...panel.root.querySelectorAll("button")].find(b => b.textContent?.trim() === label);
      button("A")!.click();
      await flush();
      const values = () => [...panel.root.querySelectorAll<HTMLInputElement>('[data-test="reorder-minimum"], [data-test="reorder-target"], [data-test="reorder-lead"]')].map(input => input.value);
      const supplierSelect = panel.root.querySelectorAll("select")[1];
      expect(values()).toEqual(["8", "12", "3"]);
      expect(supplierSelect.value).toBe("supplier");
      button(t("reorderRemove"))!.click();
      await flush();
      expect(panel.root.querySelector("fieldset")?.disabled).toBe(true);
      expect(panel.root.querySelector('[role="alert"]')?.textContent).toBe(t("reorderRuleSavedRefresh"));
      expect(values()).toEqual(["8", "12", "3"]);

      panel.root.querySelector<HTMLButtonElement>('[data-test="replenishment-retry"]')!.click();
      await flush();
      expect(panel.root.querySelector("fieldset")?.disabled).toBe(false);
      expect(panel.root.querySelector('[role="alert"]')).toBeNull();
      expect(panel.root.querySelector<HTMLSelectElement>('[data-test="reorder-product"]')?.value).toBe("A");
      expect(supplierSelect.value).toBe("");
      expect(values()).toEqual(["0", "1", "0"]);
      expect(button(t("reorderRemove"))).toBeUndefined();
      expect(save).toHaveBeenCalledExactlyOnceWith({ company_id: "company", product_id: "A", supplier_id: null });
      expect(read.mock.calls).toEqual([["company"], ["company"], ["company"]]);
    } finally {
      panel.app.unmount();
    }
  });

  it("hides a stale suggestion on read failure and only reads when retrying", async () => {
    const read = vi.spyOn(api, "reorderRules").mockResolvedValueOnce({ rules: [rule(0)] })
      .mockRejectedValueOnce(new ApiError("network", 0, "offline")).mockResolvedValue({ rules: [rule(3)] });
    const create = vi.spyOn(api, "createReorderDraft");
    const panel = setup();
    try {
      panel.toggle();
      await flush();
      expect(panel.coverage()).toContain("Incoming: 0");
      await panel.reload();
      expect(panel.coverage()).toBeUndefined();
      panel.root.querySelector<HTMLButtonElement>('[data-test="replenishment-retry"]')!.click();
      await flush();
      expect(panel.coverage()).toContain("Incoming: 3");
      expect(read).toHaveBeenCalledTimes(3);
      expect(create).not.toHaveBeenCalled();
    } finally {
      panel.app.unmount();
    }
  });
});
