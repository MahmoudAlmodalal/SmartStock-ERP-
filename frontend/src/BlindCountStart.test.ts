import { createApp, h, nextTick, ref, type App } from "vue";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "./api";
import BlindCountStart from "./BlindCountStart.vue";
import { blindCountDraftKey, blindRecountHandoffKey, loadBlindCountDraft, storeBlindCountDraft } from "./blind-count-draft";

const company = "a0000000-0000-4000-8000-000000000001";
const l = "a0000000-0000-4000-8003-000000000001";
const p = "a0000000-0000-4000-8002-000000000001";
const baseline = "a0000000-0000-4000-8002-000000000003";
const token = "a0000000-0000-4000-8002-000000000004";
const scope = { location_id: l, product_id: p, location_code: "A-01", warehouse_id: "w", warehouse_name: "Warehouse", location_label: "", sku: "RAM", unit_code: "pcs" as const };
const attempt = "a0000000-0000-4000-8002-000000000005";
const saveToken = "a0000000-0000-4000-8002-000000000006";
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

  it("retains the original start reference if the lease acknowledgement is malformed", async () => {
    vi.spyOn(crypto, "randomUUID").mockReturnValue(token);
    const start = vi.spyOn(api, "startBlindCount")
      .mockResolvedValueOnce({ baseline_id: baseline, state: "unexpected" as never })
      .mockResolvedValueOnce({ baseline_id: baseline, state: "active" });
    mount("counter");
    await settle();
    button("blind-count-start")!.click();
    await settle();
    expect(loadBlindCountDraft(sessionStorage, company, "counter")).toEqual({ request });
    button("blind-count-retry-start")!.click();
    await settle();
    expect(start.mock.calls).toEqual([[request], [request]]);
    expect(loadBlindCountDraft(sessionStorage, company, "counter")?.baseline_id).toBe(baseline);
  });

  it("requires a read to confirm the lease when resume returns an unconfirmed state", async () => {
    vi.spyOn(crypto, "randomUUID").mockReturnValue(token);
    vi.spyOn(api, "startBlindCount").mockResolvedValue({ baseline_id: baseline, state: "expired" });
    const resume = vi.spyOn(api, "resumeBlindCount").mockResolvedValue({ state: "expired" as never });
    const read = vi.spyOn(api, "blindCountStatus").mockResolvedValue({ state: "active" });
    mount("counter");
    await settle();
    button("blind-count-start")!.click();
    await settle();
    button("blind-count-resume")!.click();
    await settle();
    expect(button("blind-count-resume")).toBeNull();
    expect(host.querySelector('[data-test="blind-count-state"]')?.getAttribute("data-state")).toBe("checking");
    button("blind-count-check")!.click();
    await settle();
    expect(resume).toHaveBeenCalledOnce();
    expect(read).toHaveBeenCalledExactlyOnceWith({ company_id: company, baseline_id: baseline });
    expect(host.querySelector('[data-test="blind-count-state"]')?.getAttribute("data-state")).toBe("active");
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

  it("authenticates one mobile return before reopening the same unsent recount", async () => {
    const refScope = { company_id: company, baseline_id: baseline };
    const recount = vi.spyOn(api, "blindRecountStatus").mockResolvedValueOnce({ state: "required", scope })
      .mockResolvedValueOnce({ state: "required", scope }).mockResolvedValueOnce({ state: "changed" });
    const save = vi.spyOn(api, "saveBlindRecount");
    let finish!: (value: Awaited<ReturnType<typeof api.context>>) => void;
    const currentSession = { user: { login: "counter", name: "Counter" }, companies: [],
      company_id: company, blind_count_workspace: true };
    const auth = vi.spyOn(api, "context").mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }))
      .mockResolvedValueOnce(currentSession);
    let hidden = false;
    vi.spyOn(document, "hidden", "get").mockImplementation(() => hidden);
    sessionStorage.setItem(blindRecountHandoffKey(company, "counter"), baseline);
    mount("counter");
    await settle();
    button("blind-recount-begin")!.click();
    await settle();
    const observed = () => host.querySelector<HTMLInputElement>('[data-test="blind-recount-observed"]');
    observed()!.value = "٣";
    observed()!.dispatchEvent(new Event("input"));
    const leave = async () => {
      hidden = true;
      window.dispatchEvent(new Event("pagehide"));
      document.dispatchEvent(new Event("visibilitychange"));
      await settle();
      expect(observed()).toBeNull();
    };
    const enter = async () => {
      hidden = false;
      window.dispatchEvent(new Event("pageshow"));
      document.dispatchEvent(new Event("visibilitychange"));
      window.dispatchEvent(new Event("focus"));
      await settle();
    };

    await leave();
    await enter();
    expect(auth).toHaveBeenCalledExactlyOnceWith(company);
    expect(recount).toHaveBeenCalledExactlyOnceWith(refScope);
    expect(observed()).toBeNull();
    finish(currentSession);
    await settle();
    expect(recount.mock.calls).toEqual([[refScope], [refScope]]);
    expect(observed()?.value).toBe("٣");

    await leave();
    await enter();
    expect(auth.mock.calls).toEqual([[company], [company]]);
    expect(recount.mock.calls).toEqual([[refScope], [refScope], [refScope]]);
    expect(observed()).toBeNull();
    expect(button("blind-recount-save")).toBeNull();
    expect(save).not.toHaveBeenCalled();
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

function enterCount(value: string) {
  const input = host.querySelector<HTMLInputElement>('[data-test="blind-count-observed"]')!;
  input.value = value;
  input.dispatchEvent(new Event("input"));
}

describe("blind first count save", () => {
  it("persists an unsent physical zero, then retries the same save after a lost reply and closure", async () => {
    vi.spyOn(crypto, "randomUUID").mockReturnValue(saveToken);
    vi.spyOn(api, "previewBlindCount").mockResolvedValue(scope);
    vi.spyOn(api, "blindCountStatus").mockResolvedValueOnce({ state: "active" })
      .mockResolvedValueOnce({ state: "active" }).mockResolvedValue({ state: "closed" });
    vi.spyOn(api, "blindRecountStatus").mockResolvedValue({ state: "not_required" });
    const save = vi.spyOn(api, "saveFirstBlindCount")
      .mockRejectedValueOnce(new ApiError("network", 0, "Lost response"))
      .mockResolvedValueOnce({ attempt_id: attempt });
    storeBlindCountDraft(sessionStorage, "counter", { request, baseline_id: baseline });
    mount("counter");
    await settle();
    expect(button("blind-count-save")?.disabled).toBe(true);
    enterCount("١.٥");
    await settle();
    expect(button("blind-count-save")?.disabled).toBe(true);
    enterCount("٠");
    await settle();
    expect(save).not.toHaveBeenCalled();
    unmount();
    mount("counter");
    await settle();
    expect(host.querySelector<HTMLInputElement>('[data-test="blind-count-observed"]')?.value).toBe("٠");
    host.querySelector("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    await settle();
    expect(loadBlindCountDraft(sessionStorage, company, "counter")?.pending_save).toEqual({ operation_reference: saveToken, quantity: 0 });
    unmount();
    mount("counter");
    await settle();
    expect(button("blind-count-clear")).toBeNull();
    button("blind-count-retry-save")!.click();
    await settle();
    const payload = { company_id: company, baseline_id: baseline, operation_reference: saveToken, quantity: 0 };
    expect(save.mock.calls).toEqual([[payload], [payload]]);
    expect(host.querySelector('[data-test="blind-count-recorded"]')).not.toBeNull();
    expect(loadBlindCountDraft(sessionStorage, company, "counter")).toEqual({ request, baseline_id: baseline, attempt_id: attempt });
  });

  it("keeps typed units but prevents sending an expired draft until explicit revalidation", async () => {
    vi.spyOn(api, "previewBlindCount").mockResolvedValue(scope);
    vi.spyOn(api, "blindCountStatus").mockResolvedValue({ state: "expired" });
    const resume = vi.spyOn(api, "resumeBlindCount").mockResolvedValue({ state: "active" });
    const save = vi.spyOn(api, "saveFirstBlindCount");
    storeBlindCountDraft(sessionStorage, "counter", { request, baseline_id: baseline, observed: "3" });
    mount("counter");
    await settle();
    expect(button("blind-count-save")).toBeNull();
    expect(resume).not.toHaveBeenCalled();
    expect(save).not.toHaveBeenCalled();
    button("blind-count-resume")!.click();
    await settle();
    expect(host.querySelector<HTMLInputElement>('[data-test="blind-count-observed"]')?.value).toBe("3");
    expect(save).not.toHaveBeenCalled();
  });

  it("requires a different count after a stale baseline rejected an exact save retry", async () => {
    vi.spyOn(api, "previewBlindCount").mockResolvedValue(scope);
    vi.spyOn(api, "blindCountStatus").mockResolvedValue({ state: "changed" });
    const save = vi.spyOn(api, "saveFirstBlindCount").mockRejectedValue(new ApiError("count_baseline_changed", 409, "Changed"));
    storeBlindCountDraft(sessionStorage, "counter", { request, baseline_id: baseline, observed: "3",
      pending_save: { operation_reference: saveToken, quantity: 3 } });
    mount("counter");
    await settle();
    expect(button("blind-count-clear")).toBeNull();
    button("blind-count-retry-save")!.click();
    await settle();
    expect(save).toHaveBeenCalledWith({ company_id: company, baseline_id: baseline, operation_reference: saveToken, quantity: 3 });
    expect(button("blind-count-retry-save")).toBeNull();
    expect(button("blind-count-save")).toBeNull();
    expect(button("blind-count-clear")).not.toBeNull();
  });
});


it("renders the authorized warehouse and isolates the exact SKU when a same-code shelf draft returns", async () => {
  const preview = vi.spyOn(api, "previewBlindCount").mockResolvedValue({ ...scope, warehouse_name: "المستودع الشمالي", sku: "RAM-001" });
  storeBlindCountDraft(sessionStorage, "counter", { request });
  host = document.createElement("div");
  document.body.append(host);
  app = createApp(BlindCountStart, { companyId: company, login: "counter", buttonClass: "",
    scope: { ...scope, warehouse_name: "المستودع الجنوبي", sku: "RAM-001" } });
  app.mount(host);
  await settle();
  const recovery = host.querySelector('[data-test="blind-count-recovery-scope"]')!;
  expect(preview).toHaveBeenCalledWith({ company_id: company, location_id: l, product_id: p });
  expect(recovery.querySelector('[data-test="blind-count-scope-warehouse"] bdi')?.textContent).toBe("المستودع الشمالي");
  expect(recovery.querySelector('[data-test="blind-count-scope-shelf"] bdi')?.textContent).toBe("A-01");
  expect(recovery.querySelector('[data-test="blind-count-scope-sku"] bdi.code')?.textContent).toBe("RAM-001");
});

describe("assigned-worker recount handoff", () => {
  it("opens a blank recount for the selected shelf, and recovers an unresolved save in this account only", async () => {
    const lookup = vi.spyOn(api, "findBlindRecount").mockResolvedValue({ state: "required", baseline_id: baseline, scope });
    vi.spyOn(api, "blindRecountStatus").mockResolvedValueOnce({ state: "required", scope })
      .mockResolvedValue({ state: "recorded" });
    vi.spyOn(crypto, "randomUUID").mockReturnValue(saveToken);
    const save = vi.spyOn(api, "saveBlindRecount").mockRejectedValueOnce(new ApiError("network", 0, "Reply lost"))
      .mockResolvedValueOnce({ attempt_id: attempt });
    mount("second-worker");
    button("blind-count-find-recount")!.click();
    await settle();
    expect(lookup).toHaveBeenCalledWith({ company_id: company, location_id: l, product_id: p });
    expect(button("blind-count-start")).toBeNull();
    button("blind-recount-begin")!.click();
    await settle();
    const field = host.querySelector<HTMLInputElement>('[data-test="blind-recount-observed"]')!;
    expect(field.value).toBe("");
    field.value = "١";
    field.dispatchEvent(new Event("input"));
    await settle();
    host.querySelector("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    await settle();
    expect(button("blind-count-leave-handoff")).toBeNull();
    unmount();
    mount("other-worker");
    await settle();
    expect(button("blind-recount-retry")).toBeNull();
    expect(button("blind-count-start")).not.toBeNull();
    unmount();
    mount("second-worker");
    await settle();
    button("blind-recount-retry")!.click();
    await settle();
    const exact = { company_id: company, baseline_id: baseline, operation_reference: saveToken, quantity: 1 };
    expect(save.mock.calls).toEqual([[exact], [exact]]);
    expect(host.querySelector('[data-test="blind-recount-recorded"]')).not.toBeNull();
    button("blind-count-leave-handoff")!.click();
    await settle();
    expect(sessionStorage.getItem(blindRecountHandoffKey(company, "second-worker"))).toBeNull();
    expect(button("blind-count-start")).not.toBeNull();
  });

  it("ignores a delayed lookup when the selected shelf changes", async () => {
    let resolve!: (value: Awaited<ReturnType<typeof api.findBlindRecount>>) => void;
    vi.spyOn(api, "findBlindRecount").mockImplementation(() => new Promise(done => { resolve = done; }));
    const status = vi.spyOn(api, "blindRecountStatus");
    const selected = ref(scope);
    host = document.createElement("div");
    document.body.append(host);
    app = createApp({ render: () => h(BlindCountStart, { companyId: company, login: "counter", scope: selected.value, buttonClass: "" }) });
    app.mount(host);
    button("blind-count-find-recount")!.click();
    selected.value = { ...scope, location_id: "a0000000-0000-4000-8003-000000000002" };
    await settle();
    resolve({ state: "required", baseline_id: baseline, scope });
    await settle();
    expect(status).not.toHaveBeenCalled();
    expect(sessionStorage.getItem(blindRecountHandoffKey(company, "counter"))).toBeNull();
    expect(button("blind-count-start")).not.toBeNull();
  });
});
