import type { ReceiptRequest } from "./api";

/** One uncertain receipt per site, company and user, kept in this browser. */
const PREFIX = "smartstock:pending-receipt";

export function pendingKey(origin: string, companyId: string, user: string): string {
  return `${PREFIX}:${origin}:${companyId}:${user}`;
}

export function loadPending(storage: Storage, key: string): ReceiptRequest | null {
  try {
    const value = JSON.parse(storage.getItem(key) ?? "null");
    return value && typeof value.operation_ref === "string" ? (value as ReceiptRequest) : null;
  } catch {
    return null;
  }
}

export function savePending(storage: Storage, key: string, request: ReceiptRequest): void {
  storage.setItem(key, JSON.stringify(request));
}

export function clearPending(storage: Storage, key: string, operationRef: string): void {
  // A later submission in another tab may have replaced this slot while awaiting a reply.
  if (loadPending(storage, key)?.operation_ref === operationRef) storage.removeItem(key);
}

/** Release a verified result without treating restricted or unreadable storage as empty. */
export function releaseRecordedPending(
  storage: Pick<Storage, "getItem" | "removeItem">, key: string, request: ReceiptRequest,
): ReceiptRequest | null {
  const read = (): ReceiptRequest | null => {
    const raw = storage.getItem(key);
    if (raw === null) return null;
    const saved: ReceiptRequest | null = JSON.parse(raw);
    if (!saved || typeof saved.operation_ref !== "string" || !saved.operation_ref ||
        saved.company_id !== request.company_id) throw new Error("Unreadable pending receipt");
    return saved;
  };
  const saved = read();
  if (saved?.operation_ref !== request.operation_ref) return saved;
  storage.removeItem(key);
  return read();
}

export function newOperationRef(): string {
  return crypto.randomUUID();
}
