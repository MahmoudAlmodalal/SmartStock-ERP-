import { createApp, nextTick, type App } from "vue";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, type Order } from "./api";
import CustomerPayment from "./CustomerPayment.vue";
import { t } from "./i18n";

const sample: Order = {
  order_id: "A", external_order_id: "A", seller_account: "Store", marketplace: "DE",
  status: "partially_dispatched", sales_order: "SO-A", shipments: [], shortages: [], lines: [],
  currency: "EUR", total_amount: "100.00", paid_amount: "10.00",
  outstanding_amount: "90.00", payment_status: "partial",
};

describe("standalone terminal receipt", () => {
  const original = HTMLDialogElement.prototype.showModal;
  let app: App;
  let root: HTMLDivElement;
  const find = (selector: string) => root.querySelector<HTMLInputElement>(selector)!;
  const submit = () => find('button[type="submit"]');
  const confirm = () => find('[data-test="terminal-confirmed"]');
  const reference = '[data-test="terminal-reference"]';
  const amount = '[data-test="payment-amount"]';
  async function set(selector: string, value: string) {
    const el = find(selector);
    el.value = value;
    el.dispatchEvent(new Event(selector === "select" ? "change" : "input"));
    await nextTick();
  }
  function mount(order: Order) {
    root = document.createElement("div");
    document.body.appendChild(root);
    app = createApp(CustomerPayment, { order, companyId: "company", label: "SO-A" });
    app.mount(root);
  }

  beforeEach(() => { HTMLDialogElement.prototype.showModal = vi.fn(); });
  afterEach(() => {
    app.unmount();
    root.remove();
    vi.restoreAllMocks();
    HTMLDialogElement.prototype.showModal = original;
  });

  it("hides terminal settlement without a configured billed balance", () => {
    mount(sample);
    expect(find('option[value="card_terminal"]')).toBeNull();
  });

  it("keeps a one-cent residual precise across the supported input range", async () => {
    mount({ ...sample, outstanding_amount: "99999999999999.99" });
    await set(amount, "99999999999999,98");
    expect(find('[aria-live="polite"] bdi').textContent).toBe("0,01 EUR");
  });

  it("caps card payment at the invoiced balance and invalidates old confirmations", async () => {
    mount({ ...sample, terminal_due: "30.00" });
    await set("select", "card_terminal");
    await set(amount, "31");
    await set(reference, "TX-01");
    expect(confirm().disabled).toBe(true);
    find('[data-test="payment-full"]').click();
    await nextTick();
    expect(find(amount).value).toBe("30.00");
    await set(reference, "1111-2222-3333-4444");
    expect(confirm().disabled).toBe(true);
    await set(reference, "TX-01");
    expect(submit().disabled).toBe(true);
    confirm().click();
    await nextTick();
    expect(submit().disabled).toBe(false);
    await set(amount, "20,50");
    expect(submit().disabled).toBe(true);
    confirm().click();
    await nextTick();
    await set(reference, "TX-02");
    expect(confirm().checked).toBe(false);
    expect(submit().disabled).toBe(true);
  });

  it("replays one confirmed operation after an uncertain submission", async () => {
    const post = vi.spyOn(api, "recordCustomerPayment")
      .mockRejectedValueOnce(new ApiError("operation_unconfirmed", 0, "Unknown"))
      .mockRejectedValueOnce(new ApiError("terminal_duplicate", 409, "Duplicate"));
    mount({ ...sample, terminal_due: "30.00" });
    await set("select", "card_terminal");
    await set(amount, "20,50");
    await set(reference, "TX-01");
    confirm().click();
    await nextTick();
    const send = async () => {
      find("form").dispatchEvent(new Event("submit", { cancelable: true }));
      await Promise.resolve();
      await nextTick();
    };
    await send();
    expect(post).toHaveBeenCalledWith({
      company_id: "company", order_id: "A", operation_reference: expect.any(String),
      amount: "20.50", payment_method: "card_terminal", reference_number: "TX-01", terminal_confirmed: true,
    });
    expect(find("fieldset").disabled).toBe(true);
    await send();
    expect(post.mock.calls[0]).toEqual(post.mock.calls[1]);
    expect(root.textContent).toContain(t("errors.terminal_duplicate"));
  });
});
