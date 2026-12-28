import { describe, expect, it } from "vitest";
import { permitted } from "./navigation";
import { parseRoute } from "./route";

const companyId = "a0000000-0000-4000-8000-000000000001";

describe("cash register access", () => {
  it("requires explicit POS access even for order managers", () => {
    expect(permitted(["manage_orders", "record_payments"])).not.toContain("pos");
    expect(permitted(["record_payments"], false, true)).toContain("pos");
    expect(parseRoute(`#/${companyId}/pos`)).toEqual({ companyId, view: "pos" });
  });
});

import { createApp, nextTick, type App } from "vue";
import { afterEach, beforeEach, vi } from "vitest";
import { applyLocale } from "./i18n";
import Pos from "./Pos.vue";

const register = { register_id: "A1", currency: "EUR", warehouse_id: "W1", branch: "Berlin" };
const scope = { company_id: companyId, register_id: "A1" };
const open = { ...scope, shift_id: "S1", status: "open", opening_float: "200.00", expected_cash: "200.00",
  paid_in: "0.00", paid_out: "0.00", cash_sales: "0.00", card_sales: "0.00", counted_cash: null, difference: null,
  review_required: false, checkouts: [] };
const idle = { ...open, shift_id: null, status: "idle", opening_float: "0.00", expected_cash: "0.00" };

