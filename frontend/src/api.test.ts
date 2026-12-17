import { afterEach, describe, expect, it, vi } from "vitest";
import { api, toApiError } from "./api";

describe("API error normalization", () => {
  it("keeps application codes and fields", () => {
    const error = toApiError(400, { error: { code: "receipt_rate_missing", message: "m", fields: { product_id: "no_rate" } } });
    expect([error.code, error.status, error.uncertain]).toEqual(["receipt_rate_missing", 400, false]);
    expect(error.fields).toEqual({ product_id: "no_rate" });
  });
  it("maps framework auth and CSRF errors to sign-in", () => {
    expect(toApiError(401, null).code).toBe("authentication_required");
    expect(toApiError(403, "<html>CSRF</html>").code).toBe("authentication_required");
  });
  it("treats server errors as uncertain", () => {
    expect(toApiError(502, null).uncertain).toBe(true);
  });
  it("does not trust unknown codes", () => {
    expect(toApiError(409, { error: { code: "made_up", message: "x" } }).code).toBe("unknown");
  });
});

describe("service failure recovery", () => {
  afterEach(() => vi.unstubAllGlobals());

  const receipt = {
    company_id: "company", product_id: "item", warehouse_id: "warehouse", location_id: "shelf",
    quantity: "1", expected_unit_code: "pcs", operation_ref: "original",
  };

  it("does not suggest posting a receipt after a failed lookup or preview", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("offline")));
    const sellerFile = { company_id: "company", seller_account: "seller", marketplace: "DE", file_text: "example" };
    await expect(api.repairIntakeResult("company", "original")).rejects.toMatchObject({ code: "network" });
    await expect(api.previewAccounting({ company_id: "company" })).rejects.toMatchObject({ code: "network" });
    await expect(api.importOrders({ ...sellerFile, dry_run: "1" })).rejects.toMatchObject({ code: "network" });
    await expect(api.importOrders({ ...sellerFile, dry_run: "0" })).rejects.toMatchObject({
      code: "change_unconfirmed", uncertain: true,
    });
  });

  it("keeps a lost receipt acknowledgement pending and never resends automatically", async () => {
    const send = vi.fn().mockRejectedValue(new TypeError("offline"));
    vi.stubGlobal("fetch", send);
    await expect(api.postReceipt(receipt)).rejects.toMatchObject({
      code: "receipt_unconfirmed", uncertain: true, status: 0,
    });
    expect(send).toHaveBeenCalledTimes(1);
  });

  it("matches a receipt acknowledgement to the saved operation and its stock movement", async () => {
    const confirmed = { ...receipt, operation_ref: "original", movement_id: "SLE-1", unit: "pcs", posted_at: "2026-12-17T10:00:00Z" };
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(Response.json({ message: { ...confirmed, operation_ref: "different" } }))
      .mockResolvedValueOnce(Response.json({ message: { ...confirmed, movement_id: "" } }))
      .mockResolvedValueOnce(Response.json({ message: confirmed })));
    for (let i = 0; i < 2; i++) {
      await expect(api.postReceipt(receipt)).rejects.toMatchObject({ code: "receipt_unconfirmed", uncertain: true });
    }
    await expect(api.postReceipt(receipt)).resolves.toEqual({ data: confirmed, status: 200 });
  });

  it("preserves the original reference after an unreadable success or gateway failure", async () => {
    for (const response of [
      new Response("<html>gateway</html>"), Response.json({}), Response.json({ message: null }),
      Response.json({ error: { code: "network" } }, { status: 503 }),
    ]) {
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response));
      await expect(api.issueInvoice({ company_id: "company", order_id: "order", operation_reference: "invoice-ref" }))
        .rejects.toMatchObject({ code: "operation_unconfirmed", uncertain: true, status: response.status });
    }
  });

  it("preserves definitive errors and reports a failed read separately", async () => {
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(Response.json({ error: { code: "carrier_unavailable" } }, { status: 502 }))
      .mockResolvedValueOnce(Response.json({ error: { code: "permission_denied" } }, { status: 403 }))
      .mockResolvedValueOnce(new Response("<html>gateway</html>", { status: 502 })));
    await expect(api.context()).rejects.toMatchObject({ code: "carrier_unavailable", uncertain: false });
    await expect(api.postReceipt(receipt)).rejects.toMatchObject({ code: "permission_denied", uncertain: false });
    await expect(api.repairs("company")).rejects.toMatchObject({ code: "server", status: 502 });
  });
});

describe("blind count workspace API", () => {
  it("checks the current timing without a POST or a cached response", async () => {
    const fetchStatus = vi.fn().mockResolvedValue({
      ok: true, status: 200, json: async () => ({ message: { state: "idle_warning" } }),
    });
    vi.stubGlobal("fetch", fetchStatus);
    try {
      await expect(api.blindCountStatus({ company_id: "company", baseline_id: "baseline" }))
        .resolves.toEqual({ state: "idle_warning" });
      expect(fetchStatus).toHaveBeenCalledWith(
        "/api/method/smartstock.api.v1.blind_count_status?company_id=company&baseline_id=baseline",
        expect.objectContaining({ method: "GET", cache: "no-store", body: undefined }),
      );
    } finally {
      vi.unstubAllGlobals();
    }
  });
});
