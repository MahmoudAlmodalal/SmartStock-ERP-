/** Translate keypad digits without accepting decimal or grouping separators. */
export function normalizeUnitDigits(text: string): string {
  return text.trim().replace(/[٠-٩۰-۹]/g, digit => String(digit.charCodeAt(0) & 0xf));
}

export function directReceiptQuantity(text: string): string | null {
  const value = normalizeUnitDigits(text);
  return /^[1-9]\d{0,8}$/.test(value) ? value : null;
}

/** Parse a nonnegative whole number; each form applies its own limits. */
export function wholeUnitQuantity(text: string): number | null {
  const value = normalizeUnitDigits(text);
  if (!/^\d+$/.test(value)) return null;
  const quantity = Number(value);
  return Number.isSafeInteger(quantity) ? quantity : null;
}

/** For the existing direct-count form, zero is a count, not an empty field. */
export function directCountQuantity(raw: string): number | null {
  const text = normalizeUnitDigits(raw);
  if (!/^\d{1,7}$/.test(text)) return null;
  const units = Number(text);
  return units <= 1_000_000 ? units : null;
}
