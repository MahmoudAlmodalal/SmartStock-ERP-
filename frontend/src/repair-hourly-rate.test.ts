import { describe, expect, it } from "vitest";
import { repairHourlyRate } from "./repair-hourly-rate";

describe("repair hourly rates", () => {
  it.each([["٦٢٫٥٠", "62.50"], [" ۶۲,۵ ", "62.5"], ["0.01", "0.01"], ["٩٩٩٩٩٩٩٩٩٫٩٩", "999999999.99"]])(
    "normalizes %s without rounding", (input, expected) => expect(repairHourlyRate(input)).toBe(expected),
  );
  it.each(["", "٠", "٠٫٠٠", "٦٢٫٥٥٥", "٦٢,٥٫٠", "١٬٠٠٠", "1,000", "١e٢", "+1", "-1", "١٠٠٠٠٠٠٠٠٠"])(
    "refuses %s", input => expect(repairHourlyRate(input)).toBeNull(),
  );
});
