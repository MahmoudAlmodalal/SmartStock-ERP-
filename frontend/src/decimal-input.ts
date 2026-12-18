import { normalizeUnitDigits } from "./unit-quantity";

/**
 * Normalize a localized decimal entry to the canonical dot form the API
 * expects, without ever guessing a value:
 *
 * - Arabic-Indic and Persian digits and the Arabic decimal separator (٫)
 *   are translated, as before.
 * - A comma is the German decimal separator, so "15,50" means 15.50. A
 *   comma followed by exactly three digits ("1,000") is ambiguous with a
 *   thousands grouping and is rejected, matching the existing repair-rate
 *   and carrier-measurement policy.
 * - Grouping separators (٬, spaces, or a dot beside a comma) and repeated
 *   separators are rejected rather than inferred.
 *
 * Returns null when the entry cannot be normalized unambiguously; each
 * caller still applies its own precision, range and sign rules to the
 * canonical string.
 */
export function normalizeDecimalInput(raw: string): string | null {
  const text = normalizeUnitDigits(raw).replace(/٫/g, ".");
  if (!text) return null;
  if (/٬|\s/.test(text)) return null;
  const separators = text.match(/[.,]/g) ?? [];
  if (separators.length > 1) return null;
  if (separators[0] === ",") {
    const [whole, fraction] = text.split(",");
    if (!/^\d+$/.test(whole) || !/^\d+$/.test(fraction) || fraction.length === 3) return null;
    return `${whole}.${fraction}`;
  }
  return text;
}
