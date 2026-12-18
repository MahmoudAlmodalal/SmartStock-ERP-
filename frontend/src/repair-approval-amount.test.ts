import { describe, expect, it } from "vitest";
import { repairApprovalAmount } from "./repair-approval-amount";

describe("repair consent amounts", () => {
  it.each([["٠٫٠٠", "0.00"], ["۹۶٫۵۰", "96.50"], [" 123.456789 ", "123.456789"]])(
    "preserves the exact value of %s", (input, expected) => expect(repairApprovalAmount(input)).toBe(expected),
  );
  it.each(["", "١٬٠٠٠", "1,000", "۹۶,۵۰", "٩٦٫٥.٠", "+1", "-١", "1e3", "1.2345678", "١٠٠٠٠٠٠٠٠٠"])(
    "does not guess the value of %s", input => expect(repairApprovalAmount(input)).toBeNull(),
  );
});
