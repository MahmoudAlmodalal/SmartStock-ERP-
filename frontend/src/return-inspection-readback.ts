import type { ReturnInspectionAcknowledgement, ShipmentReturn } from "./api";

export type ReturnInspectionScope = {
  company_id: string;
  order_id: string;
  shipment_id?: string;
  delivery_return: string;
  return_id: string | null;
};

const reference = (value: unknown): value is string =>
  typeof value === "string" && value.length > 0 && value.length <= 140 && value.trim() === value;

export function matchesReturnInspectionAcknowledgement(
  scope: ReturnInspectionScope,
  disposition: "restock" | "scrap",
  reply: ReturnInspectionAcknowledgement | null | undefined,
): boolean {
  return !!reply && reference(scope.delivery_return)
    && (reply.status === "partially_returned" || reply.status === "returned")
    && reply.order_id === scope.order_id && reply.delivery_return === scope.delivery_return
    && reply.return_id === scope.return_id && reply.disposition === disposition;
}

export function returnInspectionKey(company: string, login: string): string {
  return "smartstock:return-inspection-status:" + JSON.stringify([company, login]);
}

export function restoreInspectionScope(storage: Storage, key: string, company: string): ReturnInspectionScope | null {
  const raw = storage.getItem(key);
  if (raw === null) return null;
  const scope = JSON.parse(raw) as ReturnInspectionScope | null;
  if (!scope || scope.company_id !== company || !reference(scope.order_id) || !reference(scope.delivery_return)
      || (scope.shipment_id !== undefined && !reference(scope.shipment_id))
      || (scope.return_id !== null && !reference(scope.return_id))) {
    throw new Error("Invalid stored inspection reference.");
  }
  // Retain only the read target, never the requested decision, shelf, or write reference.
  return { company_id: company, order_id: scope.order_id, shipment_id: scope.shipment_id,
    delivery_return: scope.delivery_return, return_id: scope.return_id };
}

export type RecordedInspection =
  | { status: "unconfirmed" | "quarantined" }
  | { status: "recorded"; disposition: "restock" | "scrap"; stock_entry: string | null; credit_note: string | null };

export async function readReturnInspection(
  scope: ReturnInspectionScope,
  history: (company: string, order: string, shipment?: string) => Promise<{ returns: ShipmentReturn[] }>,
): Promise<RecordedInspection> {
  if (!scope.company_id || !scope.order_id || !scope.delivery_return) return { status: "unconfirmed" };
  const reply = await history(scope.company_id, scope.order_id, scope.shipment_id);
  if (!Array.isArray(reply?.returns)) return { status: "unconfirmed" };
  const { returns } = reply;
  const matches = returns.filter(row => row?.delivery_return === scope.delivery_return && row.return_id === scope.return_id);
  if (matches.length !== 1) return { status: "unconfirmed" };
  const row = matches[0]!;
  if (row.disposition === null) return { status: "quarantined" };
  if (row.disposition !== "restock" && row.disposition !== "scrap") return { status: "unconfirmed" };
  // Report the recorded evidence, without attributing it to this operator or inferring a shelf.
  return { status: "recorded", disposition: row.disposition, stock_entry: row.stock_entry, credit_note: row.credit_note };
}
