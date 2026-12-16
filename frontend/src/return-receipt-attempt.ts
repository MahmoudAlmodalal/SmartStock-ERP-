import type { api, ReturnLine } from "./api";

export type ReturnAttempt = {
  request: Parameters<typeof api.returnShipment>[0];
  orderLabel: string;
  delivery?: string;
};

const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
const reference = (x: unknown): x is string => typeof x === "string" && x.length > 0 && x.length <= 140 && x.trim() === x;
const count = (x: unknown): x is number => typeof x === "number" && Number.isSafeInteger(x) && x > 0 && x <= 999999;
const safeSerial = /^[A-Za-z0-9][A-Za-z0-9._/-]{0,79}$/;

function linesMatch(lines: ReturnLine[] | undefined) {
  return lines === undefined || (Array.isArray(lines) && lines.length > 0 && lines.length <= 100
    && new Set(lines.map(line => line?.item_code)).size === lines.length
    && lines.every(line => {
      if (!line || !reference(line.item_code) || !count(line.quantity)
        || (line.serial_numbers !== undefined && line.batches !== undefined)) return false;
      if (line.serial_numbers !== undefined) {
        return Array.isArray(line.serial_numbers) && line.serial_numbers.length === line.quantity
          && line.serial_numbers.length <= 1000
          && line.serial_numbers.every(serial => typeof serial === "string" && safeSerial.test(serial))
          && new Set(line.serial_numbers.map(serial => serial.toLowerCase())).size === line.quantity;
      }
      if (line.batches !== undefined) {
        if (!line.batches || typeof line.batches !== "object" || Array.isArray(line.batches)) return false;
        const lots = Object.entries(line.batches);
        return lots.length > 0 && lots.length <= 100
          && lots.every(([id, qty]) => reference(id) && count(qty))
          && lots.reduce((total, [, qty]) => total + qty, 0) === line.quantity;
      }
      return true;
    }));
}

export function returnAttemptKey(company: string, login: string): string {
  return "smartstock:pending-return-receipt:" + JSON.stringify([company, login]);
}

export function readReturnAttempt(storage: Storage, key: string, company: string): ReturnAttempt | null {
  const attempt = JSON.parse(storage.getItem(key) ?? "null") as ReturnAttempt | null;
  if (attempt === null) return null;
  const request = attempt.request;
  if (request?.company_id !== company || !reference(request.order_id) || !uuid.test(request.operation_reference)
    || (request.shipment_id !== undefined && !reference(request.shipment_id))
    || !reference(attempt.orderLabel) || (attempt.delivery !== undefined && !reference(attempt.delivery)) || !linesMatch(request.lines)) {
    throw new Error("Invalid saved return receipt.");
  }
  return attempt;
}
