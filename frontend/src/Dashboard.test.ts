import { createApp, h, nextTick, ref, type App } from "vue";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, type Movement } from "./api";
import { locale, movementQuantityFormat, t } from "./i18n";
import Dashboard from "./Dashboard.vue";

type Waiting = Awaited<ReturnType<typeof api.waitingOrderPreview>>;
let app: App | undefined;
async function flush() {
  for (let i = 0; i < 6; ++i) await Promise.resolve();
  await nextTick();
}
function pending() {
  let resolve!: (value: Waiting) => void;
  let reject!: (failure: Error) => void;
  const promise = new Promise<Waiting>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}
const rows = (reference: string): Waiting => ({
  total: 1, orders: [{ order_id: reference, external_order_id: reference, seller_account: "fixture", marketplace: "DE", status: "picked" }],
});

describe("dashboard recent stock movements", () => {
  afterEach(() => { app?.unmount(); app = undefined; vi.restoreAllMocks(); });

  it.each([
    ["2026-12-20T00:30:00+02:00", "2026-12-19T23:59:00+02:00", "2026-12-20 00:30 +02:00"],
    ["2026-12-19T23:30:00+01:00", "2026-12-19T22:59:00+01:00", "2026-12-19 23:30 +01:00"],
  ])("keeps the underlying UTC order when displaying site time %s", async (laterSite, earlierSite, siteLabel) => {
    vi.spyOn(api, "shelfContents").mockRejectedValue(new Error("Not needed for these two movement rows"));
    vi.spyOn(api, "preference").mockResolvedValue({ revision: 0, value: {} });
    const latest = "2026-12-19T22:30:00Z";
    const prior = "2026-12-19T21:59:00Z";
    const entry = (id: string, utc: string, local: string): Movement => ({
      movement_id: id, posted_at: utc, posted_at_site: local, type: "receipt", operation_ref: null,
      actor: "", product_id: "fixture-product", sku: id, warehouse_id: "fixture-warehouse", warehouse_name: "Fixture",
      location_id: "fixture-shelf", location_code: "A-01", unit: "Nos", quantity: "1",
    });
    const host = document.createElement("div");
    app = createApp(Dashboard, { companyId: "company-a", role: "Owner", views: ["stock"], selected: "inventory",
      movements: [entry("later", latest, laterSite), entry("earlier", prior, earlierSite)],
      movementFailed: false, saving: false, saveFailed: false });
    const previous = locale.value;
    try {
      locale.value = "ar";
      app.mount(host);
      await flush();
      const times = () => [...host.querySelectorAll('[data-test="dashboard-movement"] time')];
      expect(times().map(time => time.getAttribute("datetime"))).toEqual([latest, prior]);
      expect(times()[0].textContent).toBe(siteLabel);
      for (const language of ["en", "de"] as const) {
        locale.value = language;
        await flush();
        expect(times().map(time => time.getAttribute("datetime"))).toEqual([latest, prior]);
        expect(times()[0].textContent).toBe(siteLabel);
      }
    } finally {
      locale.value = previous;
    }
  });

  it("shows exact movement quantity, item and shelf with no stale rows while a refresh has failed", async () => {
    vi.spyOn(api, "shelfContents").mockRejectedValue(new Error("Not relevant to movement rows"));
    vi.spyOn(api, "preference").mockResolvedValue({ revision: 0, value: {} });
    const movements = ref<Movement[]>(Array.from({ length: 6 }, (_, i) => ({
      movement_id: String(i), posted_at: "2026-12-31T22:30:00Z",
      posted_at_site: i === 0 ? "2027-01-01T00:30:00+02:00" : undefined, type: "receipt", operation_ref: null,
      actor: "Fixture operator", product_id: "private-product-id", sku: "RAM-" + i,
      warehouse_id: "private-warehouse-id", warehouse_name: i === 0 ? "North Receiving" : "South Receiving",
      location_id: "private-location-id", location_code: "A-01", unit: "kg", quantity: i === 0 ? "0.000125" : "-2",
    })));
    const failed = ref(false);
    const reading = ref(false);
    const offline = ref(false);
    const canOpenWarehouse = ref(false);
    const retry = vi.fn();
    const root = document.createElement("div");
    app = createApp({ render: () => h(Dashboard, { companyId: "company-a", role: "Owner",
      views: canOpenWarehouse.value ? ["stock", "warehouse"] : ["stock"],
      selected: "inventory", movements: movements.value, movementBusy: reading.value, movementFailed: failed.value,
      movementRefreshDisabled: offline.value, saving: false, saveFailed: false, onRetry: retry }) });
    app.mount(root);
    await flush();
    const section = root.querySelector('[data-test="dashboard-movements"]')!;
    const cards = () => [...section.querySelectorAll('[data-test="dashboard-movement"]')];
    expect(section.querySelector("h3")?.textContent).toBe(t("recentStockMovements"));
    expect(cards()).toHaveLength(5);
    expect(cards()[0].textContent).toContain("RAM-0");
    expect(cards()[0].textContent).toContain("North Receiving · A-01");
    expect(cards()[0].querySelector("time")?.textContent).toBe("2027-01-01 00:30 +02:00");
    expect(cards()[0].querySelector("time")?.getAttribute("datetime")).toBe("2026-12-31T22:30:00Z");
    expect(cards()[1].querySelector("time")?.textContent).toMatch(/ UTC$/);
    expect(cards()[0].textContent).toContain(movementQuantityFormat.value.format(0.000125) + " kg");
    expect(cards()[1].textContent).toContain("South Receiving · A-01");
    expect(cards()[1].textContent).toContain(movementQuantityFormat.value.format(-2) + " kg");
    expect(section.textContent).not.toContain("RAM-5");
    expect(section.textContent).not.toContain("private-");
    expect(section.querySelectorAll('[data-test="dashboard-movement-shelf"]')).toHaveLength(0);
    canOpenWarehouse.value = true;
    movements.value[0].warehouse_id = "north-fixture";
    movements.value[0].location_id = "north-a01";
    movements.value[1].warehouse_id = "south-fixture";
    movements.value[1].location_id = "south-a01";
    movements.value[2].location_id = "";
    await flush();
    const link = (index: number) => cards()[index].querySelector('[data-test="dashboard-movement-shelf"]');
    expect(link(0)?.getAttribute("href")).toBe("#/company-a/warehouse?warehouse=north-fixture&shelf=north-a01");
    expect(link(1)?.getAttribute("href")).toBe("#/company-a/warehouse?warehouse=south-fixture&shelf=south-a01");
    expect(link(2)).toBeNull();
    expect(link(0)?.getAttribute("aria-label")).toBe(t("openMovementShelf", { warehouse: "North Receiving", shelf: "A-01" }));
    const movementButton = section.querySelector("button")!;
    failed.value = true;
    await flush();
    expect(cards()).toHaveLength(0);
    expect(section.querySelector('[role="alert"]')?.textContent).toBe(t("loadFailed"));
    expect(section.querySelector('[data-test="dashboard-movement-retry"]')).toBe(movementButton);
    movementButton.click();
    expect(retry).toHaveBeenCalledTimes(1);
    reading.value = true;
    await flush();
    expect(section.querySelector('[role="status"]')?.textContent).toBe(t("loading"));
    expect(section.textContent).not.toContain(t("noStockMovements"));
    expect(section.querySelector('[data-test="dashboard-movement-retry"]')).toBeNull();
    expect(movementButton.getAttribute("aria-disabled")).toBe("true");
    movementButton.click();
    expect(retry).toHaveBeenCalledTimes(1);
    expect(cards()).toHaveLength(0);
    movements.value = [movements.value[1]];
    failed.value = reading.value = false;
    await flush();
    expect(cards()).toHaveLength(1);
    expect(cards()[0].textContent).toContain("RAM-1");
    const refresh = section.querySelector<HTMLButtonElement>('[data-test="dashboard-movement-refresh"]')!;
    expect(refresh).toBe(movementButton);
    expect(refresh.hasAttribute("aria-disabled")).toBe(false);
    expect(refresh.disabled).toBe(false);
    refresh.click();
    expect(retry).toHaveBeenCalledTimes(2);
    offline.value = true;
    await flush();
    expect(refresh.disabled).toBe(true);
    refresh.click();
    expect(retry).toHaveBeenCalledTimes(2);
  });
});

