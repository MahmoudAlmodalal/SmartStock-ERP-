// ERPNext sums raw line extensions, then rounds the result to cents.
// Verify that evidence without using binary floats or summing rounded lines.
const CENT_SCALE = 24n;
const MONEY = /^\d{1,28}\.\d{2}$/;
const DECIMAL = /^(\d{1,28})(?:\.(\d{1,24}))?(?:[eE]([+-]?\d{1,2}))?$/;
const SCALE = 10n ** CENT_SCALE;
type BillLine = { quantity: number; unit_rate: string; subtotal: string };

function scaledRate(rate: string): bigint | null {
  if (typeof rate !== "string" || rate.length > 60) return null;
  const parsed = DECIMAL.exec(rate);
  if (!parsed) return null;
  const [, whole, fraction = "", exponent = "0"] = parsed;
  const shift = BigInt(exponent) - BigInt(fraction.length) + CENT_SCALE + 2n;
  if (shift < 0n || shift > 50n) return null;
  const amount = BigInt(whole + fraction) * 10n ** shift;
  return amount > 0n ? amount : null;
}

function roundedCents(amount: bigint): bigint {
  const units = amount / SCALE;
  const twiceRemainder = 2n * (amount % SCALE);
  return units + (twiceRemainder > SCALE || (twiceRemainder === SCALE && units % 2n === 1n) ? 1n : 0n);
}

function moneyMatches(value: string, amount: bigint): boolean {
  return typeof value === "string" && MONEY.test(value)
    && BigInt(value.replace(".", "")) === roundedCents(amount);
}

export function previewTotalsMatch(lines: BillLine[], total: string): boolean {
  if (!lines.length || lines.length > 100) return false;
  let sum = 0n;
  for (const line of lines) {
    if (!Number.isSafeInteger(line.quantity) || line.quantity < 1) return false;
    const perUnit = scaledRate(line.unit_rate);
    if (perUnit === null) return false;
    const amount = BigInt(line.quantity) * perUnit;
    if (!moneyMatches(line.subtotal, amount)) return false;
    sum += amount;
  }
  return moneyMatches(total, sum);
}
