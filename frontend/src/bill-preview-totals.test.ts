import { describe, expect, it } from "vitest";
import { previewTotalsMatch } from "./bill-preview-totals";

describe("exact supplier bill preview amounts", () => {
  it("rejects a wrong line and a wrong total independently", () => {
    const rows = [{ quantity: 2, unit_rate: "10.00", subtotal: "20.00" }];
    expect(previewTotalsMatch(rows, "20.00")).toBe(true);
    expect(previewTotalsMatch(rows, "19.99")).toBe(false);
    expect(previewTotalsMatch([{ ...rows[0], subtotal: "19.99" }], "19.99")).toBe(false);
  });

  it("rounds each line and raw aggregate separately with cent ties rounded to even", () => {
    const rows = [
      { quantity: 1, unit_rate: "0.0050", subtotal: "0.00" },
      { quantity: 1, unit_rate: "5E-3", subtotal: "0.00" },
    ];
    expect(previewTotalsMatch(rows, "0.01")).toBe(true);
    expect(previewTotalsMatch(rows, "0.00")).toBe(false);
    expect(previewTotalsMatch([{ quantity: 3, unit_rate: "10.005", subtotal: "30.02" }], "30.02")).toBe(true);
  });

  it("does not compute on invalid decimal evidence or unsafe quantities", () => {
    expect(previewTotalsMatch([{ quantity: 1, unit_rate: "9E99", subtotal: "0.00" }], "0.00")).toBe(false);
    expect(previewTotalsMatch([{ quantity: 1.5, unit_rate: "5", subtotal: "7.50" }], "7.50")).toBe(false);
  });
});
