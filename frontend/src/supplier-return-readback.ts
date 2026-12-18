import type { SupplierOrder } from "./api";

export type SupplierReturnTarget = {
  companyId: string;
  orderId: string;
  supplierId: string;
  receiptEntry: string;
  purchaseInvoice?: string;
};
type Lookup = (companyId: string, orderId: string) => Promise<{ orders: SupplierOrder[] }>;

export async function readSupplierReturn(target: SupplierReturnTarget, lookup: Lookup): Promise<SupplierOrder | null> {
  const { orders } = await lookup(target.companyId, target.orderId);
  const matches = orders.filter(row => row?.order_id === target.orderId);
  if (matches.length !== 1) return null;
  const row = matches[0];
  const returned = row.return_stock_entry?.trim();
  if (row.supplier_id !== target.supplierId || row.status !== "returned" ||
      row.stock_entry !== target.receiptEntry || !returned || returned === target.receiptEntry ||
      (row.purchase_invoice || undefined) !== target.purchaseInvoice ||
      (target.purchaseInvoice && (!row.purchase_credit?.trim() || row.purchase_credit.trim() === target.purchaseInvoice))) {
    return null;
  }
  return row;
}

// Keep identity for reconciliation, not the return command, quantities or payment details.
export const supplierReturnHoldKey = (companyId: string, login: string) =>
  "smartstock:pending-supplier-return:" + JSON.stringify([companyId, login]);

export function readSupplierReturnHolds(storage: Storage, key: string, companyId: string): SupplierReturnTarget[] {
  const value: unknown = JSON.parse(storage.getItem(key) ?? "[]");
  if (!Array.isArray(value)) throw new Error("Unreadable supplier return holds");
  const nonempty = (v: unknown): v is string => typeof v === "string" && !!v.trim();
  const holds = new Map<string, SupplierReturnTarget>();
  for (const row of value) {
    if (!row || row.companyId !== companyId || !nonempty(row.orderId) || !nonempty(row.supplierId) ||
        !nonempty(row.receiptEntry) || (row.purchaseInvoice !== undefined && !nonempty(row.purchaseInvoice)) ||
        holds.has(row.orderId)) throw new Error("Unreadable supplier return hold");
    holds.set(row.orderId, { companyId, orderId: row.orderId, supplierId: row.supplierId,
      receiptEntry: row.receiptEntry, ...(row.purchaseInvoice ? { purchaseInvoice: row.purchaseInvoice } : {}) });
  }
  return [...holds.values()];
}

export function persistSupplierReturnHold(storage: Storage, key: string, target: SupplierReturnTarget, keep: boolean) {
  const holds = readSupplierReturnHolds(storage, key, target.companyId).filter(row => row.orderId !== target.orderId);
  if (keep) {
    const { companyId, orderId, supplierId, receiptEntry, purchaseInvoice } = target;
    holds.push({ companyId, orderId, supplierId, receiptEntry, ...(purchaseInvoice ? { purchaseInvoice } : {}) });
  }
  if (holds.length) storage.setItem(key, JSON.stringify(holds));
  else storage.removeItem(key);
}
