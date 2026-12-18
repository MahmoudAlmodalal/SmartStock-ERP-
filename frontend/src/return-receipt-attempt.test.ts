import { afterEach, describe, expect, it } from "vitest";
import { readReturnAttempt, returnAttemptKey, type ReturnAttempt } from "./return-receipt-attempt";

const company = "company-a";
const key = returnAttemptKey(company, "fixture-worker");
const operation_reference = "abcdefab-0000-4000-8000-abcdefabcdef";
const received: ReturnAttempt = { orderLabel: "ORDER-REF", delivery: "SHIPMENT-REF",
  request: { company_id: company, order_id: "order-a", shipment_id: "first-shipment", operation_reference,
    lines: [{ item_code: "part", quantity: 1, serial_numbers: ["PART-SERIAL-A"] }] } };
afterEach(() => sessionStorage.clear());

describe("return receipt recovery", () => {
  it("retains only the same company and the exact shipment, item and serial", () => {
    sessionStorage.setItem(key, JSON.stringify(received));
    expect(readReturnAttempt(sessionStorage, key, company)).toEqual(received);
    expect(readReturnAttempt(sessionStorage, returnAttemptKey(company, "other-worker"), company)).toBeNull();
    expect(() => readReturnAttempt(sessionStorage, key, "other-company")).toThrow();
  });

  it("accepts native batch IDs but rejects missing quantities and mixed tracking", () => {
    const line = { item_code: "part", quantity: 2, batches: { "Native Batch-1": 2 } };
    const save = (lines: unknown) => sessionStorage.setItem(key, JSON.stringify({ ...received,
      request: { ...received.request, lines } }));
    save([line]);
    expect(readReturnAttempt(sessionStorage, key, company)?.request.lines).toEqual([line]);
    save([{ ...line, quantity: 3 }]);
    expect(() => readReturnAttempt(sessionStorage, key, company)).toThrow();
    save([{ ...line, serial_numbers: ["A", "B"] }]);
    expect(() => readReturnAttempt(sessionStorage, key, company)).toThrow();
  });
});
