import { describe, expect, it, vi } from "vitest";
import type { ShipmentReturn } from "./api";
import { readReturnInspection } from "./return-inspection-readback";

const scope = { company_id: "fixture-company", order_id: "order-a", shipment_id: "shipment-b",
  delivery_return: "RETURN-2", return_id: "installment-2" };
const completed: ShipmentReturn = { delivery_return: "RETURN-2", return_id: "installment-2",
  posting_date: "2026-12-16", lines: [], disposition: "scrap", stock_entry: "MOVE-2", credit_note: "CREDIT-2" };

describe("read the recorded inspection of an exact quarantine receipt", () => {
  it("reads the same company, order and shipment, not the newest return", async () => {
    const history = vi.fn(async () => ({ returns: [
      { ...completed, delivery_return: "RETURN-3", return_id: "installment-3", disposition: "restock" as const }, completed,
    ] }));
    expect(await readReturnInspection(scope, history)).toEqual({
      status: "recorded", disposition: "scrap", stock_entry: "MOVE-2", credit_note: "CREDIT-2",
    });
    expect(history).toHaveBeenCalledExactlyOnceWith("fixture-company", "order-a", "shipment-b");
  });

  it("does not confirm missing, ambiguous, or differently scoped installments", async () => {
    for (const returns of [[], [completed, completed], [{ ...completed, return_id: "other" }],
      [{ ...completed, delivery_return: "RETURN-0" }]]) {
      expect(await readReturnInspection(scope, async () => ({ returns }))).toEqual({ status: "unconfirmed" });
    }
    const history = vi.fn();
    expect(await readReturnInspection({ ...scope, delivery_return: "" }, history)).toEqual({ status: "unconfirmed" });
    expect(history).not.toHaveBeenCalled();
  });

  it("recognizes a legacy whole return that is still in quarantine as not inspected", async () => {
    const returns = [{ ...completed, return_id: null, disposition: null, stock_entry: null, credit_note: null }];
    expect(await readReturnInspection({ ...scope, shipment_id: undefined, return_id: null }, async () => ({ returns })))
      .toEqual({ status: "quarantined" });
  });
});
