import { describe, expect, it, vi } from "vitest";
import { readOrderConfirmation } from "./confirm-order-readback";

const target = { companyId: "Fixture-A", orderId: "internal-a", orderReference: "SELLER-ORDER-1" };
const row = { order_id: "internal-a", external_order_id: "SELLER-ORDER-1", status: "confirmed", sales_order: "SO-A" };

describe("confirmation readback without repeating a reservation", () => {
  it("uses the exact company, order and reference, not the same reference from another seller", async () => {
    const lookup = vi.fn(async () => ({ orders: [{ ...row, order_id: "internal-b", sales_order: "SO-B" }, row] }));
    expect(await readOrderConfirmation(target, lookup)).toEqual({ status: "confirmed", salesOrder: "SO-A" });
    expect(lookup).toHaveBeenCalledExactlyOnceWith("Fixture-A", "SELLER-ORDER-1");
  });

  it("does not equate missing or ambiguous evidence with successful confirmation", async () => {
    for (const orders of [[], [row, row], [{ ...row, sales_order: null }], [{ ...row, status: "cancelled" }]]) {
      expect(await readOrderConfirmation(target, async () => ({ orders }))).toEqual({ status: "unconfirmed" });
    }
    expect(await readOrderConfirmation(target, async () => ({ orders: [{ ...row, status: "shortage", sales_order: null }] })))
      .toEqual({ status: "shortage" });
  });
});