describe("point of sale", () => {
  let app: App;
  const root = document.createElement("div");
  const find = (name: string) => root.querySelector<HTMLInputElement>(`[data-test="${name}"]`)!;
  const settle = async () => { await new Promise(resolve => setTimeout(resolve, 0)); await nextTick(); };
  async function set(name: string, value: string) {
    const input = find(name);
    input.value = value;
    input.dispatchEvent(new Event("input"));
    await nextTick();
  }
  const fetchMock = vi.fn();
  const reply = (message: unknown) => fetchMock.mockResolvedValueOnce({ ok: true, status: 200, json: async () => ({ message }) });
  const respond = (message: object) => fetchMock.mockImplementationOnce(async (_, init) => ({
    ok: true, status: 200, json: async () => ({ message: { ...message, operation_ref: JSON.parse(init.body).operation_ref } }),
  }));
  async function mount() {
    app = createApp(Pos, { companyId, login: "cashier" });
    app.mount(root);
    await settle();
  }
  beforeEach(() => {
    applyLocale("en");
    localStorage.clear();
    vi.stubGlobal("fetch", fetchMock.mockReset());
    reply({ registers: [register] });
    document.body.append(root);
  });
  afterEach(() => {
    app.unmount();
    root.remove();
    vi.unstubAllGlobals();
    localStorage.clear();
    applyLocale("de");
  });
  it("opens the configured register with the cashier’s counted float", async () => {
    reply(idle);
    await mount();
    await set("pos-float", "٢٠٠٫٠٠");
    respond(open);
    find("pos-open").click();
    await settle();
    const [url, init] = fetchMock.mock.calls[2];
    expect(url).toMatch(/\.open_pos_shift$/);
    expect(JSON.parse(init.body)).toEqual({ ...scope, operation_ref: expect.any(String), opening_float: "200.00" });
    expect(root.textContent).toContain("200.00 EUR");
  });

  it("lets Finance recover a lost variance decision without changing the original counts", async () => {
    fetchMock.mockReset();
    reply({ registers: [{ ...register, can_review: true }] });
    reply(idle);
    await mount();
    reply({ ...scope, currency: "EUR", pending: [{ close_ref: "close-A", cashier: "other", shift_id: "A",
      difference: "-10.00", card_difference: "0.00", counted_cash: "870.00", counted_card: "0.00" }] });
    find("pos-variances").click();
    await settle();
    expect(root.textContent).toContain("-10.00 EUR");
    await set("pos-resolution", "See Finance note 28");
    fetchMock.mockRejectedValueOnce(new Error("network"));
    find("pos-resolve").click();
    await settle();
    const body = JSON.parse(fetchMock.mock.calls[3][1].body);
    expect(body).toMatchObject({ ...scope, close_ref: "close-A", resolution: "See Finance note 28" });
    reply({ ...body, reviewer: "cashier", difference: "-10.00" });
    reply({ ...scope, currency: "EUR", pending: [{ close_ref: "next", cashier: "other", shift_id: "NEXT-SHIFT",
      difference: "-1.00", card_difference: "0.00", counted_cash: "90.00", counted_card: "0.00" }] });
    find("pos-retry-review").click();
    await settle();
    expect(JSON.parse(fetchMock.mock.calls[4][1].body)).toEqual(body);
    expect(root.textContent).toContain("NEXT-SHIFT");
    expect(find("pos-resolution").value).toBe("");
    expect(find("pos-resolution-done")).toBeTruthy();
  });

  it("records the actual movement and reports a €10 shortage for independent review", async () => {
    reply({ ...open, expected_cash: "830.00", cash_sales: "630.00" });
    await mount();
    await set("pos-movement", "50");
    await set("pos-reason", "Change");
    respond({ ...open, paid_in: "50.00", expected_cash: "880.00" });
    find("pos-record").click();
    await settle();
    expect(JSON.parse(fetchMock.mock.calls[2][1].body)).toMatchObject({
      ...scope, shift_id: "S1", kind: "paid_in", amount: "50.00", reason: "Change",
    });
    await set("pos-count", "870");
    respond({ ...open, status: "closed", expected_cash: "880.00", counted_cash: "870.00",
      review_required: true, difference: "-10.00" });
    find("pos-close").click();
    await settle();
    expect(root.textContent).toContain("-10.00 EUR");
    expect(find("pos-review")).toBeTruthy();
  });

  it("requires an independent terminal count when card receipts exist", async () => {
    reply({ ...open, card_sales: "120.00" });
    await mount();
    await set("pos-count", "200");
    expect(find("pos-close").disabled).toBe(true);
    await set("pos-terminal-total", "117.50");
    respond({ ...open, card_sales: "120.00", status: "closed", counted_cash: "200.00", difference: "0.00",
      counted_card: "117.50", card_difference: "-2.50", review_required: true });
    find("pos-close").click();
    await settle();
    expect(JSON.parse(fetchMock.mock.calls[2][1].body).counted_card).toBe("117.50");
    expect(root.textContent).toContain("-2.50 EUR");
    expect(find("pos-review")).toBeTruthy();
  });

  it("does not drop a malformed terminal total on a cash-only journal", async () => {
    reply(open);
    await mount();
    await set("pos-count", "200");
    await set("pos-terminal-total", "1.234,56");
    expect(find("pos-close").disabled).toBe(true);
    find("pos-close").closest("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    await settle();
    expect(fetchMock).toHaveBeenCalledTimes(2);
    await set("pos-terminal-total", "17");
    respond({ ...open, status: "closed", counted_cash: "200.00", difference: "0.00",
      counted_card: "17.00", card_difference: "17.00", review_required: true });
    find("pos-close").click();
    await settle();
    expect(JSON.parse(fetchMock.mock.calls[2][1].body).counted_card).toBe("17.00");
    expect(find("pos-review")).toBeTruthy();
  });

  it("checks the server first and requires a manual retry with the original reference if no entry exists", async () => {
    reply(open);
    await mount();
    await set("pos-count", "200");
    fetchMock.mockRejectedValueOnce(new Error("offline"));
    find("pos-close").click();
    await settle();
    const body = JSON.parse(fetchMock.mock.calls[2][1].body);
    expect(find("pos-replay")).toBeNull();
    fetchMock.mockResolvedValueOnce({ ok: false, status: 404, json: async () => ({ error: { code: "pos_result_not_found" } }) });
    find("pos-refresh").click();
    await settle();
    expect(fetchMock.mock.calls[3][0]).toContain(".pos_result?");
    expect(fetchMock).toHaveBeenCalledTimes(4);
    respond({ ...open, status: "closed", counted_cash: "200.00", difference: "0.00" });
    find("pos-replay").click();
    await settle();
    expect(JSON.parse(fetchMock.mock.calls[4][1].body)).toEqual(body);
    expect(find("pos-open")).toBeTruthy();
  });

  it("prints one payment summary without repeating the posting", async () => {
    reply({ ...open, checkouts: [{ order_id: "O1", external_order_id: "SO-001", operation_ref: "R1",
      cash: "15.00", card: "0.00", payment_entries: ["PE-1"], lines: [{ sku: "SSD", quantity: 1 }] }] });
    await mount();
    const print = vi.spyOn(window, "print").mockImplementation(() => {
      const slip = document.querySelector(".pos-payment-slip")!;
      expect(slip.textContent).toContain("PE-1");
      expect(slip.textContent).toContain("SSD");
      expect(slip.textContent).toContain("15.00 EUR");
    });
    find("pos-print").click();
    await settle();
    find("pos-print").click();
    await settle();
    expect(print).toHaveBeenCalledTimes(2);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(document.querySelector(".pos-payment-slip")).toBeNull();
    print.mockRestore();
  });

  it("requires exact split tender, prevents duplicate charging and recovers the original response after reload", async () => {
    reply(open);
    await mount();
    await set("pos-order", "SO-100");
    const order = { order_id: "O1", external_order_id: "SO-100", currency: "EUR", outstanding_amount: "30.00",
      lines: [{ sku: "GPU", quantity: 1 }] };
    reply(order);
    find("pos-find").click();
    await settle();
    expect(root.textContent).toContain("GPU");
    await set("pos-cash", "10,50");
    await set("pos-card", "19.5");
    await set("pos-terminal", "1111-2222-3333-4444");
    expect(find("pos-confirm").disabled).toBe(true);
    await set("pos-terminal", "TX-01");
    find("pos-confirm").click();
    await nextTick();
    expect(find("pos-pay").disabled).toBe(false);
    await set("pos-card", "18");
    expect(find("pos-confirm").checked).toBe(false);
    expect(find("pos-pay").disabled).toBe(true);
    await set("pos-card", "19.50");
    find("pos-confirm").click();
    await nextTick();
    fetchMock.mockRejectedValueOnce(new TypeError("connection dropped"));
    find("pos-pay").click();
    await settle();
    const post = JSON.parse(fetchMock.mock.calls[3][1].body);
    expect(post).toEqual({ ...scope, operation_ref: expect.any(String), shift_id: "S1", order_id: "O1",
      cash: "10.50", card: "19.50", terminal_reference: "TX-01", terminal_confirmed: true });
    expect(find("pos-pay").matches(":disabled")).toBe(true);
    app.unmount();
    reply({ registers: [register] });
    const done = { ...open, operation_ref: post.operation_ref, cash_sales: "10.50", card_sales: "19.50",
      checkouts: [{ ...post, external_order_id: "SO-100", payment_entries: ["PE-001"] }] };
    reply(done);
    reply(done);
    await mount();
    expect(fetchMock.mock.calls[5][0]).toContain(".pos_result?");
    expect(fetchMock.mock.calls[5][0]).toContain(post.operation_ref);
    expect(root.textContent).toContain("PE-001");
    expect(fetchMock.mock.calls.filter(([, init]) => init.method === "POST")).toHaveLength(1);
  });
});
