import { wholeUnitQuantity } from "./unit-quantity";

type ReceiptInput = { productId: string; raw: string; remaining: number };
type ReceiptLine = { product_id: string; quantity: number };
export type ReceiptInputError = {
  code: "empty" | "invalid" | "tooMany";
  productId?: string;
  remaining?: number;
};

export function parseReceiptLines(inputs: ReceiptInput[]): { lines: ReceiptLine[] } | { error: ReceiptInputError } {
  const lines: ReceiptLine[] = [];
  for (const { productId, raw, remaining } of inputs) {
    const rawQuantity = raw.trim();
    if (!rawQuantity) continue;
    const quantity = wholeUnitQuantity(rawQuantity);
    if (quantity === null) {
      return { error: { code: "invalid", productId } };
    }
    if (quantity > remaining) return { error: { code: "tooMany", productId, remaining } };
    if (quantity > 0) lines.push({ product_id: productId, quantity });
  }
  return lines.length ? { lines } : { error: { code: "empty" } };
}
