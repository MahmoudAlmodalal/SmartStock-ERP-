import { beforeEach, describe, expect, it } from "vitest";
import type { ReceiptRequest } from "./api";
import { clearPending, inspectPending, loadPending, loadPendingSku, pendingKey, releaseRecordedPending, savePending } from "./pending";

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

  it("keeps the reviewed SKU local and fences it to the exact request", () => {
    const key = pendingKey("o", "c", "u");
    savePending(localStorage, key, request, "SKU-101");
    expect(loadPending(localStorage, key)).toEqual(request);
    expect(loadPendingSku(localStorage, key, request)).toBe("SKU-101");
    expect(inspectPending(localStorage, key, request.company_id)).toEqual(request);
    expect(() => inspectPending(localStorage, key, "other")).toThrow("Unreadable pending receipt");
    localStorage.setItem(key, JSON.stringify({ company_id: "c1", operation_ref: "partial-only" }));
    expect(() => inspectPending(localStorage, key, "c1")).toThrow("Unreadable pending receipt");
    savePending(localStorage, key, request, "SKU-101");
    expect(loadPendingSku(localStorage, key, { ...request, product_id: "other" })).toBe("");
    expect(loadPendingSku(localStorage, key, { ...request, operation_ref: "other" })).toBe("");
    expect(releaseRecordedPending(localStorage, key, { ...request, operation_ref: "earlier" })).toEqual(request);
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

  it("releases only the recorded reference and reads the storage slot once", () => {
    const key = pendingKey("o", "c", "u");
    const newer = { ...request, operation_ref: "newer" };
    savePending(localStorage, key, newer);
    let reads = 0;
    const storage = {
      getItem: (k: string) => { reads++; return localStorage.getItem(k); },
      removeItem: (k: string) => localStorage.removeItem(k),
    };
    expect(releaseRecordedPending(storage, key, request)).toEqual(newer);
    expect(reads).toBe(1);
    expect(loadPending(localStorage, key)).toEqual(newer);
    expect(releaseRecordedPending(storage, key, newer)).toBeNull();
    expect(localStorage.getItem(key)).toBeNull();
  });

  it("does not interpret malformed or blocked storage as an empty pending slot", () => {
    const key = pendingKey("o", "c", "u");
    localStorage.setItem(key, "{unreadable");
    expect(() => releaseRecordedPending(localStorage, key, request)).toThrow();
    expect(localStorage.getItem(key)).toBe("{unreadable");
    savePending(localStorage, key, request);
    const blocked = new DOMException("Fixture storage blocked", "SecurityError");
    const storage = {
      getItem: (k: string) => localStorage.getItem(k),
      removeItem: () => { throw blocked; },
    };
    expect(() => releaseRecordedPending(storage, key, request)).toThrow("Fixture storage blocked");
    expect(loadPending(localStorage, key)).toEqual(request);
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
