import { createApp, h, nextTick, reactive, type App } from "vue";
import { afterEach, expect, it, vi } from "vitest";
import OrderFulfillmentPreview from "./OrderFulfillmentPreview.vue";
import { api, ApiError, type FulfillmentRehearsal } from "./api";
import { locale, numberFormat, t } from "./i18n";

let app: App | undefined;
let host: HTMLElement;
const props = reactive({ companyId: "company-a", orderId: "order-a", enabled: true, revision: 0, activeOrderId: "" });
const find = (id: string) => host.querySelector<HTMLButtonElement>(`[data-test="${id}"]`);
const toggle = () => find("fulfillment-preview-toggle")!.click();
const settle = async () => {
  for (let tick = 0; tick < 5; tick++) await nextTick();
};
const result = (company_id: string, order_id: string, sku: string): FulfillmentRehearsal => ({
  company_id, order_id,
  lines: [{ line_number: 1, sku, ordered: 5, shelf_reserved: 1, staged: 1, shipped: 2, unclassified: 1 }],
});

function mount(onSessionChanged = vi.fn()) {
  host = document.createElement("div");
  document.body.append(host);
  app = createApp({ render: () => h(OrderFulfillmentPreview, { ...props, onSessionChanged }) });
  app.mount(host);
  return onSessionChanged;
}

afterEach(() => {
  app?.unmount();
  app = undefined;
  host?.remove();
  Object.assign(props, { companyId: "company-a", orderId: "order-a", enabled: true, revision: 0, activeOrderId: "" });
  locale.value = "de";
  vi.useRealTimers();
  vi.restoreAllMocks();
});

it("never reads automatically and removes the preview when permission is removed", async () => {
  props.enabled = false;
  const read = vi.spyOn(api, "orderFulfillmentRehearsal").mockResolvedValue(result("company-a", "order-a", "SKU-A"));
  mount();
  expect(find("fulfillment-preview-toggle")).toBeNull();
  props.enabled = true;
  await settle();
  expect(read).not.toHaveBeenCalled();
  toggle();
  await settle();
  expect(read).toHaveBeenCalledWith("company-a", "order-a", expect.any(AbortSignal));
  expect(host.textContent).toContain("SKU-A");
  props.enabled = false;
  await settle();
  expect(host.textContent).not.toContain("SKU-A");
});

it("aborts and ignores a delayed response from a previous company and order", async () => {
  let resolve!: (value: FulfillmentRehearsal) => void;
  const read = vi.spyOn(api, "orderFulfillmentRehearsal")
    .mockReturnValueOnce(new Promise(r => { resolve = r; }))
    .mockResolvedValueOnce(result("company-b", "order-b", "SKU-B"));
  mount();
  toggle();
  props.companyId = "company-b";
  props.orderId = "order-b";
  await settle();
  expect(read.mock.calls[0][2]?.aborted).toBe(true);
  toggle();
  await settle();
  resolve(result("company-a", "order-a", "SKU-A"));
  await settle();
  expect(host.textContent).not.toContain("SKU-A");
  expect(host.textContent).toContain("SKU-B");
});

it("clears the old evidence before refreshing and closes when the order changes", async () => {
  const read = vi.spyOn(api, "orderFulfillmentRehearsal")
    .mockResolvedValueOnce(result("company-a", "order-a", "SKU-A"))
    .mockRejectedValueOnce(new ApiError("network", 0, "unavailable"));
  mount();
  toggle();
  await settle();
  find("fulfillment-preview-refresh")!.click();
  await settle();
  expect(host.textContent).not.toContain("SKU-A");
  expect(host.querySelector('[role="alert"]')?.textContent).toContain(t("fulfillmentPreview.failed"));
  props.revision++;
  await settle();
  expect(find("fulfillment-preview")).toBeNull();
  expect(read).toHaveBeenCalledTimes(2);
});

it("shows separate quantity buckets and keeps unexplained units distinct in Arabic", async () => {
  locale.value = "ar";
  vi.spyOn(api, "orderFulfillmentRehearsal").mockResolvedValue(result("company-a", "order-a", "SKU-A"));
  mount();
  toggle();
  await settle();
  expect(host.querySelector("bdi[dir=ltr]")?.textContent).toBe("SKU-A");
  expect(host.querySelector('[data-bucket="shipped"]')?.textContent).toBe(numberFormat.value.format(2));
  expect(host.querySelector('[data-bucket="unclassified"]')?.textContent).toBe(numberFormat.value.format(1));
  expect(host.textContent).toContain("لا تُعدّ طلبات مؤجّلة مؤكدة");
});

it("returns authentication loss to the session handler without retaining data", async () => {
  const denied = new ApiError("authentication_required", 401, "sign in");
  vi.spyOn(api, "orderFulfillmentRehearsal").mockRejectedValue(denied);
  const onSessionChanged = mount();
  toggle();
  await settle();
  expect(onSessionChanged).toHaveBeenCalledWith(denied);
  expect(find("fulfillment-preview-line")).toBeNull();
});

it("clears evidence when a different row opens without automatically re-reading", async () => {
  const read = vi.spyOn(api, "orderFulfillmentRehearsal").mockResolvedValue(result("company-a", "order-a", "SKU-A"));
  mount();
  toggle();
  props.activeOrderId = "order-a";
  await settle();
  expect(host.textContent).toContain("SKU-A");
  props.activeOrderId = "order-b";
  await settle();
  expect(host.textContent).not.toContain("SKU-A");
  expect(read).toHaveBeenCalledTimes(1);
});

it("offers a fresh scoped retry after a bounded read and discards its delayed predecessor", async () => {
  vi.useFakeTimers();
  let finish!: (value: FulfillmentRehearsal) => void;
  const read = vi.spyOn(api, "orderFulfillmentRehearsal")
    .mockReturnValueOnce(new Promise(resolve => { finish = resolve; }))
    .mockResolvedValueOnce(result("company-a", "order-a", "FRESH-SKU"));
  mount();
  toggle();
  await settle();
  await vi.advanceTimersByTimeAsync(11_999);
  expect(find("fulfillment-preview-refresh")).toBeNull();
  await vi.advanceTimersByTimeAsync(1);
  await settle();
  expect(read.mock.calls[0][2]?.aborted).toBe(true);
  expect(host.querySelector('[role="alert"]')?.textContent).toContain(t("fulfillmentPreview.failed"));
  find("fulfillment-preview-refresh")!.click();
  await settle();
  finish(result("company-a", "order-a", "LATE-SKU"));
  await settle();
  expect(host.textContent).toContain("FRESH-SKU");
  expect(host.textContent).not.toContain("LATE-SKU");
  expect(read.mock.calls.map(args => args.slice(0, 2))).toEqual([["company-a", "order-a"], ["company-a", "order-a"]]);
  expect(vi.getTimerCount()).toBe(0);
});

it("cancels a pending retry deadline when the panel closes", async () => {
  vi.useFakeTimers();
  const read = vi.spyOn(api, "orderFulfillmentRehearsal").mockReturnValue(new Promise(() => {}));
  mount();
  toggle();
  await settle();
  expect(vi.getTimerCount()).toBe(1);
  toggle();
  await settle();
  expect(read.mock.calls[0][2]?.aborted).toBe(true);
  expect(vi.getTimerCount()).toBe(0);
  await vi.advanceTimersByTimeAsync(20_000);
  expect(find("fulfillment-preview")).toBeNull();
  expect(read).toHaveBeenCalledTimes(1);
});
