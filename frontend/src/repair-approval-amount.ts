import { normalizeUnitDigits } from "./unit-quantity";

/** Preserve the exact approved amount, including zero for parts-only consent. */
export function repairApprovalAmount(raw: string): string | null {
  const amount = normalizeUnitDigits(raw).replace(/٫/g, ".");
  // A comma can be a thousands separator. Do not guess which value was approved.
  return /^\d{1,9}(?:\.\d{1,6})?$/.test(amount) ? amount : null;
}
