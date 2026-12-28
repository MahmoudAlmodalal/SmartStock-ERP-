import { createApp, nextTick } from "vue";
import { afterEach, expect, it, vi } from "vitest";
import Reports from "./Reports.vue";
import { api } from "./api";
import { locale } from "./i18n";

async function mount(granted: boolean) {
  vi.spyOn(api, "operationsSummary").mockResolvedValue({
    company_id: "a", business_date: "2026-12-28", period_start: "2026-12-01", period_end: "2026-12-28",
    sales: [], purchases: [], orders_waiting: 0, supplier_orders_waiting: 0,
    stock: { on_hand: "3", reserved: "0", unavailable: "0", value: null, currency: "" },
  });
  vi.spyOn(api, "operationsAudit").mockResolvedValue({ company_id: "a", rows: [], total: 0, page: 1, page_size: 20 });
  vi.spyOn(api, "backlog").mockResolvedValue([]);
  const root = document.createElement("div");
  const app = createApp(Reports, { companyId: "a", canExportStock: granted });
  app.mount(root);
  await nextTick();
  await nextTick();
  return { root, app };
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("hides stock document exports until granted", async () => {
  const { root, app } = await mount(false);
  expect(root.querySelector("[data-test=stock-xlsx]")).toBeNull();
  app.unmount();
});

it.each(["a", "b"])("validates the response company before saving a workbook (%s)", async company_id => {
  const { root, app } = await mount(true);
  const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
  vi.stubGlobal("URL", class extends URL { static createObjectURL = () => "blob:stock"; static revokeObjectURL = vi.fn(); });
  const message = { company_id, format: "xlsx", locale: locale.value, filename: "stock-report.xlsx", file_base64: btoa("PK\x03\x04") };
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({ message }), { headers: {"Content-Type":"application/json"} })));
  root.querySelector<HTMLButtonElement>("[data-test=stock-xlsx]")!.click();
  await nextTick();
  expect(fetch).toHaveBeenCalledTimes(1);
  await vi.waitFor(() => expect(root.querySelector<HTMLButtonElement>("[data-test=stock-xlsx]")!.disabled).toBe(false));
  expect(click).toHaveBeenCalledTimes(company_id === "a" ? 1 : 0);
  app.unmount();
});
