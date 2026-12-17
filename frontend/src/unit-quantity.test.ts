import { describe, expect, it } from "vitest";
import { directReceiptQuantity } from "./unit-quantity";

describe("manual receiving quantity", () => {
  it.each([[" ٢۳ ", "23"], ["۳", "3"], ["999999999", "999999999"]])("normalizes %s", (raw, canonical) => {
    expect(directReceiptQuantity(raw)).toBe(canonical);
  });

  it.each(["٠", "٠٢", "٢٫٥", "2.5", "١٬٠٠٠", "1,000", "٢ ٣", "١٠٠٠٠٠٠٠٠٠", "-١", "٢e٢"])(
    "rejects %s without guessing the quantity", raw => expect(directReceiptQuantity(raw)).toBeNull(),
  );
});
