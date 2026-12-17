import { createApp, nextTick, type App } from "vue";
import { afterEach, expect, it, vi } from "vitest";
import { api, ApiError } from "./api";
import { t } from "./i18n";
import DailyReceipts from "./DailyReceipts.vue";

const day = "2026-12-17";
const total = { method: "card_terminal" as const, currency: "EUR", count: 2, amount: "200.05", exceptions: 0 };
let app: App;
const root = document.createElement("div");
function mount() {
  app = createApp(DailyReceipts, { companyId: "shop" });
  app.mount(root);
}
function set(selector: string, value: string) {
  const input = root.querySelector<HTMLInputElement>(selector)!;
  input.value = value;
  input.dispatchEvent(new Event("input"));
}
async function load() {
  set("[data-test=receipt-day]", day);
  await nextTick();
  root.querySelector("form")!.dispatchEvent(new Event("submit"));
  await nextTick();
  await nextTick();
}
afterEach(() => {
  app.unmount();
  vi.restoreAllMocks();
});

it("compares card and cash separately at cent precision and clears a stale count", async () => {
  vi.spyOn(api, "dailyReceipts").mockResolvedValue({ day, totals: [total, { ...total, method: "cash" }] });
  mount();
  await load();
  expect(api.dailyReceipts).toHaveBeenCalledWith("shop", day);
  set("li input", "200,04");
  await nextTick();
  expect(root.querySelectorAll("output")).toHaveLength(1);
  expect(root.querySelector("output")!.textContent).toContain("−0,01 EUR");
  set("li input", "1e3");
  await nextTick();
  expect(root.querySelector("output")).toBeNull();
  expect(root.querySelector("[role=alert]")?.textContent).toContain(t("invalidReceiptTotal"));
  set("[data-test=receipt-day]", "2026-12-16");
  await nextTick();
  expect(root.querySelector("li")).toBeNull();
});

it("holds inconsistent rows for review and distinguishes no activity from failed reads", async () => {
  vi.spyOn(api, "dailyReceipts").mockResolvedValueOnce({ day, totals: [{ ...total, exceptions: 1 }] })
    .mockResolvedValueOnce({ day, totals: [] }).mockRejectedValueOnce(new ApiError("network", 0, "lost"));
  mount();
  await load();
  expect(root.querySelector("li input")).toBeNull();
  expect(root.querySelector("[role=alert]")!.textContent).toContain(t("receiptException", { count: 1 }));
  await load();
  expect(root.textContent).toContain(t("receiptEmpty"));
  await load();
  expect(root.textContent).not.toContain(t("receiptEmpty"));
  expect(root.querySelector("[role=alert]")!.textContent).toContain(t("errors.network"));
});

it("does not present a late report after the cashier changes date", async () => {
  let done!: (result: { day: string; totals: typeof total[] }) => void;
  vi.spyOn(api, "dailyReceipts").mockReturnValue(new Promise(resolve => { done = resolve; }));
  mount();
  await load();
  set("[data-test=receipt-day]", "2026-12-16");
  done({ day, totals: [total] });
  await nextTick();
  await nextTick();
  expect(root.querySelector("li")).toBeNull();
});
