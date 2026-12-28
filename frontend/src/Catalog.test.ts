import { createApp, nextTick, type App } from "vue";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, type Product, type SupplierOrder } from "./api";
import Catalog from "./Catalog.vue";
import { applyLocale, locale, translate } from "./i18n";

vi.mock("./InventoryTrace.vue", () => ({ default: { render: () => null } }));
vi.mock("./Replenishment.vue", () => ({ default: { render: () => null } }));

const products: Product[] = ["A", "B"].map((sku) => ({
  product_id: sku, sku, name: "Product " + sku, active: true, unit_code: "pcs",
}));
type Detail = Awaited<ReturnType<typeof api.product>>;
const detail = (index: number): Detail => ({ ...products[index], approved_rate: null });

function pending() {
  let resolve!: (data: Detail) => void;
  let reject!: (error: ApiError) => void;
  const promise = new Promise<Detail>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

const flush = async () => {
  for (let i = 0; i < 10; i++) await Promise.resolve();
  await nextTick();
};
let app: App;
let root: HTMLDivElement;
async function tab(name: string) {
  root.querySelector<HTMLButtonElement>(`[data-test="catalog-tab-${name}"]`)!.click();
  await flush();
  expect(root.querySelectorAll('[role="tabpanel"]')).toHaveLength(1);
  expect(root.querySelector('[role="tabpanel"]')?.id).toBe("catalog-panel-" + name);
}
async function openEdit(productIndex: number) {
  root.querySelectorAll<HTMLButtonElement>('[data-test="edit-product"]')[productIndex].click();
  await flush();
}

const formValue = () => root.querySelector<HTMLInputElement>('[data-test="edit-name"]')?.value;

describe("catalog product editor", () => {
  beforeEach(async () => {
    vi.spyOn(api, "catalog").mockResolvedValue({ products, total: products.length });
    vi.spyOn(api, "warehouses").mockResolvedValue({ warehouses: [] });
    vi.spyOn(api, "listCounts").mockResolvedValue({ counts: [] });
    vi.spyOn(api, "suppliers").mockResolvedValue({ suppliers: [] });
    vi.spyOn(api, "supplierOrders").mockResolvedValue({ orders: [] });
    root = document.createElement("div");
    app = createApp(Catalog, { companyId: "company", userLogin: "admin" });
    app.mount(root);
    await flush();
  });
  afterEach(() => {
    app.unmount();
    vi.restoreAllMocks();
  });

  it("shows only the selected workflow and keeps count validation inside its panel", async () => {
    expect(root.querySelectorAll('[role="tab"]')).toHaveLength(7);
    expect(root.querySelector('[aria-selected="true"]')?.id).toBe("catalog-tab-products");
    expect(root.querySelector('[data-test="count-form"]')).toBeNull();
    await tab("count");
    expect(root.querySelector('[data-test="catalog-search"]')).toBeNull();
    root.querySelector('[data-test="count-form"]')!.dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();
    expect(root.querySelector('[data-test="count-invalid"]')).not.toBeNull();
    for (const name of ["orders", "suppliers", "shelves", "add", "trace", "products"]) {
      await tab(name);
      expect(root.querySelector('[role="alert"]')).toBeNull();
      expect(root.querySelector('[data-test="count-form"]')).toBeNull();
    }
    await tab("count");
    expect(root.querySelector('[data-test="count-invalid"]')).not.toBeNull();
    expect(api.catalog).toHaveBeenCalledTimes(1);
    expect(api.supplierOrders).toHaveBeenCalledTimes(1);
  });

  it("keeps a late product failure in Products even when permission is denied", async () => {
    const request = pending();
    vi.spyOn(api, "product").mockReturnValueOnce(request.promise);
    await openEdit(0);
    await tab("add");
    request.reject(new ApiError("permission_denied", 403, "Denied"));
    await flush();
    expect(root.querySelector('[role="alert"]')).toBeNull();
    expect(root.querySelector('[data-test="product-sku"]')).not.toBeNull();
    await tab("products");
    expect(root.querySelector('[role="tabpanel"] [data-test="catalog-error"]')).not.toBeNull();
  });

  it("keeps a unit barcode distinct from carton scans and reads Arabic whole counts", async () => {
    vi.spyOn(api, "product").mockResolvedValue({ ...detail(0), revision: "v1", barcode: "UNIT",
      tracking: "none", carton: { barcode: "", units: 0 } });
    const update = vi.spyOn(api, "updateProduct").mockResolvedValue({ ...products[0], carton: { barcode: "BOX", units: 20 } });
    await openEdit(0);
    const set = (key: string, value: string) => {
      const field = root.querySelector<HTMLInputElement>(`[data-test="carton-${key}"]`)!;
      field.value = value;
      field.dispatchEvent(new Event("input"));
    };
    const submit = () => root.querySelector('[data-test="edit-form"]')!.dispatchEvent(new Event("submit"));
    set("barcode", "unit");
    set("units", "٢٠");
    submit();
    expect(update).not.toHaveBeenCalled();
    set("barcode", "BOX");
    submit();
    await flush();
    expect(update).toHaveBeenCalledWith(expect.objectContaining({ barcode: "UNIT", revision: "v1", carton: { barcode: "BOX", units: 20 } }));
  });

  it("saves exact keypad product rates and rejects ambiguous or overprecision amounts", async () => {
    vi.spyOn(api, "product").mockResolvedValue({ ...detail(0), approved_rate: "10.00", sales_rate: "20.00" });
    const update = vi.spyOn(api, "updateProduct").mockResolvedValue(products[0]);
    await openEdit(0);
    const set = (key: string, value: string) => {
      const field = root.querySelector<HTMLInputElement>(`[data-test="edit-${key}"]`)!;
      field.value = value;
      field.dispatchEvent(new Event("input"));
      return field;
    };
    const submit = () => root.querySelector('[data-test="edit-form"]')!.dispatchEvent(new Event("submit"));
    const receipt = set("rate", "");
    await flush();
    submit();
    expect(receipt.getAttribute("aria-invalid")).toBe("true");
    const sales = set("sales-rate", "١٥٬٥٠");
    set("rate", "٩٫٢٥");
    await flush();
    submit();
    expect(sales.getAttribute("aria-invalid")).toBe("true");
    set("sales-rate", "١٥٫٥٠١");
    submit();
    expect(update).not.toHaveBeenCalled();
    set("sales-rate", "۱۵٫۵۰");
    submit();
    await flush();
    expect(update).toHaveBeenCalledTimes(1);
    expect(update.mock.calls[0][0]).toMatchObject({ product_id: "A", approved_rate: "9.25", sales_rate: "15.50" });
  });

  it("allows a product name change without inventing an optional receipt rate", async () => {
    vi.spyOn(api, "product").mockResolvedValue(detail(0));
    const update = vi.spyOn(api, "updateProduct").mockResolvedValue(products[0]);
    await openEdit(0);
    const name = root.querySelector<HTMLInputElement>('[data-test="edit-name"]')!;
    name.value = "New name";
    name.dispatchEvent(new Event("input"));
    root.querySelector('[data-test="edit-form"]')!.dispatchEvent(new Event("submit"));
    await flush();
    expect(update).toHaveBeenCalledTimes(1);
    expect(update.mock.calls[0][0]).toMatchObject({ product_id: "A", name: "New name" });
    expect(update.mock.calls[0][0]).not.toHaveProperty("approved_rate");
  });

  it("blocks a stale product edit until the same product is explicitly reloaded", async () => {
    const read = vi.spyOn(api, "product")
      .mockResolvedValueOnce({ ...detail(0), sales_rate: "15.50", revision: "old" })
      .mockResolvedValueOnce({ ...detail(0), sales_rate: "17.50", revision: "new" });
    const update = vi.spyOn(api, "updateProduct")
      .mockRejectedValueOnce(new ApiError("idempotency_conflict", 409, "Changed"))
      .mockResolvedValueOnce(products[0]);
    await openEdit(0);
    const sales = () => root.querySelector<HTMLInputElement>('[data-test="edit-sales-rate"]')!;
    sales().value = "99.00";
    sales().dispatchEvent(new Event("input"));
    const submit = () => root.querySelector('[data-test="edit-form"]')!.dispatchEvent(new Event("submit"));
    submit();
    await flush();
    expect(root.querySelector('[data-test="edit-product-conflict"]')).not.toBeNull();
    expect(sales().value).toBe("99.00");
    expect(update.mock.calls[0][0]).toMatchObject({ revision: "old", sales_rate: "99.00" });
    submit();
    expect(update).toHaveBeenCalledTimes(1);
    expect(read).toHaveBeenCalledTimes(1);
    root.querySelector<HTMLButtonElement>('[data-test="edit-product-reload"]')!.click();
    await flush();
    expect(read).toHaveBeenNthCalledWith(2, "company", "A");
    expect(root.querySelector('[data-test="edit-product-conflict"]')).toBeNull();
    expect(sales().value).toBe("17.50");
    sales().value = "18.00";
    sales().dispatchEvent(new Event("input"));
    submit();
    await flush();
    expect(update.mock.calls[1][0]).toMatchObject({ revision: "new", sales_rate: "18.00" });
  });

  it("requires an explicit agreed price and replays that same priced draft after reload", async () => {
    expect(root.querySelector('[data-test="supplier-agreement-mode"]')).toBeNull();
    vi.mocked(api.supplierOrders).mockResolvedValue({ orders: [], pricing_currency: "EUR" });
    vi.mocked(api.suppliers).mockResolvedValue({ suppliers: [{ supplier_id: "supplier-1", name: "Supplier", email: "", active: true }] });
    const saved: SupplierOrder = {
      order_id: "priced-fixture", supplier_id: "supplier-1", supplier: "Supplier", product_id: "A", quantity: 6,
      lines: [{ product_id: "A", quantity: 6 }], status: "draft", location_id: null, stock_entry: null,
      invoice_amount: null, invoice_reference: null,
    };
    const request = vi.spyOn(api, "createSupplierOrder").mockResolvedValueOnce({} as SupplierOrder).mockResolvedValueOnce(saved);
    const key = 'smartstock:pending-supplier-draft:' + JSON.stringify(["company", "admin"]);
    const reload = async () => {
      app.unmount();
      app = createApp(Catalog, { companyId: "company", userLogin: "admin" });
      app.mount(root);
      await flush();
    await tab("orders");
    };
    const set = (test: string, value: string, event = "input") => {
      const field = root.querySelector<HTMLInputElement>(`[data-test="${test}"]`)!;
      field.value = value;
      field.dispatchEvent(new Event(event));
    };
    const submit = () => root.querySelector('[data-test="supplier-order-form"]')!.dispatchEvent(new Event("submit"));
    try {
      await reload();
      const mode = root.querySelector<HTMLInputElement>('[data-test="supplier-agreement-mode"]')!;
      mode.checked = true;
      mode.dispatchEvent(new Event("change"));
      set("order-supplier", "supplier-1", "change");
      set("order-product", "A", "change");
      set("order-qty", "6");
      await flush();
      set("supplier-agreement-rate", "99.00");
      set("order-product", "B", "change");
      await flush();
      expect(root.querySelector<HTMLInputElement>('[data-test="supplier-agreement-rate"]')!.value).toBe("");
      set("order-product", "A", "change");
      await flush();
      set("supplier-agreement-rate", "١٠٠٫٠٠٠٠١");
      submit();
      expect(request).not.toHaveBeenCalled();
      set("supplier-agreement-rate", "١٠٠٫٠٠٠٠");
      submit();
      await flush();
      const first = request.mock.calls[0][0];
      expect(first).toMatchObject({ company_id: "company", agreed_currency: "EUR", supplier_id: "supplier-1",
        lines: [{ product_id: "A", quantity: 6, agreed_unit_rate: "100.0000" }] });
      expect(root.querySelector('[data-test="supplier-draft-pending"]')?.textContent).toContain("100.0000 EUR");
      // Configuration removal should not strip prices or mint another retry reference.
      vi.mocked(api.supplierOrders).mockResolvedValue({ orders: [] });
      await reload();
      root.querySelector<HTMLButtonElement>('[data-test="supplier-draft-retry"]')!.click();
      await flush();
      expect(request.mock.calls).toEqual([[first], [first]]);
      expect(sessionStorage.getItem(key)).toBeNull();
    } finally {
      sessionStorage.removeItem(key);
    }
  });

  it("does not let an older supplier list erase an acknowledged new draft", async () => {
    const supplier = { supplier_id: "supplier-1", name: "Synthetic draft supplier", email: "", active: true };
    const saved: SupplierOrder = {
      order_id: "new-supplier-draft", supplier_id: supplier.supplier_id, supplier: supplier.name,
      product_id: "A", quantity: 6, lines: [{ product_id: "A", quantity: 6 }],
      status: "draft", location_id: null, stock_entry: null, invoice_amount: null, invoice_reference: null,
    };
    let returnOldList!: (result: Awaited<ReturnType<typeof api.supplierOrders>>) => void;
    const oldList = new Promise<Awaited<ReturnType<typeof api.supplierOrders>>>(resolve => { returnOldList = resolve; });
    const lists = vi.mocked(api.supplierOrders);
    lists.mockResolvedValueOnce({ orders: [] }).mockReturnValueOnce(oldList).mockResolvedValue({ orders: [saved] });
    vi.mocked(api.suppliers).mockResolvedValue({ suppliers: [supplier] });
    const createSupplier = vi.spyOn(api, "addSupplier").mockResolvedValue(supplier);
    const createOrder = vi.spyOn(api, "createSupplierOrder").mockResolvedValue(saved);
    const set = (test: string, value: string, event = "input") => {
      const field = root.querySelector<HTMLInputElement>(`[data-test="${test}"]`)!;
      field.value = value;
      field.dispatchEvent(new Event(event));
    };
    await tab("suppliers");
    set("supplier-name", supplier.name);
    root.querySelector<HTMLButtonElement>('[data-test="supplier-add"]')!.form!.dispatchEvent(new Event("submit"));
    await vi.waitFor(() => expect(lists).toHaveBeenCalledTimes(3));
    expect(createSupplier).toHaveBeenCalledTimes(1);
    await tab("orders");
    set("order-supplier", supplier.supplier_id, "change");
    set("order-product", "A", "change");
    set("order-qty", "6");
    if (root.querySelector('[data-test="order-unit-cost"]')) set("order-unit-cost", "10");
    await flush();
    root.querySelector('[data-test="supplier-order-form"]')!.dispatchEvent(new Event("submit"));
    await vi.waitFor(() => expect(root.querySelector('[data-test="supplier-order"]')?.textContent).toContain(supplier.name));
    expect(createOrder).toHaveBeenCalledTimes(1);
    await vi.waitFor(() => expect(lists).toHaveBeenCalledTimes(4));
    returnOldList({ orders: [], pricing_currency: "USD", amendment_proposals: true });
    await flush();
    expect(root.querySelector('[data-test="supplier-order"]')?.textContent).toContain("A × 6");
    expect(root.querySelector('[data-test="supplier-draft-saved"]')).not.toBeNull();
    expect(root.querySelector('[data-test="supplier-agreement-mode"]')).toBeNull();
    expect(createOrder).toHaveBeenCalledTimes(1);
  });

  it("shows verified partial invoice balances only for an enabled order and only on a read", async () => {
    const order: SupplierOrder = {
      order_id: "partial-order", supplier_id: "synthetic-supplier", supplier: "Synthetic supplier", product_id: "A",
      quantity: 10, status: "partial", lines: [{ product_id: "A", quantity: 10, received_quantity: 6, sku: "SKU-A" }],
      location_id: null, stock_entry: "RECEIPT-1", invoice_amount: null, invoice_reference: null,
      partial_bill_review_available: true,
    };
    vi.mocked(api.supplierOrders).mockResolvedValue({ orders: [order, { ...order, order_id: "disabled-order",
      partial_bill_review_available: false }] });
    const read = vi.spyOn(api, "reviewPartialSupplierBills").mockResolvedValue({
      order_id: order.order_id, currency: "EUR",
      invoices: [{ purchase_invoice: "PINV-A", reference: "A", amount: "600.00", outstanding_amount: "400.00" },
        { purchase_invoice: "PINV-B", reference: "B", amount: "440.00", outstanding_amount: "440.00" }],
      receipt_lines: [{ receipt_line_id: "LINE-1", stock_entry: "RECEIPT-1", product_id: "A", received_quantity: 6,
        billed_quantity: 6, unbilled_quantity: 0, unit_rate: "100" }],
    });
    const pay = vi.spyOn(api, "recordSupplierPayment");
    const bill = vi.spyOn(api, "recordSupplierInvoice");
    app.unmount();
    app = createApp(Catalog, { companyId: "company", userLogin: "admin" });
    app.mount(root);
    await flush();
    await tab("orders");
    expect(read).not.toHaveBeenCalled();
    const buttons = root.querySelectorAll<HTMLButtonElement>('[data-test="partial-bill-review-open"]');
    expect(buttons).toHaveLength(1);
    buttons[0].click();
    await flush();
    expect(read).toHaveBeenCalledExactlyOnceWith("company", "partial-order");
    const panel = root.querySelector('[data-test="partial-bill-review"]')!;
    expect(panel.textContent).toContain("PINV-A");
    expect(panel.textContent).toContain(translate(locale.value, "supplierPaymentOutstanding", { amount: "400.00 EUR" }));
    expect(panel.textContent).toContain("PINV-B");
    expect(panel.textContent).toContain(translate(locale.value, "supplierPaymentOutstanding", { amount: "440.00 EUR" }));
    expect(panel.textContent).toContain(translate(locale.value, "partialBillFixtureLot", { received: 6, billed: 6, unbilled: 0 }));
    expect(panel.textContent).toContain("SKU-A");
    expect(panel.querySelector('[data-test="partial-bill-native-controls"]')).toBeNull();
    expect(pay).not.toHaveBeenCalled();
    expect(bill).not.toHaveBeenCalled();
  });

  it("previews only valid unbilled lots and drops a late native result after editing", async () => {
    const order: SupplierOrder = {
      order_id: "partial-native-order", supplier_id: "supplier", supplier: "Synthetic supplier", product_id: "A",
      quantity: 10, status: "partial", lines: [{ product_id: "A", quantity: 10, received_quantity: 8, sku: "SKU-A" }],
      location_id: null, stock_entry: "RECEIPT-2", invoice_amount: null, invoice_reference: null,
      partial_bill_review_available: true,
    };
    vi.mocked(api.supplierOrders).mockResolvedValue({ orders: [order] });
    const read = vi.spyOn(api, "reviewPartialSupplierBills").mockResolvedValue({
      order_id: order.order_id, currency: "EUR", invoices: [], native_preview_available: true,
      receipt_lines: [
        { receipt_line_id: "EXHAUSTED", stock_entry: "RECEIPT-1", product_id: "A", received_quantity: 6,
          billed_quantity: 6, unbilled_quantity: 0, unit_rate: "100" },
        { receipt_line_id: "UNBILLED", stock_entry: "RECEIPT-2", product_id: "A", received_quantity: 2,
          billed_quantity: 0, unbilled_quantity: 2, unit_rate: "10.0000" },
      ],
    });
    const data = { order_id: order.order_id, currency: "EUR", posted: false as const,
      receipt_subtotal: "20.00", native_grand_total: "22.00",
      lines: [{ receipt_line_id: "UNBILLED", stock_entry: "RECEIPT-2", quantity: 2, unit_rate: "10", subtotal: "20.00" }],
    };
    let deliver!: (value: typeof data) => void;
    const preview = vi.spyOn(api, "previewPartialSupplierBill")
      .mockImplementationOnce(() => new Promise(resolve => { deliver = resolve; }))
      .mockResolvedValueOnce({ ...data, lines: [{ ...data.lines[0], stock_entry: "ANOTHER-RECEIPT" }] })
      .mockResolvedValueOnce({ ...data, receipt_subtotal: "20.01" })
      .mockResolvedValueOnce({ ...data, lines: [{ ...data.lines[0], subtotal: "19.99" }] })
      .mockResolvedValueOnce(data)
      .mockRejectedValue(new ApiError("unknown", 409, "Receive history changed"));
    const pay = vi.spyOn(api, "recordSupplierPayment");
    const bill = vi.spyOn(api, "recordSupplierInvoice");
    app.unmount();
    app = createApp(Catalog, { companyId: "company", userLogin: "admin" });
    app.mount(root);
    await flush();
    const click = (test: string) => root.querySelector<HTMLButtonElement>(`[data-test="${test}"]`)!.click();
    const set = (test: string, value: string) => {
      const field = root.querySelector<HTMLInputElement>(`[data-test="${test}"]`)!;
      field.value = value;
      field.dispatchEvent(new Event("input"));
    };
    await tab("orders");
    click("partial-bill-review-open");
    await flush();
    expect(root.querySelectorAll('[data-test="partial-bill-native-qty"]')).toHaveLength(1);
    set("partial-bill-native-reference", " BILL-1 ");
    set("partial-bill-native-qty", "3");
    click("partial-bill-native-preview");
    await flush();
    expect(preview).not.toHaveBeenCalled();
    set("partial-bill-native-qty", "٢");
    click("partial-bill-native-preview");
    await flush();
    expect(preview).toHaveBeenCalledExactlyOnceWith({ company_id: "company", order_id: order.order_id,
      reference: "BILL-1", lines: [{ receipt_line_id: "UNBILLED", quantity: 2 }] });
    set("partial-bill-native-reference", "BILL-2");
    deliver(data);
    await flush();
    expect(root.querySelector('[data-test="partial-bill-native-result"]')).toBeNull();
    for (let attempt = 0; attempt < 3; attempt++) {
      click("partial-bill-native-preview");
      await flush();
      expect(root.querySelector('[data-test="partial-bill-native-result"]')).toBeNull();
    }
    click("partial-bill-native-preview");
    await flush();
    const result = root.querySelector('[data-test="partial-bill-native-result"]')!;
    expect(result.textContent).toContain("20.00 EUR");
    expect(result.textContent).toContain("22.00 EUR");
    expect(result.textContent).toContain(translate(locale.value, "partialBillNativeEstimated"));
    const line = result.querySelector('[data-test="partial-bill-native-result-line"]')!;
    expect(line.textContent).toContain("RECEIPT-2");
    expect(line.textContent).toContain("SKU-A");
    expect(line.textContent).toContain("10 EUR");
    expect(line.textContent).toContain("20.00 EUR");
    expect(line.textContent).not.toContain("22.00 EUR");
    expect(line.textContent).not.toContain("RECEIPT-1");
    click("partial-bill-native-preview");
    await flush();
    expect(root.querySelector('[data-test="partial-bill-native-result"]')).toBeNull();
    read.mockResolvedValueOnce({ order_id: order.order_id, currency: "EUR", invoices: [], native_preview_available: true,
      receipt_lines: [{ receipt_line_id: "UNBILLED", stock_entry: "RECEIPT-2", product_id: "A", received_quantity: 2,
        billed_quantity: 1, unbilled_quantity: 1, unit_rate: "10" }] });
    click("partial-bill-review-refresh");
    await flush();
    expect(read).toHaveBeenCalledTimes(2);
    expect(preview).toHaveBeenCalledTimes(6);
    expect(root.querySelector<HTMLInputElement>('[data-test="partial-bill-native-qty"]')?.value).toBe("");
    expect(root.querySelector<HTMLInputElement>('[data-test="partial-bill-native-reference"]')?.value).toBe("BILL-2");
    expect(root.querySelector('[data-test="partial-bill-review"]')?.textContent).toContain(
      translate(locale.value, "partialBillFixtureLot", { received: 2, billed: 1, unbilled: 1 }));
    expect(pay).not.toHaveBeenCalled();
    expect(bill).not.toHaveBeenCalled();
  });

  it("checks an uncertain supplier payment by exact invoice and does not submit it twice", async () => {
    const order: SupplierOrder = {
      order_id: "pay-order", supplier_id: "supplier-1", supplier: "Synthetic supplier", product_id: "A", quantity: 1,
      status: "received", lines: [], location_id: null, stock_entry: "receipt-1",
      invoice_amount: "40.00", invoice_reference: "BILL-1", purchase_invoice: "PINV-1", outstanding_amount: "40.00", payments: [],
    };
    vi.mocked(api.supplierOrders).mockResolvedValue({ orders: [order] });
    const record = vi.spyOn(api, "recordSupplierPayment").mockRejectedValueOnce(new ApiError("network", 0, "reply interrupted"));
    const read = vi.spyOn(api, "supplierOrderLookup").mockResolvedValue({ orders: [{ ...order, outstanding_amount: "24.75",
      payments: [{ payment_entry: "PAY-1", amount: "15.25", reference: "FIXTURE-REF", posting_date: "2026-12-17" }],
    }] });
    app.unmount();
    app = createApp(Catalog, { companyId: "company", userLogin: "admin" });
    app.mount(root);
    await flush();
    await tab("orders");
    const amount = root.querySelector<HTMLInputElement>('[data-test="supplier-payment-amount"]')!;
    amount.value = "١٥٫٢٥";
    amount.dispatchEvent(new Event("input"));
    const reference = root.querySelector<HTMLInputElement>('[data-test="supplier-payment-reference"]')!;
    reference.value = "FIXTURE-REF";
    reference.dispatchEvent(new Event("input"));
    await flush();
    const submit = root.querySelector<HTMLButtonElement>('[data-test="supplier-payment-submit"]')!;
    submit.click();
    await flush();
    expect(submit.disabled).toBe(true);
    expect(root.querySelector<HTMLButtonElement>('[data-test="order-return"]')!.disabled).toBe(true);
    expect(root.querySelector('[data-test="supplier-payment-pending"]')?.textContent).toContain("PINV-1");
    expect(record).toHaveBeenCalledExactlyOnceWith({ company_id: "company", order_id: "pay-order", amount: "15.25",
      reference: "FIXTURE-REF", expected_invoice: "PINV-1" });
    root.querySelector<HTMLButtonElement>('[data-test="supplier-payment-check"]')!.click();
    await flush();
    expect(read).toHaveBeenCalledExactlyOnceWith("company", "pay-order");
    expect(record).toHaveBeenCalledTimes(1);
    expect(root.querySelector('[data-test="supplier-payment-confirmed"]')?.textContent).toContain("PAY-1");
    expect(root.querySelector('[data-test="supplier-outstanding"]')?.textContent).toContain("24.75");
  });

  it("shows historical receipt value only when the response includes a verified posted cost", async () => {
    const listed: SupplierOrder = {
      order_id: "purchase-1", supplier_id: "supplier-1", supplier: "Synthetic supplier", product_id: "A", quantity: 4,
      status: "received", lines: [{ product_id: "A", quantity: 4 }],
      location_id: null, stock_entry: "receipt-1", invoice_reference: null, invoice_amount: null,
    };
    vi.mocked(api.supplierOrders).mockResolvedValue({ orders: [listed] });
    const history = vi.spyOn(api, "supplierReceipts").mockResolvedValue({ receipts: [
      { stock_entry: "receipt-1", reference: null, warehouse_name: null, location_code: null,
        lines: [{ product_id: "A", sku: "A", quantity: 2 }], posted_cost: { amount: "20.00", currency: "EUR" } },
      { stock_entry: "receipt-2", reference: null, warehouse_name: null, location_code: null,
        lines: [{ product_id: "A", sku: "A", quantity: 2 }] },
    ] });
    app.unmount();
    app = createApp(Catalog, { companyId: "company", userLogin: "admin" });
    app.mount(root);
    await flush();
    await tab("orders");
    root.querySelector<HTMLButtonElement>('[data-test="supplier-receipt-history"]')!.click();
    await flush();
    expect(history).toHaveBeenCalledExactlyOnceWith("company", "purchase-1");
    const rows = [...root.querySelectorAll('[data-test="supplier-receipt-row"]')];
    expect(rows[0].querySelector('[data-test="supplier-receipt-posted-cost"] bdi')?.textContent).toBe("20.00 EUR");
    expect(rows[1].querySelector('[data-test="supplier-receipt-posted-cost"]')).toBeNull();
  });

  it("shows verified original supplier draft prices without mixing them with unavailable or unpriced rows", async () => {
    const base: SupplierOrder = { order_id: "draft-1", supplier_id: "supplier-1", supplier: "Synthetic supplier",
      product_id: "A", quantity: 4, status: "draft", lines: [{ product_id: "A", quantity: 4 }],
      location_id: null, stock_entry: null, invoice_reference: null, invoice_amount: null };
    vi.mocked(api.supplierOrders).mockResolvedValue({ orders: [
      { ...base, agreed_currency: "EUR", lines: [{ product_id: "A", quantity: 4, agreed_unit_rate: "18.75" }] },
      { ...base, order_id: "draft-2", agreement_unavailable: true }, { ...base, order_id: "draft-3" },
    ] });
    app.unmount();
    app = createApp(Catalog, { companyId: "company", userLogin: "admin" });
    app.mount(root);
    await flush();
    await tab("orders");
    const [verified, unavailable, legacy] = [...root.querySelectorAll('[data-test="supplier-order"]')];
    expect(verified.querySelector('[data-test="supplier-saved-agreement"]')?.textContent).toContain("18.75 EUR");
    expect(unavailable.querySelector('[data-test="supplier-saved-agreement-unavailable"]')).not.toBeNull();
    expect(unavailable.textContent).not.toContain("18.75");
    expect(legacy.querySelector('[data-test^="supplier-saved-agreement"]')).toBeNull();
  });

  it("reads only the selected invoice's receipt links and drops evidence if the panel is closed", async () => {
    const order: SupplierOrder = { order_id: "called-order", supplier_id: "s", supplier: "Supplier", product_id: "A",
      quantity: 4, status: "received", lines: [{ product_id: "A", quantity: 4 }], location_id: null,
      stock_entry: "MATERIAL-1", purchase_invoice: "NATIVE-1", invoice_reference: "BILL-1", invoice_amount: "40" };
    vi.mocked(api.supplierOrders).mockResolvedValue({ orders: [order] });
    const value = { order_id: order.order_id, scope: "linked_invoice_only" as const, status: "verified" as const,
      purchase_invoice: "NATIVE-1", currency: "EUR", lines: [{ receipt_line_id: "lot-ID", stock_entry: "MATERIAL-1",
        item_code: "internal-native-ram-id", sku: "RAM-07" as string | null, quantity: 4, unit_rate: "10",
        posted_on: "2026-12-14" as string | null, shelf_code: "A-01" as string | null }] };
    let release!: (result: typeof value) => void;
    const delayed = new Promise<typeof value>(resolve => { release = resolve; });
    const read = vi.spyOn(api, "supplierInvoiceLotEvidence").mockReturnValueOnce(delayed)
      .mockResolvedValueOnce({ order_id: order.order_id, scope: "linked_invoice_only", status: "unverified" })
      .mockResolvedValueOnce(value)
      .mockResolvedValueOnce({ ...value, lines: [{ ...value.lines[0], sku: null, posted_on: null, shelf_code: null }] });
    const posting = vi.spyOn(api, "recordSupplierInvoice");
    app.unmount();
    app = createApp(Catalog, { companyId: "company", userLogin: "admin" });
    app.mount(root);
    await flush();
    await tab("orders");
    const open = root.querySelector<HTMLButtonElement>('[data-test="supplier-invoice-lot-open"]')!;
    open.click();
    await flush();
    open.click();
    release(value);
    await flush();
    expect(read.mock.calls[0]).toEqual(["company", "called-order"]);
    expect(root.querySelector('[data-test="supplier-invoice-lot-evidence"]')).toBeNull();
    open.click();
    await flush();
    expect(root.querySelector('[data-test="supplier-invoice-lots-unverified"]')).not.toBeNull();
    expect(root.querySelector('[data-test="supplier-invoice-lot-row"]')).toBeNull();
    open.click();
    open.click();
    await flush();
    expect(root.querySelector('[data-test="supplier-invoice-lot-row"]')?.textContent).toContain("4 × 10 EUR");
    expect(root.querySelector('[data-test="supplier-invoice-lot-sku"]')?.textContent).toBe("RAM-07");
    expect(root.querySelector('[data-test="supplier-invoice-lot-row"]')?.textContent).not.toContain("internal-native-ram-id");
    expect(root.querySelector('[data-test="supplier-invoice-lot-date"]')?.textContent).toBe("2026-12-14");
    expect(root.querySelector('[data-test="supplier-invoice-lot-shelf"]')?.textContent).toBe("A-01");
    open.click();
    open.click();
    await flush();
    expect(root.querySelector('[data-test="supplier-invoice-lot-sku"]')?.textContent).toBe("internal-native-ram-id");
    expect(root.querySelector('[data-test="supplier-invoice-lot-date"]')).toBeNull();
    expect(root.querySelector('[data-test="supplier-invoice-lot-shelf"]')).toBeNull();
    expect(posting).not.toHaveBeenCalled();
  });

  it.each([false, true])("checks a held supplier return after reload without posting again (native bill: %s)", async (native) => {
    const order: SupplierOrder = { order_id: "held-return", supplier_id: "s", supplier: "Fixture Supplier",
      product_id: "A", quantity: 2, status: "received", lines: [{ product_id: "A", quantity: 2 }],
      location_id: "shelf-a", stock_entry: "RECEIPT-1", invoice_amount: "40", invoice_reference: "BILL-REF",
      purchase_invoice: native ? "BILL-NATIVE" : null };
    const other = { ...order, order_id: "other-return", supplier: "Other Supplier" };
    const returned: SupplierOrder = { ...order, status: "returned", return_stock_entry: "RETURN-1",
      purchase_credit: native ? "CREDIT-1" : null, invoice_voided: true };
    vi.mocked(api.supplierOrders).mockResolvedValue({ orders: [order, other] });
    vi.spyOn(api, "supplierReceipts").mockResolvedValue({ receipts: [{
      stock_entry: "RECEIPT-1", reference: null, warehouse_name: "Stores", location_code: "A-01",
      lines: [{ product_id: "A", sku: "RAM-07", quantity: 2 }],
    }] });
    const reverse = vi.spyOn(api, "reverseSupplierOrder").mockRejectedValue(new TypeError("Fixture response lost"));
    const lookup = vi.spyOn(api, "supplierOrderLookup").mockRejectedValueOnce(new TypeError("Fixture status read failed"))
      .mockResolvedValueOnce({ orders: [other] })
      .mockResolvedValueOnce({ orders: [returned] });
    const key = 'smartstock:pending-supplier-return:' + JSON.stringify(["company", "admin"]);
    const reload = async () => {
      app.unmount();
      app = createApp(Catalog, { companyId: "company", userLogin: "admin" });
      app.mount(root);
      await flush();
      await tab("orders");
    };
    const click = async (name: string) => {
      root.querySelector<HTMLButtonElement>('[data-test="' + name + '"]')!.click();
      await flush();
    };
    try {
      await reload();
      await click("order-return");
      const effect = root.querySelector('[data-test="supplier-return-invoice-effect"]')?.textContent;
      expect(effect).toContain("BILL-REF");
      expect(effect).toContain(translate(locale.value, native ? "supplierReturnReviewCredit" : "supplierReturnReviewReferenceOnly"));
      expect(effect).not.toContain(translate(locale.value, native ? "supplierReturnReviewReferenceOnly" : "supplierReturnReviewCredit"));
      await click("supplier-return-confirm");
      expect(reverse).toHaveBeenCalledTimes(1);
      expect(JSON.parse(sessionStorage.getItem(key)!)).toEqual([{
        companyId: "company", orderId: order.order_id, supplierId: "s", receiptEntry: "RECEIPT-1",
        ...(native ? { purchaseInvoice: "BILL-NATIVE" } : {}),
      }]);
      await reload();
      const buttons = root.querySelectorAll<HTMLButtonElement>('[data-test="order-return"]');
      expect(buttons[0].disabled).toBe(true);
      expect(buttons[1].disabled).toBe(false);
      const readState = () => root.querySelector('[data-test="supplier-return-read-result"]')?.textContent;
      await click("supplier-return-check");
      expect(readState()).toContain(translate(locale.value, "supplierReturnReadUnavailable"));
      expect(buttons[0].disabled).toBe(true);
      await click("supplier-return-check");
      expect(readState()).toContain(translate(locale.value, "supplierReturnReadUnverified"));
      expect(root.querySelector('[data-test="supplier-return-hold"]')).not.toBeNull();
      expect(root.querySelector('[data-test="supplier-return-recovered"]')).toBeNull();
      await click("supplier-return-check");
      expect(readState()).toBeUndefined();
      const evidence = root.querySelector('[data-test="supplier-return-recovered"]')?.textContent;
      expect(evidence).toContain("RETURN-1");
      expect(evidence).toContain(native ? "CREDIT-1" : translate(locale.value, "supplierReturnCreditUnverified"));
      expect(evidence).not.toContain(native ? translate(locale.value, "supplierReturnCreditUnverified") : "CREDIT-1");
      expect(sessionStorage.getItem(key)).toBeNull();
      expect(reverse).toHaveBeenCalledTimes(1);
      expect(lookup.mock.calls).toEqual(Array.from({ length: 3 }, () => ["company", order.order_id]));
    } finally { sessionStorage.removeItem(key); }
  });

  it("shows the Finance hold without marking an already credited supplier order returned", async () => {
    const order: SupplierOrder = {
      order_id: "credited-receipt", supplier_id: "s", supplier: "Synthetic Supplier", product_id: "A",
      quantity: 6, status: "received", lines: [{ product_id: "A", quantity: 6 }], location_id: null,
      stock_entry: "RECEIPT-6", purchase_invoice: "BILL-6", invoice_reference: "BILL-REF", invoice_amount: "600",
    };
    vi.mocked(api.supplierOrders).mockResolvedValue({ orders: [order] });
    vi.spyOn(api, "supplierReceipts").mockResolvedValue({ receipts: [{
      stock_entry: "RECEIPT-6", reference: null, warehouse_name: "Stores", location_code: "A-01",
      lines: [{ product_id: "A", sku: "RAM-07", quantity: 6 }],
    }] });
    const reverse = vi.spyOn(api, "reverseSupplierOrder").mockRejectedValue(new ApiError("supplier_credit_review_required", 409, "Fixture credit hold."));
    app.unmount();
    app = createApp(Catalog, { companyId: "company", userLogin: "admin" });
    app.mount(root);
    await flush();
    await tab("orders");
    root.querySelector<HTMLButtonElement>('[data-test="order-return"]')!.click();
    await flush();
    root.querySelector<HTMLButtonElement>('[data-test="supplier-return-confirm"]')!.click();
    await flush();
    expect(reverse).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ order_id: "credited-receipt", action: "return" }));
    const previous = locale.value;
    try {
      for (const language of ["en", "ar", "de"] as const) {
        applyLocale(language);
        await nextTick();
        const expected = translate(language, "errors.supplier_credit_review_required");
        expect(expected).not.toBe("errors.supplier_credit_review_required");
        expect(root.querySelector('[data-test="supplier-return-review-error"]')?.textContent).toContain(expected);
      }
    } finally {
      applyLocale(previous);
    }
    expect(root.querySelector('[data-test="catalog-error"]')).toBeNull();
    expect(root.querySelector('[data-test="supplier-return-shelf-line"]')?.textContent).toContain("RAM-07");
    expect(root.querySelector('[data-test="supplier-return-invoice-effect"]')).toBeNull();
    const confirm = root.querySelector<HTMLButtonElement>('[data-test="supplier-return-confirm"]')!;
    expect(confirm.disabled).toBe(true);
    confirm.click();
    await flush();
    expect(reverse).toHaveBeenCalledTimes(1);
    expect(root.querySelector('[data-test="supplier-return-stock-entry"]')).toBeNull();
    expect(root.querySelector('[data-test="order-return"]')).not.toBeNull();
  });

  it("resumes an unconfirmed pending price proposal without changing the original price", async () => {
    const order: SupplierOrder = { order_id: "open-priced-order", supplier_id: "s", supplier: "Supplier", product_id: "A", quantity: 10,
      status: "partial", agreed_currency: "EUR", location_id: null, stock_entry: "R1", invoice_amount: null, invoice_reference: null,
      lines: [{ product_id: "A", quantity: 10, remaining_quantity: 4, received_quantity: 6, agreed_unit_rate: "100" }] };
    vi.mocked(api.supplierOrders).mockResolvedValue({ orders: [order], pricing_currency: "EUR", amendment_proposals: true });
    const snapshot = vi.spyOn(api, "supplierOutstandingPrice").mockResolvedValue({ order_id: order.order_id, product_id: "A",
      currency: "EUR", open_units: 4, unit_rate: "100", price_revision: 1 });
    const request = vi.spyOn(api, "proposeSupplierPrice").mockRejectedValueOnce(new ApiError("network", 0, "simulated no acknowledgement"))
      .mockResolvedValueOnce({ proposal_id: "PENDING-1", order_id: order.order_id, product_id: "A", status: "pending", currency: "EUR",
        open_units: 4, current_unit_rate: "100", proposed_unit_rate: "110", price_revision: 1 });
    const receipt = vi.spyOn(api, "receiveSupplierOrder");
    const payment = vi.spyOn(api, "recordSupplierInvoice");
    const reload = async () => {
      app.unmount();
      app = createApp(Catalog, { companyId: "company", userLogin: "admin" });
      app.mount(root);
      await flush();
    await tab("orders");
    };
    const button = (test: string) => root.querySelector<HTMLButtonElement>(`[data-test="${test}"]`)!;
    const set = (test: string, value: string) => {
      const field = root.querySelector<HTMLInputElement>(`[data-test="${test}"]`)!;
      field.value = value;
      field.dispatchEvent(new Event("input"));
    };
    const key = 'smartstock:supplier-price-proposal:' + JSON.stringify(["company", "admin", order.order_id, "A"]);
    try {
      await reload();
      button("supplier-proposal-open").click();
      await flush();
      expect(button("supplier-proposal-submit").disabled).toBe(true);
      set("supplier-proposal-rate", "۱۱۰٫۰۰");
      set("supplier-proposal-reason", "New price offered by supplier");
      await flush();
      button("supplier-proposal-submit").click();
      await flush();
      expect(root.querySelector('[data-test="supplier-proposal-pending"]')?.textContent).toContain("4 × 110.00 EUR");
      await reload();
      button("supplier-proposal-open").click();
      await flush();
      expect(snapshot).toHaveBeenCalledTimes(1);
      button("supplier-proposal-retry").click();
      await flush();
      expect(request).toHaveBeenCalledTimes(2);
      expect(request.mock.calls[0][0]).toEqual(request.mock.calls[1][0]);
      expect(root.querySelector('[data-test="supplier-proposal-saved"]')?.textContent).toContain("PENDING-1");
      expect(root.querySelector('[data-test="supplier-saved-agreement"]')?.textContent).toContain("100 EUR");
      expect(sessionStorage.getItem(key)).toBeNull();
      expect(receipt).not.toHaveBeenCalled();
      expect(payment).not.toHaveBeenCalled();
      snapshot.mockResolvedValue({ order_id: order.order_id, product_id: "A", currency: "EUR", open_units: 4,
        unit_rate: "100", price_revision: 1, pending_proposal_id: "PENDING-1" });
      await reload();
      button("supplier-proposal-open").click();
      await flush();
      expect(root.querySelector('[data-test="supplier-proposal-saved"]')?.textContent).toContain("PENDING-1");
      expect(root.querySelector('[data-test="supplier-proposal-submit"]')).toBeNull();
    } finally { sessionStorage.removeItem(key); }
  });

  it("previews the exact receipt lines without billing, and discards a preview after closing history", async () => {
    const listed: SupplierOrder = {
      order_id: "purchase-1", supplier_id: "supplier-1", supplier: "Synthetic supplier", product_id: "A",
      quantity: 4, status: "partial", lines: [{ product_id: "A", quantity: 4 }],
      location_id: null, stock_entry: "receipt-1", invoice_reference: null, invoice_amount: null,
    };
    vi.mocked(api.supplierOrders).mockResolvedValue({ orders: [listed] });
    vi.spyOn(api, "supplierReceipts").mockResolvedValue({ receipts: [{
      stock_entry: "receipt-1", reference: null, warehouse_name: null, location_code: null,
      lines: [{ product_id: "A", sku: "A", quantity: 2 }], posted_cost: { amount: "20.00", currency: "EUR" },
      bill_preview_lines: [{ receipt_line_id: "receipt-line-1", quantity: 2, unit_rate: "10.00", sku: "A" }],
    }] });
    const matched = { order_id: "purchase-1", posted: false as const, currency: "EUR", receipt_subtotal: "20.00",
      lines: [{ receipt_line_id: "receipt-line-1", stock_entry: "receipt-1", quantity: 2, unit_rate: "10.00", subtotal: "20.00" }] };
    let release!: (value: typeof matched) => void;
    const delayed = new Promise<typeof matched>(resolve => { release = resolve; });
    const preview = vi.spyOn(api, "previewSupplierBill").mockReturnValueOnce(delayed).mockResolvedValue(matched);
    const bill = vi.spyOn(api, "recordSupplierInvoice");
    app.unmount();
    app = createApp(Catalog, { companyId: "company", userLogin: "admin" });
    app.mount(root);
    await flush();
    await tab("orders");
    const history = () => root.querySelector<HTMLButtonElement>('[data-test="supplier-receipt-history"]')!;
    const open = () => root.querySelector<HTMLButtonElement>('[data-test="supplier-bill-preview"]')!;
    history().click();
    await flush();
    open().click();
    await flush();
    expect(preview).toHaveBeenCalledExactlyOnceWith({
      company_id: "company", order_id: "purchase-1", lines: [{ receipt_line_id: "receipt-line-1", quantity: 2 }],
    });
    history().click();
    release(matched);
    await flush();
    expect(root.querySelector('[data-test="supplier-bill-preview-result"]')).toBeNull();
    history().click();
    await flush();
    open().click();
    await flush();
    expect(root.querySelector('[data-test="supplier-bill-preview-result"] bdi')?.textContent).toBe("20.00 EUR");
    root.querySelector<HTMLButtonElement>('[data-test="supplier-bill-preview-select"]')!.click();
    await flush();
    const amount = root.querySelector<HTMLInputElement>('[data-test="supplier-bill-preview-quantity"]')!;
    const chosen = root.querySelector<HTMLButtonElement>('[data-test="supplier-bill-preview-selected"]')!;
    for (const invalid of ["٣", "١٫٥", "۰", "-١", "١٬٠٠٠"]) {
      amount.value = invalid;
      amount.dispatchEvent(new Event("input"));
      chosen.click();
      await flush();
      expect(root.querySelector('[data-test="supplier-bill-preview-quantity-error"]')).not.toBeNull();
    }
    expect(preview).toHaveBeenCalledTimes(2);
    preview.mockResolvedValueOnce({ ...matched, receipt_subtotal: "10.00", lines: [{ ...matched.lines[0], quantity: 1, subtotal: "10.00" }] });
    amount.value = "۱";
    amount.dispatchEvent(new Event("input"));
    chosen.click();
    await flush();
    expect(preview).toHaveBeenLastCalledWith({ company_id: "company", order_id: "purchase-1",
      lines: [{ receipt_line_id: "receipt-line-1", quantity: 1 }] });
    expect(root.querySelector('[data-test="supplier-bill-preview-result"] bdi')?.textContent).toBe("10.00 EUR");
    expect(bill).not.toHaveBeenCalled();
  });

  it("shows the original SKU and rate for each exact preview line, rejecting changed rates or currency", async () => {
    vi.mocked(api.supplierOrders).mockResolvedValue({ orders: [{
      order_id: "purchase-two-lines", supplier_id: "supplier-1", supplier: "Synthetic supplier", product_id: "A",
      quantity: 4, status: "partial", lines: [{ product_id: "A", quantity: 2 }, { product_id: "B", quantity: 2 }],
      location_id: null, stock_entry: "receipt-2", invoice_reference: null, invoice_amount: null,
    }] });
    vi.spyOn(api, "supplierReceipts").mockResolvedValue({ receipts: [{
      stock_entry: "receipt-2", reference: null, warehouse_name: null, location_code: null,
      posted_cost: { amount: "25.00", currency: "EUR" },
      lines: [{ product_id: "A", sku: "RAM-07", quantity: 2 }, { product_id: "B", sku: "GPU-09", quantity: 1 }],
      bill_preview_lines: [
        { receipt_line_id: "receipt-line-a", quantity: 2, unit_rate: "10.00", sku: "RAM-07" },
        { receipt_line_id: "receipt-line-b", quantity: 1, unit_rate: "5.00", sku: "GPU-09" },
      ],
    }] });
    const result = { order_id: "purchase-two-lines", posted: false as const, currency: "EUR", receipt_subtotal: "25.00",
      lines: [
        { receipt_line_id: "receipt-line-b", stock_entry: "receipt-2", quantity: 1, unit_rate: "5.00", subtotal: "5.00" },
        { receipt_line_id: "receipt-line-a", stock_entry: "receipt-2", quantity: 2, unit_rate: "10.00", subtotal: "20.00" },
      ] };
    const preview = vi.spyOn(api, "previewSupplierBill").mockResolvedValue(result);
    const bill = vi.spyOn(api, "recordSupplierInvoice");
    app.unmount();
    app = createApp(Catalog, { companyId: "company", userLogin: "admin" });
    app.mount(root);
    await flush();
    await tab("orders");
    root.querySelector<HTMLButtonElement>('[data-test="supplier-receipt-history"]')!.click();
    await flush();
    const open = root.querySelector<HTMLButtonElement>('[data-test="supplier-bill-preview"]')!;
    open.click();
    await flush();
    const displayed = [...root.querySelectorAll('[data-test="supplier-bill-preview-result-line"]')];
    expect(displayed.map(row => [...row.querySelectorAll("bdi")].map(value => value.textContent))).toEqual([
      ["GPU-09", "1", "5.00 EUR", "5.00 EUR"], ["RAM-07", "2", "10.00 EUR", "20.00 EUR"],
    ]);
    for (const changed of [
      { ...result, currency: "USD" },
      { ...result, lines: [{ ...result.lines[0], unit_rate: "50.00" }, result.lines[1]] },
      { ...result, lines: [{ ...result.lines[0], subtotal: "8.00" }, result.lines[1]], receipt_subtotal: "28.00" },
      { ...result, receipt_subtotal: "28.00" },
    ]) {
      preview.mockResolvedValueOnce(changed);
      open.click();
      await flush();
      expect(root.querySelector('[data-test="supplier-bill-preview-result"]')).toBeNull();
      expect(root.querySelector('[data-test="supplier-receipt-row"] [role="alert"]')).not.toBeNull();
    }
    expect(bill).not.toHaveBeenCalled();
  });

  it("does not reopen an earlier product when its reply finishes last", async () => {
    const earlier = pending();
    vi.spyOn(api, "product").mockReturnValueOnce(earlier.promise).mockResolvedValueOnce(detail(1));
    await openEdit(0);
    expect(root.querySelector('[data-test="edit-loading"]')).not.toBeNull();
    await openEdit(1);
    expect(formValue()).toBe("Product B");
    earlier.resolve(detail(0));
    await flush();
    expect(formValue()).toBe("Product B");
    expect(root.querySelector('[data-test="edit-loading"]')).toBeNull();
  });

  it("does not keep the previous editable form visible during a new load", async () => {
    const later = pending();
    vi.spyOn(api, "product").mockResolvedValueOnce(detail(0)).mockReturnValueOnce(later.promise);
    await openEdit(0);
    expect(formValue()).toBe("Product A");
    await openEdit(1);
    expect(formValue()).toBeUndefined();
    later.reject(new ApiError("network", 0, "offline"));
    await flush();
    expect(root.querySelector('[data-test="catalog-error"]')).not.toBeNull();
    expect(formValue()).toBeUndefined();
  });

  it("ignores a failed reply for a product the operator no longer wants", async () => {
    const earlier = pending();
    vi.spyOn(api, "product").mockReturnValueOnce(earlier.promise).mockResolvedValueOnce(detail(1));
    await openEdit(0);
    await openEdit(1);
    earlier.reject(new ApiError("network", 0, "offline"));
    await flush();
    expect(root.querySelector('[data-test="catalog-error"]')).toBeNull();
    expect(formValue()).toBe("Product B");
  });
});

