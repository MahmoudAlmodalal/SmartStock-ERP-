import { describe, expect, it } from "vitest";
import { salesPriceInput } from "./sales-price-keypad";

describe("sales price keypad entry", () => {
  it.each([["١٥٫٥٠", "15.50"], ["۱۵.۵", "15.5"], [" ٠٫٠١ ", "0.01"], ["999999999.99", "999999999.99"]])(
    "normalizes %s to exact cents", (raw, expected) => expect(salesPriceInput(raw)).toBe(expected),
  );
  it.each(["", "٠", "٠٫٠٠", "١٥٫٥٠٠", "١٥٬٥٠", "15,50", "١e٢", "-١", "١٠٠٠٠٠٠٠٠٠"])(
    "does not guess or round %s", raw => expect(salesPriceInput(raw)).toBeNull(),
  );
});
