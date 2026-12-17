import type { ReturnLine, ReturnOption } from "./api";
import { shipmentUnitQuantity as returnUnitQuantity } from "./shipment-quantity";

export type ReturnChoice = ReturnOption & { selected: string; selectedSerials: string[]; lotQuantities: Record<string, string> };

export function returnLotQuantity(raw: string | undefined, maximum: number): number | null {
  return !raw?.trim() ? 0 : returnUnitQuantity(raw, maximum);
}

export function chosenReturnQuantities(lines: ReturnChoice[]): ReturnLine[] | null {
  const selected: ReturnLine[] = [];
  for (const line of lines) {
    if (line.tracking === "serial") {
      const serials = [...line.selectedSerials].sort();
      if (serials.length > Math.min(line.quantity, 999999) || new Set(serials).size !== serials.length ||
        serials.some(serial => !line.serial_numbers?.includes(serial))) return null;
      if (serials.length) selected.push({ item_code: line.item_code, quantity: serials.length, serial_numbers: serials });
    } else if (line.tracking === "batch") {
      const available = new Map((line.batches ?? []).map(lot => [lot.batch_id, lot.quantity]));
      const lots: [string, number][] = [];
      let quantity = 0;
      for (const [batch, raw] of Object.entries(line.lotQuantities)) {
        const maximum = available.get(batch);
        if (maximum === undefined) return null;
        const count = returnLotQuantity(raw, maximum);
        if (count === null) return null;
        if (count > 0) { lots.push([batch, count]); quantity += count; }
      }
      if (quantity > Math.min(line.quantity, 999999) || lots.length > 100) return null;
      if (quantity > 0) selected.push({ item_code: line.item_code, quantity, batches: Object.fromEntries(lots) });
    } else {
      const quantity = returnUnitQuantity(line.selected, line.quantity);
      if (quantity === null) return null;
      if (quantity > 0) selected.push({ item_code: line.item_code, quantity });
    }
  }
  return selected;
}
