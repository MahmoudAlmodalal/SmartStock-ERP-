import { describe, expect, it, vi } from "vitest";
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

describe("order list page sizes", () => {
  it("requests only five waiting orders for a preview and retains 100 for the full list", async () => {
    const fetchOrders = vi.fn().mockResolvedValue({
      ok: true, status: 200, json: async () => ({ message: { orders: [], total: 0 } }),
    });
    vi.stubGlobal("fetch", fetchOrders);
    try {
      await api.orders("company", 1, "", "", "", "waiting", 5);
      await api.orders("company", 2);
      const [preview, full] = fetchOrders.mock.calls.map(([url]) => new URL(url, "https://fixture.invalid").searchParams);
      expect([preview.get("page"), preview.get("page_size"), preview.get("stage")]).toEqual(["1", "5", "waiting"]);
      expect([full.get("page"), full.get("page_size")]).toEqual(["2", "100"]);
      expect(fetchOrders.mock.calls.every(([, init]) => init.method === "GET")).toBe(true);
    } finally {
      vi.unstubAllGlobals();
    }
  });
});
