import { describe, expect, it } from "vitest";
import { carrierMeasurement, carrierParcel } from "./carrier-measurement";

describe("carrier quote measurements", () => {
  it.each([[" ١٫٥ ", "1.5"], ["۱,۲۵", "1.25"], ["30.010", "30.010"], ["٠٫٠١", "0.01"]])(
    "preserves the exact decimal measurement without rounding: %s", (raw, expected) => {
      expect(carrierMeasurement(raw, "weight")).toBe(expected);
    },
  );
  it.each(["", "١٬٠٠٠", "١٫٢,٣", "٠", "٠٫٠٠٩", "١٠٠٫٠٠١", "1.0001", "١e٢", "-١"])("rejects %s", raw => {
    expect(carrierMeasurement(raw, "weight")).toBeNull();
  });
  it("rejects the entire parcel if one measurement is invalid", () => {
    expect(carrierParcel({ weight: "١٫٥", length: "٣٠", width: "۲۰", height: "٣٠١" })).toBeNull();
    expect(carrierParcel({ weight: "١٫٥", length: "٣٠", width: "۲۰", height: "١٠" }))
      .toEqual({ weight: "1.5", length: "30", width: "20", height: "10" });
  });
});
