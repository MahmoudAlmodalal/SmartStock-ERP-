import { normalizeUnitDigits } from "./unit-quantity";

export const parcelLimits = { weight: 100, length: 300, width: 300, height: 300 };
export type ParcelField = keyof typeof parcelLimits;

export function carrierMeasurement(raw: string, field: ParcelField): string | null {
  const normalized = normalizeUnitDigits(raw).replace(/[٫,]/g, ".");
  // Decimal markers are accepted, but grouping, signs and exponents are not.
  if (normalized.length > 16 || !/^\d+(\.\d{1,3})?$/.test(normalized)) return null;
  const value = Number(normalized);
  return value >= 0.01 && value <= parcelLimits[field] ? normalized : null;
}

export function carrierParcel(raw: Record<ParcelField, string>): Record<ParcelField, string> | null {
  const weight = carrierMeasurement(raw.weight, "weight");
  const length = carrierMeasurement(raw.length, "length");
  const width = carrierMeasurement(raw.width, "width");
  const height = carrierMeasurement(raw.height, "height");
  return weight === null || length === null || width === null || height === null ? null : { weight, length, width, height };
}
