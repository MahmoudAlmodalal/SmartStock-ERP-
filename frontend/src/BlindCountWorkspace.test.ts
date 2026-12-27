import { createApp, nextTick, type App as VueApp } from "vue";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, type BlindCountScope } from "./api";
import App from "./App.vue";
import BlindCountWorkspace from "./BlindCountWorkspace.vue";

const company = "a0000000-0000-4000-8000-000000000001";
let root: HTMLDivElement;
let app: VueApp | undefined;
async function settle() {
  for (let i = 0; i < 5; ++i) await nextTick();
}
async function mount() {
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() }));
  vi.stubGlobal("scrollTo", vi.fn());
  history.replaceState(null, "", "#/" + company + "/blindCount");
  root = document.createElement("div");
  document.body.append(root);
  app = createApp(App);
  app.mount(root);
}

function setup(enabled: boolean) {
  const context = { user: { login: "counter", name: "Counter" }, companies: [{ company_id: company, name: "Pilot", role: "Warehouse Employee" }] };
  vi.spyOn(api, "context").mockImplementation(async id => id
    ? { ...context, company_id: id, capabilities: ["view_stock"], blind_count_workspace: enabled }
    : context);
  const balances = vi.spyOn(api, "balances").mockResolvedValue({ balances: [], page: 1, page_size: 100, total: 0 });
  const movements = vi.spyOn(api, "movements").mockResolvedValue({ movements: [], page: 1, page_size: 10, total: 0 });
  vi.spyOn(api, "locations").mockResolvedValue({ locations: [
    { location_id: "l1", location_code: "A-01", warehouse_id: "w", warehouse_name: "Warehouse", label: "", active: true },
    { location_id: "l2", location_code: "B-01", warehouse_id: "w", warehouse_name: "Warehouse", label: "", active: true },
  ], total: 2 });
  const catalog = vi.spyOn(api, "catalog").mockResolvedValue({ products: [
    { product_id: "p", sku: "RAM", name: "RAM", unit_code: "pcs", active: true },
    { product_id: "serial", sku: "SERIAL", name: "Tracked", unit_code: "pcs", tracking: "serial", active: true },
  ], total: 2 });
  return { balances, movements, catalog };
}
function choose(test: string, value: string) {
  const field = root.querySelector<HTMLSelectElement>('[data-test="' + test + '"]')!;
  field.value = value;
  field.dispatchEvent(new Event("change"));
}

