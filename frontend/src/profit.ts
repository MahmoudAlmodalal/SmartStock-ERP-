import type { ComputedRef, InjectionKey } from "vue";

export const profitAccess: InjectionKey<ComputedRef<boolean>> = Symbol("profitAccess");
export const canViewProfit = (role?: string) => role === "Owner" || role === "Administrator";

type Amount = string | number | null | undefined;
export interface Estimate {
  currency: string;
  rate: Amount;
  lines: { cost: Amount; quantity: number; price?: Amount }[];
  // Saved quotes and PCs have a net total. Draft unit prices are in base currency.
  net?: Amount;
}

export function lockedRate(doc: {currency: string; base_currency?: string; locked_rate?: Amount}, base?: string) {
  if (!base || (doc.base_currency && doc.base_currency !== base)) return null;
  return !doc.currency || doc.currency === base ? 1 : doc.locked_rate;
}

function cents(value: Amount) {
  if (value == null || !/^\d+(\.\d{1,2})?$/.test(String(value))) return null;
  const [whole, fraction = ""] = String(value).split(".");
  return BigInt(whole + fraction.padEnd(2, "0"));
}

// Match commerce.money: round draft units before multiplication, convert total cost once.
function rounded(n: bigint, d: bigint) {
  return (n + d / 2n) / d;
}
export function estimate({rate, lines, net, currency}: Estimate) {
  if (!currency || !lines.length || !/^\d+(\.\d+)?$/.test(String(rate))) return null;
  const [integer, fraction = ""] = String(rate).split(".");
  const divisor = BigInt(integer + fraction);
  if (!divisor) return null;
  const scale = 10n ** BigInt(fraction.length);
  const convert = (amount: bigint) => rounded(amount * scale, divisor);
  let cost = 0n;
  let revenue = net === undefined ? 0n : cents(net);
  if (revenue === null) return null;
  for (const line of lines) {
    const unit = cents(line.cost);
    if (unit === null || !Number.isSafeInteger(line.quantity) || line.quantity <= 0) return null;
    const count = BigInt(line.quantity);
    cost += unit * count;
    if (net === undefined) {
      const price = cents(line.price);
      if (price === null) return null;
      revenue += convert(price) * count;
    }
  }
  const profit = revenue - convert(cost);
  const magnitude = profit < 0n ? -profit : profit;
  const percent = revenue ? rounded(magnitude * 10000n, revenue) : null;
  const format = (n: bigint) => (profit < 0n && n ? "−" : "") + n / 100n + "." + String(n % 100n).padStart(2, "0");
  return {amount: format(magnitude), percent: percent === null ? "—" : format(percent) + "%", loss: profit < 0n};
}