describe("catalog warehouse switching", () => {
  const warehouses = ["A", "B", "C"].map((id) => ({
    warehouse_id: id, name: "Warehouse " + id, active: true, locations: 1,
  }));
  const locations = (id: string) => ({ warehouse_id: id, locations: [{
    location_id: id + "-01", warehouse_id: id, location_code: id + "-01", label: "", active: true,
  }] });

  beforeEach(() => {
    vi.spyOn(api, "catalog").mockResolvedValue({ products, total: products.length });
    vi.spyOn(api, "warehouses").mockResolvedValue({ warehouses });
    vi.spyOn(api, "listCounts").mockResolvedValue({ counts: [] });
    vi.spyOn(api, "suppliers").mockResolvedValue({ suppliers: [] });
    vi.spyOn(api, "supplierOrders").mockResolvedValue({ orders: [] });
  });
  afterEach(() => {
    app.unmount();
    vi.restoreAllMocks();
  });

  const select = async (name: string, value: string) => {
    const input = root.querySelector<HTMLSelectElement>(`[data-test="${name}"]`)!;
    input.value = value;
    input.dispatchEvent(new Event("change"));
    await flush();
  };
  const countShelfValue = () => root.querySelector<HTMLSelectElement>('[data-test="count-shelf"]')!.value;
  const listedShelves = () => Array.from(root.querySelectorAll('[data-test="shelf"] .code'), (el) => el.textContent);

  it("opens the page containing a supplier order from a notification", async () => {
    const orders: SupplierOrder[] = Array.from({ length: 26 }, (_, index) => ({
      order_id: "order-" + index, supplier_id: "supplier", supplier: "Supplier", product_id: "A",
      quantity: 1, lines: [{ product_id: "A", quantity: 1 }], status: "draft",
      location_id: null, stock_entry: null, invoice_amount: null, invoice_reference: null,
    }));
    vi.spyOn(api, "supplierOrders").mockResolvedValue({ orders });
    vi.spyOn(api, "shelves").mockResolvedValue(locations("A"));
    root = document.createElement("div");
    app = createApp(Catalog, { companyId: "company", userLogin: "admin", record: "order-25" });
    app.mount(root);
    await flush();
    expect(root.querySelector('[role="tabpanel"]')?.id).toBe("catalog-panel-orders");
    expect(root.querySelectorAll('[data-test="supplier-order"]')).toHaveLength(1);
    expect(root.querySelector('[data-test="supplier-order"].highlighted')).not.toBeNull();
    await tab("products");
    expect(root.querySelector(".highlighted")).toBeNull();
  });

  it("paginates supplier orders but searches every page and resets when filters change", async () => {
    const rows: SupplierOrder[] = Array.from({ length: 52 }, (_, index) => ({
      order_id: "order-" + index, supplier_id: "fixture-supplier", supplier: "Supplier " + (index + 1),
      product_id: "A", quantity: 1, lines: [{ product_id: "A", quantity: 1 }], status: index % 2 ? "draft" : "cancelled",
      location_id: null, stock_entry: null, invoice_amount: null, invoice_reference: "VENDOR-" + (index + 1),
    }));
    vi.spyOn(api, "supplierOrders").mockResolvedValue({ orders: rows });
    vi.spyOn(api, "shelves").mockImplementation((_company, id) => Promise.resolve(locations(id)));
    root = document.createElement("div");
    app = createApp(Catalog, { companyId: "company", userLogin: "admin" });
    app.mount(root);
    await flush();
    await tab("orders");
    const rendered = () => root.querySelectorAll('[data-test="supplier-order"]');
    const click = async (selector: string) => {
      root.querySelector<HTMLButtonElement>(selector)!.click();
      await flush();
    };
    expect(rendered()).toHaveLength(25);
    expect(rendered()[0].textContent).toContain("Supplier 1");
    await click('[data-test="supplier-order-next"]');
    expect(rendered()).toHaveLength(25);
    expect(rendered()[0].textContent).toContain("Supplier 26");
    await click('[data-test="supplier-order-next"]');
    expect(rendered()).toHaveLength(2);
    expect(root.querySelector<HTMLButtonElement>('[data-test="supplier-order-next"]')?.disabled).toBe(true);
    await select("supplier-order-status", "draft");
    expect(rendered()).toHaveLength(25);
    expect(rendered()[0].textContent).toContain("Supplier 2");
    const search = root.querySelector<HTMLInputElement>('[data-test="supplier-order-search"]')!;
    search.value = "  vendor-52  ";
    search.dispatchEvent(new Event("input"));
    await flush();
    expect(rendered()).toHaveLength(1);
    expect(rendered()[0].textContent).toContain("Supplier 52");
    expect(root.querySelector('[data-test="supplier-order-pagination"]')).toBeNull();
    await click('[data-test="supplier-order-clear-filters"]');
    expect(rendered()).toHaveLength(25);
    expect(root.querySelector<HTMLButtonElement>('[data-test="supplier-order-prev"]')?.disabled).toBe(true);
    expect(api.supplierOrders).toHaveBeenCalledTimes(1);
  });

  it("keeps a selected remote SKU and staged label when the draft search changes", async () => {
    const offPage = { ...products[0], product_id: "outside-page", sku: "SKU-101" };
    let finishOld!: (value: { products: Product[]; total: number }) => void;
    const old = new Promise<{ products: Product[]; total: number }>(resolve => { finishOld = resolve; });
    const catalog = vi.spyOn(api, "catalog").mockImplementation((_company, query) =>
      query === "old" ? old : Promise.resolve({
        products: query === "101" ? [offPage] : query === "empty" ? [] : products,
        total: query === "101" ? 1 : query === "empty" ? 0 : products.length,
      }));
    vi.spyOn(api, "shelves").mockImplementation((_company, id) => Promise.resolve(locations(id)));
    root = document.createElement("div");
    app = createApp(Catalog, { companyId: "company", userLogin: "admin" });
    app.mount(root);
    await flush();
    await tab("orders");
    const input = root.querySelector<HTMLInputElement>('[data-test="supplier-draft-sku-search"]')!;
    const search = async (query: string) => {
      input.value = query;
      input.dispatchEvent(new Event("input"));
      input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter" }));
      await flush();
    };
    await search("old");
    await search("101");
    expect(catalog).toHaveBeenCalledWith("company", "101", 1);
    await select("order-product", offPage.product_id);
    await search("empty");
    finishOld({ products: [products[1]], total: 1 });
    await flush();
    expect(root.querySelector<HTMLSelectElement>('[data-test="order-product"]')?.value).toBe(offPage.product_id);
    expect(root.querySelector('[data-test="supplier-draft-search-empty"]')).not.toBeNull();
    const qty = root.querySelector<HTMLInputElement>('[data-test="order-qty"]')!;
    const addLine = root.querySelector<HTMLButtonElement>('[data-test="order-add-line"]')!;
    for (const invalid of ["٢٫٥", "١٠٠٠٠٠١", "٠"]) {
      qty.value = invalid;
      qty.dispatchEvent(new Event("input"));
      addLine.click();
      await flush();
      expect(root.querySelector('[data-test="order-line"]')).toBeNull();
    }
    qty.value = "۲";
    qty.dispatchEvent(new Event("input"));
    addLine.click();
    await search("");
    expect(root.querySelector('[data-test="order-line"]')?.textContent).toContain("SKU-101 × 2");
  });

  it("keeps a remote stock-count selection and quantity through a failed search and read-only retry", async () => {
    const offPage = { ...products[0], product_id: "outside-page", sku: "SKU-101" };
    const archived = { ...products[1], product_id: "archived", sku: "SKU-OLD", active: false };
    let failures = 0;
    const catalog = vi.spyOn(api, "catalog").mockImplementation(async (_company, query) => {
      if (query === "101") return { products: [offPage, archived], total: 1 };
      if (query === "next") {
        if (failures++ === 0) throw new ApiError("network", 0, "offline");
        return { products: [], total: 0 };
      }
      return { products, total: products.length };
    });
    vi.spyOn(api, "shelves").mockImplementation((_company, id) => Promise.resolve(locations(id)));
    const count = vi.spyOn(api, "countStock").mockRejectedValue(new ApiError("network", 0, "lost"));
    sessionStorage.clear();
    root = document.createElement("div");
    app = createApp(Catalog, { companyId: "company", userLogin: "admin" });
    app.mount(root);
    await flush();
    await tab("count");
    const searchInput = root.querySelector<HTMLInputElement>('[data-test="count-sku-search"]')!;
    const search = async (query: string) => {
      searchInput.value = query;
      searchInput.dispatchEvent(new Event("input"));
      searchInput.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter" }));
      await flush();
    };
    const picker = root.querySelector<HTMLSelectElement>('[data-test="count-product"]')!;
    expect(Array.from(picker.options, option => option.value)).not.toContain(offPage.product_id);
    await search("101");
    expect(catalog).toHaveBeenCalledWith("company", "101", 1);
    expect(Array.from(picker.options, option => option.value)).toEqual(["", offPage.product_id]);
    expect(root.querySelector('[data-test="supplier-draft-sku-search"]')).toBeNull();
    await tab("orders");
    expect(root.querySelector<HTMLInputElement>('[data-test="supplier-draft-sku-search"]')?.value).toBe("");
    await tab("count");
    expect(root.querySelector('[data-test="count-sku-search"]')).toBe(searchInput);
    expect(searchInput.value).toBe("101");
    await select("count-product", offPage.product_id);
    await select("count-shelf", "A-01");
    const qty = root.querySelector<HTMLInputElement>('[data-test="count-qty"]')!;
    qty.value = "7";
    qty.dispatchEvent(new Event("input"));
    await search("next");
    root.querySelector<HTMLButtonElement>('[data-test="count-search-retry"]')!.click();
    await flush();
    expect(root.querySelector('[data-test="count-search-empty"]')).not.toBeNull();
    expect(picker.value).toBe(offPage.product_id);
    expect(qty.value).toBe("7");
    expect(count).not.toHaveBeenCalled();
    root.querySelector('[data-test="count-form"]')!.dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();
    expect(count).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      company_id: "company", product_id: offPage.product_id, location_id: "A-01", counted_quantity: 7,
    }));
    expect(root.querySelector('[data-test="count-pending"]')?.textContent).toContain("SKU-101");
    sessionStorage.clear();
  });

  it("shows and searches an order-line product that is not on the first catalog page", async () => {
    const order: SupplierOrder = {
      order_id: "fixture-order", supplier_id: "fixture-supplier", supplier: "Fixture", product_id: "outside-page", quantity: 4,
      lines: [{ product_id: "outside-page", quantity: 4, sku: "SKU-101", product_name: "Industrial relay" }], status: "draft",
      location_id: null, stock_entry: null, invoice_amount: null, invoice_reference: null,
    };
    vi.spyOn(api, "supplierOrders").mockResolvedValue({ orders: [order] });
    vi.spyOn(api, "shelves").mockImplementation((_company, id) => Promise.resolve(locations(id)));
    root = document.createElement("div");
    app = createApp(Catalog, { companyId: "company", userLogin: "admin" });
    app.mount(root);
    await flush();
    await tab("orders");
    expect(root.querySelector('[data-test="supplier-order"]')?.textContent).toContain("SKU-101 × 4");
    const search = root.querySelector<HTMLInputElement>('[data-test="supplier-order-search"]')!;
    for (const term of ["  sku-101  ", "industrial relay"]) {
      search.value = term;
      search.dispatchEvent(new Event("input"));
      await flush();
      expect(root.querySelector('[data-test="supplier-order"]')?.textContent).toContain("SKU-101");
    }
    expect(api.catalog).toHaveBeenCalledTimes(1);
  });

  it("retains the same draft reference if the acknowledgement lacks an order ID", async () => {
    const key = 'smartstock:pending-supplier-draft:' + JSON.stringify(["company", "admin"]);
    const request = { company_id: "company", supplier_id: "fixture-supplier", operation_reference: "fixture-reference",
      lines: [{ product_id: "A", quantity: 4 }] };
    sessionStorage.setItem(key, JSON.stringify({ request, summary: "Fixture · A × 4" }));
    const order: SupplierOrder = {
      order_id: "fixture-order", supplier_id: "fixture-supplier", supplier: "Fixture", product_id: "A",
      quantity: 4, lines: request.lines, status: "draft", location_id: null, stock_entry: null,
      invoice_amount: null, invoice_reference: null,
    };
    const create = vi.spyOn(api, "createSupplierOrder").mockResolvedValueOnce({} as SupplierOrder).mockResolvedValueOnce(order);
    vi.spyOn(api, "shelves").mockImplementation((_company, id) => Promise.resolve(locations(id)));
    root = document.createElement("div");
    app = createApp(Catalog, { companyId: "company", userLogin: "admin" });
    app.mount(root);
    await flush();
    await tab("orders");
    const retry = () => root.querySelector<HTMLButtonElement>('[data-test="supplier-draft-retry"]')!.click();
    try {
      retry();
      await flush();
      expect(JSON.parse(sessionStorage.getItem(key)!).request).toEqual(request);
      expect(root.querySelector('[data-test="supplier-draft-saved"]')).toBeNull();
      retry();
      await flush();
      expect(create.mock.calls).toEqual([[request], [request]]);
      expect(sessionStorage.getItem(key)).toBeNull();
      expect(root.querySelector('[data-test="supplier-draft-saved"]')).not.toBeNull();
    } finally {
      sessionStorage.removeItem(key);
    }
  });

  it("shows a posted supplier credit separately from a voided reference-only invoice", async () => {
    const returned: SupplierOrder = {
      order_id: "reference-only", supplier_id: "fixture-supplier", supplier: "Fixture", product_id: "A", quantity: 4,
      lines: [{ product_id: "A", quantity: 4 }], status: "returned", location_id: "A-01",
      stock_entry: "receipt", invoice_amount: "40", invoice_reference: "REF-1", invoice_voided: true,
    };
    const credited = { ...returned, order_id: "posted-bill", purchase_invoice: "PO-1", purchase_credit: "CREDIT-10", return_stock_entry: "RETURN-10" };
    vi.spyOn(api, "supplierOrders").mockResolvedValue({ orders: [credited, returned] });
    root = document.createElement("div");
    app = createApp(Catalog, { companyId: "company", userLogin: "admin" });
    app.mount(root);
    await flush();
    await tab("orders");
    const [posted, referenceOnly] = [...root.querySelectorAll('[data-test="supplier-order"]')];
    expect(posted.querySelector('[data-test="supplier-credit-posted"]')?.textContent).toContain("CREDIT-10");
    expect(posted.querySelector('[data-test="order-invoice-voided"]')).toBeNull();
    expect(referenceOnly.querySelector('[data-test="order-invoice-voided"]')?.textContent).toContain("REF-1");
    expect(referenceOnly.querySelector('[data-test="supplier-credit-posted"]')).toBeNull();
    expect(posted.querySelector('[data-test="supplier-return-stock-entry"]')?.textContent).toContain("RETURN-10");
    expect(referenceOnly.querySelector('[data-test="supplier-return-stock-entry"]')).toBeNull();
  });

  it("shows a full receipt as saved even if refreshing supplier orders fails", async () => {
    const draft: SupplierOrder = {
      order_id: "fixture-order", supplier_id: "fixture-supplier", supplier: "Fixture", product_id: "A", quantity: 4,
      lines: [{ product_id: "A", quantity: 4 }], status: "draft", location_id: null,
      stock_entry: null, invoice_amount: null, invoice_reference: null,
    };
    const received = { ...draft, status: "received", location_id: "A-01", stock_entry: "fixture-receipt",
      receipt_stock_entry: "fixture-receipt" };
    const list = vi.spyOn(api, "supplierOrders")
      .mockResolvedValueOnce({ orders: [draft] })
      .mockRejectedValueOnce(new ApiError("network", 0, "offline"))
      .mockResolvedValue({ orders: [received] });
    vi.spyOn(api, "shelves").mockImplementation((_company, id) => Promise.resolve(locations(id)));
    const receive = vi.spyOn(api, "receiveSupplierOrder").mockImplementation(async body => ({
      ...received, receipt_company_id: body.company_id, receipt_reference: body.reference,
    }));
    root = document.createElement("div");
    app = createApp(Catalog, { companyId: "company", userLogin: "admin" });
    app.mount(root);
    await flush();
    await tab("orders");
    await select("order-shelf", "A-01");
    root.querySelector<HTMLButtonElement>('[data-test="order-receive"]')!.click();
    await flush();
    expect(receive).toHaveBeenCalledTimes(1);
    expect(root.querySelector('[data-test="supplier-order-refresh-error"]')).not.toBeNull();
    expect(root.querySelector('[data-test="order-receive"]')).toBeNull();
    expect(root.querySelector('[data-test="catalog-error"]')).toBeNull();
    root.querySelector<HTMLButtonElement>('[data-test="supplier-order-refresh"]')!.click();
    await flush();
    expect(list).toHaveBeenCalledTimes(3);
    expect(receive).toHaveBeenCalledTimes(1);
    expect(root.querySelector('[data-test="supplier-order-refresh-error"]')).toBeNull();
  });

  it.each([false, true])("refreshes a conflicting supplier delivery without posting again (retry %s)", async (retry) => {
    sessionStorage.clear();
    const draft: SupplierOrder = {
      order_id: "conflict-order", supplier_id: "fixture-supplier", supplier: "Fixture", product_id: "A", quantity: 3,
      lines: [{ product_id: "A", quantity: 3 }], status: "draft", location_id: null,
      stock_entry: null, invoice_amount: null, invoice_reference: null,
    };
    const current: SupplierOrder = { ...draft, status: "partial", stock_entry: "other-entry",
      lines: [{ product_id: "A", quantity: 3, received_quantity: 2, remaining_quantity: 1 }] };
    const list = vi.spyOn(api, "supplierOrders")
      .mockResolvedValueOnce({ orders: [draft] })
      .mockRejectedValueOnce(new ApiError("network", 0, "offline"))
      .mockResolvedValueOnce({ orders: [current] });
    vi.spyOn(api, "shelves").mockImplementation((_company, id) => Promise.resolve(locations(id)));
    const receive = vi.spyOn(api, "receiveSupplierOrder");
    if (retry) receive.mockRejectedValueOnce(new ApiError("network", 0, "offline"));
    receive.mockRejectedValueOnce(new ApiError("receipt_exceeds_order", 409, "More than the open quantity."));
    root = document.createElement("div");
    app = createApp(Catalog, { companyId: "company", userLogin: "admin" });
    app.mount(root);
    await flush();
    await tab("orders");
    await select("order-shelf", "A-01");
    const qtySelector = '[data-test="part-qty"]';
    const qty = root.querySelector<HTMLInputElement>(qtySelector)!;
    qty.value = "2";
    qty.dispatchEvent(new Event("input"));
    await flush();
    root.querySelector<HTMLButtonElement>('[data-test="order-receive-part"]')!.click();
    await flush();
    if (retry) {
      root.querySelector<HTMLButtonElement>('[data-test="supplier-receipt-retry"]')!.click();
      await flush();
      expect(receive.mock.calls[1][0]).toEqual(receive.mock.calls[0][0]);
    }
    const sent = retry ? 2 : 1;
    expect(receive).toHaveBeenCalledTimes(sent);
    await tab("products");
    expect(root.querySelector('[role="alert"]')).toBeNull();
    await tab("orders");
    expect(root.querySelector('[data-test="catalog-error"]')).not.toBeNull();
    expect(root.querySelector('[data-test="supplier-receipt-pending"]')).toBeNull();
    expect(root.querySelector<HTMLButtonElement>('[data-test="order-receive-part"]')!.disabled).toBe(true);
    root.querySelector<HTMLButtonElement>('[data-test="supplier-order-refresh"]')!.click();
    await flush();
    expect(list).toHaveBeenCalledTimes(3);
    expect(receive).toHaveBeenCalledTimes(sent);
    expect(root.querySelector<HTMLInputElement>(qtySelector)!.placeholder).toBe("1");
    expect(root.querySelector<HTMLInputElement>(qtySelector)!.value).toBe("2");
  });

  it("replays a full supplier receipt with its off-page SKU label and unchanged payload after reloading", async () => {
    sessionStorage.clear();
    const draft: SupplierOrder = {
      order_id: "full-fixture", supplier_id: "fixture-supplier", supplier: "Fixture", product_id: "off-page-id", quantity: 4,
      lines: [{ product_id: "off-page-id", sku: "SKU-101", quantity: 4, received_quantity: 1 }], status: "partial", location_id: "A-01",
      stock_entry: null, invoice_amount: null, invoice_reference: null,
    };
    const received = { ...draft, status: "received", stock_entry: "latest-order-entry", receipt_stock_entry: "same-receipt" };
    vi.spyOn(api, "supplierOrders").mockResolvedValueOnce({ orders: [draft] }).mockResolvedValue({ orders: [received] });
    vi.spyOn(api, "shelves").mockImplementation((_company, id) => Promise.resolve(locations(id)));
    const receive = vi.spyOn(api, "receiveSupplierOrder").mockRejectedValueOnce(new ApiError("unknown", 503, "temporary error"))
      .mockImplementationOnce(async body => ({
        ...received, receipt_company_id: body.company_id, receipt_reference: "another-receipt",
      }))
      .mockImplementationOnce(async body => ({
        ...received, receipt_company_id: body.company_id, receipt_reference: body.reference,
      }));
    const mount = async () => {
      root = document.createElement("div");
      app = createApp(Catalog, { companyId: "company", userLogin: "admin" });
      app.mount(root);
      await flush();
      await tab("orders");
    };
    await mount();
    await select("order-shelf", "A-01");
    const quantity = root.querySelector<HTMLInputElement>('[data-test="part-qty"]')!;
    quantity.value = "4";
    quantity.dispatchEvent(new Event("input"));
    await flush();
    root.querySelector<HTMLButtonElement>('[data-test="order-receive-part"]')!.click();
    await flush();
    expect(root.querySelector('[data-test="part-input-error"]')?.textContent).toContain("SKU-101");
    expect(receive).not.toHaveBeenCalled();
    quantity.value = "";
    quantity.dispatchEvent(new Event("input"));
    await flush();
    root.querySelector<HTMLButtonElement>('[data-test="order-receive"]')!.click();
    await flush();
    expect(root.querySelector('[data-test="supplier-receipt-pending"]')?.textContent).toContain("SKU-101 × 3");
    const first = receive.mock.calls[0][0];
    expect(first.lines).toEqual([{ product_id: "off-page-id", quantity: 3 }]);
    expect(first.reference).toBeTruthy();
    app.unmount();
    await mount();
    expect(root.querySelector('[data-test="supplier-receipt-pending"]')?.textContent).toContain("SKU-101 × 3");
    expect(receive).toHaveBeenCalledTimes(1);
    root.querySelector<HTMLButtonElement>('[data-test="supplier-receipt-retry"]')!.click();
    await flush();
    expect(receive.mock.calls.map(([payload]) => payload)).toEqual([first, first]);
    expect(root.querySelector('[data-test="supplier-receipt-pending"]')).not.toBeNull();
    expect(root.querySelector('[data-test="supplier-receipt-saved"]')).toBeNull();
    root.querySelector<HTMLButtonElement>('[data-test="supplier-receipt-retry"]')!.click();
    await flush();
    expect(receive.mock.calls.map(([payload]) => payload)).toEqual([first, first, first]);
    expect(root.querySelector('[data-test="supplier-receipt-pending"]')).toBeNull();
    const acknowledgement = root.querySelector('[data-test="supplier-receipt-saved"]')!.textContent;
    expect(acknowledgement).toContain("same-receipt");
    expect(acknowledgement).not.toContain("latest-order-entry");
    sessionStorage.clear();
  });

  it.each(["envelope", "row"] as const)("blocks a mismatched warehouse %s before a read-only retry", async mismatch => {
    const bad = mismatch === "envelope"
      ? { ...locations("A"), warehouse_id: "B" }
      : { ...locations("A"), locations: [...locations("A").locations, ...locations("B").locations] };
    const read = vi.spyOn(api, "shelves").mockResolvedValueOnce(bad).mockResolvedValueOnce(locations("A"));
    const update = vi.spyOn(api, "updateShelf");
    const count = vi.spyOn(api, "countStock");
    root = document.createElement("div");
    app = createApp(Catalog, { companyId: "company", userLogin: "admin" });
    app.mount(root);
    await flush();
    await tab("shelves");
    expect(listedShelves()).toEqual([]);
    await tab("count");
    expect(countShelfValue()).toBe("");
    await tab("shelves");
    root.querySelector<HTMLButtonElement>('[data-test="shelf-read-retry"]')!.click();
    await flush();
    expect(listedShelves()).toEqual(["A-01"]);
    expect(read.mock.calls).toEqual([["company", "A"], ["company", "A"]]);
    expect(update).not.toHaveBeenCalled();
    expect(count).not.toHaveBeenCalled();
  });

  it("clears the previous shelf choice immediately and rejects out-of-order warehouse results", async () => {
    let finishB!: (rows: ReturnType<typeof locations>) => void;
    const slowB = new Promise<ReturnType<typeof locations>>((resolve) => { finishB = resolve; });
    vi.spyOn(api, "shelves").mockImplementation((_company, id) => id === "B" ? slowB : Promise.resolve(locations(id)));
    root = document.createElement("div");
    app = createApp(Catalog, { companyId: "company", userLogin: "admin" });
    app.mount(root);
    await flush();
    await tab("shelves");
    expect(listedShelves()).toEqual(["A-01"]);
    await tab("count");
    await select("count-shelf", "A-01");
    expect(countShelfValue()).toBe("A-01");
    await select("warehouse", "B");
    expect(countShelfValue()).toBe("");
    await tab("shelves");
    expect(listedShelves()).toEqual([]);
    expect(root.querySelector('[data-test="shelves-loading"]')).not.toBeNull();
    await tab("orders");
    await select("warehouse", "C");
    await tab("shelves");
    expect(listedShelves()).toEqual(["C-01"]);
    finishB(locations("B"));
    await flush();
    expect(listedShelves()).toEqual(["C-01"]);
    await tab("count");
    expect(countShelfValue()).toBe("");
  });
});
