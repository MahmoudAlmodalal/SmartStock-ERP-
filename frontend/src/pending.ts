import type { ReceiptRequest } from "./api";

/** One uncertain receipt per site, company and user, kept in this browser. */
const PREFIX = "smartstock:pending-receipt";
type SavedPending = ReceiptRequest & { reviewed_sku?: string };
function asRequest({ reviewed_sku: _displayOnly, ...request }: SavedPending): ReceiptRequest {
  return request;
}

export function pendingKey(origin: string, companyId: string, user: string): string {
  return `${PREFIX}:${origin}:${companyId}:${user}`;
}

export function loadPending(storage: Storage, key: string): ReceiptRequest | null {
  try {
    const value = JSON.parse(storage.getItem(key) ?? "null");
    return value && typeof value.operation_ref === "string" ? asRequest(value as SavedPending) : null;
  } catch {
    return null;
  }
}

export function savePending(storage: Storage, key: string, request: ReceiptRequest, reviewedSku?: string): void {
  storage.setItem(key, JSON.stringify(reviewedSku ? { ...request, reviewed_sku: reviewedSku } : request));
}

export function loadPendingSku(storage: Storage, key: string, request: ReceiptRequest): string {
  try {
    const saved: SavedPending | null = JSON.parse(storage.getItem(key) ?? "null");
    if (saved?.operation_ref === request.operation_ref && saved.product_id === request.product_id &&
        saved.company_id === request.company_id && typeof saved.reviewed_sku === "string") return saved.reviewed_sku;
  } catch { /* A missing display hint must never block recovery. */ }
  return "";
}

export function clearPending(storage: Storage, key: string, operationRef: string): void {
  // A later submission in another tab may have replaced this slot while awaiting a reply.
  if (loadPending(storage, key)?.operation_ref === operationRef) storage.removeItem(key);
}

/** Read the company-scoped slot without treating restricted or unreadable storage as empty. */
export function inspectPending(
  storage: Pick<Storage, "getItem">, key: string, company: string,
): ReceiptRequest | null {
  const raw = storage.getItem(key);
  if (raw === null) return null;
  const saved: SavedPending | null = JSON.parse(raw);
  if (!saved || saved.company_id !== company ||
      ![saved.operation_ref, saved.product_id, saved.warehouse_id, saved.location_id, saved.quantity, saved.expected_unit_code]
        .every(value => typeof value === "string" && value.trim()) ||
      (saved.serial_numbers !== undefined && (!Array.isArray(saved.serial_numbers) ||
        !saved.serial_numbers.every(value => typeof value === "string"))) ||
      (saved.batch_number !== undefined && typeof saved.batch_number !== "string")) {
    throw new Error("Unreadable pending receipt");
  }
  return asRequest(saved);
}

/** Release a verified result without treating restricted or unreadable storage as empty. */
export function releaseRecordedPending(
  storage: Pick<Storage, "getItem" | "removeItem">, key: string, request: ReceiptRequest,
): ReceiptRequest | null {
  const read = () => inspectPending(storage, key, request.company_id);
  const saved = read();
  if (saved?.operation_ref !== request.operation_ref) return saved;
  storage.removeItem(key);
  return read();
}

export function newOperationRef(): string {
  return crypto.randomUUID();
}
