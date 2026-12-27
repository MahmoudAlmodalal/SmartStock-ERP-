import { createApp, nextTick, type App } from "vue";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, type SupplierPriceReview } from "./api";
import Review from "./SupplierPriceReview.vue";
import Proposal from "./SupplierPriceProposal.vue";

const proposal = "11111111-1111-4111-8111-111111111111";
const other = "22222222-2222-4222-8222-222222222222";
const evidence: SupplierPriceReview = { proposal_id: proposal, order_id: "order-a", product_id: "item-a", sku: "RAM-001",
  currency: "EUR", open_units: 4, current_unit_rate: "100", proposed_unit_rate: "110", price_revision: 1,
  proposed_by: "buyer@example.invalid", reason: "Supplier updated quote", state: "pending" };
let app: App;
let host: HTMLDivElement;
const field = (test: string) => host.querySelector<HTMLInputElement | HTMLTextAreaElement>(`[data-test="${test}"]`)!;
const button = (test: string) => host.querySelector<HTMLButtonElement>(`[data-test="${test}"]`)!;
const fill = (test: string, value: string) => {
  field(test).value = value;
  field(test).dispatchEvent(new Event("input"));
};
const flush = async () => { for (let i = 0; i < 10; i++) await Promise.resolve(); await nextTick(); };

describe("Independent supplier price review", () => {
  beforeEach(() => {
    host = document.createElement("div");
    app = createApp(Review, { companyId: "scope-a" });
    app.mount(host);
  });
  afterEach(() => { app.unmount(); vi.restoreAllMocks(); });

  it("requires a reason and applies only the exact reviewed proposal", async () => {
    const read = vi.spyOn(api, "reviewSupplierPriceProposal").mockResolvedValue(evidence);
    const save = vi.spyOn(api, "approveSupplierPriceProposal").mockResolvedValue({ proposal_id: proposal, status: "approved", price_revision: 2 });
    const receive = vi.spyOn(api, "receiveSupplierOrder");
    fill("supplier-review-reference", proposal);
    await flush();
    button("supplier-review-load").click();
    await flush();
    expect(read).toHaveBeenCalledExactlyOnceWith("scope-a", proposal);
    expect(host.textContent).toContain("100 → 110 EUR");
    expect(button("supplier-review-approve").disabled).toBe(true);
    fill("supplier-review-reason", "Independently checked");
    await flush();
    button("supplier-review-approve").click();
    await flush();
    expect(save).toHaveBeenCalledExactlyOnceWith({ company_id: "scope-a", proposal_id: proposal, review_reason: "Independently checked" });
    expect(receive).not.toHaveBeenCalled();
    expect(host.querySelector('[data-test="supplier-review-approved"]')).not.toBeNull();
  });

  it("requires an explicit status read after an unclear approval and never submits it again automatically", async () => {
    const read = vi.spyOn(api, "reviewSupplierPriceProposal").mockResolvedValueOnce(evidence)
      .mockResolvedValueOnce({ ...evidence, state: "approved" });
    const save = vi.spyOn(api, "approveSupplierPriceProposal")
      .mockRejectedValueOnce(new ApiError("network", 0, "The reply was lost"));
    fill("supplier-review-reference", proposal);
    await flush();
    button("supplier-review-load").click();
    await flush();
    fill("supplier-review-reason", "Independently checked");
    await flush();
    button("supplier-review-approve").click();
    await flush();
    expect(host.querySelector('[role="alert"]')).not.toBeNull();
    expect(button("supplier-review-approve")).toBeNull();
    expect(host.querySelector('[data-test="supplier-review-approved"]')).toBeNull();
    expect(read).toHaveBeenCalledOnce();
    button("supplier-review-load").click();
    await flush();
    expect(read).toHaveBeenCalledTimes(2);
    expect(host.querySelector('[data-test="supplier-review-approved"]')).not.toBeNull();
    expect(button("supplier-review-approve")).toBeNull();
    expect(save).toHaveBeenCalledOnce();
  });

  it.each([-1, 1.5, Number.MAX_SAFE_INTEGER])("refuses approval when revision %s cannot be verified", async price_revision => {
    vi.spyOn(api, "reviewSupplierPriceProposal").mockResolvedValue({ ...evidence, price_revision });
    const save = vi.spyOn(api, "approveSupplierPriceProposal");
    fill("supplier-review-reference", proposal);
    await flush();
    button("supplier-review-load").click();
    await flush();
    expect(host.querySelector('[role="alert"]')).not.toBeNull();
    expect(host.querySelector('[data-test="supplier-review-evidence"]')).toBeNull();
    expect(button("supplier-review-approve")).toBeNull();
    expect(save).not.toHaveBeenCalled();
  });

  it("drops a late response after changing the reference and never offers approval for stale evidence", async () => {
    let release!: (result: SupplierPriceReview) => void;
    const delayed = new Promise<SupplierPriceReview>(resolve => { release = resolve; });
    vi.spyOn(api, "reviewSupplierPriceProposal").mockReturnValueOnce(delayed)
      .mockResolvedValueOnce({ ...evidence, proposal_id: other, state: "unavailable" });
    const submit = vi.spyOn(api, "approveSupplierPriceProposal");
    fill("supplier-review-reference", proposal);
    await flush();
    button("supplier-review-load").click();
    fill("supplier-review-reference", other);
    release(evidence);
    await flush();
    expect(host.querySelector('[data-test="supplier-review-evidence"]')).toBeNull();
    button("supplier-review-load").click();
    await flush();
    expect(host.querySelector('[data-test="supplier-review-unavailable"]')).not.toBeNull();
    expect(host.querySelector('[data-test="supplier-review-approve"]')).toBeNull();
    expect(submit).not.toHaveBeenCalled();
  });
});

