import { describe, expect, it, vi } from "vitest";
import type { SupplierOrder } from "./api";
import { readSupplierReturn, readSupplierReturnHolds, persistSupplierReturnHold, supplierReturnHoldKey } from "./supplier-return-readback";

const target = { companyId: "company-a", orderId: "order-a", supplierId: "supplier-a", receiptEntry: "RECEIPT-1" };
const row: SupplierOrder = {
  order_id: target.orderId, supplier_id: target.supplierId, supplier: "Fixture Supplier",
  product_id: "test-item", quantity: 2, lines: [{ product_id: "test-item", quantity: 2 }],
  status: "returned", location_id: "A-01", stock_entry: target.receiptEntry, return_stock_entry: "RETURN-1",
  invoice_amount: null, invoice_reference: null,
};

describe("read-only supplier return recovery", () => {
  it("looks up the exact order in its company and reports its original return movement", async () => {
    const lookup = vi.fn(async () => ({ orders: [{ ...row, order_id: "other-order" }, row] }));
    expect(await readSupplierReturn(target, lookup)).toBe(row);
    expect(lookup).toHaveBeenCalledExactlyOnceWith(target.companyId, target.orderId);
  });
  it("keeps uncertain returns unresolved when a row or a distinct voucher is missing", async () => {
    for (const orders of [[], [row, row], [{ ...row, supplier_id: "other-supplier" }],
      [{ ...row, stock_entry: "NEW-RECEIPT" }], [{ ...row, return_stock_entry: row.stock_entry }],
      [{ ...row, return_stock_entry: " " }], [{ ...row, status: "received" }]]) {
      expect(await readSupplierReturn(target, async () => ({ orders }))).toBeNull();
    }
  });
  it("requires a linked, distinct credit for a native supplier bill without making a refund claim", async () => {
    const billedTarget = { ...target, purchaseInvoice: "BILL-1" };
    const billed = { ...row, purchase_invoice: "BILL-1", purchase_credit: "CREDIT-1" };
    expect(await readSupplierReturn(billedTarget, async () => ({ orders: [billed] }))).toBe(billed);
    for (const purchase_credit of [null, " ", "BILL-1"]) {
      expect(await readSupplierReturn(billedTarget, async () => ({ orders: [{ ...billed, purchase_credit }] }))).toBeNull();
    }
    expect(await readSupplierReturn(billedTarget, async () => ({ orders: [{ ...billed, purchase_invoice: "BILL-2" }] }))).toBeNull();
  });
});

describe("supplier return reconciliation after reload", () => {
  it("keeps only identity, partitioned by company and login, and clears just the reconciled order", () => {
    const storage = window.sessionStorage;
    const key = supplierReturnHoldKey(target.companyId, "operator-a");
    const otherKey = supplierReturnHoldKey(target.companyId, "operator-b");
    const otherOrder = { ...target, orderId: "order-b" };
    try {
      const form = { ...target, action: "return", amount: "200", paymentReference: "private-test-payment" };
      persistSupplierReturnHold(storage, key, form, true);
      persistSupplierReturnHold(storage, key, otherOrder, true);
      expect(JSON.parse(storage.getItem(key)!)).toEqual([target, otherOrder]);
      expect(readSupplierReturnHolds(storage, otherKey, target.companyId)).toEqual([]);
      expect(() => readSupplierReturnHolds(storage, key, "other-company")).toThrow();
      persistSupplierReturnHold(storage, key, target, false);
      expect(readSupplierReturnHolds(storage, key, target.companyId)).toEqual([otherOrder]);
      persistSupplierReturnHold(storage, key, otherOrder, false);
      expect(storage.getItem(key)).toBeNull();
    } finally { storage.removeItem(key); }
  });
});
