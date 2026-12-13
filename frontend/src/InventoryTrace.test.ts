import { createApp, nextTick, type App } from "vue";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, type InventoryTrace as Trace } from "./api";
import InventoryTrace from "./InventoryTrace.vue";

const product = { product_id: "product", sku: "TRACE-001", active: true, name: "Fixture", unit_code: "pcs", tracking: "serial_batch" as const };
const trace = (identifier: string, page = 1, hasMore = false): Trace => ({
  sku: "TRACE-001", identifier, page, has_more: hasMore, warranty_expiry: null, movements: [],
});
function pending() {
  let resolve!: (response: Trace) => void;
  let reject!: (failure: ApiError) => void;
  const promise = new Promise<Trace>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}
async function flush() {
  for (let i = 0; i < 6; ++i) await Promise.resolve();
  await nextTick();
}

let root: HTMLDivElement;
let app: App | undefined;
async function setup() {
  root = document.createElement("div");
  app = createApp(InventoryTrace, { companyId: "company", products: [product], input: "", button: "" });
  app.mount(root);
  const select = root.querySelector("select")!;
  select.value = product.product_id;
  select.dispatchEvent(new Event("change"));
  await flush();
}
async function edit(text: string) {
  const input = root.querySelector<HTMLInputElement>('[data-test="trace-identifier"]')!;
  input.value = text;
  input.dispatchEvent(new Event("input"));
  await flush();
}
async function submit() {
  root.querySelector("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
  await flush();
}
const result = () => root.querySelector('[data-test="trace-result"]')?.textContent;

describe("inventory trace search", () => {
  afterEach(() => { app?.unmount(); vi.restoreAllMocks(); });

  it("ignores a delayed serial result after the operator changes the lookup", async () => {
    const old = pending();
    const current = pending();
    const search = vi.spyOn(api, "traceInventory").mockReturnValueOnce(old.promise).mockReturnValueOnce(current.promise);
    await setup();
    await edit("OLD");
    await submit();
    await edit("  CURRENT  ");
    await submit();
    expect(search.mock.calls).toEqual([
      ["company", "product", "serial", "OLD", 1], ["company", "product", "serial", "CURRENT", 1],
    ]);
    current.resolve(trace("CURRENT"));
    await flush();
    old.resolve(trace("OLD"));
    await flush();
    expect(result()).toContain("CURRENT");
    expect(result()).not.toContain("OLD");
  });

  it("clears a completed lookup when edited and keeps page reads scoped to the submitted criteria", async () => {
    const page = pending();
    const search = vi.spyOn(api, "traceInventory").mockResolvedValueOnce(trace("FIRST", 1, true)).mockReturnValueOnce(page.promise);
    await setup();
    await edit("FIRST");
    await submit();
    expect(result()).toContain("FIRST");
    root.querySelector<HTMLButtonElement>('button[type="button"]')!.click();
    await flush();
    expect(search).toHaveBeenLastCalledWith("company", "product", "serial", "FIRST", 2);
    await edit("NEXT");
    expect(result()).toBeUndefined();
    page.reject(new ApiError("network", 0, "offline"));
    await flush();
    expect(root.querySelector('[role="alert"]')).toBeNull();
    expect(root.querySelector('button[type="button"]')).toBeNull();
  });
});
