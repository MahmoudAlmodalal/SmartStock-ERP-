import { afterEach, describe, expect, it, vi } from "vitest";
import { cancellationHoldKey, clearCancellationHold, readCancellationHolds, readOrderCancellation, rememberCancellationHold } from "./cancel-order-readback";

const target = { companyId: "company-1", orderId: "order-1", orderReference: "SELLER-ORDER-1" };
const matching = { order_id: target.orderId, external_order_id: target.orderReference, status: "return_pending" };

describe("read the recorded state of the exact order after a lost cancellation reply", () => {
  it("uses the selected company and reference but requires the same internal order ID", async () => {
    const related = { ...matching, order_id: "order-2", status: "cancelled" };
    const lookup = vi.fn(async () => ({ orders: [related, matching] }));
    expect(await readOrderCancellation(target, lookup)).toBe("return_pending");
    expect(lookup).toHaveBeenCalledExactlyOnceWith(target.companyId, target.orderReference);
    expect(await readOrderCancellation(target, async () => ({ orders: [related] }))).toBe("unconfirmed");
  });

  it("distinguishes recorded cancellation from an order still in motion", async () => {
    for (const status of ["confirmed", "dispatched", "partially_returned", "cancelled"]) {
      expect(await readOrderCancellation(target, async () => ({ orders: [{ ...matching, status }] })))
        .toBe(status === "cancelled" ? "cancelled" : "unconfirmed");
    }
    expect(await readOrderCancellation(target, async () => ({ orders: [matching, matching] }))).toBe("unconfirmed");
  });
});


describe("same-tab cancellation holds", () => {
  const key = cancellationHoldKey(target.companyId, "operator-1");
  const other = { ...target, orderId: "order-2" };
  afterEach(() => sessionStorage.clear());

  it("restores exact order identities for this login and clears only the matched order", () => {
    rememberCancellationHold(sessionStorage, key, target);
    rememberCancellationHold(sessionStorage, key, other);
    expect(readCancellationHolds(sessionStorage, key, target.companyId)).toEqual([target, other]);
    expect(readCancellationHolds(sessionStorage, cancellationHoldKey(target.companyId, "other"), target.companyId)).toEqual([]);
    clearCancellationHold(sessionStorage, key, { ...target, orderReference: "different" });
    expect(readCancellationHolds(sessionStorage, key, target.companyId)).toEqual([target, other]);
    clearCancellationHold(sessionStorage, key, target);
    expect(readCancellationHolds(sessionStorage, key, target.companyId)).toEqual([other]);
  });

  it("does not overwrite an existing hold or interpret malformed storage as an empty list", () => {
    rememberCancellationHold(sessionStorage, key, target);
    expect(() => rememberCancellationHold(sessionStorage, key, target)).toThrow();
    expect(() => readCancellationHolds(sessionStorage, key, "another-company")).toThrow();
    sessionStorage.setItem(key, "{}");
    expect(() => readCancellationHolds(sessionStorage, key, target.companyId)).toThrow();
  });
});
