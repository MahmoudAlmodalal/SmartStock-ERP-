import { describe, expect, it } from "vitest";
import { chosenReturnQuantities, type ReturnChoice } from "./return-quantity";

const plain: ReturnChoice = { item_code: "PLAIN", sku: "P", quantity: 4, selected: "۲", selectedSerials: [], lotQuantities: {} };
const tracked: ReturnChoice = { ...plain, item_code: "LOT", tracking: "batch", quantity: 3,
  batches: [{ batch_id: "one", batch_number: "A", quantity: 2 }, { batch_id: "two", batch_number: "B", quantity: 2 }],
  lotQuantities: { one: "٢", two: "  " },
};
describe("selected return quantities", () => {
  it("reads plain and batch keypad quantities and ignores blank optional batch fields", () => {
    expect(chosenReturnQuantities([plain, tracked])).toEqual([
      { item_code: "PLAIN", quantity: 2 }, { item_code: "LOT", quantity: 2, batches: { one: 2 } },
    ]);
  });
  const invalidLots: Record<string, string>[] = [{ one: "٢٫٥" }, { one: "٣" }, { one: "٢", two: "٢" }, { unknown: "١" }];
  it.each(invalidLots)("blocks the whole return when one batch selection is invalid", lotQuantities => {
    expect(chosenReturnQuantities([plain, { ...tracked, lotQuantities }])).toBeNull();
  });
  it.each(["", "٤٫٥", "٥", "-١"])("does not silently drop an invalid required quantity %s", selected => {
    expect(chosenReturnQuantities([{ ...plain, selected }, tracked])).toBeNull();
  });
  it("retains selected serial identities and rejects an unknown one", () => {
    const serial: ReturnChoice = { ...plain, item_code: "SERIAL", tracking: "serial",
      serial_numbers: ["B", "A"], selectedSerials: ["B", "A"] };
    expect(chosenReturnQuantities([serial])).toEqual([{ item_code: "SERIAL", quantity: 2, serial_numbers: ["A", "B"] }]);
    expect(chosenReturnQuantities([{ ...serial, selectedSerials: ["C"] }])).toBeNull();
  });
});
