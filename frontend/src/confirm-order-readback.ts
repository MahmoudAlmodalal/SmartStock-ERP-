import type { Order } from "./api";
import type { CancellationTarget } from "./cancel-order-readback";

type ConfirmationRow = Pick<Order, "order_id" | "external_order_id" | "status" | "sales_order">;
export type OrderConfirmationReadback =
  | { status: "confirmed"; salesOrder: string }
  | { status: "shortage" | "unconfirmed" };

export async function readOrderConfirmation(
  target: CancellationTarget,
  lookup: (company: string, reference: string) => Promise<{ orders: ConfirmationRow[] }>,
): Promise<OrderConfirmationReadback> {
  if (!target.companyId || !target.orderId || !target.orderReference) return { status: "unconfirmed" };
  const result = await lookup(target.companyId, target.orderReference);
  if (!Array.isArray(result?.orders)) return { status: "unconfirmed" };
  const rows = result.orders.filter(order => order?.order_id === target.orderId && order.external_order_id === target.orderReference);
  if (rows.length !== 1) return { status: "unconfirmed" };
  const order = rows[0];
  if (order?.status === "confirmed" && typeof order.sales_order === "string" && order.sales_order.trim()) {
    return { status: "confirmed", salesOrder: order.sales_order };
  }
  if (order?.status === "shortage") return { status: "shortage" };
  return { status: "unconfirmed" };
}
