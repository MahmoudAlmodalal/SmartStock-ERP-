import { createHash } from "node:crypto";
import { createApp, nextTick, type App } from "vue";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, type Invoice, type Order } from "./api";
import Orders from "./Orders.vue";
import { locale, t } from "./i18n";

const order = (id: string): Order => ({
  order_id: id, external_order_id: id, seller_account: "Fixture Seller", marketplace: "DE",
  status: "confirmed", sales_order: "SO-" + id, shortages: [], lines: [{ seller_sku: "RAM-001", quantity: 5 }],
});
const pick = (id: string) => ({
  lines: [{ sku: "RAM-001", name: "Memory", location_id: id + "-shelf", location_code: id, quantity: 5 }],
});

let root: HTMLDivElement;
let app: App | undefined;
const flush = async () => {
  for (let i = 0; i < 5; i++) await Promise.resolve();
  await nextTick();
};
async function mount(initialOrderId?: string, attach = false, fulfillmentPreviewEnabled = false) {
  root = document.createElement("div");
  if (attach) document.body.appendChild(root);
  app = createApp(Orders, { companyId: "fixture-company", userLogin: "fixture-user", initialOrderId, fulfillmentPreviewEnabled });
  app.mount(root);
  await flush();
}
const row = (id: string) => [...root.querySelectorAll('[data-test="order"]')]
  .find(entry => entry.querySelector('[data-test="order-ref"]')?.textContent === id)!;
const button = (id: string) => row(id).querySelector<HTMLButtonElement>('[data-test="order-picklist"]')!;
function delayed() {
  let resolve!: (data: ReturnType<typeof pick>) => void;
  const reply = new Promise<ReturnType<typeof pick>>(done => { resolve = done; });
  return { reply, resolve };
}

