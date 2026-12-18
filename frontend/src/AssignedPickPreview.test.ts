import { createApp, h, nextTick, ref, type App } from "vue";
import { afterEach, describe, expect, it, vi } from "vitest";
import AssignedPickPreview from "./AssignedPickPreview.vue";
import { api, ApiError, type AssignedPickPreview as PickResult } from "./api";
import { t } from "./i18n";

const company = "a0000000-0000-4000-8000-000000000001";
const first = "a0000000-0000-4000-8000-000000000011";
const second = "a0000000-0000-4000-8000-000000000012";
let app: App | undefined;
let host: HTMLElement;
const login = ref("fixture-worker");

function mount(onSessionChanged = vi.fn()) {
  host = document.createElement("div");
  document.body.append(host);
  app = createApp({ render: () => h(AssignedPickPreview, { companyId: company, login: login.value, onSessionChanged }) });
  app.mount(host);
}

function type(value: string) {
  const input = host.querySelector<HTMLInputElement>('[data-test="assigned-pick-reference"]')!;
  input.value = value;
  input.dispatchEvent(new Event("input"));
}

function open() {
  host.querySelector<HTMLButtonElement>('[data-test="assigned-pick-open"]')!.click();
}

async function settle() {
  for (let i = 0; i < 5; i++) await nextTick();
}

const fixture = (order_id: string, sku: string): PickResult => ({ order_id, lines: [{ sku, shelf: "A-01", quantity: 2 }] });

afterEach(() => {
  app?.unmount();
  host?.remove();
  login.value = "fixture-worker";
  vi.restoreAllMocks();
});

