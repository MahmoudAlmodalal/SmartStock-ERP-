import { normalizeDecimalInput } from "./decimal-input";

/** Match the server's positive two-decimal rate, without rounding or grouping. */
export function positiveRepairCharge(raw: string): string | null {
  const rate = normalizeDecimalInput(raw);
  if (rate === null || !/^\d{1,9}(?:\.\d{1,2})?$/.test(rate) || !/[1-9]/.test(rate)) return null;
  return rate;
}

export const repairHourlyRate = positiveRepairCharge;
