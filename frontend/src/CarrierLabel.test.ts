import { createApp, nextTick, type App } from "vue";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, type CarrierLabel } from "./api";
import Label from "./CarrierLabel.vue";

const scope = { company_id: "company", order_id: "order", shipment_id: "shipment" };
const quoted: CarrierLabel = {
  carrier: "DPD", status: "quoted", rate_id: "rate-a", service: "Fixture parcel", amount: "5.19", currency: "EUR",
  reference: "label-a", transaction_id: null, tracking_number: null,
};
const view = (label: CarrierLabel) => ({ carriers: ["DPD"], label, test_mode: true });
const serviceError = () => new ApiError("server", 503, "Fixture response unavailable");
let host: HTMLDivElement;
let app: App;
const buy = () => host.querySelector<HTMLButtonElement>('[data-test="carrier-purchase"]');
const refresh = () => host.querySelector<HTMLButtonElement>('[data-test="carrier-status-refresh"]');
const flush = async () => { for (let i = 0; i < 8; i++) await Promise.resolve(); await nextTick(); };

describe("carrier label status after uncertain purchase", () => {
  beforeEach(() => {
    host = document.createElement("div");
    app = createApp(Label, { companyId: "company", orderId: "order", shipmentId: "shipment", input: "", button: "" });
  });
  afterEach(() => { app.unmount(); vi.restoreAllMocks(); });

  it("shows tracking after an explicit status read even when the first read also fails", async () => {
    const read = vi.spyOn(api, "carrierLabel").mockResolvedValueOnce(view(quoted)).mockRejectedValueOnce(serviceError())
      .mockResolvedValueOnce(view({ ...quoted, status: "ready", tracking_number: "TRACK-FIXTURE" }));
    const purchase = vi.spyOn(api, "purchaseCarrierLabel").mockRejectedValue(serviceError());
    app.mount(host);
    await flush();
    buy()!.click();
    await flush();
    expect(buy()).toBeNull();
    expect(read).toHaveBeenCalledOnce();
    expect(host.querySelector('[data-test="carrier-purchase-unclear"]')).not.toBeNull();
    refresh()!.click();
    await flush();
    expect(buy()).toBeNull();
    expect(refresh()?.disabled).toBe(false);
    refresh()!.click();
    await flush();
    expect(purchase).toHaveBeenCalledExactlyOnceWith({ ...scope, rate_id: "rate-a" });
    expect(read.mock.calls).toEqual([[scope], [scope], [scope]]);
    expect(buy()).toBeNull();
    expect(refresh()).toBeNull();
    expect(host.textContent).toContain("TRACK-FIXTURE");
  });

  it("only makes a quote actionable again after the server read and never buys automatically", async () => {
    vi.spyOn(api, "carrierLabel").mockResolvedValueOnce(view(quoted))
      .mockResolvedValueOnce(view({ ...quoted, rate_id: "rate-b" }));
    const purchase = vi.spyOn(api, "purchaseCarrierLabel").mockResolvedValueOnce(quoted)
      .mockResolvedValueOnce({ ...quoted, rate_id: "rate-b", status: "requesting" });
    app.mount(host);
    await flush();
    buy()!.click();
    await flush();
    expect(buy()).toBeNull();
    refresh()!.click();
    await flush();
    expect(purchase).toHaveBeenCalledOnce();
    buy()!.click();
    await flush();
    expect(purchase.mock.calls).toEqual([[{ ...scope, rate_id: "rate-a" }], [{ ...scope, rate_id: "rate-b" }]]);
    expect(refresh()).not.toBeNull();
  });
});
