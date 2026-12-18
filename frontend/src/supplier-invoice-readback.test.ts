import { describe, expect, it } from "vitest";
import { matchSupplierBill, supplierInvoiceAmountInput, supplierInvoiceCents, type SupplierBillAttempt } from "./supplier-invoice-readback";
import type { SupplierOrder } from "./api";

const attempt: SupplierBillAttempt = {
  request: { company_id: "company", order_id: "order", amount: "10.50", reference: "BILL-1" },
  supplierId: "supplier",
};
const listed: SupplierOrder = {
  order_id: "order", supplier_id: "supplier", supplier: "Fixture", product_id: "A", quantity: 1,
  lines: [], status: "received", location_id: null, stock_entry: "receipt",
  invoice_amount: "10.500", invoice_reference: "BILL-1",
};
describe("read back a supplier bill", () => {
  it.each([null, "PINV-1"])("returns only the exact matching outcome: %s", purchase_invoice => {
    const order = { ...listed, purchase_invoice };
    expect(matchSupplierBill(attempt, [order])).toEqual({ state: "found", order });
  });
  it("distinguishes empty state from a competing or voided bill", () => {
    expect(matchSupplierBill(attempt, [{ ...listed, invoice_amount: null, invoice_reference: null }]).state).toBe("absent");
    for (const different of [{ invoice_reference: "OTHER" }, { invoice_amount: "10.51" },
      { invoice_voided: true }, { status: "returned" as const }, { purchase_credit: "RET-1" }]) {
      expect(matchSupplierBill(attempt, [{ ...listed, ...different }]).state).toBe("conflict");
    }
  });
  it("does not treat a wrong, missing or duplicated order as a negative result", () => {
    for (const rows of [[], [listed, listed], [{ ...listed, supplier_id: "another" }], [{ ...listed, order_id: "another" }]]) {
      expect(matchSupplierBill(attempt, rows).state).toBe("unavailable");
    }
  });
  it("preserves Arabic and Persian keypad cents but rejects grouped or ambiguous input", () => {
    expect(supplierInvoiceAmountInput("٨٠٫٢٥")).toBe("80.25");
    expect(supplierInvoiceAmountInput("۸۰٫۲۵")).toBe("80.25");
    expect(supplierInvoiceAmountInput("٨٠٬٢٥٠")).toBeNull();
    expect(supplierInvoiceAmountInput("80,25")).toBe("80.25");
    expect(supplierInvoiceAmountInput("1,000")).toBeNull();
  });
  it.each(["0", "1e3", "1000000000", "1.0001", "1,000", "-1"])("rejects ambiguous or invalid amount %s", amount => {
    expect(supplierInvoiceCents(amount)).toBeNull();
  });
});
