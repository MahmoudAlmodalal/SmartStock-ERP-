/** Mobile Arabic keyboards can supply either Arabic-Indic digit set.
 * A blank is no proposal. Fractions, grouping, signs and unsafe integers are invalid. */
export function parsePutawayQuantity(text: string): number | null {
  const input = text.trim();
  if (!input) return null;
  const normalized = input.replace(/[\u0660-\u0669\u06f0-\u06f9]/g, digit => {
    const point = digit.charCodeAt(0);
    return String(point - (point >= 0x06f0 ? 0x06f0 : 0x0660));
  });
  if (!/^[0-9]+$/.test(normalized)) return Number.NaN;
  const quantity = Number(normalized);
  return Number.isSafeInteger(quantity) ? quantity : Number.NaN;
}
