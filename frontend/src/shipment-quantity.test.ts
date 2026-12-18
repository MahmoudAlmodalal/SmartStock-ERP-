import { describe, expect, it } from "vitest";
import { chosenShipmentQuantities } from "./shipment-quantity";

const line = (item_code: string, selected: string, quantity = 5) => ({ item_code, selected, quantity });
describe("split shipment quantities", () => {
  it("accepts keypad digits as exact whole units, and zero skips a line", () => {
    expect(chosenShipmentQuantities([line("A", " ٢ "), line("B", "۰")])).toEqual([{ item_code: "A", quantity: 2 }]);
  });
  it.each(["", "١٫٥", "-١", "١٬٠٠٠", "٦"])("blocks the entire shipment on an invalid line: %s", selected => {
    expect(chosenShipmentQuantities([line("A", "2"), line("B", selected)])).toBeNull();
  });
  it("cannot exceed the backend's per-line limit", () => {
    expect(chosenShipmentQuantities([line("A", "١٠٠٠٠٠٠", 1000000)])).toBeNull();
  });
});
