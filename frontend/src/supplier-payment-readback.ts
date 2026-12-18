import type { SupplierOrder } from "./api";
import { supplierInvoiceCents, type SupplierBillRequest } from "./supplier-invoice-readback";

type Payment = NonNullable<SupplierOrder["payments"]>[number];
export type SupplierPaymentAttempt = { request: SupplierBillRequest; supplierId: string; invoiceId: string };
export type SupplierPaymentStatus = { state: "found"; order: SupplierOrder; payment: Payment }
  | { state: "absent" | "conflict" | "unavailable" };

export function matchSupplierPayment(attempt: SupplierPaymentAttempt, orders: SupplierOrder[]): SupplierPaymentStatus {
  if (orders.length !== 1) return { state: "unavailable" };
  const [order] = orders;
  if (order.order_id !== attempt.request.order_id || order.supplier_id !== attempt.supplierId) return { state: "unavailable" };
  if (order.status !== "received" || order.purchase_invoice !== attempt.invoiceId || order.invoice_voided || order.purchase_credit) {
    return { state: "conflict" };
  }
  if (!Array.isArray(order.payments)) return { state: "unavailable" };
  const reference = attempt.request.reference.toLowerCase();
  const matching = order.payments.filter(payment => payment.reference?.toLowerCase() === reference);
  if (!matching.length) return { state: "absent" };
  const [payment] = matching;
  const cents = supplierInvoiceCents(attempt.request.amount);
  if (matching.length !== 1 || cents === null || !payment.payment_entry || supplierInvoiceCents(payment.amount) !== cents) {
    return { state: "conflict" };
  }
  return { state: "found", order, payment };
}
