import { createApp, nextTick, ref, computed, type App } from "vue";
import { afterEach, expect, it, vi } from "vitest";
import { api, type Order, type RepairDetail, type SalesQuote } from "./api";
import { locale } from "./i18n";
import { canViewProfit, estimate, lockedRate, profitAccess } from "./profit";
import { internationalPhone, orderSummary, quoteSummary, repairSummary } from "./whatsapp";
import WhatsAppShare from "./WhatsAppShare.vue";
import Quotes from "./Quotes.vue";
import PCBuilder from "./PCBuilder.vue";

const root = document.createElement("div");
let app: App | undefined;
afterEach(() => {
  app?.unmount();
  app = undefined;
  vi.restoreAllMocks();
  locale.value = "de";
});

const quote: SalesQuote = {
  quote_id: "Q-1", customer_id: "customer", price_list_id: null, currency: "USD",
  total: "1250.00", valid_until: "2026-12-01", order_id: null, locked_rate: "2",
  lines: [{sku: "CPU & RAM + SSD", product_id: "p", unit_price: "625", quantity: 2}],
};

it("normalizes only explicit international numbers", () => {
  expect(internationalPhone("٠٠٩٧٠ (٥٩) ۱۲۳-۴۵۶۷")).toBe("970591234567");
  expect(internationalPhone("+49 30.123456")).toBe("4930123456");
  for (const value of ["", "0591234567", "49123456789", "+000", "+1x23456789", "+1234567890123456"])
    expect(internationalPhone(value)).toBe("");
});

it("opens an Arabic prefilled WhatsApp link in German UI, prompting each time for local numbers", () => {
  const open = vi.spyOn(window, "open").mockReturnValue(null);
  const prompt = vi.spyOn(window, "prompt").mockReturnValueOnce("+49 30123456").mockReturnValueOnce(null);
  app = createApp(WhatsAppShare, {phone: "030123456", summary: quoteSummary(quote, "2026-12-15")});
  app.mount(root);
  root.querySelector("button")!.click();
  root.querySelector("button")!.click();
  expect(open).toHaveBeenCalledTimes(1);
  expect(prompt).toHaveBeenCalledTimes(2);
  expect(open).toHaveBeenCalledWith(expect.any(String), "_blank", "noopener,noreferrer");
  const url = new URL(String(open.mock.calls[0][0]));
  expect(url.origin + url.pathname).toBe("https://wa.me/4930123456");
  const message = url.searchParams.get("text");
  for (const part of ["Q-1", "CPU & RAM + SSD × 2", "1,250.00 USD", "منتهي الصلاحية"]) expect(message).toContain(part);
  expect(quoteSummary({...quote, order_id: "order"}, "2026-12-15").status).toContain("تحويله");
});

it("shares only confirmed orders and cleared finished builds", () => {
  const order = {display_code: "ORD-1", status: "confirmed", sale: {total: "80", currency: "EUR"},
    notes: "private", lines: [{seller_sku: "PC", quantity: 1}]} as Order;
  expect(orderSummary(order)?.reference).toBe("ORD-1");
  expect(JSON.stringify(orderSummary(order))).not.toContain("private");
  order.status = "picked";
  expect(orderSummary(order)).toBeUndefined();
  order.build = {status: "completed"} as Order["build"];
  expect(orderSummary(order)).toBeUndefined();
  order.ready_for_pickup = true;
  expect(orderSummary(order)?.status).toBe("جاهز للاستلام");
  order.status = "dispatched";
  expect(orderSummary(order)).toBeUndefined();
});

it("requires an invoice and shares only the repaired device and customer charges", () => {
  const repair = {display_code: "MNT-5", device: "Laptop", status: "ready", diagnosis: "internal", parts_cost: "999"} as RepairDetail;
  expect(repairSummary(repair)).toBeUndefined();
  repair.invoice = "INV-5";
  expect(repairSummary(repair)).toBeUndefined();
  repair.invoice_summary = {total: "50", currency: "ILS", items: [{name: "Service", quantity: 1}]};
  const summary = repairSummary(repair);
  expect(summary?.items.map(i => i.name)).toEqual(["Laptop", "Service"]);
  expect(summary?.total).toBe("50");
  expect(JSON.stringify(summary)).not.toMatch(/999|internal/);
});

