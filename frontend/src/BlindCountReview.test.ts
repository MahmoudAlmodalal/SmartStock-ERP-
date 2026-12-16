import { createApp, h, nextTick, ref, type App } from "vue";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, type BlindCountReviewLookup } from "./api";
import BlindCountReview from "./BlindCountReview.vue";
import BlindCountStart from "./BlindCountStart.vue";
import { t } from "./i18n";

const companyId = "a0000000-0000-4000-8000-000000000001";
const scope = { warehouse_id: "w", warehouse_name: "Warehouse", location_id: "l", location_code: "A-01", location_label: "",
  product_id: "p", sku: "RAM-001", unit_code: "pcs" as const };
const paired = { state: "independent_review" as const, scope, expected_quantity: 9, first_quantity: 4, recount_quantity: 5, final_quantity: 0 };
const nodes: { app: App; host: HTMLElement }[] = [];
function mount(app: App) {
  const host = document.createElement("div");
  document.body.append(host);
  app.mount(host);
  nodes.push({ app, host });
  return host;
}
function find<T extends HTMLElement = HTMLElement>(host: HTMLElement, test: string) {
  return host.querySelector<T>('[data-test="blind-review-' + test + '"]');
}
async function flush() { for (let i = 0; i < 8; i += 1) await nextTick(); }
afterEach(() => {
  for (const { app, host } of nodes.splice(0)) { app.unmount(); host.remove(); }
  vi.restoreAllMocks();
});

