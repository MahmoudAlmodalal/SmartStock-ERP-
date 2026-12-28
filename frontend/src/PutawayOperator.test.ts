import { createApp, h, nextTick, type App } from "vue";
import { afterEach, expect, it, vi } from "vitest";
import { applyLocale } from "./i18n";
import PutawayOperator from "./PutawayOperator.vue";

const scope = { companyId: "a", warehouseId: "one", actor: "user", locationId: "shelf", code: "A1" };
const line = { product_id: "p", sku: "SSD", receipt_detail: "item", accepted: 4 };
let app: App;
const host = document.createElement("div");
function mount() {
  document.body.append(host);
  app = createApp({ render: () => h(PutawayOperator, scope) });
  app.mount(host);
}
function button(text: string) {
  return Array.from(host.querySelectorAll("button")).find(b => b.textContent?.includes(text))!;
}
afterEach(() => { app.unmount(); host.remove(); sessionStorage.clear(); vi.unstubAllGlobals(); });
it("recovers an interrupted move from its receipt and original reference, without a second POST", async () => {
  applyLocale("en");
  let submitted = {};
  const fetch = vi.fn(async (url: string, init: RequestInit) => {
    const success = (message: object) => ({ ok: true, status: 200, json: async () => ({ message }) });
    if (url.includes("putaway_sources")) return success({ receipt: "PR-1", lines: [line] });
    if (url.includes("preview_putaway")) return success({ receipt: "PR-1", ...line, location_id: "shelf", remaining: 4 });
    if (url.includes("confirm_putaway")) {
      submitted = JSON.parse(String(init.body));
      throw new Error("connection lost");
    }
    if (url.includes("putaway_result")) return success({ ...submitted, stock_entry: "MOVE-1" });
    throw new Error(url);
  });
  vi.stubGlobal("fetch", fetch);
  mount();
  const input = host.querySelector("input")!;
  input.value = "PR-1";
  input.dispatchEvent(new Event("input"));
  await nextTick();
  button("Look up").click();
  await vi.waitFor(() => expect(button("SSD")).toBeDefined());
  button("SSD").click();
  await vi.waitFor(() => expect(button("Confirm")).toBeDefined());
  button("Confirm").click();
  await vi.waitFor(() => expect(button("Check")).toBeDefined());
  app.unmount();
  mount();
  button("Check").click();
  await vi.waitFor(() => expect(host.textContent).toContain("MOVE-1"));
  expect(fetch.mock.calls.filter(([, init]) => init.method === "POST")).toHaveLength(1);
});

it("sends scanned serials with the exact receipt child and selected supplier lot", async () => {
  applyLocale("en");
  const tracked = { ...line, batch: true, serials: true };
  let submitted: Record<string, unknown> = {};
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
    const success = (message: object) => ({ ok: true, status: 200, json: async () => ({ message }) });
    if (url.includes("putaway_sources")) return success({ receipt: "PR-1", lines: [tracked] });
    if (url.includes("preview_putaway")) return success({ receipt: "PR-1", ...tracked, location_id: "shelf", remaining: 4 });
    submitted = JSON.parse(String(init.body));
    return success({ ...submitted, stock_entry: "MOVE-2" });
  }));
  mount();
  function fill(selector: string, text: string) {
    const input = host.querySelector<HTMLInputElement>(selector)!;
    input.value = text;
    input.dispatchEvent(new Event("input"));
  }
  fill("input", "PR-1");
  await nextTick();
  button("Look up").click();
  await vi.waitFor(() => expect(button("SSD")).toBeDefined());
  button("SSD").click();
  await vi.waitFor(() => expect(button("Confirm")).toBeDefined());
  fill("input[type=number]", "2");
  fill("input[maxlength='80']", "LOT-1");
  fill("textarea", "SN-2\nSN-1\n");
  await nextTick();
  button("Confirm").click();
  await vi.waitFor(() => expect(host.textContent).toContain("MOVE-2"));
  expect(submitted).toEqual({
    company_id: "a", warehouse_id: "one", location_id: "shelf", receipt: "PR-1", receipt_detail: "item",
    product_id: "p", operation_ref: expect.any(String), quantity: 2, serial_numbers: ["SN-1", "SN-2"], batch_number: "LOT-1",
  });
});
