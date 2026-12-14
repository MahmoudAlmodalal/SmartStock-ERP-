import { createApp, nextTick, type App } from "vue";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "./api";
import BlindCountStart from "./BlindCountStart.vue";
import { blindCountDraftKey, loadBlindCountDraft, storeBlindCountDraft } from "./blind-count-draft";

const company = "a0000000-0000-4000-8000-000000000001";
const l = "a0000000-0000-4000-8003-000000000001";
const p = "a0000000-0000-4000-8002-000000000001";
const baseline = "a0000000-0000-4000-8002-000000000003";
const token = "a0000000-0000-4000-8002-000000000004";
const scope = { location_id: l, product_id: p, location_code: "A-01", warehouse_id: "w", location_label: "", sku: "RAM", unit_code: "pcs" as const };
const request = { company_id: company, location_id: l, product_id: p, operation_reference: token };
let app: App | undefined;
let host: HTMLDivElement;
function mount(login: string, onSessionChanged = vi.fn()) {
  host = document.createElement("div");
  document.body.append(host);
  app = createApp(BlindCountStart, { companyId: company, login, scope, buttonClass: "", onSessionChanged });
  app.mount(host);
}
function unmount() {
  app?.unmount();
  app = undefined;
  host?.remove();
}
function button(test: string) {
  return host.querySelector<HTMLButtonElement>('[data-test="' + test + '"]');
}
async function settle() { for (let i = 0; i < 7; ++i) await nextTick(); }
afterEach(() => { unmount(); sessionStorage.clear(); vi.restoreAllMocks(); });

describe("blind start recovery", () => {
  it("retries the same start after a lost reply and reload, then resumes only on demand", async () => {
    vi.spyOn(crypto, "randomUUID").mockReturnValue(token);
    vi.spyOn(api, "previewBlindCount").mockResolvedValue(scope);
    const start = vi.spyOn(api, "startBlindCount")
      .mockRejectedValueOnce(new ApiError("network", 0, "Lost response"))
      .mockResolvedValueOnce({ baseline_id: baseline, state: "idle_warning" });
    const status = vi.spyOn(api, "blindCountStatus").mockResolvedValue({ state: "expired" });
    const resume = vi.spyOn(api, "resumeBlindCount").mockResolvedValue({ state: "active" });
    mount("counter");
    await settle();
    button("blind-count-start")!.click();
    await settle();
    expect(loadBlindCountDraft(sessionStorage, company, "counter")).toEqual({ request });
    unmount();
    mount("counter");
    await settle();
    button("blind-count-retry-start")!.click();
    await settle();
    expect(start.mock.calls).toEqual([[request], [request]]);
    expect(resume).not.toHaveBeenCalled();
    unmount();
    mount("counter");
    await settle();
    await settle();
    expect(status).toHaveBeenCalledWith({ company_id: company, baseline_id: baseline });
    expect(resume).not.toHaveBeenCalled();
    button("blind-count-resume")!.click();
    await settle();
    expect(resume).toHaveBeenCalledWith({ company_id: company, baseline_id: baseline });
  });

  it("does not show another login's draft and hides a stale login after focus", async () => {
    storeBlindCountDraft(sessionStorage, "original", { request });
    vi.spyOn(api, "previewBlindCount").mockResolvedValue(scope);
    const start = vi.spyOn(api, "startBlindCount");
    const changed = vi.fn();
    vi.spyOn(api, "context").mockResolvedValue({ user: { login: "other", name: "Other" }, companies: [],
      company_id: company, blind_count_workspace: true });
    mount("other", changed);
    expect(button("blind-count-retry-start")).toBeNull();
    unmount();
    mount("original", changed);
    await settle();
    expect(button("blind-count-retry-start")).not.toBeNull();
    window.dispatchEvent(new Event("focus"));
    await settle();
    expect(changed).toHaveBeenCalledOnce();
    expect(button("blind-count-retry-start")).toBeNull();
    expect(start).not.toHaveBeenCalled();
  });

  it("does not send when the draft cannot be stored", async () => {
    vi.spyOn(crypto, "randomUUID").mockReturnValue(token);
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked"); });
    const start = vi.spyOn(api, "startBlindCount");
    mount("counter");
    await settle();
    button("blind-count-start")!.click();
    await settle();
    expect(start).not.toHaveBeenCalled();
    expect(host.querySelector('[data-test="blind-count-storage-error"]')).not.toBeNull();
    expect(sessionStorage.getItem(blindCountDraftKey(company, "counter"))).toBeNull();
  });
});
