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

export function newOperationRef(): string {
  return crypto.randomUUID();
}
