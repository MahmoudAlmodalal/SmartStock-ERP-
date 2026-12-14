import type { BlindCountStart } from "./api";

export type BlindCountDraft = { request: BlindCountStart; baseline_id?: string };
const UUID = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i;
export const isBlindCountId = (id: unknown): id is string => typeof id === "string" && UUID.test(id);

export const blindCountDraftKey = (companyId: string, login: string) =>
  "smartstock:blind-count:" + JSON.stringify([companyId, login]);

export function loadBlindCountDraft(storage: Storage, companyId: string, login: string): BlindCountDraft | null {
  const raw = storage.getItem(blindCountDraftKey(companyId, login));
  if (raw === null) return null;
  const value = JSON.parse(raw);
  const req = value?.request;
  if (!req || req.company_id !== companyId || !isBlindCountId(req.location_id) || !isBlindCountId(req.product_id)
    || !isBlindCountId(req.operation_reference) || (value.baseline_id !== undefined && !isBlindCountId(value.baseline_id))) {
    throw new Error("Invalid blind count draft");
  }
  // Reconstruct the exact approved fields instead of forwarding stored extras.
  return {
    request: {
      company_id: companyId, location_id: req.location_id, product_id: req.product_id,
      operation_reference: req.operation_reference,
    },
    ...(value.baseline_id ? { baseline_id: value.baseline_id } : {}),
  };
}

export function storeBlindCountDraft(storage: Storage, login: string, value: BlindCountDraft): void {
  storage.setItem(blindCountDraftKey(value.request.company_id, login), JSON.stringify(value));
}
