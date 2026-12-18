import { describe, expect, it } from "vitest";
import { normalizeDecimalInput } from "./decimal-input";

describe("localized decimal entry", () => {
  it.each([
    ["15.50", "15.50"],
    ["15,50", "15.50"],
    ["15,5", "15.5"],
    ["0,01", "0.01"],
    ["1234,5678", "1234.5678"],
    ["١٥٫٥٠", "15.50"],
    ["۱۵,۵۰", "15.50"],
    [" 62,50 ", "62.50"],
    ["100", "100"],
    ["١٠٠", "100"],
  ])("normalizes %s to %s", (raw, expected) => expect(normalizeDecimalInput(raw)).toBe(expected));

  it.each([
    "",
    " ",
    "1,000",
    "10,000",
    "1.234,56",
    "1,234.56",
    "١٬٠٠٠",
    "1 000,50",
    "15,",
    ",50",
    "15,,50",
    "15.5.0",
    "١٥٫٥,٠",
  ])("does not guess %s", raw => expect(normalizeDecimalInput(raw)).toBeNull());
});
