import { expect, it } from "vitest";
import { parsePutawayQuantity } from "./putaway-quantity";

it("accepts ASCII and both Arabic digit sets as exact whole units", () => {
  expect(parsePutawayQuantity("2")).toBe(2);
  expect(parsePutawayQuantity(" ٢٣ ")).toBe(23);
  expect(parsePutawayQuantity("۱۲")).toBe(12);
  expect(parsePutawayQuantity(" \t")).toBeNull();
});
it("rejects decimal, separators, sign, exponent, controls and unsafe integer", () => {
  for (const input of ["٢٫٥", "٢٬٠٠٠", "2,000", "2.0", "+2", "-٢", "2e3", "١ ٢", "١\u200f", "9007199254740992"]) {
    expect(parsePutawayQuantity(input), input).toBeNaN();
  }
});
