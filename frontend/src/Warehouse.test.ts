import { createApp, nextTick, type App } from "vue";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, type ShelfContents } from "./api";
import Warehouse from "./Warehouse.vue";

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
      location_id: code, location_code: code, label: "", warehouse_id: "warehouse",
      warehouse_name: "Warehouse", active: true, items: [], totals,
    }],
    totals: { ...totals, shelves: 1 }, page: 1, page_size: 100, total: 1,
  };
}

let root: HTMLDivElement;
let app: App | undefined;
function mount() {
  root = document.createElement("div");
  app = createApp(Warehouse, { companyId: "company" });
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
