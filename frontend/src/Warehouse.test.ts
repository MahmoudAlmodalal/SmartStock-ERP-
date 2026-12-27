import { createApp, nextTick, type App } from "vue";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, type ShelfContents } from "./api";
import Warehouse from "./Warehouse.vue";
import { t } from "./i18n";

function pending() {
  let resolve!: (data: ShelfContents) => void;
  let reject!: (error: ApiError) => void;
  const promise = new Promise<ShelfContents>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function shelf(code: string): ShelfContents {
  const totals = { lines: 0, on_hand: "0", reserved: "0", available: "0" };
  return {
    staging: null,
    shelves: [{
      location_id: code, location_code: code, label: "", warehouse_id: "WH-A",
      warehouse_name: "Warehouse", active: true, items: [], totals,
    }],
    totals: { ...totals, shelves: 1 }, page: 1, page_size: 100, total: 1,
  };
}

let root: HTMLDivElement;
let app: App | undefined;
function mount(warehouse?: string, onSessionChanged?: (error: ApiError) => void, location?: string) {
  root = document.createElement("div");
  app = createApp(Warehouse, { companyId: "company", warehouse, onSessionChanged, shelf: location });
  app.mount(root);
}
function search(text: string) {
  const input = root.querySelector<HTMLInputElement>('[data-test="warehouse-search"]')!;
  input.value = text;
  input.dispatchEvent(new Event("input"));
}
const shownShelf = () => root.querySelector('[data-test="warehouse-shelf-code"]')?.textContent;
const finish = async () => {
  await Promise.resolve();
  await nextTick();
};

describe("warehouse shelf search", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => {
    app?.unmount();
    app = undefined;
    root.remove();
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it("keeps the newest results when an earlier search finishes last", async () => {
    const earlier = pending();
    const later = pending();
    const fetch = vi.spyOn(api, "shelfContents").mockResolvedValueOnce(shelf("INITIAL"))
      .mockReturnValueOnce(earlier.promise).mockReturnValueOnce(later.promise);
    mount();
    await finish();
    search("A-01");
    await vi.advanceTimersByTimeAsync(250);
    search(" B-03 ");
    await vi.advanceTimersByTimeAsync(250);
    expect(fetch.mock.calls).toEqual([["company", undefined, 1, undefined], ["company", "A-01", 1, undefined], ["company", "B-03", 1, undefined]]);
    later.resolve(shelf("B-03"));
    await finish();
    earlier.resolve(shelf("A-01"));
    await finish();
    expect(shownShelf()).toBe("B-03");
  });

  it("labels filtered quantities and clears just the search while keeping the same warehouse", async () => {
    const fetch = vi.spyOn(api, "shelfContents").mockResolvedValueOnce(shelf("ALL"))
      .mockResolvedValueOnce(shelf("MATCH")).mockResolvedValueOnce(shelf("ALL"));
    mount("WH-A");
    await finish();
    expect(root.querySelector('[data-test="warehouse-filtered-totals"]')).toBeNull();
    search(" RAM ");
    await vi.advanceTimersByTimeAsync(250);
    expect(shownShelf()).toBe("MATCH");
    expect(root.querySelector('[data-test="warehouse-filtered-totals"]')?.getAttribute("role")).toBe("status");
    root.querySelector<HTMLButtonElement>('[data-test="warehouse-clear-search"]')!.click();
    await vi.advanceTimersByTimeAsync(250);
    expect(fetch.mock.calls).toEqual([["company", undefined, 1, "WH-A"], ["company", "RAM", 1, "WH-A"],
      ["company", undefined, 1, "WH-A"]]);
    expect(root.querySelector('[data-test="warehouse-filtered-totals"]')).toBeNull();
    expect(shownShelf()).toBe("ALL");
  });

  it("commits a scanned shelf search on Enter without a duplicate delayed read", async () => {
    const fetch = vi.spyOn(api, "shelfContents").mockResolvedValueOnce(shelf("ALL")).mockResolvedValueOnce(shelf("A-01"));
    mount("WH-A");
    await finish();
    search("  A-01  ");
    expect(fetch).toHaveBeenCalledOnce();
    const input = root.querySelector<HTMLInputElement>('[data-test="warehouse-search"]')!;
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    await finish();
    expect(shownShelf()).toBe("A-01");
    await vi.advanceTimersByTimeAsync(350);
    expect(fetch.mock.calls).toEqual([["company", undefined, 1, "WH-A"], ["company", "A-01", 1, "WH-A"]]);
  });

  it("ignores an earlier failure even during the debounce for the latest search", async () => {
    const earlier = pending();
    vi.spyOn(api, "shelfContents").mockReturnValueOnce(earlier.promise).mockResolvedValueOnce(shelf("A-01"));
    mount();
    search("A-01");
    earlier.reject(new ApiError("network", 0, "offline"));
    await finish();
    expect(root.querySelector('[role="alert"]')).toBeNull();
    expect(root.querySelector('[role="status"]')).not.toBeNull();
    await vi.advanceTimersByTimeAsync(250);
    expect(shownShelf()).toBe("A-01");
  });

  it("retries the same warehouse search and failed page without showing the previous page", async () => {
    const retryReply = pending();
    const fetch = vi.spyOn(api, "shelfContents").mockResolvedValueOnce(shelf("INITIAL"))
      .mockResolvedValueOnce({ ...shelf("FIRST"), total: 101 })
      .mockRejectedValueOnce(new ApiError("unknown", 503, "temporarily unavailable"))
      .mockReturnValueOnce(retryReply.promise);
    mount("WH-A");
    await finish();
    search(" RAM ");
    await vi.advanceTimersByTimeAsync(250);
    expect(shownShelf()).toBe("FIRST");
    [...root.querySelectorAll<HTMLButtonElement>("button")].find(b => b.textContent?.trim() === t("reportNext"))!.click();
    await finish();
    expect(shownShelf()).toBeUndefined();
    const retry = root.querySelector<HTMLButtonElement>('[data-test="warehouse-retry"]')!;
    retry.click();
    retry.click();
    await finish();
    expect(shownShelf()).toBeUndefined();
    expect(fetch.mock.calls.slice(-2)).toEqual([["company", "RAM", 2, "WH-A"], ["company", "RAM", 2, "WH-A"]]);
    expect(fetch).toHaveBeenCalledTimes(4);
    retryReply.resolve({ ...shelf("SECOND"), page: 2, total: 101 });
    await finish();
    expect(shownShelf()).toBe("SECOND");
  });

  it("opens the last remaining shelf page when the requested page disappears", async () => {
    const restored = pending();
    const spy = vi.spyOn(api, "shelfContents")
      .mockResolvedValueOnce({ ...shelf("FIRST"), total: 201 })
      .mockResolvedValueOnce({ ...shelf("SECOND"), page: 2, total: 201 })
      .mockResolvedValueOnce({ ...shelf("UNSHOWN"), shelves: [], page: 3, total: 101 })
      .mockReturnValueOnce(restored.promise);
    mount("WH-A");
    await finish();
    [...root.querySelectorAll<HTMLButtonElement>("button")].find(b => b.textContent?.trim() === t("reportNext"))!.click();
    await finish();
    [...root.querySelectorAll<HTMLButtonElement>("button")].find(b => b.textContent?.trim() === t("reportNext"))!.click();
    await finish();
    expect(root.querySelector('[data-test="warehouse-empty"]')).toBeNull();
    expect(spy.mock.calls.slice(-2)).toEqual([["company", undefined, 3, "WH-A"], ["company", undefined, 2, "WH-A"]]);
    restored.resolve({ ...shelf("STILL-SECOND"), page: 2, total: 101 });
    await finish();
    expect(shownShelf()).toBe("STILL-SECOND");
  });

  it("ignores the late correction for a warehouse search that has changed", async () => {
    const correction = pending();
    const fetch = vi.spyOn(api, "shelfContents")
      .mockResolvedValueOnce({ ...shelf("FIRST"), total: 101 })
      .mockResolvedValueOnce({ ...shelf("GONE"), shelves: [], page: 2, total: 3 })
      .mockReturnValueOnce(correction.promise)
      .mockResolvedValueOnce(shelf("NEW"));
    mount("WH-A");
    await finish();
    [...root.querySelectorAll<HTMLButtonElement>("button")].find(b => b.textContent?.trim() === t("reportNext"))!.click();
    await finish();
    expect(fetch.mock.calls.slice(-2)).toEqual([["company", undefined, 2, "WH-A"], ["company", undefined, 1, "WH-A"]]);
    search(" NEW ");
    await vi.advanceTimersByTimeAsync(250);
    correction.resolve(shelf("OLD"));
    await finish();
    expect(shownShelf()).toBe("NEW");
  });

  it("retries the corrected page after a failed read instead of reopening the missing page", async () => {
    const fetch = vi.spyOn(api, "shelfContents")
      .mockResolvedValueOnce({ ...shelf("FIRST"), total: 101 })
      .mockResolvedValueOnce({ ...shelf("GONE"), shelves: [], page: 2, total: 3 })
      .mockRejectedValueOnce(new ApiError("network", 0, "interrupted correction"))
      .mockResolvedValueOnce(shelf("RECOVERED"));
    mount("WH-A");
    await finish();
    [...root.querySelectorAll<HTMLButtonElement>("button")].find(b => b.textContent?.trim() === t("reportNext"))!.click();
    await finish();
    await finish();
    expect(shownShelf()).toBeUndefined();
    root.querySelector<HTMLButtonElement>('[data-test="warehouse-retry"]')!.click();
    await finish();
    expect(fetch.mock.calls.map(call => call[2])).toEqual([1, 2, 1, 1]);
    expect(shownShelf()).toBe("RECOVERED");
  });

  it.each(["warehouse", "page"] as const)("rejects an inconsistent %s reply and retries the selected scope", async mismatch => {
    const wrong = shelf("WRONG");
    if (mismatch === "warehouse") wrong.shelves[0]!.warehouse_id = "WH-B";
    else wrong.page = 3;
    const fetch = vi.spyOn(api, "shelfContents").mockResolvedValueOnce(wrong).mockResolvedValueOnce(shelf("A-01"));
    mount("WH-A");
    await finish();
    expect(shownShelf()).toBeUndefined();
    expect(root.querySelector('[data-test="warehouse-total-on-hand"]')).toBeNull();
    root.querySelector<HTMLButtonElement>('[data-test="warehouse-retry"]')!.click();
    await finish();
    expect(fetch.mock.calls).toEqual([["company", undefined, 1, "WH-A"], ["company", undefined, 1, "WH-A"]]);
    expect(shownShelf()).toBe("A-01");
  });

  it("does not show invalid stock as zero and refreshes the exact search on retry", async () => {
    const empty = shelf("BAD-TOTAL");
    empty.totals.on_hand = "";
    const badItem = shelf("BAD-ITEM");
    badItem.shelves[0]!.items = [{ product_id: null, sku: "RAM", name: "Memory", unit_code: "pcs",
      quantity: "1", reserved_quantity: "wrong", available_quantity: "-1" }];
    const good = shelf("ZERO");
    good.shelves[0]!.items = [{ product_id: null, sku: "RAM", name: "Memory", unit_code: "pcs",
      quantity: "0", reserved_quantity: "1.5", available_quantity: "-1.5" }];
    const fetch = vi.spyOn(api, "shelfContents").mockResolvedValueOnce(shelf("FIRST"))
      .mockResolvedValueOnce(empty).mockResolvedValueOnce(badItem).mockResolvedValueOnce(good);
    mount("WH-A");
    await finish();
    search(" RAM ");
    await vi.advanceTimersByTimeAsync(250);
    for (let attempt = 0; attempt < 2; attempt++) {
      expect(root.querySelector('[role="alert"]')).not.toBeNull();
      expect(root.querySelector('[data-test="warehouse-total-on-hand"]')).toBeNull();
      expect(shownShelf()).toBeUndefined();
      root.querySelector<HTMLButtonElement>('[data-test="warehouse-retry"]')!.click();
      await finish();
    }
    expect(fetch.mock.calls.slice(1)).toEqual(Array.from({ length: 3 }, () => ["company", "RAM", 1, "WH-A"]));
    expect(shownShelf()).toBe("ZERO");
    expect(root.querySelector('[data-test="warehouse-total-on-hand"]')?.textContent).toBe("0");
    expect(root.querySelector('[data-test="warehouse-item"]')).not.toBeNull();
  });

  it("pages from below the results and focuses the new heading without taking focus from an active search", async () => {
    const second = pending();
    const first = pending();
    const read = vi.spyOn(api, "shelfContents").mockResolvedValueOnce({ ...shelf("FIRST"), total: 3, page_size: 2 })
      .mockReturnValueOnce(second.promise).mockReturnValueOnce(first.promise);

    mount("WH-A");
    document.body.append(root);
    await finish();
    expect(root.querySelector('[data-test="warehouse-page-top"]')).not.toBeNull();
    const bottomNext = root.querySelectorAll<HTMLButtonElement>('[data-test="warehouse-page-bottom"] button')[1]!;
    bottomNext.focus();
    bottomNext.click();
    second.resolve({ ...shelf("SECOND"), total: 3, page: 2, page_size: 2 });
    await finish();
    await finish();
    expect(shownShelf()).toBe("SECOND");
    expect(read).toHaveBeenLastCalledWith("company", undefined, 2, "WH-A");
    expect(document.activeElement).toBe(root.querySelector('[data-test="warehouse-results-heading"]'));

    const bottomPrev = root.querySelector<HTMLButtonElement>('[data-test="warehouse-page-bottom"] button')!;
    bottomPrev.focus();
    bottomPrev.click();
    const input = root.querySelector<HTMLInputElement>('[data-test="warehouse-search"]')!;
    input.focus();
    first.resolve({ ...shelf("FIRST-AGAIN"), total: 3, page_size: 2 });
    await finish();
    await finish();
    expect(shownShelf()).toBe("FIRST-AGAIN");
    expect(document.activeElement).toBe(input);
  });

  it("refreshes the current search and mounted warehouse page once", async () => {
    const result = pending();
    const fetch = vi.spyOn(api, "shelfContents").mockResolvedValueOnce({ ...shelf("INITIAL"), total: 101 })
      .mockResolvedValueOnce({ ...shelf("FIRST"), total: 101 })
      .mockResolvedValueOnce({ ...shelf("SECOND"), page: 2, total: 101 })
      .mockReturnValueOnce(result.promise);
    mount("WH-A");
    await finish();
    search(" RAM ");
    await vi.advanceTimersByTimeAsync(250);
    [...root.querySelectorAll<HTMLButtonElement>("button")].find(b => b.textContent?.trim() === t("reportNext"))!.click();
    await finish();
    const refresh = root.querySelector<HTMLButtonElement>('[data-test="warehouse-refresh-stock"]')!;
    refresh.click();
    refresh.click();
    await finish();
    expect(refresh.disabled).toBe(true);
    expect(fetch).toHaveBeenCalledTimes(4);
    expect(fetch).toHaveBeenLastCalledWith("company", "RAM", 2, "WH-A");
    result.resolve({ ...shelf("REFRESHED"), page: 2, total: 101 });
    await finish();
    expect(shownShelf()).toBe("REFRESHED");
    expect(refresh.disabled).toBe(false);
  });

  it("accepts only the linked shelf and keeps its exact ID on refresh", async () => {
    const sameLabel = shelf("A-01");
    sameLabel.shelves[0]!.location_id = "other-shelf";
    const expected = shelf("A-01");
    expected.shelves[0]!.location_id = "linked-shelf";
    const fetch = vi.spyOn(api, "shelfContents").mockResolvedValueOnce(sameLabel).mockResolvedValue(expected);
    mount("WH-A", undefined, "linked-shelf");
    await finish();
    expect(shownShelf()).toBeUndefined();
    expect(root.querySelector('[data-test="warehouse-all-shelves"]')?.getAttribute("href")).toBe("#/company/warehouse?warehouse=WH-A");
    root.querySelector<HTMLButtonElement>('[data-test="warehouse-retry"]')!.click();
    await finish();
    expect(shownShelf()).toBe("A-01");
    root.querySelector<HTMLButtonElement>('[data-test="warehouse-refresh-stock"]')!.click();
    await finish();
    expect(fetch.mock.calls).toEqual(Array.from({ length: 3 }, () => ["company", undefined, 1, "WH-A", "linked-shelf"]));
  });

  it("does not offer a retry or expose earlier warehouse data after permission is denied", async () => {
    vi.spyOn(api, "shelfContents").mockResolvedValueOnce(shelf("FIRST"))
      .mockRejectedValueOnce(new ApiError("permission_denied", 403, "not assigned"));
    mount("WH-A");
    await finish();
    expect(shownShelf()).toBe("FIRST");
    search("A-01");
    await vi.advanceTimersByTimeAsync(250);
    expect(shownShelf()).toBeUndefined();
    expect(root.querySelector('[data-test="warehouse-denied"]')).not.toBeNull();
    expect(root.querySelector('[data-test="warehouse-retry"]')).toBeNull();
  });

  it("tells the app to show sign-in when refreshing the current warehouse loses authentication", async () => {
    const reportSession = vi.fn();
    const failure = new ApiError("authentication_required", 401, "sign in");
    vi.spyOn(api, "shelfContents").mockResolvedValueOnce(shelf("A-01")).mockRejectedValueOnce(failure);
    mount("WH-A", reportSession);
    await finish();
    expect(shownShelf()).toBe("A-01");
    root.querySelector<HTMLButtonElement>('[data-test="warehouse-refresh-stock"]')!.click();
    await finish();
    expect(reportSession).toHaveBeenCalledExactlyOnceWith(failure);
    expect(shownShelf()).toBeUndefined();
    expect(root.querySelector('[data-test="warehouse-retry"]')).toBeNull();
  });

  it("does not report old authentication failures or current warehouse permission denial as session expiry", async () => {
    const reportSession = vi.fn();
    const former = pending();
    vi.spyOn(api, "shelfContents").mockReturnValueOnce(former.promise)
      .mockRejectedValueOnce(new ApiError("permission_denied", 403, "not assigned"));
    mount("WH-A", reportSession);
    search("B-03");
    former.reject(new ApiError("authentication_required", 401, "from the older search"));
    await finish();
    expect(reportSession).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(250);
    expect(root.querySelector('[data-test="warehouse-denied"]')).not.toBeNull();
    expect(reportSession).not.toHaveBeenCalled();
  });

  it("shows the current error and cancels queued searches when leaving the warehouse", async () => {
    const fetch = vi.spyOn(api, "shelfContents").mockRejectedValueOnce(new ApiError("network", 0, "offline"));
    mount();
    await finish();
    expect(root.querySelector('[role="alert"]')).not.toBeNull();
    search("A-01");
    app!.unmount();
    app = undefined;
    await vi.advanceTimersByTimeAsync(250);
    expect(fetch).toHaveBeenCalledTimes(1);
  });
});