describe("order pick list selection", () => {
  it("validates check details and refreshes the Arabic balance after settlement", async () => {
    const old = locale.value;
    const original = HTMLDialogElement.prototype.showModal;
    HTMLDialogElement.prototype.showModal = vi.fn();
    try {
      locale.value = "ar";
      const partial: Order = { ...order("A"), currency: "ILS", total_amount: "1000.00",
        paid_amount: "250.00", outstanding_amount: "750.00", payment_status: "partial" };
      vi.mocked(api.orders).mockResolvedValueOnce({ orders: [partial], total: 1 })
        .mockResolvedValue({ orders: [{ ...partial, paid_amount: "1000.00", outstanding_amount: "0.00", payment_status: "paid" }], total: 1 });
      const post = vi.spyOn(api, "recordCustomerPayment").mockResolvedValue({ payment_entry: "PE-1" });
      await mount();
      expect(row("A").textContent).toContain("مدفوع جزئياً / عربون");
      row("A").querySelector<HTMLButtonElement>('[data-test="payment-open"]')!.click();
      await flush();
      const form = root.querySelector<HTMLFormElement>('[data-test="payment-form"]')!;
      const submit = form.querySelector<HTMLButtonElement>('[type="submit"]')!;
      const set = async (selector: string, value: string) => {
        const el = form.querySelector<HTMLInputElement>(selector)!;
        el.value = value;
        el.dispatchEvent(new Event(selector === "select" ? "change" : "input"));
        await flush();
      };
      await set("input", "751");
      expect(submit.disabled).toBe(true);
      form.querySelector<HTMLButtonElement>('[data-test="payment-full"]')!.click();
      await set("select", "check");
      expect(submit.disabled).toBe(true);
      await set("input[maxlength]", "CHK-5");
      await set("input[type=date]", "2026-12-15");
      expect(submit.disabled).toBe(false);
      form.dispatchEvent(new Event("submit", { cancelable: true }));
      await flush();
      expect(post).toHaveBeenCalledWith(expect.objectContaining({ amount: "750.00", payment_method: "check",
        reference_number: "CHK-5", reference_date: "2026-12-15" }));
      expect(row("A").textContent).toContain("مدفوع بالكامل");
      expect(row("A").querySelector('[data-test="payment-open"]')).toBeNull();
    } finally {
      locale.value = old;
      HTMLDialogElement.prototype.showModal = original;
    }
  });
  it("opens on the list, keeps direct drafts and hides operation UUIDs", async () => {
    const id = "12ac4155-4412-4318-8d00-000000000001";
    vi.mocked(api.orders).mockResolvedValue({ orders: [
      { ...order(id), external_order_id: "SO-" + id, display_code: "SO-2026-0104" },
      { ...order("MARKET-7"), display_code: "SO-2026-0105" },
    ], total: 2 });
    await mount();
    const get = (key: string) => root.querySelector<HTMLElement>(`[data-test="${key}"]`);
    expect(get("orders-list")?.style.display).not.toBe("none");
    expect(get("quick-order")).toBeNull();
    expect(get("tab-pcTitle")).toBeNull();
    expect(row("SO-2026-0104").textContent).not.toContain(id);
    expect(row("SO-2026-0105").textContent).toContain("MARKET-7");
    get("tab-newDirect")!.click();
    await flush();
    expect(get("orders-list")?.style.display).toBe("none");
    const name = get("quick-name") as HTMLInputElement;
    name.value = "Draft";
    name.dispatchEvent(new Event("input"));
    get("tab-sellerFiles")!.click();
    await flush();
    expect(get("quick-order")?.style.display).toBe("none");
    get("tab-newDirect")!.click();
    await flush();
    expect((get("quick-name") as HTMLInputElement).value).toBe("Draft");
    get("tab-ordersTitle")!.click();
    await flush();
    expect(get("orders-list")?.style.display).not.toBe("none");
  });

  beforeEach(() => {
    sessionStorage.clear();
    const randomUUID = crypto.randomUUID.bind(crypto);
    vi.stubGlobal("crypto", { randomUUID, subtle: { async digest(_algo: string, data: Uint8Array) {
      return Uint8Array.from(createHash("sha256").update(data).digest()).buffer;
    } } });
    vi.spyOn(api, "orders").mockResolvedValue({ orders: [order("A"), order("B")], total: 2 });
    vi.spyOn(api, "importReviews").mockResolvedValue({ reviews: [] });
  });
  afterEach(() => {
    app?.unmount();
    root?.remove();
    app = undefined;
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("does not advertise fulfillment by default", async () => {
    const read = vi.spyOn(api, "orderFulfillmentRehearsal");
    await mount();
    expect(root.querySelector('[data-test="fulfillment-preview-toggle"]')).toBeNull();
    expect(read).not.toHaveBeenCalled();
  });

  it("limits the enabled order preview to one ordinary order at a time", async () => {
    vi.mocked(api.orders).mockResolvedValue({ orders: [order("A"), order("B"), { ...order("BUILD"), work_order: "WO" }], total: 3 });
    const read = vi.spyOn(api, "orderFulfillmentRehearsal").mockImplementation(async (company_id, order_id) => ({
      company_id, order_id, lines: [
        { line_number: 1, sku: order_id + "-SKU", ordered: 2, shelf_reserved: 0, staged: 1, shipped: 1, unclassified: 0 },
      ],
    }));
    await mount(undefined, false, true);
    const open = (id: string) => row(id).querySelector<HTMLButtonElement>('[data-test="fulfillment-preview-toggle"]');
    expect(open("BUILD")).toBeNull();
    expect(read).not.toHaveBeenCalled();
    open("A")!.click();
    await flush();
    expect(row("A").textContent).toContain("A-SKU");
    open("B")!.click();
    await flush();
    expect(row("A").textContent).not.toContain("A-SKU");
    expect(row("B").textContent).toContain("B-SKU");
    expect(read.mock.calls.map(args => args.slice(0, 2))).toEqual([["fixture-company", "A"], ["fixture-company", "B"]]);
  });

  it("clears fulfillment data when Orders goes to the background or enters browser history", async () => {
    const state = vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
    const first = { company_id: "fixture-company", order_id: "A", lines: [
      { line_number: 1, sku: "SHOWN-SKU", ordered: 1, shelf_reserved: 0, staged: 1, shipped: 0, unclassified: 0 },
    ] };
    let finish!: (snapshot: typeof first) => void;
    const request = vi.spyOn(api, "orderFulfillmentRehearsal").mockResolvedValueOnce(first)
      .mockImplementationOnce(() => new Promise(done => { finish = done; }));
    await mount(undefined, false, true);
    const toggle = row("A").querySelector<HTMLButtonElement>('[data-test="fulfillment-preview-toggle"]')!;
    toggle.click();
    await flush();
    expect(row("A").textContent).toContain("SHOWN-SKU");
    state.mockReturnValue("hidden");
    document.dispatchEvent(new Event("visibilitychange"));
    await flush();
    expect(row("A").querySelector('[data-test="fulfillment-preview"]')).toBeNull();
    state.mockReturnValue("visible");
    document.dispatchEvent(new Event("visibilitychange"));
    await flush();
    expect(request).toHaveBeenCalledTimes(1);
    toggle.click();
    await flush();
    window.dispatchEvent(new Event("pagehide"));
    await flush();
    expect(request.mock.calls[1][2]?.aborted).toBe(true);
    finish(first);
    await flush();
    expect(row("A").querySelector('[data-test="fulfillment-preview"]')).toBeNull();
    window.dispatchEvent(new Event("pageshow"));
    await flush();
    expect(request).toHaveBeenCalledTimes(2);
  });

  it("loads and retries only the exact linked order, never the similarly named order", async () => {
    const id = "a0000000-0000-4000-8000-000000000010";
    const correct = { ...order(id), external_order_id: "ORDER-10" };
    const other = { ...order("other"), external_order_id: "ORDER-100" };
    const exact = vi.spyOn(api, "orderById")
      .mockResolvedValueOnce({ orders: [other], total: 1 })
      .mockResolvedValueOnce({ orders: [correct], total: 1, page: 1, page_size: 1 });
    await mount(id);
    expect(root.querySelector('[data-test="order"]')).toBeNull();
    expect(root.querySelector('[data-test="orders-refresh-error"]')).not.toBeNull();
    root.querySelector<HTMLButtonElement>('[data-test="orders-refresh"]')!.click();
    await flush();
    expect(row("ORDER-10")).toBeDefined();
    expect(row("ORDER-100")).toBeUndefined();
    expect(root.querySelector('[data-test="orders-open-all"]')?.getAttribute("href")).toBe("#/fixture-company/orders");
    expect(root.querySelector('[data-test="orders-search"]')).toBeNull();
    expect(exact.mock.calls).toEqual([["fixture-company", id], ["fixture-company", id]]);
    expect(api.orders).not.toHaveBeenCalled();
  });

  it.each([false, true])("moves focus on the first confirmed link only if the user has not moved outside the orders screen (%s)", async outside => {
    const id = "a0000000-0000-4000-8000-000000000010";
    let open!: (value: { orders: Order[]; total: number }) => void;
    vi.spyOn(api, "orderById").mockReturnValueOnce(new Promise(done => { open = done; }));
    const otherControl = document.createElement("button");
    document.body.appendChild(otherControl);
    try {
      await mount(id, true);
      if (outside) otherControl.focus();
      open({ orders: [order(id)], total: 1 });
      await flush();
      await nextTick();
      expect(document.activeElement).toBe(outside ? otherControl : root.querySelector("#ordersTitle"));
    } finally {
      otherControl.remove();
    }
  });

  it("keeps an unavailable linked order empty instead of falling back to all orders", async () => {
    const id = "a0000000-0000-4000-8000-000000000010";
    vi.spyOn(api, "orderById").mockResolvedValue({ orders: [], total: 0 });
    await mount(id);
    expect(root.querySelector('[data-test="orders-empty"]')?.textContent).toBe(t("ordersLinkedMissing"));
    expect(root.querySelector('[data-test="orders-open-all"]')).not.toBeNull();
    expect(api.orders).not.toHaveBeenCalled();
  });

  it("opens the matching shipment invoice from a sync alert without issuing one", async () => {
    const shipments = ["one", "two"].map(id => ({
      shipment_id: id, delivery_note: "DN-" + id, sales_invoice: "INV-" + id, status: "dispatched",
      delivery_return: null, return_id: null, lines: [],
    }));
    vi.mocked(api.orders).mockResolvedValue({ orders: [
      { ...order("A"), display_code: "SO-123", status: "dispatched", shipments },
    ], total: 1 });
    const get = vi.spyOn(api, "getInvoice").mockResolvedValue({
      order_id: "A", shipment_id: "two", invoice: "INV-two", delivery_note: "DN-two", currency: "EUR", total: "10",
      synchronization: { status: "pending", destination: "default", last_failure_code: "closed_period" }, lines: [],
    });
    const issue = vi.spyOn(api, "issueInvoice");
    root = document.createElement("div");
    app = createApp(Orders, { companyId: "C", userLogin: "user", initial: "SO-123", initialInvoice: "INV-two" });
    app.mount(root);
    await flush();
    await flush();
    expect(get).toHaveBeenCalledWith("C", "A", "two");
    expect(issue).not.toHaveBeenCalled();
    expect(root.querySelector('[data-test="invoice-number"]')?.textContent).toBe("INV-two");
  });

  it("requires a delivery-note choice before invoicing multiple shipments", async () => {
    const orderId = "10000000-0000-4000-8000-0000000000aa";
    const shipmentIds = ["10000000-0000-4000-8000-0000000000a1", "10000000-0000-4000-8000-0000000000a2"];
    const shipments = ["one", "two"].map((id, index) => ({
      shipment_id: shipmentIds[index], delivery_note: "DN-" + id, sales_invoice: null, status: "dispatched",
      delivery_return: null, return_id: null, lines: [],
    }));
    vi.mocked(api.orders).mockResolvedValue({ orders: [{ ...order("A"), order_id: orderId, status: "dispatched", shipments }], total: 1 });
    const issue = vi.spyOn(api, "issueInvoice").mockResolvedValue({
      order_id: orderId, shipment_id: shipmentIds[1], invoice: "INV-two", delivery_note: "DN-two", currency: "EUR", total: "10",
      synchronization: { status: "pending", destination: "default" }, lines: [],
    });
    await mount();
    row("A").querySelector<HTMLButtonElement>('[data-test="shipment-invoice"]')!.click();
    await flush();
    expect(issue).not.toHaveBeenCalled();
    const choices = row("A").querySelectorAll<HTMLButtonElement>('[data-test="invoice-choice"] button');
    expect([...choices].map(choice => choice.textContent)).toEqual(["DN-one", "DN-two"]);
    choices[1].click();
    await flush();
    expect(issue).toHaveBeenCalledWith(expect.objectContaining({ order_id: orderId, shipment_id: shipmentIds[1] }));
  });

  it("makes a whole uninvoiced multi-unit return deliberate and does not send after cancellation", async () => {
    const sold = { ...order("UNINVOICED-ORDER"), status: "dispatched", sales_invoice: null };
    vi.spyOn(api, "orders").mockResolvedValue({ orders: [sold], total: 1 });
    const ask = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
    const post = vi.spyOn(api, "returnShipment").mockResolvedValue({
      order_id: sold.order_id, delivery_note: "DN-TEST", delivery_return: "RET-TEST",
      status: "return_inspection", credit_note: null,
    });
    await mount();
    const button = row(sold.order_id).querySelector<HTMLButtonElement>('[data-test="shipment-return"]')!;
    button.click();
    await flush();
    expect(ask).toHaveBeenCalledExactlyOnceWith(t("confirmUninvoicedWholeReturn", { reference: sold.external_order_id }));
    expect(post).not.toHaveBeenCalled();
    button.click();
    await flush();
    expect(post).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      company_id: "fixture-company", order_id: sold.order_id, lines: undefined, shipment_id: undefined,
    }));
  });

  it("retries return lines without an unrelated order refresh or sending a return", async () => {
    const dispatched = { ...order("SOLD"), status: "dispatched", sales_invoice: "SI-SOLD", delivery_note: "DN-SOLD" };
    const list = vi.spyOn(api, "orders").mockResolvedValueOnce({ orders: [dispatched], total: 1 })
      .mockRejectedValue(new ApiError("server", 503, "The separate list read should not run."));
    const lookup = vi.spyOn(api, "returnableItems").mockRejectedValueOnce(new ApiError("server", 503, "Temporary return lookup"))
      .mockResolvedValueOnce({ lines: [] });
    const post = vi.spyOn(api, "returnShipment");
    await mount();

    const select = row("SOLD").querySelector<HTMLButtonElement>('[data-test="return-select-lines"]')!;
    select.click();
    await flush();
    expect(select.disabled).toBe(false);
    expect(root.querySelector('[data-test="return-quantities"]')).toBeNull();
    expect(root.querySelector('[data-test="orders-refresh-error"]')).toBeNull();
    select.click();
    await flush();

    expect(root.querySelector('[data-test="return-quantities"]')).not.toBeNull();
    expect(list).toHaveBeenCalledOnce();
    expect(lookup.mock.calls).toEqual([["fixture-company", "SOLD", undefined], ["fixture-company", "SOLD", undefined]]);
    expect(post).not.toHaveBeenCalled();
  });

  it("opens and closes return history and customer requests without reloading the list", async () => {
    const dispatched = { ...order("SOLD"), status: "partially_returned", channel: "direct" as const, delivery_return: "RET-SOLD" };
    const list = vi.spyOn(api, "orders").mockResolvedValueOnce({ orders: [dispatched], total: 1 })
      .mockRejectedValue(new ApiError("server", 503, "The separate list read should not run."));
    const history = vi.spyOn(api, "returnHistory").mockResolvedValue({ returns: [] });
    const requests = vi.spyOn(api, "portalStaffReturns").mockResolvedValue({ returns: [] });
    await mount();

    const readButton = (name: string) => [...row("SOLD").querySelectorAll("button")]
      .find(button => button.textContent === t(name))!;
    for (const name of ["returnHistory", "portalCustomerReturns"]) {
      const toggle = readButton(name);
      expect(toggle).toBeDefined();
      toggle.click();
      await flush();
      expect(toggle.getAttribute("aria-expanded")).toBe("true");
      toggle.click();
      await flush();
      expect(toggle.getAttribute("aria-expanded")).toBe("false");
    }
    expect(list).toHaveBeenCalledOnce();
    expect(history).toHaveBeenCalledExactlyOnceWith("fixture-company", "SOLD", undefined);
    expect(requests).toHaveBeenCalledExactlyOnceWith("fixture-company", "SOLD");
  });

  it("removes the previous return choices on a failed switch between shipments of one order", async () => {
    const aLines = [{ item_code: "RAM", sku: "RAM-001", quantity: 1 }];
    const bLines = [{ ...aLines[0], quantity: 2 }];
    const first = { shipment_id: "ship-A", delivery_note: "DN-A", sales_invoice: "SI-A", status: "dispatched",
      return_id: null, delivery_return: null, lines: aLines };
    const second = { ...first, shipment_id: "ship-B", delivery_note: "DN-B", sales_invoice: "SI-B", lines: bLines };
    vi.spyOn(api, "orders").mockResolvedValue({ orders: [{ ...order("SPLIT"), status: "dispatched", shipments: [first, second] }], total: 1 });
    const read = vi.spyOn(api, "returnableItems").mockResolvedValueOnce({ lines: aLines })
      .mockRejectedValueOnce(new ApiError("server", 503, "Temporary shipment lookup"))
      .mockResolvedValueOnce({ lines: bLines });
    const post = vi.spyOn(api, "returnShipment");
    await mount();
    const controls = [...row("SPLIT").querySelectorAll('[data-test="order-more"] + .choices [data-test="shipment-actions"]')].map(line =>
      [...line.querySelectorAll("button")].find(b => b.textContent === t("returnSelectLines"))!);
    const form = () => row("SPLIT").querySelector('[data-test="return-quantities"]');
    controls[0].click();
    await flush();
    expect(form()?.textContent).toContain("DN-A");
    const quantity = form()!.querySelector<HTMLInputElement>('[data-test="return-line-quantity"]')!;
    quantity.value = "1";
    quantity.dispatchEvent(new Event("input"));
    await flush();

    controls[1].click();
    await flush();
    expect(form()).toBeNull();
    expect(controls.map(b => b.getAttribute("aria-expanded"))).toEqual(["false", "false"]);
    controls[1].click();
    await flush();
    expect(form()?.textContent).toContain("DN-B");
    expect(form()?.textContent).not.toContain("DN-A");
    expect(form()?.querySelector<HTMLButtonElement>('[data-test="return-selected-submit"]')?.disabled).toBe(true);
    expect(read.mock.calls).toEqual([
      ["fixture-company", "SPLIT", "ship-A"], ["fixture-company", "SPLIT", "ship-B"], ["fixture-company", "SPLIT", "ship-B"],
    ]);
    expect(post).not.toHaveBeenCalled();
  });

  it("does not leave an older return history visible when a different shipment is unavailable", async () => {
    const first = { shipment_id: "ship-A", delivery_note: "DN-A", sales_invoice: "SI-A", status: "partially_returned",
      return_id: "return-A", delivery_return: "RET-A", lines: [] };
    const second = { ...first, shipment_id: "ship-B", delivery_note: "DN-B", return_id: "return-B", delivery_return: "RET-B" };
    vi.spyOn(api, "orders").mockResolvedValue({
      orders: [{ ...order("SPLIT"), status: "partially_returned", shipments: [first, second] }], total: 1,
    });
    const voucher = { return_id: "return-A", delivery_return: "RET-A", posting_date: "2026-12-20",
      credit_note: null, disposition: null, stock_entry: null, lines: [] };
    const read = vi.spyOn(api, "returnHistory").mockResolvedValueOnce({ returns: [voucher] })
      .mockRejectedValueOnce(new ApiError("server", 503, "Temporary return history lookup"))
      .mockResolvedValueOnce({ returns: [{ ...voucher, return_id: "return-B", delivery_return: "RET-B" }] });
    await mount();
    const controls = [...row("SPLIT").querySelectorAll('[data-test="order-more"] + .choices [data-test="shipment-actions"]')].map(line =>
      [...line.querySelectorAll("button")].find(b => b.textContent === t("returnHistory"))!);
    const history = () => row("SPLIT").querySelector('[data-test="return-history"]');
    controls[0].click();
    await flush();
    expect(history()?.textContent).toContain("RET-A");
    controls[1].click();
    await flush();
    expect(history()).toBeNull();
    expect(controls.map(b => b.getAttribute("aria-expanded"))).toEqual(["false", "false"]);
    controls[1].click();
    await flush();
    expect(history()?.textContent).toContain("RET-B");
    expect(history()?.textContent).not.toContain("RET-A");
    expect(read.mock.calls).toEqual([
      ["fixture-company", "SPLIT", "ship-A"], ["fixture-company", "SPLIT", "ship-B"], ["fixture-company", "SPLIT", "ship-B"],
    ]);
  });

  it("keeps the newer order with its entered quantity when the older reply arrives last", async () => {
    const waiting = delayed();
    vi.spyOn(api, "pickList").mockReturnValueOnce(waiting.reply).mockResolvedValueOnce(pick("B"));
    await mount();
    button("A").click();
    button("B").click();
    await flush();
    const collected = row("B").querySelector<HTMLInputElement>('[data-test="collect-qty"]')!;
    collected.value = "2";
    collected.dispatchEvent(new Event("input"));
    waiting.resolve(pick("A"));
    await flush();
    expect(row("A").querySelector('[data-test="picklist"]')).toBeNull();
    expect(row("B").querySelector<HTMLInputElement>('[data-test="collect-qty"]')?.value).toBe("2");
  });

  it("blocks another order change until the first change has refreshed the list", async () => {
    const current = [{ ...order("A"), status: "imported" }, { ...order("B"), status: "imported" }];
    const updated = [order("A"), current[1]];
    let resume!: (data: { orders: Order[]; total: number }) => void;
    const refreshing = new Promise<{ orders: Order[]; total: number }>(done => { resume = done; });
    vi.spyOn(api, "orders").mockResolvedValueOnce({ orders: current, total: 2 })
      .mockReturnValueOnce(refreshing).mockResolvedValue({ orders: updated, total: 2 });
    const confirm = vi.spyOn(api, "confirmOrder").mockResolvedValue({ order_id: "A", status: "confirmed" });
    await mount();
    const action = (id: string) => row(id).querySelector<HTMLButtonElement>('[data-test="order-confirm"]')!;
    action("A").click();
    await flush();
    expect(action("B").disabled).toBe(true);
    action("B").click();
    expect(confirm.mock.calls).toEqual([[{ company_id: "fixture-company", order_id: "A" }]]);
    resume({ orders: updated, total: 2 });
    await flush();
    expect(action("B").disabled).toBe(false);
    action("B").click();
    expect(confirm).toHaveBeenLastCalledWith({ company_id: "fixture-company", order_id: "B" });
    await flush();
  });

  it("holds only the exact order during uncertain cancellation and checks its recorded status without resending", async () => {
    const selected = { ...order("A"), status: "picked" };
    const unrelated = { ...order("B"), status: "imported" };
    vi.spyOn(api, "orders").mockResolvedValue({ orders: [selected, unrelated], total: 2 });
    const cancel = vi.spyOn(api, "cancelOrder").mockRejectedValueOnce(new ApiError("network", 0, "offline"));
    const read = vi.spyOn(api, "cancellationOrderLookup")
      .mockResolvedValueOnce({ orders: [{ ...selected, order_id: "OTHER", status: "cancelled" }] })
      .mockResolvedValueOnce({ orders: [{ ...selected, status: "return_pending" }] });
    await mount();
    row("A").querySelector<HTMLButtonElement>('[data-test="order-cancel"]')!.click();
    await flush();
    expect(row("A").querySelector("fieldset")?.hasAttribute("disabled")).toBe(true);
    expect(row("B").querySelector("fieldset")?.hasAttribute("disabled")).toBe(false);
    expect(row("B").querySelector<HTMLButtonElement>('[data-test="order-confirm"]')?.disabled).toBe(false);
    const check = root.querySelector<HTMLButtonElement>('[data-test="order-cancel-check"]')!;
    check.click();
    await flush();
    expect(root.querySelector('[data-test="order-cancel-pending"]')).not.toBeNull();
    check.click();
    await flush();
    expect(read.mock.calls).toEqual([["fixture-company", "A"], ["fixture-company", "A"]]);
    expect(cancel).toHaveBeenCalledTimes(1);
    expect(root.querySelector('[data-test="order-cancel-readback"]')?.textContent).toContain(t("orderCancelStagingObserved"));
    expect(root.querySelector('[data-test="order-cancel-pending"]')).toBeNull();
  });

  it.each([
    ["a different invoice", { invoice: "SIN-OTHER" }],
    ["a different destination", { destination: "other" }],
    ["a blank posting reference", { external_reference: "   " }],
  ])("keeps the previous state when an accounting reply contains %s", async (_label, mismatch) => {
    const sale = { ...order("A"), status: "dispatched", sales_invoice: "SIN-1" };
    vi.spyOn(api, "orders").mockResolvedValue({ orders: [sale], total: 1 });
    const invoice: Invoice = {
      order_id: "A", invoice: "SIN-1", delivery_note: "DN-1", currency: "EUR", total: "20.00",
      synchronization: { status: "needs_reconciliation", destination: "default", external_reference: null }, lines: [],
    };
    const confirmed = { invoice: invoice.invoice, status: "confirmed", destination: "default", external_reference: "EXT-SAVED" };
    const read = vi.spyOn(api, "getInvoice").mockResolvedValueOnce(invoice)
      .mockResolvedValueOnce({ ...invoice, synchronization: confirmed });
    const retry = vi.spyOn(api, "retryTransfer").mockResolvedValueOnce({ ...confirmed, ...mismatch });
    await mount();
    const button = (name: string) => row("A").querySelector<HTMLButtonElement>(`[data-test="${name}"]`)!;
    button("invoice-show").click();
    await flush();
    const earlier = row("A").querySelector<HTMLSelectElement>('[data-test="transfer-earlier"]')!;
    earlier.value = "posted";
    earlier.dispatchEvent(new Event("change"));
    await flush();
    const reference = row("A").querySelector<HTMLInputElement>('[data-test="transfer-reference"]')!;
    reference.value = "EXT-REVIEWED";
    reference.dispatchEvent(new Event("input"));
    await flush();
    button("transfer-retry").click();
    await flush();
    expect(retry).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      company_id: "fixture-company", invoice: "SIN-1", earlier_posting: "posted", external_reference: "EXT-REVIEWED",
    }));
    expect(earlier.value).toBe("");
    expect(button("transfer-retry").disabled).toBe(true);
    expect(row("A").querySelector('[data-test="transfer-unverified"]')).not.toBeNull();
    expect(row("A").querySelector('[data-test="invoice-external"]')).toBeNull();
    button("transfer-refresh").click();
    await flush();
    expect(read.mock.calls).toEqual([["fixture-company", "A", undefined], ["fixture-company", "A", undefined]]);
    expect(retry).toHaveBeenCalledTimes(1);
    expect(row("A").querySelector('[data-test="transfer-unverified"]')).toBeNull();
    expect(row("A").querySelector('[data-test="invoice-external"]')?.textContent).toContain("EXT-SAVED");
  });

  it("refreshes the list without sending an acknowledged order change again", async () => {
    const imported = { ...order("A"), status: "imported" };
    const list = vi.spyOn(api, "orders").mockResolvedValueOnce({ orders: [imported], total: 1 })
      .mockRejectedValueOnce(new ApiError("network", 0, "offline"))
      .mockResolvedValue({ orders: [order("A")], total: 1 });
    const confirm = vi.spyOn(api, "confirmOrder").mockResolvedValue({ order_id: "A", status: "confirmed" });
    await mount();
    const change = row("A").querySelector<HTMLButtonElement>('[data-test="order-confirm"]')!;
    change.click();
    await flush();
    expect(change.disabled).toBe(true);
    expect(root.querySelector('[data-test="orders-refresh-error"]')).not.toBeNull();
    root.querySelector<HTMLButtonElement>('[data-test="orders-refresh"]')!.click();
    await flush();
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(list).toHaveBeenCalledTimes(3);
    expect(root.querySelector('[data-test="orders-refresh-error"]')).toBeNull();
    expect(row("A").querySelector('[data-test="order-status"]')?.getAttribute("data-status")).toBe("confirmed");
  });

  it("opens serialized build completion without a redundant order reload, then refreshes after the actual acknowledgement", async () => {
    const buildOrder: Order = { ...order("A"), status: "assembling", work_order: "WO-A",
      build: { work_order: "WO-A", status: "picked", can_cancel: true, components: [], shortages: [], failures: [] } };
    const list = vi.spyOn(api, "orders").mockResolvedValueOnce({ orders: [buildOrder], total: 1 })
      .mockRejectedValueOnce(new ApiError("network", 0, "List temporarily unavailable"));
    vi.spyOn(api, "buildCompletionOptions").mockResolvedValue({ serial_mode: "serial" });
    const complete = vi.spyOn(api, "completeBuild").mockResolvedValue({
      work_order: "WO-A", device_serial: "SERIAL-01", status: "picked",
    });
    await mount();
    row("A").querySelector<HTMLButtonElement>('[data-test="build-complete"]')!.click();
    await flush();
    const input = row("A").querySelector<HTMLInputElement>('[data-test="build-serial-value"]')!;
    expect(input.matches(":disabled")).toBe(false);
    expect(list).toHaveBeenCalledTimes(1);
    expect(complete).not.toHaveBeenCalled();
    expect(root.querySelector('[data-test="orders-refresh-error"]')).toBeNull();
    input.value = "SERIAL-01";
    input.dispatchEvent(new Event("input"));
    await flush();
    row("A").querySelector<HTMLFormElement>('[data-test="build-serial-form"]')!.dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();
    expect(complete).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      company_id: "fixture-company", work_order: "WO-A", device_serial: "SERIAL-01",
    }));
    expect(list).toHaveBeenCalledTimes(2);
    expect(row("A").querySelector('[data-test="build-serial-confirmed"]')?.textContent).toContain("SERIAL-01");
    expect(root.querySelector('[data-test="orders-refresh-error"]')).not.toBeNull();
  });

  it("binds a quick pick to the just-read reservation IDs and amounts", async () => {
    const line = pick("A").lines[0];
    vi.spyOn(api, "pickList").mockResolvedValue({ lines: [
      { ...line, reservation_id: "first-reservation", quantity: 2 },
      { ...line, reservation_id: "second-reservation", quantity: 3 },
    ] });
    const confirm = vi.spyOn(api, "confirmPick").mockResolvedValue({ status: "picked" });
    await mount();
    row("A").querySelector<HTMLButtonElement>('[data-test="order-pick"]')!.click();
    await flush();
    expect(confirm).toHaveBeenCalledExactlyOnceWith({ company_id: "fixture-company", order_id: "A", picked: [
      { reservation_id: "first-reservation", location_id: line.location_id, sku: line.sku, quantity: 2 },
      { reservation_id: "second-reservation", location_id: line.location_id, sku: line.sku, quantity: 3 },
    ] });
  });

  it.each(["picking", "confirmed"] as const)(
    "reviews staged and remaining quantities before any write, even when the list status is %s",
    async status => {
      const fresh = { ...pick("A").lines[0], quantity: 2, reservation_id: "remaining-reservation" };
      vi.mocked(api.orders).mockResolvedValue({ orders: [{ ...order("A"), status }, order("B")], total: 2 });
      const read = vi.spyOn(api, "pickList").mockResolvedValue({
        lines: [fresh], picked: [{ ...fresh, quantity: 3, reservation_id: "staged-reservation" }],
      });
      const post = vi.spyOn(api, "confirmPick").mockResolvedValue({ status: "picked" });
      await mount();
      expect(row("A").querySelector('[data-test="pick-result-unconfirmed"]')).toBeNull();
      row("A").querySelector<HTMLButtonElement>('[data-test="order-pick"]')!.click();
      await flush();
      expect(read.mock.calls).toEqual([["fixture-company", "A"]]);
      expect(post).not.toHaveBeenCalled();
      expect(row("A").querySelector('[data-test="picked-line"]')?.textContent).toContain("× 3");
      expect(row("A").querySelector<HTMLInputElement>('[data-test="collect-qty"]')?.value).toBe("2");
      row("A").querySelector<HTMLButtonElement>('[data-test="pick-collected"]')!.click();
      await flush();
      expect(post).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
        order_id: "A", picked: [{ reservation_id: "remaining-reservation", location_id: "A-shelf", sku: "RAM-001", quantity: 2 }],
      }));
    },
  );

  it("does not submit a quick pick when an exact reservation reference is missing", async () => {
    const line = pick("A").lines[0];
    vi.spyOn(api, "pickList").mockResolvedValue({ lines: [{ ...line, reservation_id: " " }] });
    const confirm = vi.spyOn(api, "confirmPick").mockResolvedValue({ status: "picked" });
    await mount();
    row("A").querySelector<HTMLButtonElement>('[data-test="order-pick"]')!.click();
    await flush();
    expect(confirm).not.toHaveBeenCalled();
    expect(root.querySelector('[data-test="orders-error"]')).not.toBeNull();
  });

  it("closes a replaced pick reservation and requires a fresh read without another write", async () => {
    const line = pick("A").lines[0];
    const read = vi.spyOn(api, "pickList")
      .mockResolvedValueOnce({ lines: [{ ...line, reservation_id: "old-reservation" }] })
      .mockResolvedValueOnce({ lines: [{ ...line, reservation_id: "new-reservation", quantity: 1 }] });
    const send = vi.spyOn(api, "confirmPick").mockRejectedValue(new ApiError("pick_reservation_changed", 409, "Reservation changed"));
    await mount();
    button("A").click();
    await flush();
    row("A").querySelector<HTMLButtonElement>('[data-test="pick-collected"]')!.click();
    await flush();
    expect(root.querySelector('[data-test="orders-error"]')?.textContent).toContain(t("errors.pick_reservation_changed"));
    expect(row("A").querySelector('[data-test="pick-collected"]')).toBeNull();
    expect(send).toHaveBeenCalledTimes(1);
    button("A").click();
    await flush();
    expect(read).toHaveBeenCalledTimes(2);
    expect(row("A").querySelector<HTMLInputElement>('[data-test="collect-qty"]')?.value).toBe("1");
    expect(send).toHaveBeenCalledTimes(1);
  });

  it("closes an unconfirmed partial pick and shows staged and remaining quantities only after a fresh read", async () => {
    const line = pick("A").lines[0];
    const read = vi.spyOn(api, "pickList")
      .mockResolvedValueOnce({ lines: [{ ...line, reservation_id: "old-reservation" }] })
      .mockResolvedValueOnce({
        lines: [{ ...line, reservation_id: "remaining-reservation", quantity: 2 }],
        picked: [{ ...line, reservation_id: "staged-reservation", quantity: 3 }],
      });
    vi.mocked(api.orders).mockResolvedValueOnce({ orders: [order("A"), order("B")], total: 2 })
      .mockResolvedValue({ orders: [{ ...order("A"), status: "picking" }, order("B")], total: 2 });
    const send = vi.spyOn(api, "confirmPick").mockRejectedValue(new ApiError("network", 0, "Reply lost"));
    await mount();
    button("A").click();
    await flush();
    const qty = row("A").querySelector<HTMLInputElement>('[data-test="collect-qty"]')!;
    qty.value = "3";
    qty.dispatchEvent(new Event("input"));
    await flush();
    row("A").querySelector<HTMLButtonElement>('[data-test="pick-collected"]')!.click();
    await flush();

    expect(send).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      order_id: "A", picked: [expect.objectContaining({ reservation_id: "old-reservation", quantity: 3 })],
    }));
    expect(row("A").querySelector('[data-test="pick-collected"]')).toBeNull();
    expect(row("A").querySelector('[data-test="pick-result-unconfirmed"]')?.textContent).toBe(t("pickResultUnconfirmed"));
    const quick = (id: string) => row(id).querySelector<HTMLButtonElement>('[data-test="order-pick"]')!;
    expect(quick("A").disabled).toBe(true);
    expect(quick("B").disabled).toBe(false);
    expect(read).toHaveBeenCalledTimes(1);
    button("A").click();
    await flush();
    expect(read.mock.calls).toEqual([["fixture-company", "A"], ["fixture-company", "A"]]);
    expect(row("A").querySelector('[data-test="picked-line"]')?.textContent).toContain("× 3");
    expect(row("A").querySelector<HTMLInputElement>('[data-test="collect-qty"]')?.value).toBe("2");
    expect(quick("A").disabled).toBe(true);
    expect(send).toHaveBeenCalledTimes(1);
  });

  it("blocks an immediate quick-pick retry for only the order whose write outcome is unknown", async () => {
    const line = { ...pick("A").lines[0], reservation_id: "reservation-A" };
    const read = vi.spyOn(api, "pickList").mockResolvedValue({ lines: [line] });
    const post = vi.spyOn(api, "confirmPick").mockRejectedValue(new ApiError("server", 503, "No reply"));
    await mount();
    const quick = (id: string) => row(id).querySelector<HTMLButtonElement>('[data-test="order-pick"]')!;
    quick("A").click();
    await flush();
    expect(row("A").querySelector('[data-test="pick-result-unconfirmed"]')).not.toBeNull();
    expect(quick("A").disabled).toBe(true);
    expect(quick("B").disabled).toBe(false);
    quick("A").click();
    await flush();
    expect(read.mock.calls).toEqual([["fixture-company", "A"]]);
    expect(post).toHaveBeenCalledOnce();
  });

  it("keeps separate quantities when the same SKU is reserved twice on the same shelf", async () => {
    const line = pick("A").lines[0];
    vi.spyOn(api, "pickList").mockResolvedValue({ lines: [
      { ...line, reservation_id: "first-reservation", quantity: 2 },
      { ...line, reservation_id: "second-reservation", quantity: 3 },
    ] });
    const confirm = vi.spyOn(api, "confirmPick").mockResolvedValue({ status: "picking" });
    await mount();
    button("A").click();
    await flush();
    const inputs = [...row("A").querySelectorAll<HTMLInputElement>('[data-test="collect-qty"]')];
    inputs[0].value = "1";
    inputs[0].dispatchEvent(new Event("input"));
    await flush();
    expect(inputs.map(input => input.value)).toEqual(["1", "3"]);
    row("A").querySelector<HTMLButtonElement>('[data-test="pick-collected"]')!.click();
    await flush();
    expect(confirm).toHaveBeenCalledWith({ company_id: "fixture-company", order_id: "A", picked: [
      { reservation_id: "first-reservation", location_id: line.location_id, sku: line.sku, quantity: 1 },
      { reservation_id: "second-reservation", location_id: line.location_id, sku: line.sku, quantity: 3 },
    ] });
  });

  it("reviews the remaining staged shipment before asking for physical handoff", async () => {
    vi.mocked(api.orders).mockResolvedValue({ orders: [{ ...order("A"), status: "partially_dispatched" }], total: 1 });
    const read = vi.spyOn(api, "shipmentOptions")
      .mockResolvedValue({ lines: [{ item_code: "RAM-001", sku: "RAM-001", quantity: 2 }] });
    const send = vi.spyOn(api, "dispatchOrder").mockResolvedValue({ status: "dispatched", delivery_note: "DN-A" });
    await mount();
    row("A").querySelector<HTMLButtonElement>('[data-test="shipment-dispatch-remaining"]')!.click();
    await flush();

    expect(read.mock.calls).toEqual([["fixture-company", "A"]]);
    expect(send).not.toHaveBeenCalled();
    expect(Object.keys(sessionStorage).some(key => key.startsWith("smartstock:pending-shipment:"))).toBe(false);
    const form = row("A").querySelector<HTMLFormElement>('[data-test="shipment-quantities"]')!;
    expect(form.querySelector<HTMLInputElement>("input")?.value).toBe("2");
    form.dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();
    expect(send).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      order_id: "A", lines: [{ item_code: "RAM-001", quantity: 2 }],
    }));
  });

  it("retries an unconfirmed split shipment with the same reference and quantities after reload", async () => {
    vi.spyOn(api, "orders").mockResolvedValue({ orders: [{ ...order("A"), status: "picked" }], total: 1 });
    vi.spyOn(api, "shipmentOptions").mockResolvedValue({ lines: [{ item_code: "RAM-001", sku: "RAM-001", quantity: 5 }] });
    const send = vi.spyOn(api, "dispatchOrder").mockRejectedValueOnce(new ApiError("network", 0, "offline"))
      .mockResolvedValue({ status: "partially_dispatched", delivery_note: "DN-A" });
    await mount();
    row("A").querySelector<HTMLButtonElement>('[data-test="shipment-select"]')!.click();
    await flush();
    const form = row("A").querySelector<HTMLFormElement>('[data-test="shipment-quantities"]')!;
    const quantity = form.querySelector("input")!;
    quantity.value = "1";
    quantity.dispatchEvent(new Event("input"));
    await nextTick();
    form.dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();
    expect(send).toHaveBeenCalledTimes(1);
    const original = send.mock.calls[0][0];
    expect(original.lines).toEqual([{ item_code: "RAM-001", quantity: 1 }]);
    expect(original.operation_reference).toBeTruthy();
    app!.unmount();
    app = undefined;
    await mount();
    expect(row("A").querySelector<HTMLButtonElement>('[data-test="shipment-select"]')!.disabled).toBe(true);
    root.querySelector<HTMLButtonElement>('[data-test="shipment-retry"]')!.click();
    await flush();
    expect(send.mock.calls.map(([request]) => request)).toEqual([original, original]);
    expect(root.querySelector('[data-test="shipment-pending"]')).toBeNull();
  });

  it("blocks invalid pick quantities before sending and accepts a valid partial count", async () => {
    vi.spyOn(api, "pickList").mockResolvedValue(pick("A"));
    const confirm = vi.spyOn(api, "confirmPick").mockResolvedValue({ status: "picking" });
    await mount();
    button("A").click();
    await flush();
    const quantity = row("A").querySelector<HTMLInputElement>('[data-test="collect-qty"]')!;
    const confirmButton = row("A").querySelector<HTMLButtonElement>('[data-test="pick-collected"]')!;
    for (const invalid of ["", "-1", "1.5", "6"]) {
      quantity.value = invalid;
      quantity.dispatchEvent(new Event("input"));
      await flush();
      expect(quantity.getAttribute("aria-invalid")).toBe("true");
      expect(confirmButton.disabled).toBe(true);
    }
    quantity.value = "0";
    quantity.dispatchEvent(new Event("input"));
    await flush();
    expect(confirmButton.disabled).toBe(true);
    expect(confirm).not.toHaveBeenCalled();
    quantity.value = "2";
    quantity.dispatchEvent(new Event("input"));
    await flush();
    expect(confirmButton.disabled).toBe(false);
    confirmButton.click();
    await flush();
    expect(confirm).toHaveBeenCalledWith({ company_id: "fixture-company", order_id: "A", picked: [
      { location_id: "A-shelf", sku: "RAM-001", quantity: 2 },
    ] });
  });

  it("rejects duplicate scans ignoring case and allows a distinct serial", async () => {
    vi.spyOn(api, "pickList").mockResolvedValue({ lines: [{ ...pick("A").lines[0], requires_serials: true }] });
    const confirm = vi.spyOn(api, "confirmPick").mockResolvedValue({ status: "picking" });
    await mount();
    button("A").click();
    await flush();
    const scans = row("A").querySelector<HTMLTextAreaElement>('[data-test="pick-scan-serials"]')!;
    const confirmButton = row("A").querySelector<HTMLButtonElement>('[data-test="pick-collected"]')!;
    scans.value = "ITEM-01\nitem-01";
    scans.dispatchEvent(new Event("input"));
    await flush();
    expect(scans.getAttribute("aria-invalid")).toBe("true");
    expect(confirmButton.disabled).toBe(true);
    expect(confirm).not.toHaveBeenCalled();
    scans.value = "ITEM-01";
    scans.dispatchEvent(new Event("input"));
    await flush();
    expect(confirmButton.disabled).toBe(false);
    confirmButton.click();
    await flush();
    expect(confirm).toHaveBeenCalledWith({ company_id: "fixture-company", order_id: "A", picked: [
      { location_id: "A-shelf", sku: "RAM-001", quantity: 1, serial_numbers: ["ITEM-01"] },
    ] });
  });

  it("can reach orders after the first 100 and retry the requested page read", async () => {
    const fetch = vi.spyOn(api, "orders")
      .mockResolvedValueOnce({ orders: [order("FIRST")], total: 101 })
      .mockRejectedValueOnce(new ApiError("network", 0, "offline"))
      .mockResolvedValueOnce({ orders: [order("LAST")], total: 101 })
      .mockResolvedValueOnce({ orders: [order("FIRST")], total: 101 });
    await mount();
    root.querySelector<HTMLButtonElement>('[data-test="orders-next"]')!.click();
    await flush();
    expect(row("FIRST")).toBeDefined();
    expect(root.querySelector('[data-test="orders-refresh-error"]')).not.toBeNull();
    root.querySelector<HTMLButtonElement>('[data-test="orders-refresh"]')!.click();
    await flush();
    expect(row("LAST")).toBeDefined();
    expect(row("FIRST")).toBeUndefined();
    expect(root.querySelector<HTMLButtonElement>('[data-test="orders-next"]')!.disabled).toBe(true);
    root.querySelector<HTMLButtonElement>('[data-test="orders-prev"]')!.click();
    await flush();
    expect(row("FIRST")).toBeDefined();
    expect(fetch.mock.calls).toEqual([
      ["fixture-company", 1], ["fixture-company", 2], ["fixture-company", 2], ["fixture-company", 1],
    ]);
  });

  it.each([
    { dry: true, newOrders: 1, target: 2 },
    { dry: false, newOrders: 0, target: 2 },
    { dry: false, newOrders: 1, target: 1 },
  ])("refreshes page $target after an order import (preview: $dry, new: $newOrders)", async ({ dry, newOrders, target }) => {
    const list = vi.spyOn(api, "orders")
      .mockImplementation(async (_company, page = 1) => ({ orders: [order(page === 1 ? "FIRST" : "LAST")], page, total: 101 }));
    const save = vi.spyOn(api, "importOrders").mockResolvedValue({
      dry_run: dry, rows: 1, orders_new: newOrders, orders_duplicate: 1 - newOrders, orders_review: 0, problems: [],
    });
    await mount();
    root.querySelector<HTMLButtonElement>('[data-test="orders-next"]')!.click();
    await flush();
    expect(row("LAST")).toBeDefined();
    const file = root.querySelector<HTMLTextAreaElement>('[data-test="import-file"]')!;
    file.value = "synthetic order";
    file.dispatchEvent(new Event("input"));
    await nextTick();
    if (dry) root.querySelector<HTMLButtonElement>('[data-test="import-preview"]')!.click();
    else file.closest("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();
    expect(save).toHaveBeenCalledTimes(1);
    expect(list).toHaveBeenLastCalledWith("fixture-company", target);
    expect(row(target === 1 ? "FIRST" : "LAST")).toBeDefined();
    expect(root.querySelector('[data-test="import-result"]')).not.toBeNull();
  });

  it("finds an order beyond the current page and retries the same submitted reference", async () => {
    const list = vi.spyOn(api, "orders")
      .mockResolvedValueOnce({ orders: [order("FIRST")], page: 1, total: 101 })
      .mockRejectedValueOnce(new ApiError("network", 0, "offline"))
      .mockResolvedValueOnce({ orders: [order("LAST")], page: 1, total: 1 })
      .mockResolvedValueOnce({ orders: [order("FIRST")], page: 1, total: 101 });
    await mount();
    const search = root.querySelector<HTMLInputElement>('[data-test="orders-search"]');
    expect(search).not.toBeNull();
    search!.value = " LAST ";
    search!.dispatchEvent(new Event("input"));
    await nextTick();
    search!.closest("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();
    expect(row("FIRST")).toBeDefined();
    expect(list).toHaveBeenLastCalledWith("fixture-company", 1, "LAST");
    root.querySelector<HTMLButtonElement>('[data-test="orders-refresh"]')!.click();
    await flush();
    expect(row("LAST")).toBeDefined();
    expect(list).toHaveBeenLastCalledWith("fixture-company", 1, "LAST");
    expect(root.querySelector('[data-test="orders-page"]')).toBeNull();
    root.querySelector<HTMLButtonElement>('[data-test="orders-search-clear"]')!.click();
    await flush();
    expect(row("FIRST")).toBeDefined();
    expect(list).toHaveBeenLastCalledWith("fixture-company", 1);
  });

  it("filters by status and returns to the last valid page when an order leaves that status", async () => {
    const before = { ...order("LAST"), status: "imported" };
    const list = vi.spyOn(api, "orders")
      .mockResolvedValueOnce({ orders: [order("FIRST")], page: 1, total: 200 })
      .mockResolvedValueOnce({ orders: [before], page: 1, total: 101 })
      .mockResolvedValueOnce({ orders: [before], page: 2, total: 101 })
      .mockResolvedValueOnce({ orders: [], page: 2, total: 100 })
      .mockResolvedValueOnce({ orders: [{ ...before, order_id: "OTHER", external_order_id: "OTHER" }], page: 1, total: 100 });
    vi.spyOn(api, "confirmOrder").mockResolvedValue({ order_id: "LAST", status: "confirmed" });
    await mount();
    const status = root.querySelector<HTMLSelectElement>('[data-test="orders-status"]');
    expect(status).not.toBeNull();
    status!.value = "imported";
    status!.dispatchEvent(new Event("change"));
    await flush();
    root.querySelector<HTMLButtonElement>('[data-test="orders-next"]')!.click();
    await flush();
    expect(list).toHaveBeenLastCalledWith("fixture-company", 2, "", "imported");
    row("LAST").querySelector<HTMLButtonElement>('[data-test="order-confirm"]')!.click();
    await flush();
    expect(list).toHaveBeenLastCalledWith("fixture-company", 1, "", "imported");
    expect(row("OTHER")).toBeDefined();
    expect(root.querySelector('[data-test="orders-page"]')).toBeNull();
  });

  it("announces the matching total and exact range on a short last page", async () => {
    vi.spyOn(api, "orders")
      .mockResolvedValueOnce({ orders: [order("FIRST"), order("SECOND")], page: 1, page_size: 2, total: 3 })
      .mockResolvedValueOnce({ orders: [order("LAST")], page: 2, page_size: 2, total: 3 });
    await mount();
    const range = () => root.querySelector('[data-test="orders-range"]');
    expect(range()?.getAttribute("aria-live")).toBe("polite");
    expect(range()?.textContent).toBe("Bestellungen 1 bis 2 von 3");
    root.querySelector<HTMLButtonElement>('[data-test="orders-next"]')!.click();
    await flush();
    expect(range()?.textContent).toBe("Bestellung 3 von 3");
  });

  it("keeps orders usable while import reviews are delayed and retries only the review read", async () => {
    let rejectReview!: (error: ApiError) => void;
    const pending = new Promise<{ reviews: [] }>((_resolve, reject) => { rejectReview = reject; });
    const getReviews = vi.spyOn(api, "importReviews")
      .mockReturnValueOnce(pending)
      .mockResolvedValueOnce({ reviews: [{ review_id: "review-1", external_order_id: "BAD", row: 2, reason: "malformed", detail: "", source_ref: "fixture" }] });
    const list = vi.spyOn(api, "orders");
    await mount();
    expect(row("A")).toBeDefined();
    expect(button("A").disabled).toBe(false);
    rejectReview(new ApiError("network", 0, "offline"));
    await flush();
    expect(root.querySelector('[data-test="orders-refresh-error"]')).toBeNull();
    expect(button("A").disabled).toBe(false);
    root.querySelector<HTMLButtonElement>('[data-test="review-refresh"]')!.click();
    await flush();
    expect(getReviews).toHaveBeenCalledTimes(2);
    expect(list).toHaveBeenCalledTimes(1);
    expect(root.querySelector('[data-test="review-row"]')?.textContent).toContain("BAD");
  });

  it("does not overwrite pasted text with a file read that finishes late or send any import", async () => {
    const send = vi.spyOn(api, "importOrders");
    await mount();
    const picker = root.querySelector<HTMLInputElement>('[data-test="import-picker"]');
    expect(picker).not.toBeNull();
    let read!: (bytes: ArrayBuffer) => void;
    const pending = new Promise<ArrayBuffer>(done => { read = done; });
    Object.defineProperty(picker, "files", { value: [{ size: 10, arrayBuffer: () => pending }], configurable: true });
    picker!.dispatchEvent(new Event("change"));
    await flush();
    expect(root.querySelector<HTMLButtonElement>('[data-test="import-run"]')?.disabled).toBe(true);
    const text = root.querySelector<HTMLTextAreaElement>('[data-test="import-file"]')!;
    text.value = "manual draft";
    text.dispatchEvent(new Event("input"));
    read(new TextEncoder().encode("older file").buffer as ArrayBuffer);
    await flush();
    expect(text.value).toBe("manual draft");
    expect(root.querySelector<HTMLButtonElement>('[data-test="import-run"]')?.disabled).toBe(false);
    expect(send).not.toHaveBeenCalled();
  });

  it("states when the server returns only part of the import problem list", async () => {
    const result = {
      dry_run: true, rows: 102, orders_new: 0, orders_duplicate: 0, orders_review: 102,
      problems: Array.from({ length: 100 }, (_, i) => ({ row: i + 1, reason: "unmapped_sku" })),
      problems_total: 102,
    };
    vi.spyOn(api, "importOrders").mockResolvedValueOnce(result)
      .mockResolvedValueOnce({ ...result, problems_total: 100 });
    await mount();
    const text = root.querySelector<HTMLTextAreaElement>('[data-test="import-file"]')!;
    text.value = "synthetic file";
    text.dispatchEvent(new Event("input"));
    await nextTick();
    const preview = root.querySelector<HTMLButtonElement>('[data-test="import-preview"]')!;
    preview.click();
    await flush();
    expect(root.querySelector('[data-test="import-problem-limit"]')?.textContent).toMatch(/100.*102/);
    expect(root.querySelectorAll('[data-test="import-problem"]')).toHaveLength(100);
    preview.click();
    await flush();
    expect(root.querySelector('[data-test="import-problem-limit"]')).toBeNull();
  });

  it("can retry a failed second review page without reloading the orders list", async () => {
    const review = (id: string) => ({ review_id: id, external_order_id: id, row: 2, reason: "unmapped_sku", detail: "", source_ref: "fixture" });
    const list = vi.spyOn(api, "orders");
    const getReviews = vi.spyOn(api, "importReviews")
      .mockResolvedValueOnce({ reviews: [review("FIRST-REVIEW")], page: 1, page_size: 100, total: 101 })
      .mockRejectedValueOnce(new ApiError("network", 0, "offline"))
      .mockResolvedValueOnce({ reviews: [review("LAST-REVIEW")], page: 2, page_size: 100, total: 101 });
    await mount();
    const next = root.querySelector<HTMLButtonElement>('[data-test="review-next"]');
    expect(next).not.toBeNull();
    next!.click();
    await flush();
    expect(root.querySelector('[data-test="review-row"]')).toBeNull();
    expect(button("A").disabled).toBe(false);
    root.querySelector<HTMLButtonElement>('[data-test="review-refresh"]')!.click();
    await flush();
    expect(root.querySelector('[data-test="review-row"]')?.textContent).toContain("LAST-REVIEW");
    expect(getReviews.mock.calls.map(([, page]) => page)).toEqual([1, 2, 2]);
    expect(list).toHaveBeenCalledTimes(1);
  });

  it("associates an import validation message with the field and clears it when edited", async () => {
    vi.spyOn(api, "importOrders").mockRejectedValueOnce(new ApiError("validation_error", 400, "Invalid request.", {
      file_text: "Missing columns: sku",
    }));
    await mount();
    const file = root.querySelector<HTMLTextAreaElement>('[data-test="import-file"]')!;
    file.value = "broken header";
    file.dispatchEvent(new Event("input"));
    await nextTick();
    root.querySelector<HTMLButtonElement>('[data-test="import-preview"]')!.click();
    await flush();
    expect(file.getAttribute("aria-invalid")).toBe("true");
    const description = file.getAttribute("aria-describedby");
    expect(description).toBeTruthy();
    expect(root.querySelector("#" + description)?.textContent).toContain("Missing columns: sku");
    expect(root.querySelector('[data-test="orders-error"]')).toBeNull();
    file.value = "corrected header";
    file.dispatchEvent(new Event("input"));
    await flush();
    expect(file.hasAttribute("aria-invalid")).toBe(false);
    expect(root.querySelector("#" + description)).toBeNull();
  });

  it("keeps the draft and offers a read-only preview when an import reply is lost", async () => {
    const post = vi.spyOn(api, "importOrders")
      .mockRejectedValueOnce(new ApiError("network", 0, "offline"))
      .mockResolvedValueOnce({ dry_run: true, rows: 1, orders_new: 0, orders_duplicate: 1, orders_review: 0, problems: [] });
    await mount();
    const file = root.querySelector<HTMLTextAreaElement>('[data-test="import-file"]')!;
    file.value = "same seller file";
    file.dispatchEvent(new Event("input"));
    await nextTick();
    file.closest("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();
    expect(root.querySelector('[data-test="import-unconfirmed"]')).not.toBeNull();
    expect(file.value).toBe("same seller file");
    expect(post).toHaveBeenCalledTimes(1);
    root.querySelector<HTMLButtonElement>('[data-test="import-preview"]')!.click();
    await flush();
    expect(post.mock.calls.map(([payload]) => payload.dry_run)).toEqual(["0", "1"]);
    expect(post.mock.calls[1][0].file_text).toBe("same seller file");
    expect(root.querySelector('[data-test="import-unconfirmed"]')).toBeNull();
  });

  it("does not save when the tab's held import marker is corrupt", async () => {
    sessionStorage.setItem('smartstock:pending-seller-import:["fixture-company","fixture-user"]', "invalid marker");
    const post = vi.spyOn(api, "importOrders");
    await mount();
    const file = root.querySelector<HTMLTextAreaElement>('[data-test="import-file"]')!;
    file.value = "test seller file";
    file.dispatchEvent(new Event("input"));
    await nextTick();
    expect(root.querySelector('[data-test="import-hold-storage"]')).not.toBeNull();
    expect(root.querySelector<HTMLButtonElement>('[data-test="import-run"]')?.disabled).toBe(true);
    file.closest("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();
    expect(post).not.toHaveBeenCalled();
  });

  it("shows the affected order reference only when the import preview identified it", async () => {
    vi.spyOn(api, "importOrders").mockResolvedValueOnce({
      dry_run: true, rows: 2, orders_new: 0, orders_duplicate: 0, orders_review: 2, problems_total: 2,
      problems: [
        { row: 5, order_id: "AFFECTED-9", reason: "unmapped_sku" },
        { row: 6, order_id: "", reason: "malformed" },
      ],
    });
    await mount();
    const file = root.querySelector<HTMLTextAreaElement>('[data-test="import-file"]')!;
    file.value = "synthetic file";
    file.dispatchEvent(new Event("input"));
    await nextTick();
    root.querySelector<HTMLButtonElement>('[data-test="import-preview"]')!.click();
    await flush();
    const visible = [...root.querySelectorAll('[data-test="import-problem"]')];
    expect(visible[0].querySelector('[data-test="import-problem-ref"]')?.textContent).toContain("AFFECTED-9");
    expect(visible[1].querySelector('[data-test="import-problem-ref"]')).toBeNull();
  });

  it("lets staff manually check for new reviews without reloading orders", async () => {
    const entry = { review_id: "new-review", external_order_id: "NEW-PROBLEM", row: 5, reason: "unmapped_sku", detail: "", source_ref: "fixture" };
    const getReviews = vi.spyOn(api, "importReviews").mockResolvedValueOnce({ reviews: [] })
      .mockResolvedValueOnce({ reviews: [entry], page: 1, page_size: 100, total: 1 });
    const list = vi.spyOn(api, "orders");
    await mount();
    expect(root.querySelector('[data-test="review-empty"]')).not.toBeNull();
    const refresh = root.querySelector<HTMLButtonElement>('[data-test="review-refresh"]')!;
    refresh.click();
    await flush();
    expect(root.querySelector('[data-test="review-empty"]')).toBeNull();
    expect(root.querySelector('[data-test="review-ref"]')?.textContent).toBe("NEW-PROBLEM");
    expect(getReviews.mock.calls.map(([, page]) => page)).toEqual([1, 1]);
    expect(list).toHaveBeenCalledTimes(1);
  });

  it("can close a loading list without opening it again when the request finishes", async () => {
    const waiting = delayed();
    const request = vi.spyOn(api, "pickList").mockReturnValue(waiting.reply);
    await mount();
    button("A").click();
    button("A").click();
    waiting.resolve(pick("A"));
    await flush();
    expect(request).toHaveBeenCalledTimes(1);
    expect(row("A").querySelector('[data-test="picklist"]')).toBeNull();
  });
});
