import { wholeUnitQuantity } from "./unit-quantity";

export type ShipmentQuantityChoice = { item_code: string; quantity: number; selected: string };
export const shipmentLimit = (available: number) => Math.min(available, 999999);

export function shipmentUnitQuantity(raw: string, available: number): number | null {
  const units = wholeUnitQuantity(raw);
  return units !== null && units <= shipmentLimit(available) ? units : null;
}

export function chosenShipmentQuantities(choices: ShipmentQuantityChoice[]): { item_code: string; quantity: number }[] | null {
  const shipment: { item_code: string; quantity: number }[] = [];
  for (const line of choices) {
    const units = shipmentUnitQuantity(line.selected, line.quantity);
    if (units === null) return null;
    if (units > 0) shipment.push({ item_code: line.item_code, quantity: units });
  }
  return shipment;
}
