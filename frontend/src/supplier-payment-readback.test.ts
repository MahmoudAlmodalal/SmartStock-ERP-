import { describe, expect, it } from "vitest";
import type { SupplierOrder } from "./api";
import { matchSupplierPayment, type SupplierPaymentAttempt } from "./supplier-payment-readback";

const attempt: SupplierPaymentAttempt = {
  request: { company_id: "company", order_id: "order", amount: "15.25", reference: "pay-ref" },
  supplierId: "supplier", invoiceId: "PINV-1",
};
const entry = { payment_entry: "PE-1", reference: "PAY-REF", amount: "15.250", posting_date: "2026-12-17" };
const order: SupplierOrder = {
  order_id: "order", supplier_id: "supplier", supplier: "Supplier", product_id: "A", quantity: 1,
  status: "received", lines: [], location_id: null, stock_entry: "receipt", invoice_reference: "BILL-1",
  invoice_amount: "40", purchase_invoice: "PINV-1", payments: [entry],
};
describe("exact supplier payment readback", () => {
  it("recovers a matching payment allocation even after a later payment", () => {
    const read = { ...order, payments: [entry, { ...entry, payment_entry: "PE-2", reference: "unrelated" }] };
    expect(matchSupplierPayment(attempt, [read])).toEqual({ state: "found", order: read, payment: entry });
  });
  it("distinguishes absent, unavailable and conflicting outcomes", () => {
    expect(matchSupplierPayment(attempt, [{ ...order, payments: [] }]).state).toBe("absent");
    for (const rows of [[], [order, order], [{ ...order, supplier_id: "other" }], [{ ...order, payments: undefined }]]) {
      expect(matchSupplierPayment(attempt, rows).state).toBe("unavailable");
    }
    for (const different of [{ purchase_invoice: "PINV-2" }, { status: "returned" as const },
      { payments: [entry, { ...entry, payment_entry: "PE-2" }] }, { payments: [{ ...entry, amount: "15.26" }] }, { purchase_credit: "credit" }]) {
      expect(matchSupplierPayment(attempt, [{ ...order, ...different }]).state).toBe("conflict");
    }
  });
});
