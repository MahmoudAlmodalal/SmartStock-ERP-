import { normalizeDecimalInput } from "./decimal-input";

/** Preserve the exact approved amount, including zero for parts-only consent. */
export function repairApprovalAmount(raw: string): string | null {
  // A German decimal comma is accepted, but an ambiguous grouping comma
  // ("1,000") is not: never guess which value was approved.
  const amount = normalizeDecimalInput(raw);
  return amount !== null && /^\d{1,9}(?:\.\d{1,6})?$/.test(amount) ? amount : null;
}
