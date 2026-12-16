import { createApp, nextTick, type App } from "vue";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "./api";
import { t } from "./i18n";
import Dashboard from "./Dashboard.vue";

type Waiting = Awaited<ReturnType<typeof api.orders>>;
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
  total: 1, orders: [{ order_id: reference, external_order_id: reference, marketplace: "DE" } as Waiting["orders"][number]],
});

describe("waiting order preview", () => {
  afterEach(() => { app?.unmount(); app = undefined; vi.restoreAllMocks(); });

  it("retries the waiting list alone without closing the panel", async () => {
    const again = pending();
    const orders = vi.spyOn(api, "orders").mockRejectedValueOnce(new Error("Interrupted")).mockReturnValueOnce(again.promise);
    const summary = vi.spyOn(api, "operationsSummary").mockResolvedValue({
      business_date: "2027-01-01", period_start: "2027-01-01", period_end: "2027-01-01",
      sales: [], purchases: [], orders_waiting: 1, supplier_orders_waiting: 0,
      stock: { on_hand: "0", reserved: "0", unavailable: "0", value: null, currency: "" },
    });
    const stock = vi.spyOn(api, "shelfContents").mockRejectedValue(new Error("Not relevant to this preview"));
    vi.spyOn(api, "preference").mockResolvedValue({ revision: 0, value: {} });
    const root = document.createElement("div");
    app = createApp(Dashboard, { companyId: "company-a", role: "Owner", views: ["orders", "reports"],
      selected: "overview", movements: [], stockFailed: false, saving: false, saveFailed: false });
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
    expect(panel.querySelector('[role="alert"]')).toBeNull();
    expect(orders.mock.calls).toEqual(Array.from({ length: 2 }, () => ["company-a", 1, "", "", "", "waiting", 5]));
    expect(summary).toHaveBeenCalledTimes(1);
    expect(stock).toHaveBeenCalledTimes(1);
  });

  it.each(["failure", "success"])("ignores a late %s from a closed waiting-order preview", async outcome => {
    const old = pending(), current = pending();
    const orders = vi.spyOn(api, "orders").mockReturnValueOnce(old.promise).mockReturnValueOnce(current.promise);
    vi.spyOn(api, "operationsSummary").mockResolvedValue({
      business_date: "2027-01-01", period_start: "2027-01-01", period_end: "2027-01-01",
      sales: [], purchases: [], orders_waiting: 1, supplier_orders_waiting: 0,
      stock: { on_hand: "0", reserved: "0", unavailable: "0", value: null, currency: "" },
    });
    vi.spyOn(api, "shelfContents").mockRejectedValue(new Error("Not relevant to this preview"));
    vi.spyOn(api, "preference").mockResolvedValue({ revision: 0, value: {} });
    const root = document.createElement("div");
    app = createApp(Dashboard, { companyId: "company-a", role: "Owner", views: ["orders", "reports"],
      selected: "overview", movements: [], stockFailed: false, saving: false, saveFailed: false });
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
    expect(orders.mock.calls).toEqual(Array.from({ length: 2 }, () => ["company-a", 1, "", "", "", "waiting", 5]));
  });
});
