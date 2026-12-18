import type { Order } from "./api";

export type CancellationTarget = { companyId: string; orderId: string; orderReference: string };
export type RecordedCancellation = "cancelled" | "return_pending" | "unconfirmed";

const HOLD_LIMIT = 20;
const reference = (value: unknown): value is string =>
  typeof value === "string" && value.length > 0 && value.length <= 140 && value.trim() === value;

export const cancellationHoldKey = (company: string, login: string) =>
  "smartstock:pending-order-cancellations:" + JSON.stringify([company, login]);

export function readCancellationHolds(storage: Storage, key: string, company: string): CancellationTarget[] {
  const raw: unknown = JSON.parse(storage.getItem(key) ?? "[]");
  if (!Array.isArray(raw) || raw.length > HOLD_LIMIT || !raw.every(target => target && target.companyId === company
      && reference(target.orderId) && reference(target.orderReference))
      || new Set(raw.map(target => target.orderId)).size !== raw.length) {
    throw new Error("Invalid held cancellations.");
  }
  return raw.map(target => ({ companyId: company, orderId: target.orderId, orderReference: target.orderReference }));
}

export function rememberCancellationHold(storage: Storage, key: string, target: CancellationTarget): void {
  if (![target.companyId, target.orderId, target.orderReference].every(reference)) throw new Error("Invalid cancellation identity.");
  const holds = readCancellationHolds(storage, key, target.companyId);
  if (holds.length === HOLD_LIMIT || holds.some(item => item.orderId === target.orderId)) {
    throw new Error("Cancellation already held or list is full.");
  }
  storage.setItem(key, JSON.stringify([...holds, { companyId: target.companyId, orderId: target.orderId, orderReference: target.orderReference }]));
}

export function clearCancellationHold(storage: Storage, key: string, target: CancellationTarget): void {
  const holds = readCancellationHolds(storage, key, target.companyId);
  const keep = holds.filter(item => item.orderId !== target.orderId || item.orderReference !== target.orderReference);
  if (keep.length) storage.setItem(key, JSON.stringify(keep));
  else storage.removeItem(key);
}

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