describe("assigned pick preview", () => {
  it("validates the reference and displays a read-only scoped result", async () => {
    const lookup = vi.spyOn(api, "assignedPickPreview").mockResolvedValue(fixture(first, "RAM-001"));
    const write = vi.spyOn(api, "confirmPick");
    mount();
    type("not-an-id");
    open();
    await settle();
    expect(lookup).not.toHaveBeenCalled();
    expect(host.querySelector('[data-test="assigned-pick-error"]')).not.toBeNull();
    type(first);
    open();
    await settle();
    expect(lookup).toHaveBeenCalledOnce();
    expect(lookup).toHaveBeenCalledWith(company, first);
    const line = host.querySelector('[data-test="assigned-pick-line"]');
    expect(line?.textContent).toContain("RAM-001");
    expect(line?.textContent).toContain("A-01");
    expect(write).not.toHaveBeenCalled();
    expect(host.querySelectorAll("button")).toHaveLength(1);
  });

  it("ignores late responses after the reference or signed-in actor changes", async () => {
    let finish!: (result: PickResult) => void;
    vi.spyOn(api, "assignedPickPreview")
      .mockReturnValueOnce(new Promise(resolve => { finish = resolve; }))
      .mockResolvedValueOnce(fixture(second, "GPU-001"));
    mount();
    type(first);
    open();
    await settle();
    type(second);
    await settle();
    open();
    await settle();
    finish(fixture(first, "OLD-ONLY"));
    await settle();
    expect(host.textContent).toContain("GPU-001");
    expect(host.textContent).not.toContain("OLD-ONLY");
    login.value = "different-fixture-worker";
    await settle();
    expect(host.querySelector('[data-test="assigned-pick-line"]')).toBeNull();
    expect(host.querySelector<HTMLInputElement>('[data-test="assigned-pick-reference"]')?.value).toBe("");
  });

  it("accepts a supervisor's short reference without sending an internal order ID", async () => {
    const lookup = vi.spyOn(api, "assignedPickByReference").mockResolvedValue({
      reference: "F3NW-T76A-JK2M-Q", lines: [{ sku: "RAM-001", shelf: "B-03", quantity: 1 }],
    });
    const uuidLookup = vi.spyOn(api, "assignedPickPreview");
    mount();
    type("f3nw-t76a-jk2m-q");
    open();
    await settle();
    expect(lookup).toHaveBeenCalledWith(company, "F3NWT76AJK2MQ");
    expect(uuidLookup).not.toHaveBeenCalled();
    expect(host.querySelector('[data-test="assigned-pick-line"]')?.textContent).toContain("B-03");
    expect(host.textContent).not.toContain(first);
  });

  it("reads Arabic and Eastern Arabic digits in typed pick codes without weakening the Base32 alphabet", async () => {
    const lookup = vi.spyOn(api, "assignedPickByReference").mockResolvedValue({
      reference: "F3NW-T76A-JK2M-Q", lines: [{ sku: "RAM-001", shelf: "B-03", quantity: 1 }],
    });
    mount();
    type("f٣nw-t۷٦a-jk٢m-q");
    open();
    await settle();
    expect(lookup).toHaveBeenCalledExactlyOnceWith(company, "F3NWT76AJK2MQ");
    expect(host.querySelector('[data-test="assigned-pick-line"]')?.textContent).toContain("B-03");
    type("f٠nw-t۷٦a-jk٢m-q");
    open();
    await settle();
    expect(lookup).toHaveBeenCalledTimes(1);
    expect(host.querySelector('[data-test="assigned-pick-error"]')).not.toBeNull();
    expect(host.querySelector('[data-test="assigned-pick-line"]')).toBeNull();
  });

  it("does not display a response for a different short reference", async () => {
    vi.spyOn(api, "assignedPickByReference").mockResolvedValue({
      reference: "A3NW-T76A-JK2M-Q", lines: [{ sku: "WRONG", shelf: "B-03", quantity: 1 }],
    });
    mount();
    type("F3NWT76AJK2MQ");
    open();
    await settle();
    expect(host.querySelector('[data-test="assigned-pick-line"]')).toBeNull();
    expect(host.querySelector('[data-test="assigned-pick-error"]')).not.toBeNull();
  });

  it("asks the parent to clear the session when the scoped read is unauthenticated", async () => {
    const auth = new ApiError("authentication_required", 401, "Fixture session ended.");
    vi.spyOn(api, "assignedPickPreview").mockRejectedValue(auth);
    const expired = vi.fn();
    mount(expired);
    type(first);
    open();
    await settle();
    expect(expired).toHaveBeenCalledWith(auth);
    expect(host.querySelector('[data-test="assigned-pick-line"]')).toBeNull();
  });

  it("announces the current read without showing stale shelves or repeating it", async () => {
    let finish!: (value: PickResult) => void;
    const lookup = vi.spyOn(api, "assignedPickPreview")
      .mockResolvedValueOnce(fixture(first, "PREVIOUS"))
      .mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
    const write = vi.spyOn(api, "confirmPick");
    mount();
    const status = host.querySelector('[data-test="assigned-pick-read-status"][role="status"]')!;
    const openButton = host.querySelector<HTMLButtonElement>('[data-test="assigned-pick-open"]')!;
    expect(status.textContent?.trim()).toBe("");
    type(first);
    open();
    await settle();
    expect(host.textContent).toContain("PREVIOUS");

    window.dispatchEvent(new Event("pagehide"));
    await settle();
    expect(host.textContent).not.toContain("PREVIOUS");
    window.dispatchEvent(new Event("pageshow"));
    document.dispatchEvent(new Event("visibilitychange"));
    await settle();
    expect(status.textContent?.trim()).toBe(t("assignedPickChecking"));
    expect(host.textContent).not.toContain("PREVIOUS");
    expect(openButton.disabled).toBe(true);
    open();
    expect(lookup).toHaveBeenNthCalledWith(2, company, first);
    expect(lookup).toHaveBeenCalledTimes(2);

    finish(fixture(first, "CURRENT"));
    await settle();
    expect(status.textContent?.trim()).toBe("");
    expect(host.textContent).toContain("CURRENT");
    expect(host.textContent).not.toContain("PREVIOUS");
    expect(openButton.disabled).toBe(false);
    expect(write).not.toHaveBeenCalled();
  });

  it("hides stale shelves while away and accepts a new code after the retained code expires", async () => {
    const unavailable = new ApiError("unknown", 404, "No fresh assigned pick was found.");
    const lookup = vi.spyOn(api, "assignedPickByReference")
      .mockResolvedValueOnce({ reference: "F3NW-T76A-JK2M-Q", lines: [{ sku: "RAM-001", shelf: "B-03", quantity: 1 }] })
      .mockRejectedValueOnce(unavailable)
      .mockResolvedValueOnce({ reference: "A3NW-T76A-JK2M-Q", lines: [{ sku: "RAM-001", shelf: "B-03", quantity: 1 }] });
    let visibility: DocumentVisibilityState = "visible";
    vi.spyOn(document, "visibilityState", "get").mockImplementation(() => visibility);
    mount();
    type("F3NW-T76A-JK2M-Q");
    open();
    await settle();
    expect(host.textContent).toContain("B-03");
    visibility = "hidden";
    document.dispatchEvent(new Event("visibilitychange"));
    window.dispatchEvent(new Event("pagehide"));
    await settle();
    expect(host.textContent).not.toContain("B-03");
    expect(lookup).toHaveBeenCalledTimes(1);
    visibility = "visible";
    window.dispatchEvent(new Event("pageshow"));
    document.dispatchEvent(new Event("visibilitychange"));
    await settle();
    expect(lookup).toHaveBeenCalledTimes(2);
    expect(lookup).toHaveBeenLastCalledWith(company, "F3NWT76AJK2MQ");
    expect(host.querySelector('[data-test="assigned-pick-error"]')?.textContent?.trim()).toBe(t("assignedPickUnavailable"));
    expect(host.textContent).not.toContain("B-03");
    type("A3NW-T76A-JK2M-Q");
    open();
    await settle();
    expect(lookup).toHaveBeenLastCalledWith(company, "A3NWT76AJK2MQ");
    expect(host.querySelector('[data-test="assigned-pick-error"]')).toBeNull();
    expect(host.textContent).toContain("B-03");
  });

  it("does not render a response that arrives while hidden or recheck for a different actor", async () => {
    let finish!: (value: PickResult) => void;
    const lookup = vi.spyOn(api, "assignedPickPreview").mockReturnValue(new Promise(resolve => { finish = resolve; }));
    let visibility: DocumentVisibilityState = "visible";
    vi.spyOn(document, "visibilityState", "get").mockImplementation(() => visibility);
    mount();
    type(first);
    open();
    await settle();
    visibility = "hidden";
    document.dispatchEvent(new Event("visibilitychange"));
    finish(fixture(first, "OLD-ONLY"));
    await settle();
    expect(host.textContent).not.toContain("OLD-ONLY");
    login.value = "replacement-worker";
    visibility = "visible";
    document.dispatchEvent(new Event("visibilitychange"));
    await settle();
    expect(lookup).toHaveBeenCalledTimes(1);
    expect(host.querySelector<HTMLInputElement>('[data-test="assigned-pick-reference"]')?.value).toBe("");
  });
});
