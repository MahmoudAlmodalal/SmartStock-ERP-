import { createApp, nextTick, type App } from "vue";
import { afterEach, describe, expect, it, vi } from "vitest";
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
  expect(root.querySelector('[data-test="portal-records-retry"]')).toBeTruthy();
  const select = root.querySelector<HTMLSelectElement>("label select")!;
  select.value = "two";
  select.dispatchEvent(new Event("change"));
  await settle();
  expect(api.portalOrders).toHaveBeenLastCalledWith("two", 1, "");
  resolve(empty);
  await settle();
  expect(root.textContent).toContain(t("reportNext"));
});

describe("customer portal record reads", () => {
  const account = "synthetic-account";
  const orders = { orders: [], page: 1, has_more: false };
  const repairs = { repairs: [], page: 1, has_more: false };
  let app: App | undefined;
  let host: HTMLDivElement;
  const flush = async () => { for (let i = 0; i < 10; i++) await nextTick(); };
  const field = () => host.querySelector<HTMLInputElement>('input[type="search"]')!;
  const retry = () => host.querySelector<HTMLButtonElement>('[data-test="portal-records-retry"]');
  function enter(value: string) {
    field().value = value;
    field().dispatchEvent(new Event("input"));
  }
  function mount() {
    vi.spyOn(api, "portalAccounts").mockResolvedValue({ accounts: [{ account_id: account, company: "Fixture", customer: "Synthetic buyer" }] });
    host = document.createElement("div");
    document.body.append(host);
    app = createApp(CustomerPortal);
    app.mount(host);
  }
  afterEach(() => { app?.unmount(); host?.remove(); vi.restoreAllMocks(); });

  it("offers an exact read-only retry after one panel fails without using its late companion response", async () => {
    let release!: (value: typeof repairs) => void;
    const onePart = new Promise<typeof repairs>(resolve => { release = resolve; });
    const readOrders = vi.spyOn(api, "portalOrders").mockResolvedValueOnce(orders)
      .mockRejectedValueOnce(new ApiError("server", 503, "Fixture network interruption"))
      .mockResolvedValueOnce(orders);
    const readRepairs = vi.spyOn(api, "portalRepairs").mockResolvedValueOnce(repairs)
      .mockReturnValueOnce(onePart).mockResolvedValueOnce(repairs);
    const write = vi.spyOn(api, "requestPortalReturn");
    mount();
    await flush();
    enter("PO-123");
    field().form!.dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();
    expect(host.querySelector('[data-test="portal-records-error"] [role="alert"]')?.textContent).toBe(t("portalRecordsReadFailed"));
    expect(host.querySelector("#ordersTitle")).toBeNull();
    enter("different search");
    await flush();
    expect(retry()).toBeNull();
    enter("PO-123");
    await flush();
    retry()!.click();
    await flush();
    release(repairs);
    await flush();
    expect(host.querySelector("#ordersTitle")).not.toBeNull();
    expect(readOrders.mock.calls).toEqual([[account, 1, ""], [account, 1, "PO-123"], [account, 1, "PO-123"]]);
    expect(readRepairs.mock.calls).toEqual(readOrders.mock.calls);
    expect(retry()).toBeNull();
    expect(write).not.toHaveBeenCalled();
  });

  it("keeps Previous when a later repair page is empty and uses customer-facing empty states", async () => {
    const readOrders = vi.spyOn(api, "portalOrders").mockResolvedValue(orders);
    const first = { ...repairs, has_more: true, repairs: [{
      repair_id: "fixture-repair", reference: "MNT-0001", display_code: "MNT-0001", device: "Fixture laptop", serial_number: "FIXTURE-REPAIR",
      status: "ready" as const, invoice: null,
    }] };
    const readRepairs = vi.spyOn(api, "portalRepairs").mockResolvedValueOnce(first)
      .mockResolvedValueOnce({ ...repairs, page: 2 }).mockResolvedValueOnce(first);
    const write = vi.spyOn(api, "requestPortalReturn");
    mount();
    await flush();
    const button = (key: string) => [...host.querySelectorAll<HTMLButtonElement>("button")]
      .find(candidate => candidate.textContent?.trim() === t(key));
    expect(host.textContent).toContain("Fixture laptop");
    button("reportNext")!.click();
    await flush();
    expect(host.textContent).not.toContain("Fixture laptop");
    expect(button("reportPrevious")).toBeDefined();
    expect(host.textContent).toContain(t("portalRepairPageEmpty"));
    expect(host.textContent).toContain(t("portalOrdersEmpty"));
    expect(host.textContent).not.toContain(t("ordersEmpty"));
    button("reportPrevious")!.click();
    await flush();
    expect(host.textContent).toContain("Fixture laptop");
    expect(readRepairs.mock.calls).toEqual([[account, 1, ""], [account, 2, ""], [account, 1, ""]]);
    expect(readOrders).toHaveBeenCalledExactlyOnceWith(account, 1, "");
    expect(write).not.toHaveBeenCalled();
  });

  it("does not offer a transient retry after a permission refusal", async () => {
    vi.spyOn(api, "portalOrders").mockRejectedValueOnce(new ApiError("permission_denied", 403, "Synthetic refusal"));
    vi.spyOn(api, "portalRepairs").mockResolvedValueOnce(repairs);
    mount();
    await flush();
    expect(host.querySelector('[role="alert"]')?.textContent).toBe(t("errors.permission_denied"));
    expect(host.querySelector("#ordersTitle")).toBeNull();
    expect(retry()).toBeNull();
  });
});

it("removes stale customer records and rechecks grants after a denied invoice download", async () => {
  const grants = vi.spyOn(api, "portalAccounts").mockResolvedValueOnce({ accounts: [account] })
    .mockResolvedValueOnce({ accounts: [] });
  vi.spyOn(api, "portalOrders").mockResolvedValue({ ...empty, orders: [{
    order_id: "order-1", reference: "ORD-1", status: "dispatched", lines: [], return_requests: [],
    shipments: [{ shipment_id: null, delivery_note: "DN-1", invoice: "INV-1", status: "dispatched" }],
  }] });
  vi.spyOn(api, "portalRepairs").mockResolvedValue(repairs);
  vi.spyOn(api, "portalDocument").mockRejectedValue(new ApiError("portal_not_found", 404, "Access removed"));
  mount();
  await settle();
  const button = (name: string) => [...root.querySelectorAll("button")].find(b => b.textContent?.trim() === t(name))!;
  button("portalDownloadInvoice").click();
  await settle();
  expect(root.textContent).not.toContain("DN-1");
  expect(root.textContent).not.toContain(account.customer);
  expect(root.querySelector('[data-test="portal-order"]')).toBeNull();
  button("retry").click();
  await settle();
  expect(grants).toHaveBeenCalledTimes(2);
  expect(root.textContent).toContain(t("portalNoAccess"));
});
