import { describe, expect, it } from "vitest";
import { agreedRateFromKeypad, isUnitRate } from "./supplier-price-proposal";

describe("supplier unit rate keypad entry", () => {
  it.each([["١٠٠٫٠٠٠٠", "100.0000"], ["۱۱۰٫۰۰", "110.00"], [" ٠٫٠٠٠١ ", "0.0001"], ["100,25", "100.25"], ["100,2500", "100.2500"]])(
    "preserves the exact agreed price %s", (input, expected) => expect(agreedRateFromKeypad(input)).toBe(expected),
  );
  it.each(["", "٠", "١٠٠٫٠٠٠٠١", "١٠٬٠٠٠", "10,000", "١e٢", "-١", "١٠٠٠٠٠٠٠٠٠"])(
    "rejects %s rather than guessing or rounding", input => expect(agreedRateFromKeypad(input)).toBeNull(),
  );
  it("does not loosen the server or stored request validator", () => {
    expect(isUnitRate("١٠٠٫٠٠")).toBe(false);
    expect(isUnitRate("100.00")).toBe(true);
  });
});
