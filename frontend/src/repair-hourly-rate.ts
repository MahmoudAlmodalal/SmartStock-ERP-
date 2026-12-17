import { normalizeUnitDigits } from "./unit-quantity";

/** Match the server's positive two-decimal rate, without rounding or grouping. */
export function positiveRepairCharge(raw: string): string | null {
  const rate = normalizeUnitDigits(raw).replace(/[٫,]/g, ".");
  if (!/^\d{1,9}(?:\.\d{1,2})?$/.test(rate) || !/[1-9]/.test(rate)) return null;
  return rate;
}

export const repairHourlyRate = positiveRepairCharge;
