import { afterEach, describe, expect, it, vi } from "vitest";
import { locale } from "./i18n";
import { api, toApiError } from "./api";

describe("API error normalization", () => {
  it("keeps application codes and fields", () => {
    const error = toApiError(400, { error: { code: "receipt_rate_missing", message: "m", fields: { product_id: "no_rate" } } });
    expect([error.code, error.status, error.uncertain]).toEqual(["receipt_rate_missing", 400, false]);
    expect(error.fields).toEqual({ product_id: "no_rate" });
  });
  it("treats a supplier payment draft mismatch as a known refusal before posting", () => {
    const error = toApiError(409, { error: { code: "supplier_payment_draft_mismatch" } });
    expect([error.code, error.status, error.uncertain]).toEqual(["supplier_payment_draft_mismatch", 409, false]);
  });
  it("maps framework auth and CSRF errors to sign-in", () => {
    expect(toApiError(401, null).code).toBe("authentication_required");
    expect(toApiError(403, "<html>CSRF</html>").code).toBe("authentication_required");
  });
  it("treats server errors as uncertain", () => {
    expect(toApiError(502, null).uncertain).toBe(true);
  });
  it("preserves a return quantity mismatch as a definitive reconciliation hold", () => {
    const error = toApiError(409, { error: { code: "return_quantity_conflict" } });
    expect([error.code, error.status, error.uncertain]).toEqual(["return_quantity_conflict", 409, false]);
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

describe("stock balance response", () => {
  it("rejects incomplete product and shelf quantities while accepting valid zero and negative availability", async () => {
    const row = { product_id: "product", sku: "RAM", unit_code: "pcs", total_quantity: "0", reserved_quantity: "1.5",
      available_quantity: "-1.5", locations: [{ location_id: "shelf", warehouse_id: "warehouse", location_code: "A-01", quantity: "0" }] };
    const page = { balances: [row], page: 2, page_size: 100, total: 101 };
    const read = vi.fn();
    const reply = (message: unknown) => ({ ok: true, status: 200, json: async () => ({ message }) });
    read.mockResolvedValueOnce(reply({ ...page, balances: [{ ...row, available_quantity: "" }] }))
      .mockResolvedValueOnce(reply({ ...page, balances: [{ ...row, locations: [{ ...row.locations[0], quantity: null }] }] }))
      .mockResolvedValueOnce(reply({ ...page, page: 3 }))
      .mockResolvedValueOnce(reply(page));
    vi.stubGlobal("fetch", read);
    try {
      for (let attempt = 0; attempt < 3; attempt++) {
        await expect(api.balances("company", "RAM", 2)).rejects.toMatchObject({ code: "server", status: 502 });
      }
      await expect(api.balances("company", "RAM", 2)).resolves.toEqual(page);
      expect(read).toHaveBeenCalledTimes(4);
    } finally {
      vi.unstubAllGlobals();
    }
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

describe("shipment option scope", () => {
  it("rejects another order or company before freezing staged quantities for dispatch", async () => {
    const lines = [{ item_code: "RAM", sku: "RAM-001", quantity: 1 }];
    const exact = { company_id: "company", order_id: "order", lines };
    const reply = (message: unknown) => ({ ok: true, status: 200, json: async () => ({ message }) });
    const fetchOptions = vi.fn()
      .mockResolvedValueOnce(reply({ ...exact, company_id: "another-company" }))
      .mockResolvedValueOnce(reply({ ...exact, order_id: "another-order" }))
      .mockResolvedValueOnce(reply({ ...exact, lines: null }))
      .mockResolvedValueOnce(reply(exact));
    vi.stubGlobal("fetch", fetchOptions);
    try {
      for (let i = 0; i < 3; i++) {
        await expect(api.shipmentOptions("company", "order")).rejects.toMatchObject({ code: "server", status: 502 });
      }
      await expect(api.shipmentOptions("company", "order")).resolves.toEqual({ lines });
      expect(fetchOptions).toHaveBeenLastCalledWith(
        "/api/method/smartstock.api.v1.shipment_options?company_id=company&order_id=order",
        expect.objectContaining({ method: "GET", cache: "no-store", body: undefined }),
      );
    } finally { vi.unstubAllGlobals(); }
  });
});

describe("split dispatch acknowledgement", () => {
  it("treats another shipment confirmation as uncertain and accepts the exact persisted reference", async () => {
    const scope = { company_id: "company", order_id: "order" };
    const request = { ...scope, operation_reference: "attempt", lines: [{ item_code: "RAM", quantity: 1 }] };
    const exact = { ...scope, operation_reference: "attempt", shipment_id: "shipment", delivery_note: "DN-1",
      status: "partially_dispatched" };
    const whole = { order_id: scope.order_id, delivery_note: "DN-2", status: "dispatched" };
    const wrong = [
      {},
      { ...exact, company_id: "other-company" },
      { ...exact, order_id: "other-order" },
      { ...exact, operation_reference: "other-attempt" },
      { ...exact, shipment_id: "" },
      { ...exact, delivery_note: " " },
    ];
    const post = vi.fn();
    for (const message of [...wrong, exact, whole]) {
      post.mockResolvedValueOnce({ ok: true, status: 200, json: async () => ({ message }) });
    }
    vi.stubGlobal("fetch", post);
    try {
      for (const _ of wrong) {
        await expect(api.dispatchOrder(request)).rejects.toMatchObject({ code: "server", status: 502, uncertain: true });
      }
      await expect(api.dispatchOrder(request)).resolves.toEqual(exact);
      await expect(api.dispatchOrder(scope)).resolves.toEqual(whole);
      expect(post).toHaveBeenCalledTimes(wrong.length + 2);
    } finally { vi.unstubAllGlobals(); }
  });
});

describe("split dispatch read-back", () => {
  it("requires an uncached exact company, order and operation reference for both result states", async () => {
    const scope = { company_id: "company", order_id: "order", operation_reference: "dispatch" };
    const recorded = { ...scope, status: "recorded", shipment_id: "shipment", delivery_note: "DN-3" };
    const unconfirmed = { ...scope, status: "unconfirmed" };
    const wrong = [
      { ...unconfirmed, company_id: "another-company" },
      { ...recorded, order_id: "another-order" },
      { ...recorded, operation_reference: "another-reference" },
      { ...recorded, delivery_note: "" },
      { ...recorded, status: "sent" },
    ];
    const read = vi.fn();
    for (const message of [...wrong, unconfirmed, recorded]) {
      read.mockResolvedValueOnce({ ok: true, status: 200, json: async () => ({ message }) });
    }
    vi.stubGlobal("fetch", read);
    try {
      for (const _ of wrong) {
        await expect(api.dispatchResult("company", "order", "dispatch")).rejects.toMatchObject({ code: "server", status: 502 });
      }
      await expect(api.dispatchResult("company", "order", "dispatch")).resolves.toEqual(unconfirmed);
      await expect(api.dispatchResult("company", "order", "dispatch")).resolves.toEqual(recorded);
      expect(read).toHaveBeenLastCalledWith(
        "/api/method/smartstock.api.v1.dispatch_result?company_id=company&order_id=order&operation_reference=dispatch",
        expect.objectContaining({ method: "GET", cache: "no-store", body: undefined }),
      );
    } finally { vi.unstubAllGlobals(); }
  });
});

describe("returnable item scope", () => {
  it("requires the current company, order and exact shipment in an uncached return read", async () => {
    const lines = [{ item_code: "RAM", sku: "RAM-001", quantity: 1 }];
    const exact = { company_id: "company", order_id: "order", shipment_id: "shipment", lines };
    const reply = (message: unknown) => ({ ok: true, status: 200, json: async () => ({ message }) });
    const fetchItems = vi.fn()
      .mockResolvedValueOnce(reply({ ...exact, company_id: "other-company" }))
      .mockResolvedValueOnce(reply({ ...exact, order_id: "other-order" }))
      .mockResolvedValueOnce(reply({ ...exact, shipment_id: "other-shipment" }))
      .mockResolvedValueOnce(reply({ ...exact, lines: null }))
      .mockResolvedValueOnce(reply(exact));
    vi.stubGlobal("fetch", fetchItems);
    try {
      for (let i = 0; i < 4; i++) {
        await expect(api.returnableItems("company", "order", "shipment")).rejects.toMatchObject({ code: "server", status: 502 });
      }
      await expect(api.returnableItems("company", "order", "shipment")).resolves.toEqual({ lines });
      expect(fetchItems).toHaveBeenLastCalledWith(
        "/api/method/smartstock.api.v1.returnable_items?company_id=company&order_id=order&shipment_id=shipment",
        expect.objectContaining({ method: "GET", cache: "no-store", body: undefined }),
      );
    } finally { vi.unstubAllGlobals(); }
  });

  it("distinguishes a whole-order return from a shipment and requires an explicit null shipment scope", async () => {
    const base = { company_id: "company", order_id: "order", lines: [] };
    const reply = (message: unknown) => ({ ok: true, status: 200, json: async () => ({ message }) });
    const fetchItems = vi.fn().mockResolvedValueOnce(reply(base))
      .mockResolvedValueOnce(reply({ ...base, shipment_id: "shipment" }))
      .mockResolvedValueOnce(reply({ ...base, shipment_id: null }));
    vi.stubGlobal("fetch", fetchItems);
    try {
      await expect(api.returnableItems("company", "order")).rejects.toMatchObject({ code: "server", status: 502 });
      await expect(api.returnableItems("company", "order")).rejects.toMatchObject({ code: "server", status: 502 });
      await expect(api.returnableItems("company", "order")).resolves.toEqual({ lines: [] });
    } finally { vi.unstubAllGlobals(); }
  });
});

describe("cancellable product reads", () => {
  it("forwards the receiving signal only with the exact, read-only product lookup", async () => {
    const controller = new AbortController();
    const products = { products: [], total: 0 };
    const fetchProduct = vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => ({ message: products }) });
    vi.stubGlobal("fetch", fetchProduct);
    try {
      await expect(api.products("fixture-company", "RAM-001", true, controller.signal)).resolves.toEqual(products);
      expect(fetchProduct).toHaveBeenLastCalledWith(
        "/api/method/smartstock.api.v1.list_products?company_id=fixture-company&search=RAM-001&exact=1&active=1&page_size=100",
        expect.objectContaining({ method: "GET", signal: controller.signal, body: undefined }),
      );
      await api.products("fixture-company");
      expect(fetchProduct.mock.lastCall?.[1]).not.toHaveProperty("signal");
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

describe("order list page sizes", () => {
  it("requests only five waiting orders for a preview and retains 100 for the full list", async () => {
    const fetchOrders = vi.fn().mockResolvedValue({
      ok: true, status: 200, json: async () => ({ message: {
        company_id: "company", stage: "waiting", page: 1, page_size: 5, orders: [], total: 0,
      } }),
    });
    vi.stubGlobal("fetch", fetchOrders);
    try {
      await api.waitingOrderPreview("company");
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

describe("live verification reads", () => {
  it("reads the approved profitability fixture without sending claims or caching numbers", async () => {
    const body = { order_id: "order", gross_profit: "20.00", contribution_after_freight: null,
      missing_sources: ["carrier"], rehearsal_only: true };
    const get = vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => ({ message: body }) });
    vi.stubGlobal("fetch", get);
    try {
      await expect(api.orderProfitabilityRehearsal("company", "order")).resolves.toEqual(body);
      expect(get).toHaveBeenCalledExactlyOnceWith(
        "/api/method/smartstock.api.v1.order_profitability_rehearsal?company_id=company&order_id=order",
        expect.objectContaining({ method: "GET", cache: "no-store", body: undefined }),
      );
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("opts in to unused supplier credits only by an authenticated no-store GET", async () => {
    const get = vi.fn().mockResolvedValue({
      ok: true, status: 200, json: async () => ({ message: { unallocated_credit_notes: [] } }),
    });
    vi.stubGlobal("fetch", get);
    try {
      await expect(api.supplierPayablesSnapshot("company", "supplier", "2026-12-19"))
        .resolves.toEqual({ unallocated_credit_notes: [] });
      expect(get).toHaveBeenCalledExactlyOnceWith(
        "/api/method/smartstock.api.v1.supplier_payables_rehearsal?company_id=company&supplier_id=supplier&as_of=2026-12-19&credit_view=1",
        expect.objectContaining({ method: "GET", cache: "no-store", body: undefined }),
      );
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it.each([
    { company_id: "another-company" },
    { period_start: "2026-11-01" },
    { period_end: "2026-12-10" },
  ])("rejects a summary outside the requested company or period (%j)", async mismatch => {
    const summary = { company_id: "company", business_date: "2026-12-12",
      period_start: "2026-12-01", period_end: "2026-12-11" };
    const result = (message: typeof summary) => ({ ok: true, status: 200, json: async () => ({ message }) });
    const fetchRead = vi.fn().mockResolvedValueOnce(result({ ...summary, ...mismatch })).mockResolvedValueOnce(result(summary));
    vi.stubGlobal("fetch", fetchRead);
    try {
      const load = () => api.operationsSummary("company", "2026-12-01", "2026-12-11");
      await expect(load()).rejects.toMatchObject({ code: "server", status: 502 });
      await expect(load()).resolves.toEqual(summary);
      for (const [url, options] of fetchRead.mock.calls) {
        expect(url).toBe("/api/method/smartstock.api.v1.operations_summary?company_id=company&period_start=2026-12-01&period_end=2026-12-11");
        expect(options).toMatchObject({ method: "GET", cache: "no-store", body: undefined });
      }
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("matches default summary scope against the ERPNext business month and company", async () => {
    const summary = { company_id: "company", business_date: "2027-01-02",
      period_start: "2027-01-01", period_end: "2027-01-02" };
    const result = (message: Partial<typeof summary>) => ({ ok: true, status: 200, json: async () => ({ message }) });
    const fetchRead = vi.fn().mockResolvedValueOnce(result({ ...summary, period_start: "2026-12-01" }))
      .mockResolvedValueOnce(result({ ...summary, company_id: undefined })).mockResolvedValueOnce(result(summary));
    vi.stubGlobal("fetch", fetchRead);
    try {
      await expect(api.operationsSummary("company")).rejects.toMatchObject({ code: "server", status: 502 });
      await expect(api.operationsSummary("company")).rejects.toMatchObject({ code: "server", status: 502 });
      await expect(api.operationsSummary("company")).resolves.toEqual(summary);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it.each([
    { company_id: "another-company" },
    { page: 1 },
    { page_size: 0 },
    { total: -1 },
    { rows: null },
  ])("rejects an unverified audit page (%j)", async mismatch => {
    const page = { company_id: "company", page: 2, page_size: 25, total: 26,
      rows: [{ name: "audit-26", creation: "2026-12-12 10:00:00", action: "verified", actor: "operator", target_user: "warehouse" }] };
    const response = (message: unknown) => ({ ok: true, status: 200, json: async () => ({ message }) });
    const fetchRead = vi.fn().mockResolvedValueOnce(response({ ...page, ...mismatch })).mockResolvedValueOnce(response(page));
    vi.stubGlobal("fetch", fetchRead);
    try {
      await expect(api.operationsAudit("company", 2)).rejects.toMatchObject({ code: "server", status: 502 });
      await expect(api.operationsAudit("company", 2)).resolves.toEqual(page);
      expect(fetchRead).toHaveBeenCalledTimes(2);
      for (const [url, options] of fetchRead.mock.calls) {
        expect(url).toBe("/api/method/smartstock.api.v1.operations_audit?company_id=company&page=2");
        expect(options).toMatchObject({ method: "GET", cache: "no-store", body: undefined });
      }
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it.each([
    { company_id: "other-company" },
    { operation_ref: "other-reference" },
    { customer_id: "other-buyer" },
    { lines: [{ product_id: "sku", sku: "RAM-FIXTURE", quantity: 3, unit_price: "15.50" }] },
  ])("holds a saved quote when the acknowledgement does not match (%j)", async mismatch => {
    const request = { company_id: "company", customer_id: "buyer", valid_until: "2027-01-17",
      operation_ref: "fixture-quote", lines: [{ product_id: "sku", quantity: 2 }] };
    const quote = { quote_id: "QUOTE-FIXTURE", customer_id: "buyer", price_list_id: null,
      valid_until: "2027-01-17", currency: "EUR", order_id: null, total: "31.00",
      lines: [{ product_id: "sku", sku: "RAM-FIXTURE", quantity: 2, unit_price: "15.50" }] };
    const envelope = { ...quote, company_id: request.company_id, operation_ref: request.operation_ref };
    const reply = (message: unknown) => ({ ok: true, status: 200, json: async () => ({ message }) });
    const send = vi.fn().mockResolvedValueOnce(reply({ ...envelope, ...mismatch })).mockResolvedValueOnce(reply(envelope));
    vi.stubGlobal("fetch", send);
    try {
      await expect(api.createSalesQuote(request)).rejects.toMatchObject({ code: "server", status: 502, uncertain: true });
      await expect(api.createSalesQuote(request)).resolves.toEqual(quote);
      expect(send).toHaveBeenCalledTimes(2);
      for (const [url, options] of send.mock.calls) {
        expect(url).toBe("/api/method/smartstock.api.v1.create_sales_quote");
        expect(options.method).toBe("POST");
        expect(JSON.parse(options.body)).toEqual(request);
      }
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it.each([
    { company_id: "other-company" }, { quote_id: "other-quote" },
    { locale: "wrong-locale" }, { pdf_base64: "bm90IGEgcGRm" },
  ])("refuses quote PDF content outside its requested company, quote or language (%j)", async mismatch => {
    const file = { company_id: "company", quote_id: "quote", locale: locale.value, pdf_base64: "JVBERi0xLjQKJSVFT0Y=" };
    const response = (message: unknown) => ({ ok: true, status: 200, json: async () => ({ message }) });
    const read = vi.fn().mockResolvedValueOnce(response({ ...file, ...mismatch })).mockResolvedValueOnce(response(file));
    vi.stubGlobal("fetch", read);
    try {
      await expect(api.salesQuotePdf("company", "quote")).rejects.toMatchObject({ code: "server", status: 502 });
      await expect(api.salesQuotePdf("company", "quote")).resolves.toEqual({ pdf_base64: file.pdf_base64 });
      expect(read).toHaveBeenCalledTimes(2);
      for (const [url, options] of read.mock.calls) {
        expect(url).toBe(`/api/method/smartstock.api.v1.print_sales_quote?company_id=company&quote_id=quote&format=pdf&locale=${file.locale}`);
        expect(options).toMatchObject({ method: "GET", cache: "no-store", body: undefined });
      }
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it.each([
    { company_id: "another-company" }, { order_id: "another-order" },
    { shipment_id: null }, { invoice: "different-invoice" }, { locale: "wrong-locale" },
  ])("refuses invoice print data outside the selected scope (%j)", async mismatch => {
    const scope = { company_id: "company", order_id: "order", shipment_id: "shipment",
      invoice: "exact-invoice", locale: locale.value };
    const correct = { html: "<h1>Verified invoice</h1>", document: "invoice", order_id: "shipment", scope };
    const response = (message: unknown) => ({ ok: true, status: 200, json: async () => ({ message }) });
    const read = vi.fn().mockResolvedValueOnce(response({ ...correct, scope: { ...scope, ...mismatch } }))
      .mockResolvedValueOnce(response(correct));
    vi.stubGlobal("fetch", read);
    try {
      const load = () => api.printInvoice("company", "order", "shipment", "exact-invoice");
      await expect(load()).rejects.toMatchObject({ code: "server", status: 502 });
      await expect(load()).resolves.toBe(correct.html);
      for (const [url, options] of read.mock.calls) {
        expect(url).toBe(`/api/method/smartstock.api.v1.print_invoice?company_id=company&order_id=order&shipment_id=shipment&locale=${scope.locale}`);
        expect(options).toMatchObject({ method: "GET", cache: "no-store", body: undefined });
      }
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("reports a replaced pick reservation from the server as a definitive refresh conflict", async () => {
    const read = vi.fn().mockResolvedValue({
      ok: false, status: 409,
      json: async () => ({ error: { code: "pick_reservation_changed", message: "Reservation changed" } }),
    });
    vi.stubGlobal("fetch", read);
    try {
      await expect(api.confirmPick({ company_id: "company", order_id: "order" }))
        .rejects.toMatchObject({ code: "pick_reservation_changed", status: 409, uncertain: false });
      expect(read).toHaveBeenCalledTimes(1);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it.each([
    { company_id: "another-company" }, { order_id: "another-order" },
    { lines: null }, { picked: null },
  ])("withholds a picking read outside the selected order (%j)", async mismatch => {
    const correct = { company_id: "company", order_id: "order",
      lines: [{ sku: "RAM-001", location_id: "shelf", quantity: 1 }] };
    const response = (message: unknown) => ({ ok: true, status: 200, json: async () => ({ message }) });
    const read = vi.fn().mockResolvedValueOnce(response({ ...correct, ...mismatch })).mockResolvedValueOnce(response(correct));
    vi.stubGlobal("fetch", read);
    try {
      await expect(api.pickList("company", "order")).rejects.toMatchObject({ code: "server", status: 502 });
      await expect(api.pickList("company", "order")).resolves.toEqual({ lines: correct.lines });
      for (const [url, options] of read.mock.calls) {
        expect(url).toBe("/api/method/smartstock.api.v1.get_pick_list?company_id=company&order_id=order");
        expect(options).toMatchObject({ method: "GET", cache: "no-store", body: undefined });
      }
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it.each([
    { scope: { company_id: "another-company" } }, { scope: { work_order: "another-build" } },
    { scope: { locale: "wrong-locale" } }, { document: "pick_list" }, { html: " " },
  ])("refuses a parts print for a different selected build scope (%j)", async mismatch => {
    const scope = { company_id: "company", work_order: "build", locale: locale.value };
    const correct = { html: "<h1>Verified parts list</h1>", document: "build_pick_list", scope };
    const bad = { ...correct, ...mismatch, scope: { ...scope, ...("scope" in mismatch ? mismatch.scope : {}) } };
    const response = (message: unknown) => ({ ok: true, status: 200, json: async () => ({ message }) });
    const read = vi.fn().mockResolvedValueOnce(response(bad)).mockResolvedValueOnce(response(correct));
    vi.stubGlobal("fetch", read);
    try {
      const load = () => api.printBuildPickList("company", "build");
      await expect(load()).rejects.toMatchObject({ code: "server", status: 502 });
      await expect(load()).resolves.toBe(correct.html);
      for (const [url, options] of read.mock.calls) {
        expect(url).toBe(`/api/method/smartstock.api.v1.print_build_pick_list?company_id=company&work_order=build&locale=${scope.locale}`);
        expect(options).toMatchObject({ method: "GET", cache: "no-store", body: undefined });
      }
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it.each([
    { scope: { company_id: "another-company" } }, { scope: { order_id: "another-order" } },
    { scope: { locale: "wrong-locale" } }, { document: "delivery_note" }, { html: " " },
  ])("refuses a pick list print for a different selected scope (%j)", async mismatch => {
    const scope = { company_id: "company", order_id: "order", locale: locale.value };
    const correct = { html: "<h1>Verified pick list</h1>", document: "pick_list", scope };
    const bad = { ...correct, ...mismatch, scope: { ...scope, ...("scope" in mismatch ? mismatch.scope : {}) } };
    const response = (message: unknown) => ({ ok: true, status: 200, json: async () => ({ message }) });
    const read = vi.fn().mockResolvedValueOnce(response(bad)).mockResolvedValueOnce(response(correct));
    vi.stubGlobal("fetch", read);
    try {
      const load = () => api.printDocument("company", "order", "pick_list");
      await expect(load()).rejects.toMatchObject({ code: "server", status: 502 });
      await expect(load()).resolves.toBe(correct.html);
      for (const [url, options] of read.mock.calls) {
        expect(url).toBe(`/api/method/smartstock.api.v1.print_pick_list?company_id=company&order_id=order&locale=${scope.locale}`);
        expect(options).toMatchObject({ method: "GET", cache: "no-store", body: undefined });
      }
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it.each([
    { company_id: "another-company" }, { order_id: "another-order" },
    { shipment_id: null }, { delivery_note: "different-note" }, { locale: "wrong-locale" },
  ])("refuses a delivery print for a mismatched selected scope (%j)", async mismatch => {
    const scope = { company_id: "company", order_id: "order", shipment_id: "shipment",
      delivery_note: "exact-note", locale: locale.value };
    const correct = { html: "<h1>Verified delivery note</h1>", document: "delivery_note", order_id: "shipment", scope };
    const response = (message: unknown) => ({ ok: true, status: 200, json: async () => ({ message }) });
    const read = vi.fn().mockResolvedValueOnce(response({ ...correct, scope: { ...scope, ...mismatch } }))
      .mockResolvedValueOnce(response(correct));
    vi.stubGlobal("fetch", read);
    try {
      const load = () => api.printDocument("company", "order", "delivery_note", "shipment", "exact-note");
      await expect(load()).rejects.toMatchObject({ code: "server", status: 502 });
      await expect(load()).resolves.toBe(correct.html);
      for (const [url, options] of read.mock.calls) {
        expect(url).toBe(`/api/method/smartstock.api.v1.print_delivery_note?company_id=company&order_id=order&shipment_id=shipment&locale=${scope.locale}`);
        expect(options).toMatchObject({ method: "GET", cache: "no-store", body: undefined });
      }
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("withholds backlog totals for another company and accepts an exact fresh read", async () => {
    const days = [{ day: "2026-12-15", orders: 2, purchases: 1, captured: "2026-12-15 10:00:00" }];
    const response = (company_id: string) => ({ ok: true, status: 200, json: async () => ({ message: { company_id, days } }) });
    const fetchRead = vi.fn().mockResolvedValueOnce(response("another-company")).mockResolvedValueOnce(response("company"));
    vi.stubGlobal("fetch", fetchRead);
    try {
      await expect(api.backlog("company")).rejects.toMatchObject({ code: "server", status: 502 });
      await expect(api.backlog("company")).resolves.toEqual(days);
      expect(fetchRead).toHaveBeenCalledTimes(2);
      for (const [url, options] of fetchRead.mock.calls) {
        expect(url).toBe("/api/method/smartstock.api.v1.backlog_history?company_id=company");
        expect(options).toMatchObject({ method: "GET", cache: "no-store", body: undefined });
      }
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("requests one opted-in partial bill review without caching or a write", async () => {
    const get = vi.fn().mockResolvedValue({
      ok: true, status: 200, json: async () => ({ message: { order_id: "order", currency: "EUR", invoices: [], receipt_lines: [] } }),
    });
    vi.stubGlobal("fetch", get);
    try {
      await expect(api.reviewPartialSupplierBills("company", "order")).resolves.toMatchObject({ order_id: "order" });
      expect(get).toHaveBeenCalledExactlyOnceWith(
        "/api/method/smartstock.api.v1.review_partial_supplier_bills?company_id=company&order_id=order",
        expect.objectContaining({ method: "GET", cache: "no-store", body: undefined }),
      );
    } finally {
      vi.unstubAllGlobals();
    }
  });
  it.each([
    {
      endpoint: "trace_inventory",
      read: () => api.traceInventory("company", "sku", "batch", "LOT-07", 2, "cursor"),
      query: { company_id: "company", product_id: "sku", kind: "batch", identifier: "LOT-07", page: "2", after_movement: "cursor" },
    },
    {
      endpoint: "list_shelf_contents",
      read: () => api.shelfContents("company", "RAM", 2, "warehouse"),
      query: { company_id: "company", search: "RAM", warehouse_id: "warehouse", page: "2", page_size: "100" },
    },
    {
      endpoint: "list_shelf_contents",
      read: () => api.shelfContents("company", undefined, 1, "warehouse", "location"),
      query: { company_id: "company", warehouse_id: "warehouse", location_id: "location", page: "1", page_size: "100" },
    },
    {
      endpoint: "list_balances",
      read: () => api.balances("company", "RAM", 2),
      query: { company_id: "company", search: "RAM", page: "2", page_size: "100" },
    },
    {
      endpoint: "list_movements",
      read: () => api.movements("company", 2, "sku"),
      query: { company_id: "company", product_id: "sku", page: "2", page_size: "10" },
    },
    {
      endpoint: "list_movements",
      read: () => api.movements("company"),
      query: { company_id: "company", page: "1", page_size: "10" },
    },
    {
      endpoint: "receipt_result",
      read: () => api.receiptResult("company", "warehouse", "reference"),
      query: { company_id: "company", warehouse_id: "warehouse", operation_ref: "reference" },
    },
    {
      endpoint: "stock_report_csv",
      read: () => api.stockReport("company"),
      query: { company_id: "company" },
    },
    {
      endpoint: "get_invoice",
      read: () => api.getInvoice("company", "order", "shipment"),
      query: { company_id: "company", order_id: "order", shipment_id: "shipment" },
    },
    {
      endpoint: "preview_blind_count_scope",
      read: () => api.previewBlindCount({ company_id: "company", location_id: "shelf", product_id: "sku" }),
      query: { company_id: "company", location_id: "shelf", product_id: "sku" },
    },
  ])("uses a new read-only request for each $endpoint recheck", async ({ endpoint, read, query }) => {
    const message = endpoint === "list_balances" ? { page: Number(query.page), page_size: 100, total: 0, balances: [] } : {};
    const fetchRead = vi.fn().mockResolvedValue({
      ok: true, status: 200, json: async () => ({ message }),
    });
    vi.stubGlobal("fetch", fetchRead);
    try {
      await read();
      await read();
      expect(fetchRead).toHaveBeenCalledTimes(2);
      for (const [url, options] of fetchRead.mock.calls) {
        const parsed = new URL(url, "https://fixture.invalid");
        expect(parsed.pathname).toBe("/api/method/smartstock.api.v1." + endpoint);
        expect(Object.fromEntries(parsed.searchParams)).toEqual(query);
        expect(options).toMatchObject({ method: "GET", cache: "no-store", body: undefined });
      }
    } finally {
      vi.unstubAllGlobals();
    }
  });
});


describe("order fulfillment rehearsal API", () => {
  const line = { line_number: 1, sku: "RAM", ordered: 5, shelf_reserved: 1, staged: 1, shipped: 2, unclassified: 1 };
  const snapshot = { company_id: "company-a", order_id: "order-a", lines: [line] };
  const reply = (message: unknown) => ({ ok: true, status: 200, json: async () => ({ message }) });

  it("uses a fresh scoped GET and keeps repeated SKUs separate by line", async () => {
    const second = { ...line, line_number: 2, ordered: 1, shelf_reserved: 0, staged: 0, shipped: 0, unclassified: 1 };
    const read = vi.fn().mockResolvedValue(reply({ ...snapshot, lines: [line, { ...second, native_row: "not for display" }] }));
    vi.stubGlobal("fetch", read);
    try {
      const { signal } = new AbortController();
      await expect(api.orderFulfillmentRehearsal("company-a", "order-a", signal))
        .resolves.toEqual({ ...snapshot, lines: [line, second] });
      expect(read).toHaveBeenCalledOnce();
      const [url, options] = read.mock.calls[0];
      expect(url).toContain("order_fulfillment_rehearsal?company_id=company-a&order_id=order-a");
      expect(options).toMatchObject({ method: "GET", cache: "no-store", signal });
      expect(options.body).toBeUndefined();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it.each([
    { ...snapshot, company_id: "company-b" },
    { ...snapshot, order_id: "order-b" },
    { ...snapshot, lines: [] },
    { ...snapshot, lines: [line, line] },
    { ...snapshot, lines: [null] },
    { ...snapshot, lines: [{ ...line, sku: " " }] },
    { ...snapshot, lines: [{ ...line, staged: "1" }] },
    { ...snapshot, lines: [{ ...line, shipped: 1.5 }] },
    { ...snapshot, lines: [{ ...line, shipped: -1 }] },
    { ...snapshot, lines: [{ ...line, ordered: Number.MAX_SAFE_INTEGER + 1 }] },
    { ...snapshot, lines: [{ ...line, unclassified: 0 }] },
    { ...snapshot, lines: [{ ...line, shipped: 4 }] },
  ])("rejects incompatible scope or quantity evidence (%#)", async (malformed) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply(malformed)));
    try {
      await expect(api.orderFulfillmentRehearsal("company-a", "order-a"))
        .rejects.toMatchObject({ code: "server", status: 502 });
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

describe("catalog import readback", () => {
  const rows = [
    { sku: "0001", name: "Cable", unit_code: "pcs", barcode: "00042" },
    { sku: "0002", name: "Adapter", unit_code: "box" },
  ];
  const good = { rows: 2, valid: 1, errors: [{ row: 2, field: "unit_code", message: "Choose an approved unit." }] };
  const envelope = (message: unknown) => ({ ok: true, status: 200, json: async () => ({ message }) });

  it("keeps an empty or oversized review local", async () => {
    const read = vi.fn();
    vi.stubGlobal("fetch", read);
    try {
      await expect(api.validateCatalogImport("company-a", [])).rejects.toMatchObject({ code: "validation_error" });
      await expect(api.validateCatalogImport("company-a", Array.from({ length: 501 }, () => rows[0])))
        .rejects.toMatchObject({ code: "validation_error" });
      expect(read).not.toHaveBeenCalled();
    } finally { vi.unstubAllGlobals(); }
  });

  it("calls only the read-only validation method, preserving barcode text and the request scope", async () => {
    const fetch = vi.fn().mockResolvedValue(envelope(good));
    vi.stubGlobal("fetch", fetch);
    try {
      const { signal } = new AbortController();
      await expect(api.validateCatalogImport("company-a", rows, signal)).resolves.toEqual(good);
      expect(fetch).toHaveBeenCalledOnce();
      const [url, opts] = fetch.mock.calls[0];
      expect(url).toContain(".validate_catalog_import");
      expect(opts).toMatchObject({ method: "POST", cache: "no-store", signal });
      expect(JSON.parse(opts.body)).toEqual({ company_id: "company-a", rows });
    } finally { vi.unstubAllGlobals(); }
  });

  it.each([
    { ...good, rows: 3 },
    { ...good, valid: 2 },
    { ...good, errors: [{ ...good.errors[0], row: 3 }] },
    { ...good, errors: [{ ...good.errors[0], message: "" }] },
    { ...good, errors: [null] },
    { ...good, errors: [{ ...good.errors[0], reason: "repeated_value", related_row: 2 }] },
    { ...good, errors: [{ ...good.errors[0], reason: "repeated_value" }] },
    { ...good, errors: [{ ...good.errors[0], reason: "unknown_reason" }] },
  ])("rejects inconsistent review output (%#)", async (invalid) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(envelope(invalid)));
    try {
      await expect(api.validateCatalogImport("company-a", rows)).rejects.toMatchObject({ code: "server", status: 502 });
    } finally { vi.unstubAllGlobals(); }
  });
});
