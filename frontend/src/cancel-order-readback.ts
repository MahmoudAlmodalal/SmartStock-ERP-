import type { Order } from "./api";

export type CancellationTarget = { companyId: string; orderId: string; orderReference: string };
export type RecordedCancellation = "cancelled" | "return_pending" | "unconfirmed";

export async function readOrderCancellation(
  target: CancellationTarget,
  lookup: (company: string, reference: string) => Promise<{ orders: Pick<Order, "order_id" | "external_order_id" | "status">[] }>,
): Promise<RecordedCancellation> {
  if (!target.companyId || !target.orderId || !target.orderReference) return "unconfirmed";
  const reply = await lookup(target.companyId, target.orderReference);
  if (!Array.isArray(reply?.orders)) return "unconfirmed";
  const matches = reply.orders.filter(row =>
    row?.order_id === target.orderId && row.external_order_id === target.orderReference);
  // A different seller can reuse this external reference. A held return is not a completed cancellation.
  if (matches.length !== 1) return "unconfirmed";
  const status = matches[0]?.status;
  return status === "cancelled" || status === "return_pending" ? status : "unconfirmed";
}
