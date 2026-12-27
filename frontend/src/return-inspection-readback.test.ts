import { afterEach, describe, expect, it, vi } from "vitest";
import type { ShipmentReturn } from "./api";
import { matchesReturnInspectionAcknowledgement, readReturnInspection, restoreInspectionScope, returnInspectionKey } from "./return-inspection-readback";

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


describe("remember only the exact inspection history target in this browser tab", () => {
  afterEach(() => sessionStorage.clear());

  it("restores a read target for the same company and login without any write decision", () => {
    const key = returnInspectionKey(scope.company_id, "receiver-fixture");
    sessionStorage.setItem(key, JSON.stringify({ ...scope, disposition: "scrap", operation_reference: "never-replay" }));
    expect(restoreInspectionScope(sessionStorage, key, scope.company_id)).toEqual(scope);
    expect(() => restoreInspectionScope(sessionStorage, key, "another-company")).toThrow();
    expect(restoreInspectionScope(sessionStorage, returnInspectionKey(scope.company_id, "other-user"), scope.company_id)).toBeNull();
  });

  it("never restores an incomplete shipment or quarantine target", () => {
    const key = returnInspectionKey(scope.company_id, "receiver-fixture");
    for (const change of [{ shipment_id: 5 }, { delivery_return: "" }, { return_id: undefined }]) {
      sessionStorage.setItem(key, JSON.stringify({ ...scope, ...change }));
      expect(() => restoreInspectionScope(sessionStorage, key, scope.company_id)).toThrow();
    }
  });
});


it("accepts an inspection acknowledgement only for the exact order, quarantine receipt, installment and disposition", () => {
  const scope = { company_id: "company", order_id: "order", shipment_id: "shipment",
    delivery_return: "RET-1", return_id: "partial-1" };
  const recorded = { status: "partially_returned", order_id: "order", delivery_return: "RET-1",
    return_id: "partial-1", disposition: "restock" as const, credit_note: "CR-1" };
  expect(matchesReturnInspectionAcknowledgement(scope, "restock", recorded)).toBe(true);
  for (const foreign of [
    { ...recorded, status: "return_inspection" }, { ...recorded, order_id: "other-order" },
    { ...recorded, delivery_return: "RET-OTHER" }, { ...recorded, return_id: "partial-other" },
    { ...recorded, return_id: null }, { ...recorded, disposition: "scrap" as const }, undefined,
  ]) expect(matchesReturnInspectionAcknowledgement(scope, "restock", foreign)).toBe(false);
  expect(matchesReturnInspectionAcknowledgement({ ...scope, return_id: null }, "restock",
    { ...recorded, status: "returned", return_id: null })).toBe(true);
});
