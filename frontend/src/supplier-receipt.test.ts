import { describe, expect, it } from "vitest";
import { parseReceiptLines } from "./supplier-receipt";

const row = (productId: string, raw: string, remaining = 5) => ({ productId, raw, remaining });
describe("partial supplier receipt quantities", () => {
  it("accepts whole quantities and skips blank or zero lines", () => {
    expect(parseReceiptLines([row("a", " ٢ "), row("b", ""), row("c", "۰")])).toEqual({
      lines: [{ product_id: "a", quantity: 2 }],
    });
  });
  it.each(["abc", "-2", "1.5", "١٫٥", "١٬٠٠٠", "2e0", "9007199254740993"])("rejects the entire receipt for an invalid line (%s)", (raw) => {
    expect(parseReceiptLines([row("a", "2"), row("b", raw)])).toEqual({ error: { code: "invalid", productId: "b" } });
  });
  it("rejects input beyond the remaining quantity with the affected line", () => {
    expect(parseReceiptLines([row("a", "2"), row("b", "۴", 3)])).toEqual({
      error: { code: "tooMany", productId: "b", remaining: 3 },
    });
  });
  it("does not submit an empty receipt", () => {
    expect(parseReceiptLines([row("a", " "), row("b", "0")])).toEqual({ error: { code: "empty" } });
  });
});
