import { createApp, nextTick, type App } from "vue";
import { afterEach, expect, it, vi } from "vitest";
import { api, ApiError } from "./api";
import { locale, t } from "./i18n";
import CustomerPortal from "./CustomerPortal.vue";

const account = { account_id: "one", company: "Shop", customer: "Customer" };
const empty = { orders: [], page: 1, has_more: false };
const repairs = { repairs: [], page: 1, has_more: false };
const root = document.createElement("div");
let app: App;
async function settle() {
  for (let i = 0; i < 10; i++) await nextTick();
}
function mount() {
  app = createApp(CustomerPortal);
  app.mount(root);
}
afterEach(() => {
  app.unmount();
  vi.restoreAllMocks();
  locale.value = "de";
});

it.each(["de", "ar", "en"] as const)("reports loading, empty and filtered orders in %s", async language => {
  locale.value = language;
  vi.spyOn(api, "portalAccounts").mockResolvedValue({ accounts: [account] });
  vi.spyOn(api, "portalOrders").mockResolvedValue(empty);
  vi.spyOn(api, "portalRepairs").mockResolvedValue(repairs);
  mount();
  await nextTick();
  expect(root.querySelector("[role=status]")?.textContent).toBe(t("loading"));
  await settle();
  expect(root.textContent).toContain(t("portalOrdersEmpty"));
  expect(root.textContent).not.toContain(t("ordersEmpty"));
  const input = root.querySelector("input")!;
  input.value = "missing";
  input.dispatchEvent(new Event("input"));
  root.querySelector("form")!.dispatchEvent(new Event("submit"));
  await settle();
  expect(root.textContent).toContain(t("portalOrdersNoMatch"));
  expect(api.portalOrders).toHaveBeenLastCalledWith("one", 1, "missing");
});

it("keeps a failed account's late response out of the next account", async () => {
  vi.spyOn(api, "portalAccounts").mockResolvedValue({ accounts: [account, { ...account, account_id: "two" }] });
  let resolve!: (value: typeof empty) => void;
  const pending = new Promise<typeof empty>(done => { resolve = done; });
  vi.spyOn(api, "portalOrders").mockReturnValueOnce(pending).mockResolvedValue({ ...empty, has_more: true });
  vi.spyOn(api, "portalRepairs").mockRejectedValueOnce(new ApiError("network", 0, "offline")).mockResolvedValue(repairs);
  mount();
  await settle();
  expect(root.querySelector("[role=alert] button")).toBeTruthy();
  const select = root.querySelector<HTMLSelectElement>("label select")!;
  select.value = "two";
  select.dispatchEvent(new Event("change"));
  await settle();
  expect(api.portalOrders).toHaveBeenLastCalledWith("two", 1, "");
  resolve(empty);
  await settle();
  expect(root.textContent).toContain(t("reportNext"));
});
