import { describe, expect, it, vi } from "vitest";
import { readOrderCancellation } from "./cancel-order-readback";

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
