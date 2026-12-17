import { createApp, nextTick, type App } from "vue";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "./api";
import BlindRecount from "./BlindRecount.vue";
import { blindRecountDraftKey, loadBlindRecountDraft } from "./blind-count-draft";

const companyId = "a0000000-0000-4000-8000-000000000001";
const baselineId = "a0000000-0000-4000-8008-000000000001";
const reference = "a0000000-0000-4000-8008-000000000002";
const receipt = "a0000000-0000-4000-8008-000000000003";
const refScope = { company_id: companyId, baseline_id: baselineId };
const scope = { warehouse_id: "w", warehouse_name: "Warehouse", location_id: "l", location_code: "A-01", location_label: "", product_id: "p", sku: "RAM-001", unit_code: "pcs" as const };
let host: HTMLDivElement;
let app: App | undefined;
function mount(login = "counter", onClearReady = vi.fn()) {
  host = document.createElement("div");
  document.body.append(host);
  app = createApp(BlindRecount, { companyId, login, baselineId, buttonClass: "", onClearReady });
  app.mount(host);
  return onClearReady;
}
function unmount() { app?.unmount(); app = undefined; host?.remove(); }
function target<T extends HTMLElement>(name: string): T | null { return host.querySelector('[data-test="blind-recount-' + name + '"]'); }
async function flush() { for (let i = 0; i < 7; ++i) await nextTick(); }
afterEach(() => { unmount(); sessionStorage.clear(); vi.restoreAllMocks(); });

describe("blind recount", () => {
  it("starts blank and replays the exact saved recount even after the server shows recorded", async () => {
    vi.spyOn(api, "blindRecountStatus").mockResolvedValueOnce({ state: "required", scope })
      .mockResolvedValue({ state: "recorded" });
    vi.spyOn(crypto, "randomUUID").mockReturnValue(reference);
    const save = vi.spyOn(api, "saveBlindRecount").mockRejectedValueOnce(new ApiError("network", 0, "Lost acknowledgement"))
      .mockResolvedValueOnce({ attempt_id: receipt });
    const clear = mount();
    await flush();
    expect(clear).toHaveBeenLastCalledWith(false);
    target("begin")!.click();
    await flush();
    const input = target<HTMLInputElement>("observed")!;
    expect(input.value).toBe("");
    input.value = "2";
    input.dispatchEvent(new Event("input"));
    await flush();
    host.querySelector("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();
    expect(clear).toHaveBeenLastCalledWith(false);
    unmount();
    mount("another");
    await flush();
    expect(target("retry")).toBeNull();
    expect(target("observed")).toBeNull();
    unmount();
    const clearRecovered = mount();
    await flush();
    expect(clearRecovered).toHaveBeenLastCalledWith(false);
    target("retry")!.click();
    await flush();
    const payload = { ...refScope, operation_reference: reference, quantity: 2 };
    expect(save.mock.calls).toEqual([[payload], [payload]]);
    expect(target("recorded")).not.toBeNull();
    expect(clearRecovered).toHaveBeenLastCalledWith(true);
    expect(loadBlindRecountDraft(sessionStorage, blindRecountDraftKey(companyId, "counter", baselineId)))
      .toEqual({ observed: "", attempt_id: receipt });
  });

  it("never opens a recount form when the first count matched or its private baseline changed", async () => {
    vi.spyOn(api, "blindRecountStatus").mockResolvedValueOnce({ state: "not_required" }).mockResolvedValueOnce({ state: "changed" });
    const save = vi.spyOn(api, "saveBlindRecount");
    for (let i = 0; i < 2; ++i) {
      const clear = mount();
      await flush();
      expect(target("begin")).toBeNull();
      expect(target("observed")).toBeNull();
      expect(clear).toHaveBeenLastCalledWith(true);
      unmount();
    }
    expect(save).not.toHaveBeenCalled();
  });
});
