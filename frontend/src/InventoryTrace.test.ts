import { createApp, nextTick, type App } from "vue";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, type InventoryTrace as Trace } from "./api";
import InventoryTrace from "./InventoryTrace.vue";
import { locale } from "./i18n";

const product = { product_id: "product", sku: "TRACE-001", active: true, name: "Fixture", unit_code: "pcs", tracking: "serial_batch" as const };
const trace = (identifier: string, page = 1, hasMore = false): Trace => ({
  product_id: product.product_id, kind: "serial", sku: "TRACE-001", identifier, page, has_more: hasMore, warranty_expiry: null, movements: [],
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
async function setup(products = [product]) {
  root = document.createElement("div");
  app = createApp(InventoryTrace, { companyId: "company", products, input: "", button: "" });
  app.mount(root);
  if (products.length) chooseProduct(product.product_id);
  await flush();
}
function chooseProduct(id: string) {
  const select = root.querySelector<HTMLSelectElement>('[data-test="trace-product"]')!;
  select.value = id;
  select.dispatchEvent(new Event("change"));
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
const original = {
  work_order: "WORK-001", stock_entry: "MANUFACTURED-001", components: [
    { item_code: "MEMORY", warehouse: "Assembly", quantity: "1", serial_numbers: ["PART-SERIAL-1"], batch_numbers: ["LOT-1"] },
    { item_code: "CASE", warehouse: "Assembly", quantity: "2", serial_numbers: [], batch_numbers: [] },
  ],
};
const originalPanel = () => root.querySelector('[data-test="trace-original-assembly"]');
const componentCheck = {
  component_check_id: "CHECK-SLOTS-001", repair_id: "REPAIR-001", checked_at: "2026-12-14 09:30:00",
  observed_slots: [{ slot: "MEMORY-2", product_id: "MEMORY-PRODUCT", sku: "MEMORY", part_serial: "OBSERVED-PART-2" }],
};
const componentPanel = () => root.querySelector('[data-test="trace-component-check"]');

describe("inventory trace search", () => {
  afterEach(() => { app?.unmount(); locale.value = "de"; vi.restoreAllMocks(); });

  it("finds an archived tracked SKU when the initial catalog has no tracked products", async () => {
    const archived = { ...product, product_id: "archived", sku: "TRACE-101", active: false, tracking: "batch" as const };
    const untracked = { ...product, product_id: "ordinary", sku: "ORDINARY", tracking: "none" as const };
    const catalog = vi.spyOn(api, "catalog").mockResolvedValue({ products: [untracked, archived], total: 2 });
    const search = vi.spyOn(api, "traceInventory").mockResolvedValue({ ...trace("LOT-101"), product_id: archived.product_id, kind: "batch", sku: archived.sku });
    await setup([]);
    const sku = root.querySelector<HTMLInputElement>('[data-test="trace-sku-search"]')!;
    sku.value = "TRACE-101";
    sku.dispatchEvent(new Event("input"));
    sku.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter" }));
    await flush();
    expect(catalog).toHaveBeenCalledExactlyOnceWith("company", "TRACE-101", undefined);
    const select = root.querySelector<HTMLSelectElement>('[data-test="trace-product"]')!;
    expect(Array.from(select.options, option => option.value)).toEqual(["", archived.product_id]);
    chooseProduct(archived.product_id);
    await edit("LOT-101");
    await submit();
    expect(search).toHaveBeenCalledExactlyOnceWith("company", archived.product_id, "batch", "LOT-101", 1);
    expect(result()).toBe("TRACE-101 · LOT-101");
  });

  it("retries an interrupted first trace read with the same item and serial", async () => {
    const read = vi.spyOn(api, "traceInventory")
      .mockRejectedValueOnce(new ApiError("network", 0, "Fixture connection interrupted"))
      .mockResolvedValueOnce(trace("SER/001"));
    await setup();
    await edit(" SER/001 ");
    await submit();
    expect(result()).toBeUndefined();
    root.querySelector<HTMLButtonElement>('[data-test="trace-retry-lookup"]')!.click();
    await flush();
    expect(read.mock.calls).toEqual([
      ["company", "product", "serial", "SER/001", 1],
      ["company", "product", "serial", "SER/001", 1],
    ]);
    expect(result()).toContain("SER/001");
    expect(root.querySelector('[data-test="trace-retry-lookup"]')).toBeNull();
  });

  it("does not offer a retry for a refused read and removes a failed lookup on edit", async () => {
    vi.spyOn(api, "traceInventory")
      .mockRejectedValueOnce(new ApiError("permission_denied", 403, "Fixture unassigned"))
      .mockRejectedValueOnce(new ApiError("network", 0, "Fixture connection interrupted"));
    await setup();
    await edit("FIRST");
    await submit();
    expect(root.querySelector('[data-test="trace-retry-lookup"]')).toBeNull();
    await edit("SECOND");
    await submit();
    expect(root.querySelector('[data-test="trace-retry-lookup"]')).not.toBeNull();
    await edit("THIRD");
    expect(root.querySelector('[data-test="trace-retry-lookup"]')).toBeNull();
    expect(result()).toBeUndefined();
  });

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
    old.resolve({ ...trace("OLD"), original_assembly: original, latest_component_check: componentCheck });
    await flush();
    expect(result()).toContain("CURRENT");
    expect(result()).not.toContain("OLD");
    expect(originalPanel()).toBeNull();
    expect(componentPanel()).toBeNull();
  });

  it("requires a fresh scan after changing product or switching between serial and batch", async () => {
    const replacementProduct = { ...product, product_id: "replacement", sku: "TRACE-002" };
    const search = vi.spyOn(api, "traceInventory").mockResolvedValueOnce(trace("OLD"))
      .mockResolvedValueOnce({ ...trace("NEW-LOT"), product_id: replacementProduct.product_id, kind: "batch", sku: replacementProduct.sku });
    await setup([product, replacementProduct]);
    await edit("OLD");
    await submit();
    expect(result()).toContain("OLD");
    chooseProduct(replacementProduct.product_id);
    await flush();
    expect(root.querySelector<HTMLInputElement>('[data-test="trace-identifier"]')!.value).toBe("");
    expect(result()).toBeUndefined();
    await submit();
    expect(search).toHaveBeenCalledTimes(1);

    await edit("UNSENT-SERIAL");
    const kind = root.querySelector<HTMLSelectElement>('[data-test="trace-kind"]')!;
    kind.value = "batch";
    kind.dispatchEvent(new Event("change"));
    await flush();
    expect(root.querySelector<HTMLInputElement>('[data-test="trace-identifier"]')!.value).toBe("");
    await submit();
    expect(search).toHaveBeenCalledTimes(1);
    await edit("NEW-LOT");
    await submit();
    expect(search).toHaveBeenLastCalledWith("company", replacementProduct.product_id, "batch", "NEW-LOT", 1);
    expect(result()).toBe("TRACE-002 · NEW-LOT");
  });

  it("shows original posted parts separately from current history and clears them when the serial changes", async () => {
    locale.value = "en";
    vi.spyOn(api, "traceInventory").mockResolvedValueOnce({
      ...trace("FIRST"), original_assembly: original,
      repair_history: { has_more: true, visits: [{ display_code: "MNT-0042", repair_id: "REPAIR-001", received_date: "2026-12-14", status: "returned" }] },
      installation_history: { has_more: false, checks: [{ installation_id: "CHECK-001", repair_id: "REPAIR-001",
        part_serial: "REPLACEMENT-001", stock_entry: "ISSUE-001", recorded_date: "2026-12-14", stock_issue_state: "cancelled" }] },
    }).mockResolvedValueOnce({ ...trace("SECOND"), original_assembly: null, repair_history: null });
    await setup();
    await edit("FIRST");
    await submit();
    const panel = originalPanel();
    expect(panel?.textContent).toContain("WORK-001");
    expect(panel?.textContent).toContain("MANUFACTURED-001");
    expect(panel?.textContent).toContain("These may differ from the parts currently installed.");
    const rows = panel!.querySelectorAll('[data-test="trace-original-component"]');
    expect(rows).toHaveLength(2);
    expect(rows[0].textContent).toContain("PART-SERIAL-1");
    expect(rows[0].textContent).toContain("LOT-1");
    expect(rows[1].textContent).toContain("CASE × 2");
    expect(rows[1].textContent).toContain("No serial or batch recorded.");
    const service = () => root.querySelector('[data-test="trace-device-repairs"]')?.textContent;
    expect(service()).toContain("MNT-0042");
    expect(service()).toContain("2026-12-14");
    expect(service()).toContain("They do not confirm which parts were installed.");
    expect(service()).toContain("Older visits are available in Repairs.");
    const installations = () => root.querySelector('[data-test="trace-device-installations"]')?.textContent;
    expect(installations()).toContain("REPLACEMENT-001");
    expect(installations()).toContain("Stock issue cancelled.");
    expect(installations()).toContain("They do not list all parts currently installed.");
    expect(panel?.textContent).not.toContain("REPLACEMENT-001");
    await edit("SECOND");
    expect(service()).toBeUndefined();
    expect(installations()).toBeUndefined();
    expect(originalPanel()).toBeNull();
    await submit();
    expect(result()).toContain("SECOND");
    expect(originalPanel()).toBeNull();
  });

  it("shows only slots in the latest physical observation and clears it on a different serial", async () => {
    locale.value = "en";
    vi.spyOn(api, "traceInventory")
      .mockResolvedValueOnce({ ...trace("CHECKED"), original_assembly: original, latest_component_check: componentCheck })
      .mockResolvedValueOnce({ ...trace("UNCHECKED"), original_assembly: original, latest_component_check: null });
    await setup();
    await edit("CHECKED");
    await submit();
    const panel = componentPanel();
    expect(panel?.textContent).toContain("2026-12-14 09:30:00");
    expect(panel?.textContent).toContain("OBSERVED-PART-2");
    expect(panel?.textContent).toContain("Other slots are unknown, not empty.");
    expect(panel?.textContent).not.toContain("PART-SERIAL-1");
    expect(panel?.querySelectorAll('[data-test="trace-observed-slot"]')).toHaveLength(1);
    await edit("UNCHECKED");
    expect(componentPanel()).toBeNull();
    await submit();
    expect(componentPanel()).toBeNull();
    expect(root.querySelector('[data-test="trace-no-component-check"]')?.textContent).toContain("No physical slot check");
  });

  it("explains the printed-label format and never searches with unsupported characters", async () => {
    const search = vi.spyOn(api, "traceInventory").mockResolvedValue(trace("Device/SL-123.4_A"));
    await setup();
    await edit("TEST ١٢");
    const input = root.querySelector<HTMLInputElement>('[data-test="trace-identifier"]')!;
    expect(input.getAttribute("aria-invalid")).toBe("true");
    expect(root.querySelector("#trace-label-format")).not.toBeNull();
    await submit();
    expect(search).not.toHaveBeenCalled();
    await edit("  Device/SL-123.4_A  ");
    expect(input.getAttribute("aria-invalid")).toBeNull();
    await submit();
    expect(search).toHaveBeenCalledExactlyOnceWith("company", "product", "serial", "Device/SL-123.4_A", 1);
  });

  it("shows the exact ERPNext posting time and preserves a date-only older result", async () => {
    locale.value = "en";
    const base = { posting_date: "2026-12-15", warehouse: "Test shelf", voucher_type: "Stock Entry",
      quantity: "1", invoices: [], work_order: null };
    vi.spyOn(api, "traceInventory").mockResolvedValue({
      ...trace("TIMED"), movements: [
        { ...base, movement_id: "new", voucher_no: "NEW", posting_datetime: "2026-12-15T00:05:07" },
        { ...base, movement_id: "old", voucher_no: "OLD" },
      ],
    });
    await setup();
    await edit("TIMED");
    await submit();
    const times = [...root.querySelectorAll("time")];
    expect(times.map(time => [time.dateTime, time.textContent])).toEqual([
      ["2026-12-15T00:05:07", "2026-12-15 00:05:07"], ["2026-12-15", "2026-12-15"],
    ]);
    expect(root.textContent).toContain("Movement posting times use the ERPNext site time zone.");
  });

  it("retries the failed movement page without losing the last confirmed results", async () => {
    locale.value = "en";
    const search = vi.spyOn(api, "traceInventory").mockResolvedValueOnce(trace("TRACE-SERIAL", 1, true))
      .mockRejectedValueOnce(new ApiError("network", 0, "offline"))
      .mockResolvedValueOnce(trace("TRACE-SERIAL", 2));
    await setup();
    await edit("TRACE-SERIAL");
    await submit();
    root.querySelector<HTMLButtonElement>('[data-test="trace-next"]')!.click();
    await flush();
    expect(result()).toContain("TRACE-SERIAL");
    const pageStatus = root.querySelector('[data-test="trace-confirmed-page"]')!;
    expect(pageStatus.getAttribute("role")).toBe("status");
    expect(pageStatus.getAttribute("aria-atomic")).toBe("true");
    expect(pageStatus.textContent).toBe("Movement page 1");
    expect(root.querySelector('[role="alert"]')).not.toBeNull();
    root.querySelector<HTMLButtonElement>('[data-test="trace-retry-page"]')!.click();
    await flush();
    expect(search.mock.calls).toEqual([1, 2, 2].map(page => ["company", "product", "serial", "TRACE-SERIAL", page]));
    expect(pageStatus.textContent).toBe("Movement page 2");
    locale.value = "ar";
    await flush();
    expect(pageStatus.textContent).toBe(`صفحة الحركات ${new Intl.NumberFormat("ar").format(2)}`);
    expect(root.querySelector('[data-test="trace-retry-page"]')).toBeNull();
    expect(root.querySelector('[role="alert"]')).toBeNull();
  });

  it.each([
    { identifier: "WRONG-LABEL" }, { product_id: "OTHER-PRODUCT" }, { kind: "batch" as const },
  ])("never displays trace history from a first reply with a different scope (%o)", async (different) => {
    const search = vi.spyOn(api, "traceInventory")
      .mockResolvedValueOnce({ ...trace("PART"), ...different }).mockResolvedValueOnce(trace("PART"));
    await setup();
    await edit("PART");
    await submit();
    expect(result()).toBeUndefined();
    expect(root.textContent).not.toContain("WRONG-LABEL");
    root.querySelector<HTMLButtonElement>('[data-test="trace-retry-lookup"]')!.click();
    await flush();
    expect(search.mock.calls).toEqual([1, 1].map(page => ["company", "product", "serial", "PART", page]));
    expect(result()).toContain("PART");
  });

  it("keeps the last confirmed movement page and cursor when a reply has the wrong page", async () => {
    const search = vi.spyOn(api, "traceInventory")
      .mockResolvedValueOnce({ ...trace("PART", 1, true), next_after_movement: "A" })
      .mockResolvedValueOnce({ ...trace("PART", 3, true), next_after_movement: "WRONG" })
      .mockResolvedValueOnce(trace("PART", 2));
    await setup();
    await edit("PART");
    await submit();
    root.querySelector<HTMLButtonElement>('[data-test="trace-next"]')!.click();
    await flush();
    expect(root.querySelector('[data-test="trace-confirmed-page"]')?.textContent?.trim()).toContain("1");
    root.querySelector<HTMLButtonElement>('[data-test="trace-retry-page"]')!.click();
    await flush();
    expect(search.mock.calls.map(call => call.slice(4))).toEqual([[1], [2, "A"], [2, "A"]]);
    expect(root.querySelector('[data-test="trace-confirmed-page"]')?.textContent?.trim()).toContain("2");
  });

  it("uses saved boundaries for next, retry and previous, and drops them on a fresh first page", async () => {
    const search = vi.spyOn(api, "traceInventory")
      .mockResolvedValueOnce({ ...trace("PART", 1, true), next_after_movement: "A" })
      .mockRejectedValueOnce(new ApiError("network", 0, "offline"))
      .mockResolvedValueOnce({ ...trace("PART", 2, true), next_after_movement: "B" })
      .mockResolvedValueOnce({ ...trace("PART", 3), next_after_movement: null })
      .mockResolvedValueOnce({ ...trace("PART", 2, true), next_after_movement: "B" })
      .mockResolvedValueOnce({ ...trace("PART", 1, true), next_after_movement: "NEW" })
      .mockResolvedValueOnce({ ...trace("PART", 2), next_after_movement: null });
    await setup();
    await edit("PART");
    await submit();
    const click = async (selector: string, index = 0) => {
      root.querySelectorAll<HTMLButtonElement>(selector)[index].click();
      await flush();
    };
    await click('[data-test="trace-next"]');
    await click('[data-test="trace-retry-page"]');
    await click('[data-test="trace-next"]');
    await click('[data-test="trace-prev"]');
    await click('[data-test="trace-prev"]');
    await click('[data-test="trace-next"]');
    expect(search.mock.calls.map(call => call.slice(4))).toEqual([[1], [2, "A"], [2, "A"], [3, "B"], [2, "A"], [1], [2, "NEW"]]);
  });

  it.each([
    ["authentication_required", 401],
    ["permission_denied", 403],
    ["company_inactive", 409],
  ] as const)("clears visible trace evidence and cursor on %s", async (code, status) => {
    const search = vi.spyOn(api, "traceInventory")
      .mockResolvedValueOnce({ ...trace("PART", 1, true), original_assembly: original,
        latest_component_check: componentCheck, next_after_movement: "EARLIER" })
      .mockRejectedValueOnce(new ApiError(code, status, "Access is no longer available"))
      .mockResolvedValueOnce(trace("PART"));
    await setup();
    await edit("PART");
    await submit();
    expect(originalPanel()).not.toBeNull();
    expect(componentPanel()).not.toBeNull();
    const next = root.querySelector<HTMLButtonElement>('[data-test="trace-next"]')!;
    next.click();
    await flush();
    expect(root.querySelector('[role="alert"]')).not.toBeNull();
    expect(result()).toBeUndefined();
    expect(originalPanel()).toBeNull();
    expect(componentPanel()).toBeNull();
    expect(root.querySelector('[data-test="trace-confirmed-page"]')?.textContent).toBe("");
    expect(root.querySelector('[data-test="trace-retry-page"]')).toBeNull();
    await submit();
    expect(result()).toContain("PART");
    expect(search.mock.calls.map(call => call.slice(4))).toEqual([[1], [2, "EARLIER"], [1]]);
  });

  it("returns to page one instead of silently shifting when the server rejects a boundary", async () => {
    locale.value = "en";
    const search = vi.spyOn(api, "traceInventory")
      .mockResolvedValueOnce({ ...trace("PART", 1, true), next_after_movement: "OLD" })
      .mockRejectedValueOnce(new ApiError("validation_error", 400, "Invalid", { after_movement: "Restart" }))
      .mockResolvedValueOnce({ ...trace("PART", 1), next_after_movement: null });
    await setup();
    await edit("PART");
    await submit();
    root.querySelector<HTMLButtonElement>('[data-test="trace-next"]')!.click();
    await flush();
    expect(root.querySelector('[role="alert"]')?.textContent).toContain("Movement history changed.");
    expect(root.querySelector('[data-test="trace-retry-page"]')).toBeNull();
    expect(root.querySelector('[data-test="trace-confirmed-page"]')?.textContent).toBe("Movement page 1");
    root.querySelector<HTMLButtonElement>('[data-test="trace-restart"]')!.click();
    await flush();
    expect(search.mock.calls.map(call => call.slice(4))).toEqual([[1], [2, "OLD"], [1]]);
    expect(root.querySelector('[role="alert"]')).toBeNull();
  });

  it("clears a completed lookup when edited and keeps page reads scoped to the submitted criteria", async () => {
    const page = pending();
    const search = vi.spyOn(api, "traceInventory").mockResolvedValueOnce(trace("FIRST", 1, true)).mockReturnValueOnce(page.promise);
    await setup();
    await edit("FIRST");
    await submit();
    expect(result()).toContain("FIRST");
    root.querySelector<HTMLButtonElement>('[data-test="trace-next"]')!.click();
    await flush();
    expect(search).toHaveBeenLastCalledWith("company", "product", "serial", "FIRST", 2);
    await edit("NEXT");
    expect(result()).toBeUndefined();
    const pageStatus = root.querySelector('[data-test="trace-confirmed-page"]')!;
    expect(pageStatus.textContent).toBe("");
    expect(pageStatus.classList.contains("sr-only")).toBe(true);
    page.reject(new ApiError("network", 0, "offline"));
    await flush();
    expect(root.querySelector('[role="alert"]')).toBeNull();
    expect(root.querySelector('[data-test="trace-next"]')).toBeNull();
  });
});