it("rounds draft prices per unit and costs once, handles break-even, missing values and zero sales", () => {
  const input = {currency: "USD", rate: "2", lines: [{price: "1.01", cost: "1.00", quantity: 2}]};
  expect(estimate(input)).toEqual({amount: "0.02", percent: "1.96%", loss: false});
  expect(estimate({...input, net: 1})?.loss).toBe(false);
  expect(estimate({...input, net: 0})).toEqual({amount: "−1.00", percent: "—", loss: true});
  expect(estimate({...input, rate: null})).toBeNull();
  expect(estimate({...input, lines: [{quantity: 1, cost: null, price: 10}]})).toBeNull();
  expect(lockedRate(quote, "ILS")).toBe("2");
  expect(lockedRate({...quote, base_currency: "EUR"}, "ILS")).toBeNull();
});

async function flush() {
  for (let i = 0; i < 8; i++) await Promise.resolve();
  await nextTick();
}
async function change(selector: string, value: string) {
  const field = root.querySelector<HTMLInputElement>(selector)!;
  field.value = value;
  field.dispatchEvent(new Event(field.tagName === "SELECT" ? "change" : "input"));
  await flush();
}

it("shows saved and live quote margins to management and clears them on role changes", async () => {
  locale.value = "ar";
  vi.spyOn(api, "currencies").mockResolvedValue({base_currency: "ILS", sales_currency: "ILS", purchase_currency: "ILS", currencies: ["ILS", "USD"], rate: "2"});
  vi.spyOn(api, "catalog").mockResolvedValue({products: [{product_id: "p", name: "PC", sku: "PC", active: true, unit_code: "pcs"}], total: 1});
  vi.spyOn(api, "sales").mockResolvedValue({business_date: "2026-12-15", quotes: [quote], customers: [],
    pricing: {p: {cost: 1000, price: 1250}}, price_lists: [{price_list_id: "promo", title: "Promo", prices: {p: "900"}}]});
  const role = ref("Administrator");
  app = createApp(Quotes, {companyId: "a"});
  app.provide(profitAccess, computed(() => canViewProfit(role.value))).mount(root);
  await flush();
  expect(root.textContent).toContain("250.00 USD (20.00%)");
  await change("[data-test=quote-product]", "p");
  root.querySelector<HTMLButtonElement>("[data-test=quote-line-add]")!.click();
  await flush();
  expect(root.textContent).toContain("250.00 ILS (20.00%)");
  await change("[data-test=quote-select-price-list]", "promo");
  root.querySelector<HTMLButtonElement>("[data-test=quote-source-confirm]")!.click();
  await flush();
  expect(root.textContent).toContain("−100.00 ILS");
  await change("[data-test=quote-currency]", "USD");
  expect(root.textContent).toContain("−50.00 USD");
  expect(root.querySelector("[data-test=below-cost]")).toBeTruthy();
  role.value = "Warehouse Employee";
  await flush();
  expect(root.querySelector("[data-test=profit]")).toBeNull();
  expect(canViewProfit("Viewer")).toBe(false);
});

it("updates the Owner's PC estimate with quantities and the locked exchange rate", async () => {
  vi.spyOn(api, "pcWorkspace").mockResolvedValue({base: "ILS", customers: [], devices: [],
    products: [{product_id: "p", name: "RAM", sku: "RAM", available: 3, cost: 160}],
    orders: [{order_id: "o", sku: "PC", price: 100, currency: "USD", locked_rate: "2", customer: "Customer",
      reference: "ORD", components: [{product_id: "p", quantity: 1}]}]});
  app = createApp(PCBuilder, {company: "a", caps: ["configure_pc"]});
  app.provide(profitAccess, computed(() => canViewProfit("Owner"))).mount(root);
  const panel = root.querySelector("details")!;
  panel.open = true;
  panel.dispatchEvent(new Event("toggle"));
  await flush();
  await change("[data-test=pc-order]", "o");
  expect(root.textContent).toContain("20.00 USD (20.00%)");
  await change("input[type=number]", "2");
  expect(root.textContent).toContain("−60.00 USD (−60.00%)");
  expect(root.querySelector("[data-test=below-cost]")).toBeTruthy();
});