afterEach(() => {
  app?.unmount();
  app = undefined;
  root?.remove();
  history.replaceState(null, "", "/");
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("blind count deep link", () => {
  it("does not request stock data and ignores the previous scope's late preview", async () => {
    const { balances, movements } = setup(true);
    let complete!: (result: BlindCountScope) => void;
    const preview = vi.spyOn(api, "previewBlindCount").mockImplementationOnce(() => new Promise(resolve => { complete = resolve; }))
      .mockResolvedValueOnce({ location_id: "l2", product_id: "p", warehouse_id: "w", warehouse_name: "Warehouse", location_code: "B-01", location_label: "", sku: "RAM", unit_code: "pcs" });
    await mount();
    await settle();
    expect(root.querySelector('[data-test="nav-blindCount"]')).not.toBeNull();
    expect(root.querySelector('option[value="serial"]')).toBeNull();
    choose("blind-count-shelf", "l1");
    choose("blind-count-product", "p");
    await settle();
    root.querySelector("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    expect(preview).toHaveBeenLastCalledWith({ company_id: company, location_id: "l1", product_id: "p" });
    choose("blind-count-shelf", "l2");
    await settle();
    root.querySelector("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    await settle();
    complete({ location_id: "l1", product_id: "p", warehouse_id: "w", warehouse_name: "Warehouse", location_code: "A-01", location_label: "", sku: "RAM", unit_code: "pcs" });
    await settle();
    expect(root.querySelector('[data-test="blind-count-scope"]')?.textContent).toContain("B-01");
    expect(balances).not.toHaveBeenCalled();
    expect(movements).not.toHaveBeenCalled();
  }, 20000);

  it("restores the standard stock preload only after leaving the blind route for Stock", async () => {
    const { balances, movements } = setup(true);
    await mount();
    await settle();
    expect(balances).not.toHaveBeenCalled();
    history.replaceState(null, "", "#/" + company + "/stock");
    window.dispatchEvent(new Event("hashchange"));
    await settle();
    expect(balances).toHaveBeenCalledOnce();
    expect(movements).toHaveBeenCalledOnce();
  }, 20000);

  it("hides the workspace when disabled without fetching shelf, product or stock data", async () => {
    const { balances, movements, catalog } = setup(false);
    await mount();
    await settle();
    expect(root.querySelector('[data-test="nav-blindCount"]')).toBeNull();
    expect(root.querySelector('[data-test="blind-count-denied"]')).not.toBeNull();
    expect(catalog).not.toHaveBeenCalled();
    expect(balances).not.toHaveBeenCalled();
    expect(movements).not.toHaveBeenCalled();
  });
});


describe("blind count shelf pagination", () => {
  const shelf = { location_id: "l1", location_code: "A-01", warehouse_id: "w", warehouse_name: "Warehouse", label: "", active: true };
  function mountShelfPicker(onSessionChanged?: () => void) {
    root = document.createElement("div");
    app = createApp(BlindCountWorkspace, { companyId: company, login: "counter", onSessionChanged });
    app.mount(root);
  }

  it("recovers the last available shelf page without requesting balances or selecting a shelf implicitly", async () => {
    const { balances, movements } = setup(true);
    const locations = vi.mocked(api.locations)
      .mockResolvedValueOnce({ locations: [shelf], total: 101 })
      .mockResolvedValueOnce({ locations: [], total: 1 })
      .mockResolvedValueOnce({ locations: [shelf], total: 1 });
    mountShelfPicker();
    await settle();
    root.querySelector<HTMLButtonElement>('[data-test="blind-count-next-shelves"]')!.click();
    await settle();
    expect(locations.mock.calls).toEqual([[company, undefined, 1], [company, undefined, 2], [company, undefined, 1]]);
    const chooser = root.querySelector<HTMLSelectElement>('[data-test="blind-count-shelf"]')!;
    expect(chooser.options.length).toBe(2);
    expect(chooser.value).toBe("");
    expect(root.querySelector('[data-test="blind-count-next-shelves"]')).toBeNull();
    expect(balances).not.toHaveBeenCalled();
    expect(movements).not.toHaveBeenCalled();
  });

  it("reports when a page has no active shelves and leaves count preview unavailable", async () => {
    setup(true);
    vi.mocked(api.locations).mockResolvedValue({ locations: [{ ...shelf, active: false }], total: 1 });
    mountShelfPicker();
    await settle();
    expect(root.querySelector('[data-test="blind-count-no-active-shelves"]')).not.toBeNull();
    expect(root.querySelector<HTMLButtonElement>('[data-test="blind-count-preview"]')?.disabled).toBe(true);
  });
  it("notifies the session once if both shelf and SKU reads need sign-in", async () => {
    setup(true);
    const expired = new ApiError("authentication_required", 401, "Sign-in required");
    vi.mocked(api.locations).mockRejectedValue(expired);
    vi.mocked(api.catalog).mockRejectedValue(expired);
    const onSessionChanged = vi.fn();
    mountShelfPicker(onSessionChanged);
    await settle();
    expect(onSessionChanged).toHaveBeenCalledOnce();
    expect(root.querySelector('[data-test="blind-count-scope"]')).toBeNull();
  });

  it("ignores a late sign-in error from a previous shelf preview", async () => {
    setup(true);
    const expired = new ApiError("authentication_required", 401, "Sign-in required");
    let rejectOld!: (error: ApiError) => void;
    let rejectNew!: (error: ApiError) => void;
    vi.spyOn(api, "previewBlindCount")
      .mockImplementationOnce(() => new Promise((_resolve, reject) => { rejectOld = reject; }))
      .mockImplementationOnce(() => new Promise((_resolve, reject) => { rejectNew = reject; }));
    const onSessionChanged = vi.fn();
    mountShelfPicker(onSessionChanged);
    await settle();
    choose("blind-count-shelf", "l1");
    choose("blind-count-product", "p");
    await settle();
    root.querySelector("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    choose("blind-count-shelf", "l2");
    await settle();
    root.querySelector("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    rejectOld(expired);
    await settle();
    expect(onSessionChanged).not.toHaveBeenCalled();
    rejectNew(expired);
    await settle();
    expect(onSessionChanged).toHaveBeenCalledOnce();
    expect(root.querySelector('[data-test="blind-count-scope"]')).toBeNull();
  });

  it("withholds a preview from a different warehouse and reloads the same shelf page without stock data", async () => {
    const { balances, movements } = setup(true);
    const valid = { location_id: "l1", product_id: "p", warehouse_id: "w", warehouse_name: "Warehouse",
      location_code: "A-01", location_label: "", sku: "RAM", unit_code: "pcs" } as const;
    const preview = vi.spyOn(api, "previewBlindCount")
      .mockResolvedValueOnce({ ...valid, warehouse_id: "other-warehouse" })
      .mockResolvedValueOnce(valid);
    mountShelfPicker();
    await settle();
    choose("blind-count-shelf", "l1");
    choose("blind-count-product", "p");
    await settle();
    root.querySelector("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    await settle();
    expect(root.querySelector('[data-test="blind-count-preview-mismatch"]')).not.toBeNull();
    expect(root.querySelector('[data-test="blind-count-scope"]')).toBeNull();
    expect(root.querySelector<HTMLButtonElement>('[data-test="blind-count-preview"]')?.disabled).toBe(true);
    root.querySelector<HTMLButtonElement>('[data-test="blind-count-reload-shelves"]')!.click();
    await settle();
    expect(vi.mocked(api.locations).mock.calls).toEqual([[company, undefined, 1], [company, undefined, 1]]);
    expect(root.querySelector<HTMLSelectElement>('[data-test="blind-count-shelf"]')?.value).toBe("");
    expect(root.querySelector<HTMLSelectElement>('[data-test="blind-count-product"]')?.value).toBe("p");
    choose("blind-count-shelf", "l1");
    await settle();
    root.querySelector("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    await settle();
    expect(preview).toHaveBeenCalledTimes(2);
    expect(root.querySelector('[data-test="blind-count-scope"]')?.textContent).toContain("A-01");
    expect(balances).not.toHaveBeenCalled();
    expect(movements).not.toHaveBeenCalled();
  });

  it("reads a scanned shelf immediately on Enter without previewing a count or selecting a shelf", async () => {
    const { balances, movements } = setup(true);
    const preview = vi.spyOn(api, "previewBlindCount");
    vi.useFakeTimers();
    try {
      mountShelfPicker();
      await settle();
      choose("blind-count-product", "p");
      const field = root.querySelector<HTMLInputElement>('[data-test="blind-count-shelf-search"]')!;
      field.value = "  A-01  ";
      field.dispatchEvent(new Event("input"));
      expect(api.locations).toHaveBeenCalledOnce();
      field.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
      expect(api.locations).toHaveBeenLastCalledWith(company, "A-01", 1);
      await settle();
      await vi.advanceTimersByTimeAsync(350);
      expect(api.locations).toHaveBeenCalledTimes(2);
      expect(root.querySelector<HTMLSelectElement>('[data-test="blind-count-shelf"]')?.value).toBe("");
      expect(root.querySelector<HTMLSelectElement>('[data-test="blind-count-product"]')?.value).toBe("p");
      expect(preview).not.toHaveBeenCalled();
      expect(balances).not.toHaveBeenCalled();
      expect(movements).not.toHaveBeenCalled();
    } finally { vi.useRealTimers(); }
  });

});
