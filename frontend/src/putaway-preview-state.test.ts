import { effectScope, ref } from "vue";
import { describe, expect, it, vi } from "vitest";
import { PREVIEW_TIMEOUT_MS, usePutawayPreview, type PutawayScope, type PutawaySelection, type PutawaySnapshot } from "./putaway-preview-state";

const selection: PutawaySelection = {
  companyId: "company-a", warehouseId: "warehouse", locationId: "shelf", productId: "product",
  viewerKey: "employee-a", receiptLineKey: "row-a",
};

function response(scope: PutawayScope): PutawaySnapshot {
  return { ...scope, heldQuantity: 4, receiptRemaining: 2, shelfAvailable: 1, sku: "SSD", shelfCode: "A-01", warehouseName: "North sample warehouse" };
}

function deferred() {
  let finish!: (value: PutawaySnapshot) => void;
  let fail!: (error: Error) => void;
  const promise = new Promise<PutawaySnapshot>((resolve, reject) => { finish = resolve; fail = reject; });
  return { promise, finish, fail };
}

describe("put-away preview refresh", () => {
  it("clears evidence on actor switches and ignores requests completed after abort", async () => {
    const pending = deferred();
    const reader = vi.fn((_scope: PutawayScope, _signal: AbortSignal) => pending.promise);
    const view = ref<PutawaySelection | null>({ ...selection });
    const owner = effectScope();
    const state = owner.run(() => usePutawayPreview(view, reader))!;
    try {
      expect(reader).not.toHaveBeenCalled();
      const retrieval = state.refresh();
      const [scope, signal] = reader.mock.calls[0];
      view.value = { ...selection, viewerKey: "employee-b" };
      expect(signal.aborted).toBe(true);
      expect(state.scope.value).toBeNull();
      pending.finish(response(scope));
      await retrieval;
      expect(state.snapshot.value).toBeNull();
      expect(state.unavailable.value).toBe(false);
    } finally { owner.stop(); }
  });

  it("uses a fresh review key and never lets a slow response overwrite a newer one", async () => {
    const first = deferred();
    const second = deferred();
    const reader = vi.fn((_scope: PutawayScope, _signal: AbortSignal) => first.promise).mockReturnValueOnce(first.promise)
      .mockReturnValueOnce(second.promise);
    const owner = effectScope();
    const state = owner.run(() => usePutawayPreview(ref({ ...selection }), reader))!;
    try {
      const slow = state.refresh();
      const fast = state.refresh();
      const [older, signal] = reader.mock.calls[0];
      const [current] = reader.mock.calls[1];
      expect(older.reviewKey).not.toEqual(current.reviewKey);
      expect(signal.aborted).toBe(true);
      second.finish(response(current));
      await fast;
      first.fail(new Error("late error"));
      await slow;
      expect(state.snapshot.value).toEqual(response(current));
      expect(state.loading.value).toBe(false);
      expect(state.unavailable.value).toBe(false);
    } finally { owner.stop(); }
  });

  it("lets an operator retry a stuck preview and rejects the late result", async () => {
    vi.useFakeTimers();
    const slow = deferred();
    const reader = vi.fn(async (scope: PutawayScope, _signal: AbortSignal) => response(scope))
      .mockReturnValueOnce(slow.promise);
    const owner = effectScope();
    const state = owner.run(() => usePutawayPreview(ref({ ...selection }), reader))!;
    try {
      const stuck = state.refresh();
      const [old, signal] = reader.mock.calls[0];
      await vi.advanceTimersByTimeAsync(PREVIEW_TIMEOUT_MS);
      expect(signal.aborted).toBe(true);
      expect(state.loading.value).toBe(false);
      expect(state.unavailable.value).toBe(true);
      expect(state.scope.value).toBeNull();
      await state.refresh();
      const [newer] = reader.mock.calls[1];
      expect(newer.reviewKey).not.toBe(old.reviewKey);
      slow.finish(response(old));
      await stuck;
      expect(state.snapshot.value).toEqual(response(newer));
      expect(state.unavailable.value).toBe(false);
      expect(vi.getTimerCount()).toBe(0);
    } finally { owner.stop(); vi.useRealTimers(); }
  });

  it("does not read a preview when the browser cannot generate a review key", async () => {
    vi.stubGlobal("crypto", {});
    const reader = vi.fn(async (scope: PutawayScope, _signal: AbortSignal) => response(scope));
    const owner = effectScope();
    const state = owner.run(() => usePutawayPreview(ref({ ...selection }), reader))!;
    try {
      await state.refresh();
      expect(reader).not.toHaveBeenCalled();
      expect(state.scope.value).toBeNull();
      expect(state.unavailable.value).toBe(true);
      expect(state.loading.value).toBe(false);
    } finally { owner.stop(); vi.unstubAllGlobals(); }
  });

  it("does not accept a mismatched receipt and cancels on disposal", async () => {
    const pending = deferred();
    const reader = vi.fn(async (scope: PutawayScope, _signal: AbortSignal) => response({ ...scope, receiptLineKey: "other" }));
    const owner = effectScope();
    const state = owner.run(() => usePutawayPreview(ref({ ...selection }), reader))!;
    await state.refresh();
    expect(state.snapshot.value).toBeNull();
    expect(state.unavailable.value).toBe(true);
    reader.mockReturnValueOnce(pending.promise);
    const retrieval = state.refresh();
    const [scope, signal] = reader.mock.calls[1];
    owner.stop();
    expect(signal.aborted).toBe(true);
    pending.finish(response(scope));
    await retrieval;
    expect(state.snapshot.value).toBeNull();
  });
});
