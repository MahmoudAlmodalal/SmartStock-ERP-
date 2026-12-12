import { beforeEach, describe, expect, it } from "vitest";
import type { ReceiptRequest } from "./api";
import { clearPending, loadPending, pendingKey, savePending } from "./pending";

const request: ReceiptRequest = {
  company_id: "c1", product_id: "p", warehouse_id: "w", location_id: "l",
  operation_ref: "op", quantity: "10", expected_unit_code: "pcs",
};

describe("pending receipt store", () => {
  beforeEach(() => localStorage.clear());

  it("keeps a submission under its site, company and user", () => {
    const a = pendingKey("https://a.test", "c1", "u@x");
    savePending(localStorage, a, request);
    expect(loadPending(localStorage, a)).toEqual(request);
    expect(loadPending(localStorage, pendingKey("https://a.test", "c2", "u@x"))).toBeNull();
    expect(loadPending(localStorage, pendingKey("https://a.test", "c1", "other@x"))).toBeNull();
    expect(loadPending(localStorage, pendingKey("https://b.test", "c1", "u@x"))).toBeNull();
  });

  it("leaves a newer receipt in the slot when the older receipt settles", () => {
    const key = pendingKey("o", "c", "u");
    const newer = { ...request, operation_ref: "newer" };
    savePending(localStorage, key, request);
    savePending(localStorage, key, newer);
    clearPending(localStorage, key, request.operation_ref);
    expect(loadPending(localStorage, key)).toEqual(newer);
    clearPending(localStorage, key, newer.operation_ref);
    expect(loadPending(localStorage, key)).toBeNull();
  });

  it("clears and ignores corrupt data", () => {
    const key = pendingKey("o", "c", "u");
    savePending(localStorage, key, request);
    clearPending(localStorage, key, request.operation_ref);
    expect(loadPending(localStorage, key)).toBeNull();
    localStorage.setItem(key, "{broken");
    expect(loadPending(localStorage, key)).toBeNull();
  });
});
