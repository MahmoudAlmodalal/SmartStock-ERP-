import type { BlindCountStart } from "./api";
import { normalizeUnitDigits } from "./unit-quantity";

export type BlindCountDraft = {
  request: BlindCountStart;
  baseline_id?: string;
  observed?: string;
  pending_save?: { operation_reference: string; quantity: number };
  attempt_id?: string;
};
const UUID = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i;
export const isBlindCountId = (id: unknown): id is string => typeof id === "string" && UUID.test(id);

export function observedUnits(text: string): number | null {
  const normalized = normalizeUnitDigits(text);
  if (!/^\d{1,7}$/.test(normalized)) return null;
  const units = Number(normalized);
  return units <= 1_000_000 ? units : null;
}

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
  const { observed, pending_save: pending, attempt_id: attempt } = value;
  if ((observed !== undefined && (!value.baseline_id || typeof observed !== "string" || observed.length > 16))
    || (attempt !== undefined && (!value.baseline_id || !isBlindCountId(attempt) || observed !== undefined || pending !== undefined))
    || (pending !== undefined && (!value.baseline_id || !pending || !isBlindCountId(pending.operation_reference)
      || pending.operation_reference === req.operation_reference || !Number.isInteger(pending.quantity)
      || pending.quantity !== observedUnits(observed ?? "")))) {
    throw new Error("Invalid blind count evidence draft");
  }
  // Reconstruct the exact approved fields instead of forwarding stored extras.
  return {
    request: {
      company_id: companyId, location_id: req.location_id, product_id: req.product_id,
      operation_reference: req.operation_reference,
    },
    ...(value.baseline_id ? { baseline_id: value.baseline_id } : {}),
    ...(observed !== undefined ? { observed } : {}),
    ...(pending ? { pending_save: { operation_reference: pending.operation_reference, quantity: pending.quantity } } : {}),
    ...(attempt ? { attempt_id: attempt } : {}),
  };
}

export function storeBlindCountDraft(storage: Storage, login: string, value: BlindCountDraft): void {
  storage.setItem(blindCountDraftKey(value.request.company_id, login), JSON.stringify(value));
}

export type BlindRecountDraft = {
  observed: string;
  pending?: { operation_reference: string; quantity: number };
  attempt_id?: string;
};

export const blindRecountDraftKey = (companyId: string, login: string, baseline: string) =>
  "smartstock:blind-recount:" + JSON.stringify([companyId, login, baseline]);

export function loadBlindRecountDraft(storage: Storage, key: string): BlindRecountDraft | null {
  const raw = storage.getItem(key);
  if (raw === null) return null;
  const draft = JSON.parse(raw);
  const observed = draft?.observed;
  const pending = draft?.pending;
  const receipt = draft?.attempt_id;
  if (typeof observed !== "string" || observed.length > 16
    || (pending !== undefined && (!pending || !isBlindCountId(pending.operation_reference)
      || !Number.isInteger(pending.quantity) || pending.quantity !== observedUnits(observed)))
    || (receipt !== undefined && (!isBlindCountId(receipt) || observed !== "" || pending !== undefined))) {
    throw new Error("Invalid blind recount draft");
  }
  return {
    observed,
    ...(pending ? { pending: { operation_reference: pending.operation_reference, quantity: pending.quantity } } : {}),
    ...(receipt ? { attempt_id: receipt } : {}),
  };
}

export const blindRecountHandoffKey = (companyId: string, login: string) =>
  "smartstock:blind-recount-handoff:" + JSON.stringify([companyId, login]);

export function loadBlindRecountHandoff(storage: Storage, key: string): string | null {
  const baseline = storage.getItem(key);
  if (baseline !== null && !isBlindCountId(baseline)) throw new Error("Invalid blind recount handoff.");
  return baseline;
}
