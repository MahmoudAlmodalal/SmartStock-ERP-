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
// A structured gateway envelope can normalize to unknown even when the status is 503.
const serviceError = () => new ApiError("unknown", 503, "Fixture response unavailable");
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

describe("carrier quote status after an uncertain reply", () => {
  beforeEach(() => {
    host = document.createElement("div");
    app = createApp(Label, { companyId: "company", orderId: "order", shipmentId: "shipment", input: "", button: "" });
  });
  afterEach(() => { app.unmount(); vi.restoreAllMocks(); });

  const empty = { carriers: ["DPD"], label: null, test_mode: true };
  const quoteForm = () => host.querySelector<HTMLFormElement>("form");
  function setWeightAndDimensions() {
    for (const [field, value] of Object.entries({ weight: "١٫٥", length: "30", width: "20", height: "10" })) {
      const input = host.querySelector<HTMLInputElement>(`[data-test="carrier-measurement-${field}"]`)!;
      input.value = value;
      input.dispatchEvent(new Event("input"));
    }
  }

  it("recovers the shipment's current saved quote after a failed read without quoting or buying twice", async () => {
    const read = vi.spyOn(api, "carrierLabel").mockResolvedValueOnce(empty).mockRejectedValueOnce(serviceError())
      .mockResolvedValueOnce(view({ ...quoted, rate_id: "rate-saved" }));
    const quote = vi.spyOn(api, "quoteCarrierLabel").mockRejectedValueOnce(serviceError());
    const purchase = vi.spyOn(api, "purchaseCarrierLabel").mockResolvedValue(quoted);
    app.mount(host);
    await flush();
    setWeightAndDimensions();
    await flush();
    quoteForm()!.dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();
    expect(quote).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ ...scope, parcel: { weight: "1.5", length: "30", width: "20", height: "10" } }));
    expect(host.querySelector('[data-test="carrier-quote-check"]')).not.toBeNull();
    expect(quoteForm()).toBeNull();
    expect(buy()).toBeNull();
    refresh()!.click();
    await flush();
    expect(quoteForm()).toBeNull();
    expect(buy()).toBeNull();
    refresh()!.click();
    await flush();
    expect(read.mock.calls).toEqual([[scope], [scope], [scope]]);
    expect(quote).toHaveBeenCalledOnce();
    expect(purchase).not.toHaveBeenCalled();
    expect(host.querySelector('[data-test="carrier-quote-readback"]')).not.toBeNull();
    expect(buy()).not.toBeNull();
  });

  it("restores parcel edits without resending when the read finds no saved quote", async () => {
    const read = vi.spyOn(api, "carrierLabel").mockResolvedValue(empty);
    const quote = vi.spyOn(api, "quoteCarrierLabel").mockResolvedValueOnce({ ...quoted, rate_id: "" });
    app.mount(host);
    await flush();
    setWeightAndDimensions();
    await flush();
    quoteForm()!.dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();
    expect(quoteForm()).toBeNull();
    refresh()!.click();
    await flush();
    expect(read.mock.calls).toEqual([[scope], [scope]]);
    expect(quote).toHaveBeenCalledOnce();
    expect(buy()).toBeNull();
    expect(quoteForm()?.querySelector<HTMLInputElement>('[data-test="carrier-measurement-weight"]')?.value).toBe("١٫٥");
    expect(host.querySelector('[data-test="carrier-quote-readback"]')).not.toBeNull();
  });
});

describe("expired shipping quotes", () => {
  beforeEach(() => {
    host = document.createElement("div");
    app = createApp(Label, { companyId: "company", orderId: "order", shipmentId: "shipment", input: "", button: "" });
  });
  afterEach(() => { app.unmount(); vi.restoreAllMocks(); });

  it("shows an already expired quote without offering to buy it", async () => {
    vi.spyOn(api, "carrierLabel").mockResolvedValue(view({ ...quoted, quote_expired: true }));
    const purchase = vi.spyOn(api, "purchaseCarrierLabel").mockResolvedValue(quoted);
    const quote = vi.spyOn(api, "quoteCarrierLabel").mockResolvedValue(quoted);
    app.mount(host);
    await flush();
    expect(host.querySelector('[data-test="carrier-quote-expired"]')).not.toBeNull();
    expect(buy()).toBeNull();
    host.querySelector<HTMLButtonElement>('[data-test="carrier-new-quote"]')!.click();
    await flush();
    expect(host.querySelector("form")).not.toBeNull();
    expect(purchase).not.toHaveBeenCalled();
    expect(quote).not.toHaveBeenCalled();
  });

  it("handles expiry between loading and clicking without treating it as an uncertain purchase", async () => {
    const read = vi.spyOn(api, "carrierLabel").mockResolvedValue(view(quoted));
    const purchase = vi.spyOn(api, "purchaseCarrierLabel").mockRejectedValueOnce(
      new ApiError("carrier_quote_expired", 409, "Expired")
    );
    app.mount(host);
    await flush();
    buy()!.click();
    await flush();
    expect(host.querySelector('[data-test="carrier-quote-expired"]')).not.toBeNull();
    expect(buy()).toBeNull();
    expect(refresh()).toBeNull();
    expect(host.querySelector('[data-test="carrier-new-quote"]')).not.toBeNull();
    expect(purchase).toHaveBeenCalledExactlyOnceWith({ ...scope, rate_id: "rate-a" });
    expect(read).toHaveBeenCalledOnce();
  });
});
