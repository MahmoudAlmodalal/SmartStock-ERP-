import { createApp, nextTick, type App } from "vue";
import { afterEach, describe, expect, it, vi } from "vitest";
import CustomerPortal from "./CustomerPortal.vue";
import { api, ApiError } from "./api";
import { t } from "./i18n";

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

describe("customer portal record reads", () => {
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
      repair_id: "fixture-repair", device: "Fixture laptop", serial_number: "FIXTURE-REPAIR",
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