describe("Supplier price proposal recovery", () => {
  afterEach(() => { app.unmount(); sessionStorage.clear(); vi.restoreAllMocks(); });

  it("keeps a structured 503 proposal across unmount and retries exactly the same request", async () => {
    const read = vi.spyOn(api, "supplierOutstandingPrice").mockResolvedValue({
      order_id: "order-a", product_id: "item-a", currency: "EUR", open_units: 4, unit_rate: "100", price_revision: 1,
    });
    const save = vi.spyOn(api, "proposeSupplierPrice")
      .mockRejectedValueOnce(new ApiError("unknown", 503, "Gateway temporarily unavailable"))
      .mockResolvedValueOnce({ proposal_id: proposal, order_id: "order-a", product_id: "item-a", currency: "EUR",
        open_units: 4, current_unit_rate: "100", proposed_unit_rate: "110", price_revision: 1, status: "pending" });
    const mount = () => {
      host = document.createElement("div");
      app = createApp(Proposal, { companyId: "scope-a", userLogin: "buyer@example.invalid", orderId: "order-a",
        productId: "item-a", sku: "RAM-001", input: "", button: "" });
      app.mount(host);
    };
    mount();
    await flush();
    fill("supplier-proposal-rate", "١١٠");
    fill("supplier-proposal-reason", "Supplier updated quote");
    await flush();
    button("supplier-proposal-submit").click();
    await flush();
    expect(button("supplier-proposal-submit")).toBeNull();
    expect(host.querySelector('[data-test="supplier-proposal-pending"]')?.textContent).toContain("4 × 110 EUR");
    expect(save).toHaveBeenCalledOnce();

    app.unmount();
    mount();
    await flush();
    expect(button("supplier-proposal-submit")).toBeNull();
    expect(read).toHaveBeenCalledOnce();
    button("supplier-proposal-retry").click();
    await flush();
    expect(save).toHaveBeenCalledTimes(2);
    expect(save.mock.calls[1]?.[0]).toEqual(save.mock.calls[0]?.[0]);
    expect(host.querySelector('[data-test="supplier-proposal-saved"]')?.textContent).toContain(proposal);
  });
});
