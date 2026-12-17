import { describe, expect, it } from "vitest";
import { collectedUnitQuantity, directReceiptQuantity } from "./unit-quantity";

describe("manual receiving quantity", () => {
  it.each([[" ٢۳ ", "23"], ["۳", "3"], ["999999999", "999999999"]])("normalizes %s", (raw, canonical) => {
    expect(directReceiptQuantity(raw)).toBe(canonical);
  });

  it.each(["٠", "٠٢", "٢٫٥", "2.5", "١٬٠٠٠", "1,000", "٢ ٣", "١٠٠٠٠٠٠٠٠٠", "-١", "٢e٢"])(
    "rejects %s without guessing the quantity", raw => expect(directReceiptQuantity(raw)).toBeNull(),
  );
});

describe("manually collected pick quantity", () => {
  it.each([["٠", 0], [" ۰٣ ", 3], ["3", 3]])("reads %s as a whole quantity", (raw, quantity) => {
    expect(collectedUnitQuantity(raw)).toBe(quantity);
  });

  it.each(["", " ", "٣٫٥", "3.0", "٣٬٠٠٠", "-١", "١e١", "9007199254740992"])(
    "rejects %j", raw => expect(collectedUnitQuantity(raw)).toBeNull(),
  );
});