describe("waiting order preview", () => {
  afterEach(() => { app?.unmount(); app = undefined; vi.restoreAllMocks(); });

  it.each([
    { company_id: "company-b" },
    { stage: null },
    { page: 2 },
    { rowStatus: "dispatched" },
  ])("refuses a waiting preview outside its verified scope (%j)", async mismatch => {
    const row = { order_id: "fixture-order", external_order_id: "VERIFIED-WAITING", status: "picked" };
    const valid = { company_id: "company-a", stage: "waiting", page: 1, page_size: 5, total: 1, orders: [row] };
    const bad = { ...valid, ...mismatch, orders: [{ ...row, external_order_id: "WRONG-WAITING",
      status: "rowStatus" in mismatch ? mismatch.rowStatus : row.status }] };
    const response = (message: unknown) => ({ ok: true, status: 200, json: async () => ({ message }) });
    const read = vi.fn().mockResolvedValueOnce(response(bad)).mockResolvedValueOnce(response(valid));
    vi.stubGlobal("fetch", read);
    vi.spyOn(api, "operationsSummary").mockResolvedValue({
      company_id: "company-a", business_date: "2027-01-01", period_start: "2027-01-01", period_end: "2027-01-01",
      sales: [], purchases: [], orders_waiting: 1, supplier_orders_waiting: 0,
      stock: { on_hand: "0", reserved: "0", unavailable: "0", value: null, currency: "" },
    });
    vi.spyOn(api, "shelfContents").mockRejectedValue(new Error("Not relevant to this preview"));
    vi.spyOn(api, "preference").mockResolvedValue({ revision: 0, value: {} });
    try {
      const root = document.createElement("div");
      app = createApp(Dashboard, { companyId: "company-a", role: "Owner", views: ["orders", "reports"],
        selected: "overview", movements: [], movementFailed: false, saving: false, saveFailed: false });
      app.mount(root);
      await flush();
      [...root.querySelectorAll("button")].find(button => button.textContent?.trim() === t("reportOpenOrders"))!.click();
      await flush();
      const panel = root.querySelector('[data-test="metric-preview"]')!;
      expect(panel.textContent).not.toContain("WRONG-WAITING");
      expect(panel.querySelector("a.dash-row")).toBeNull();
      panel.querySelector<HTMLButtonElement>('[data-test="waiting-preview-retry"]')!.click();
      await flush();
      expect(panel.textContent).toContain("VERIFIED-WAITING");
      expect(read).toHaveBeenCalledTimes(2);
      for (const [url, options] of read.mock.calls) {
        const query = new URL(url, "https://fixture.invalid").searchParams;
        expect(Object.fromEntries(query)).toEqual({ company_id: "company-a", page: "1", page_size: "5", stage: "waiting" });
        expect(options).toMatchObject({ method: "GET", cache: "no-store", body: undefined });
      }
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("retries the waiting list alone without closing the panel", async () => {
    const again = pending();
    const orders = vi.spyOn(api, "waitingOrderPreview").mockRejectedValueOnce(new Error("Interrupted")).mockReturnValueOnce(again.promise);
    const summary = vi.spyOn(api, "operationsSummary").mockResolvedValue({
      company_id: "company-a", business_date: "2027-01-01", period_start: "2027-01-01", period_end: "2027-01-01",
      sales: [], purchases: [], orders_waiting: 1, supplier_orders_waiting: 0,
      stock: { on_hand: "0", reserved: "0", unavailable: "0", value: null, currency: "" },
    });
    const stock = vi.spyOn(api, "shelfContents").mockRejectedValue(new Error("Not relevant to this preview"));
    vi.spyOn(api, "preference").mockResolvedValue({ revision: 0, value: {} });
    const root = document.createElement("div");
    app = createApp(Dashboard, { companyId: "company-a", role: "Owner", views: ["orders", "reports"],
      selected: "overview", movements: [], movementFailed: false, saving: false, saveFailed: false });
    app.mount(root);
    await flush();
    [...root.querySelectorAll("button")].find(button => button.textContent?.trim() === t("reportOpenOrders"))!.click();
    await flush();
    const panel = root.querySelector('[data-test="metric-preview"]')!;
    expect(panel.querySelector('[role="alert"]')?.textContent).toBe(t("loadFailed"));
    panel.querySelector<HTMLButtonElement>('[data-test="waiting-preview-retry"]')!.click();
    await flush();
    expect(panel.querySelector('[role="status"]')?.textContent).toBe(t("loading"));
    expect(panel.querySelector('[data-test="waiting-preview-retry"]')).toBeNull();
    again.resolve(rows("RECOVERED-ORDER"));
    await flush();
    expect(panel.textContent).toContain("RECOVERED-ORDER");
    expect(panel.querySelector("a.dash-row")?.getAttribute("href")).toBe("#/company-a/orders?record=RECOVERED-ORDER");
    expect(panel.querySelector('[role="alert"]')).toBeNull();
    expect(orders.mock.calls).toEqual(Array.from({ length: 2 }, () => ["company-a"]));
    expect(summary).toHaveBeenCalledTimes(1);
    expect(stock).toHaveBeenCalledTimes(1);
  });

  it.each(["failure", "success"])("ignores a late %s from a closed waiting-order preview", async outcome => {
    const old = pending(), current = pending();
    const orders = vi.spyOn(api, "waitingOrderPreview").mockReturnValueOnce(old.promise).mockReturnValueOnce(current.promise);
    vi.spyOn(api, "operationsSummary").mockResolvedValue({
      company_id: "company-a", business_date: "2027-01-01", period_start: "2027-01-01", period_end: "2027-01-01",
      sales: [], purchases: [], orders_waiting: 1, supplier_orders_waiting: 0,
      stock: { on_hand: "0", reserved: "0", unavailable: "0", value: null, currency: "" },
    });
    vi.spyOn(api, "shelfContents").mockRejectedValue(new Error("Not relevant to this preview"));
    vi.spyOn(api, "preference").mockResolvedValue({ revision: 0, value: {} });
    const root = document.createElement("div");
    app = createApp(Dashboard, { companyId: "company-a", role: "Owner", views: ["orders", "reports"],
      selected: "overview", movements: [], movementFailed: false, saving: false, saveFailed: false });
    app.mount(root);
    await flush();
    const metric = [...root.querySelectorAll("button")].find(button => button.textContent?.trim() === t("reportOpenOrders"))!;
    const preview = () => root.querySelector('[data-test="metric-preview"]');
    metric.click();
    await flush();
    metric.click();
    await flush();
    expect(preview()).toBeNull();
    metric.click();
    await flush();
    current.resolve(rows("CURRENT-ORDER"));
    await flush();
    expect(preview()?.textContent).toContain("CURRENT-ORDER");
    if (outcome === "failure") old.reject(new Error("Earlier read interrupted"));
    else old.resolve(rows("OLD-ORDER"));
    await flush();
    expect(preview()?.textContent).toContain("CURRENT-ORDER");
    expect(preview()?.textContent).not.toContain("OLD-ORDER");
    expect(preview()?.querySelector('[role="alert"]')).toBeNull();
    expect(orders.mock.calls).toEqual(Array.from({ length: 2 }, () => ["company-a"]));
  });
});

describe("dashboard layout recovery", () => {
  afterEach(() => { app?.unmount(); app = undefined; vi.restoreAllMocks(); });

  it("recovers saved layout without refreshing dashboard figures or saving default settings", async () => {
    const summary = vi.spyOn(api, "operationsSummary").mockResolvedValue({
      company_id: "company-a", business_date: "2027-01-01", period_start: "2027-01-01", period_end: "2027-01-01",
      sales: [], purchases: [], orders_waiting: 1, supplier_orders_waiting: 0,
      stock: { on_hand: "0", reserved: "0", unavailable: "0", value: null, currency: "" },
    });
    const stock = vi.spyOn(api, "shelfContents").mockRejectedValue(new Error("Not relevant to this layout"));
    const preferences = vi.spyOn(api, "preference").mockRejectedValueOnce(new Error("Temporary read failure"))
      .mockResolvedValue({ revision: 2, value: { hidden: ["reportOpenPurchases"] } });
    const write = vi.spyOn(api, "savePreference");
    const root = document.createElement("div");
    app = createApp(Dashboard, { companyId: "company-a", role: "Owner", views: ["orders", "reports"],
      selected: "overview", movements: [], movementFailed: false, saving: false, saveFailed: false });
    app.mount(root);
    await flush();
    expect(root.querySelector("details")).toBeNull();
    expect(root.querySelector(".metrics")?.textContent).toContain(t("reportOpenOrders"));
    expect(root.querySelector(".metrics")?.textContent).toContain(t("reportOpenPurchases"));
    root.querySelector<HTMLButtonElement>('[data-test="dashboard-layout-retry"]')!.click();
    await flush();
    expect(root.querySelector("details")).not.toBeNull();
    expect(root.querySelector('[data-test="dashboard-layout-retry"]')).toBeNull();
    expect(root.querySelector(".metrics")?.textContent).not.toContain(t("reportOpenPurchases"));
    expect(preferences.mock.calls).toEqual([
      ["company-a", "personal-overview"], ["company-a", "template-overview"],
      ["company-a", "personal-overview"], ["company-a", "template-overview"],
    ]);
    expect(summary).toHaveBeenCalledTimes(1);
    expect(stock).toHaveBeenCalledTimes(1);
    expect(write).not.toHaveBeenCalled();
  });
});
