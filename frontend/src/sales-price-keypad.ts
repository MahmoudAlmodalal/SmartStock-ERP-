import { normalizeDecimalInput } from "./decimal-input";

/** Keep the exact authorized unit price. Never infer a grouping separator or round. */
export function salesPriceInput(raw: string): string | null {
  const value = normalizeDecimalInput(raw);
  return value !== null && /^\d{1,9}(?:\.\d{1,2})?$/.test(value) && /[1-9]/.test(value) ? value : null;
}
