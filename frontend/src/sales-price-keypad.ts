import { normalizeUnitDigits } from "./unit-quantity";

/** Keep the exact authorized unit price. Never infer a grouping separator or round. */
export function salesPriceInput(raw: string): string | null {
  const value = normalizeUnitDigits(raw).replace(/٫/g, ".");
  return /^\d{1,9}(?:\.\d{1,2})?$/.test(value) && /[1-9]/.test(value) ? value : null;
}
