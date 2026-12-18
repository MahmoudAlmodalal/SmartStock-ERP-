import type { SupplierOrder } from "./api";
import { normalizeDecimalInput } from "./decimal-input";

export type SupplierBillRequest = { company_id: string; order_id: string; amount: string; reference: string };
export type SupplierBillAttempt = { request: SupplierBillRequest; supplierId: string };
export type SupplierBillStatus = { state: "found"; order: SupplierOrder } | { state: "absent" | "conflict" | "unavailable" };

export function supplierInvoiceCents(raw: string): number | null {
  // Preserve the exact cents. Reject symbols, grouping, precision beyond cents, and exponent notation.
  const match = /^(\d{1,9})(?:\.(\d{1,2})(?:0*))?$/.exec(raw.trim());
  if (!match) return null;
  const cents = Number(match[1]) * 100 + Number((match[2] ?? "").padEnd(2, "0"));
  return cents > 0 ? cents : null;
}

export function supplierInvoiceAmountInput(raw: string): string | null {
  const amount = normalizeDecimalInput(raw);
  return amount !== null && supplierInvoiceCents(amount) !== null ? amount : null;
}
export function matchSupplierBill(attempt: SupplierBillAttempt, orders: SupplierOrder[]): SupplierBillStatus {
  if (orders.length !== 1) return { state: "unavailable" };
  const [order] = orders;
  if (order.order_id !== attempt.request.order_id || order.supplier_id !== attempt.supplierId) return { state: "unavailable" };
  if (order.status !== "received" || order.invoice_voided || order.purchase_credit) return { state: "conflict" };
  if (!order.invoice_amount && !order.invoice_reference && !order.purchase_invoice) return { state: "absent" };
  const requested = supplierInvoiceCents(attempt.request.amount);
  const recorded = order.invoice_amount ? supplierInvoiceCents(order.invoice_amount) : null;
  if (requested !== null && requested === recorded && order.invoice_reference === attempt.request.reference) return { state: "found", order };
  return { state: "conflict" };
}