describe("read-only independent review", () => {
  it("requests no evidence before the reviewer opens the exact scope, and hides old figures on refresh", async () => {
    const review = vi.spyOn(api, "findBlindCountReview").mockResolvedValueOnce(paired)
      .mockResolvedValue({ state: "baseline_changed" });
    const host = mount(createApp(BlindCountReview, { companyId, scope, buttonClass: "" }));
    expect(review).not.toHaveBeenCalled();
    find<HTMLButtonElement>(host, "open")!.click();
    await flush();
    expect(review).toHaveBeenCalledWith({ company_id: companyId, location_id: scope.location_id, product_id: scope.product_id });
    const values = Array.from(find(host, "evidence")!.querySelectorAll("dd")).map(node => node.textContent);
    expect(values).toEqual(["9", "4", "5", "0"]);
    find<HTMLButtonElement>(host, "hide")!.click();
    await flush();
    expect(find(host, "evidence")).toBeNull();
    find<HTMLButtonElement>(host, "open")!.click();
    await flush();
    expect(find(host, "result")).not.toBeNull();
    expect(find(host, "evidence")).toBeNull();
  });

  it("only shows a recorded zero decision for current agreeing evidence and offers no write action", async () => {
    const found = { ...paired, first_quantity: 9, recount_quantity: 9, final_quantity: undefined, zero_adjustment_rehearsed: true as const };
    vi.spyOn(api, "findBlindCountReview").mockResolvedValueOnce(found)
      .mockResolvedValueOnce({ ...found, first_quantity: 4 })
      .mockResolvedValue({ state: "baseline_changed" });
    const host = mount(createApp(BlindCountReview, { companyId, scope, buttonClass: "" }));
    expect(find(host, "rehearsal")).toBeNull();
    find<HTMLButtonElement>(host, "open")!.click();
    await flush();
    expect(find(host, "rehearsal")?.textContent).toContain(t("blindReviewZeroRehearsed"));
    expect(host.querySelectorAll("button")).toHaveLength(2);
    find<HTMLButtonElement>(host, "open")!.click();
    await flush();
    expect(find(host, "rehearsal")).toBeNull();
    expect(find(host, "error")).not.toBeNull();
    find<HTMLButtonElement>(host, "open")!.click();
    await flush();
    expect(find(host, "rehearsal")).toBeNull();
    expect(find(host, "evidence")).toBeNull();
  });

  it("shows the exact current reserved units without guessing a disputed shortfall", async () => {
    const unknown = { ...paired, state: "investigation_required" as const, final_quantity: undefined,
      reservation_context: { reserved_quantity: 8 } };
    const verified = { ...unknown, first_quantity: 6, recount_quantity: 6, state: "independent_review" as const,
      reservation_context: { reserved_quantity: 8, shortfall_quantity: 2 } };
    vi.spyOn(api, "findBlindCountReview").mockResolvedValueOnce(unknown)
      .mockResolvedValueOnce(verified).mockResolvedValue({ ...unknown, reservation_context: { reserved_quantity: 8, shortfall_quantity: 2 } });
    const host = mount(createApp(BlindCountReview, { companyId, scope, buttonClass: "" }));
    find<HTMLButtonElement>(host, "open")!.click();
    await flush();
    const values = () => Array.from(find(host, "reservations")!.querySelectorAll("dd")).map(node => node.textContent);
    expect(values()).toEqual(["8"]);
    expect(host.textContent).toContain(t("blindReviewReservationPending"));
    find<HTMLButtonElement>(host, "open")!.click();
    await flush();
    expect(values()).toEqual(["8", "2"]);
    find<HTMLButtonElement>(host, "open")!.click();
    await flush();
    expect(find(host, "reservations")).toBeNull();
    expect(find(host, "error")).not.toBeNull();
  });

  it("drops a response after a shelf change and shows no numbers when review is denied", async () => {
    let answer!: (result: BlindCountReviewLookup) => void;
    vi.spyOn(api, "findBlindCountReview").mockImplementationOnce(() => new Promise(resolve => { answer = resolve; }))
      .mockRejectedValueOnce(new ApiError("permission_denied", 403, "Not independent"));
    const selected = ref(scope);
    const host = mount(createApp({ render: () => h(BlindCountReview, { companyId, scope: selected.value, buttonClass: "" }) }));
    find<HTMLButtonElement>(host, "open")!.click();
    selected.value = { ...scope, location_id: "new", location_code: "B-03" };
    await flush();
    answer(paired);
    await flush();
    expect(find(host, "evidence")).toBeNull();
    find<HTMLButtonElement>(host, "open")!.click();
    await flush();
    expect(find(host, "error")).not.toBeNull();
    expect(find(host, "result")).toBeNull();
    expect(find(host, "evidence")).toBeNull();
  });

  it("clears figures as soon as the tab is hidden and requires a fresh explicit review", async () => {
    const review = vi.spyOn(api, "findBlindCountReview").mockResolvedValueOnce(paired)
      .mockResolvedValue({ state: "baseline_changed" });
    const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(false);
    const host = mount(createApp(BlindCountReview, { companyId, scope, buttonClass: "" }));
    find<HTMLButtonElement>(host, "open")!.click();
    await flush();
    expect(find(host, "evidence")).not.toBeNull();
    hidden.mockReturnValue(true);
    document.dispatchEvent(new Event("visibilitychange"));
    await flush();
    expect(find(host, "result")).toBeNull();
    find<HTMLButtonElement>(host, "open")!.click();
    expect(review).toHaveBeenCalledOnce();
    hidden.mockReturnValue(false);
    document.dispatchEvent(new Event("visibilitychange"));
    await flush();
    expect(find(host, "result")).toBeNull();
    expect(review).toHaveBeenCalledOnce();
    find<HTMLButtonElement>(host, "open")!.click();
    await flush();
    expect(review).toHaveBeenCalledTimes(2);
    expect(find(host, "result")).not.toBeNull();
    expect(find(host, "evidence")).toBeNull();
  });

  it("discards a pending review response when the browser leaves the page", async () => {
    let answer!: (result: BlindCountReviewLookup) => void;
    vi.spyOn(api, "findBlindCountReview").mockImplementation(() => new Promise(resolve => { answer = resolve; }));
    const host = mount(createApp(BlindCountReview, { companyId, scope, buttonClass: "" }));
    find<HTMLButtonElement>(host, "open")!.click();
    window.dispatchEvent(new Event("pagehide"));
    answer(paired);
    await flush();
    expect(find(host, "result")).toBeNull();
    expect(find<HTMLButtonElement>(host, "open")?.disabled).toBe(false);
  });

  it("hides evidence during focus revalidation and handles lost reviewer role", async () => {
    const review = vi.spyOn(api, "findBlindCountReview").mockResolvedValue(paired);
    const base = { companyId, login: "reviewer", scope, buttonClass: "" };
    const worker = mount(createApp(BlindCountStart, base));
    expect(find(worker, "open")).toBeNull();
    expect(review).not.toHaveBeenCalled();
    const changed = vi.fn();
    vi.spyOn(api, "context").mockResolvedValue({ user: { login: "reviewer", name: "Reviewer" },
      companies: [], company_id: companyId, blind_count_workspace: true, blind_count_review: false });
    const owner = mount(createApp(BlindCountStart, { ...base, reviewEnabled: true, onSessionChanged: changed }));
    find<HTMLButtonElement>(owner, "open")!.click();
    await flush();
    expect(find(owner, "evidence")).not.toBeNull();
    window.dispatchEvent(new Event("focus"));
    await flush();
    expect(changed).toHaveBeenCalledOnce();
    expect(find(owner, "evidence")).toBeNull();
    expect(find(owner, "open")).toBeNull();
  });
});
