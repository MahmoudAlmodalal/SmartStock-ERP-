import { createApp, nextTick } from "vue";
import { expect, it, vi } from "vitest";
import { api, ApiError } from "./api";
import Inbox from "./Inbox.vue";

async function flush() {
  for (let i = 0; i < 6; ++i) await Promise.resolve();
  await nextTick();
}

it("keeps the last verified alerts during an interrupted refresh without writing stale preferences", async () => {
  vi.useFakeTimers();
  vi.spyOn(document, "hidden", "get").mockReturnValue(false);
  const event = { id: "alert-1", view: "orders" as const, label: "ORDER-001", time: "2027-01-01" };
  const fetchInbox = vi.spyOn(api, "inbox").mockResolvedValueOnce([event])
    .mockRejectedValueOnce(new Error("Interrupted"))
    .mockResolvedValueOnce([{ ...event, id: "alert-2", label: "ORDER-002" }]);
  vi.spyOn(api, "preference").mockResolvedValue({ revision: 1, value: { read: [], muted: [] } });
  const save = vi.spyOn(api, "savePreference").mockResolvedValue({ revision: 2, value: {} });
  const root = document.createElement("div");
  const app = createApp(Inbox, { company: "company-a", views: ["orders"] });
  try {
    app.mount(root);
    await flush();
    const markAll = () => root.querySelector<HTMLButtonElement>('[data-test="inbox-mark-all"]')!;
    expect(root.textContent).toContain("ORDER-001");
    expect(markAll().disabled).toBe(false);
    await vi.advanceTimersByTimeAsync(30_000);
    await flush();
    expect(root.textContent).toContain("ORDER-001");
    expect(markAll().disabled).toBe(true);
    markAll().click();
    expect(save).not.toHaveBeenCalled();
    root.querySelector<HTMLButtonElement>('[data-test="inbox-retry"]')!.click();
    await flush();
    expect(root.textContent).toContain("ORDER-002");
    expect(root.textContent).not.toContain("ORDER-001");
    expect(markAll().disabled).toBe(false);
    expect(fetchInbox).toHaveBeenCalledTimes(3);
    expect(save).not.toHaveBeenCalled();
  } finally {
    app.unmount();
    vi.restoreAllMocks();
    vi.useRealTimers();
  }
});

it.each(["authentication_required", "permission_denied", "company_inactive"] as const)(
  "drops cached alerts on %s even if the other refresh request fails first",
  async code => {
    vi.useFakeTimers();
    vi.spyOn(document, "hidden", "get").mockReturnValue(false);
    vi.spyOn(api, "inbox").mockResolvedValueOnce([{ id: "alert", view: "orders", label: "STALE-ORDER", time: "2027-01-01" }])
      .mockRejectedValueOnce(new Error("Temporary network failure"));
    let deny!: (error: ApiError) => void;
    const pending = new Promise<never>((_, reject) => { deny = reject; });
    vi.spyOn(api, "preference").mockResolvedValueOnce({ revision: 1, value: { read: [], muted: [] } })
      .mockReturnValueOnce(pending);
    const save = vi.spyOn(api, "savePreference");
    const root = document.createElement("div");
    const app = createApp(Inbox, { company: "company-a", views: ["orders"] });
    try {
      app.mount(root);
      await flush();
      expect(root.textContent).toContain("STALE-ORDER");
      await vi.advanceTimersByTimeAsync(30_000);
      await flush();
      expect(root.textContent).toContain("STALE-ORDER");
      deny(new ApiError(code, code === "authentication_required" ? 401 : code === "permission_denied" ? 403 : 409, "Access changed"));
      await flush();
      expect(root.textContent).not.toContain("STALE-ORDER");
      expect(root.querySelector('[data-test="inbox-mark-all"]')).toBeNull();
      expect(root.querySelector<HTMLFieldSetElement>("fieldset")?.disabled).toBe(true);
      expect(save).not.toHaveBeenCalled();
    } finally {
      app.unmount();
      vi.restoreAllMocks();
      vi.useRealTimers();
    }
  },
);

it("only updates a notification checkbox after the saved setting is confirmed", async () => {
  const event = { id: "alert-1", view: "orders" as const, label: "ORDER-001", time: "2027-01-01" };
  vi.spyOn(api, "inbox").mockResolvedValue([event]);
  vi.spyOn(api, "preference").mockResolvedValue({ revision: 1, value: { read: [], muted: [] } });
  const save = vi.spyOn(api, "savePreference").mockRejectedValueOnce(new Error("Interrupted save"))
    .mockResolvedValueOnce({ revision: 2, value: { read: [], muted: ["orders"] } });
  const root = document.createElement("div");
  const app = createApp(Inbox, { company: "company-a", views: ["orders"] });
  try {
    app.mount(root);
    await flush();
    const mute = root.querySelector<HTMLInputElement>('[data-test="inbox-mute-orders"]')!;
    const toggle = () => {
      mute.checked = false;
      mute.dispatchEvent(new Event("change"));
    };
    expect(mute.checked).toBe(true);
    toggle();
    expect(mute.checked).toBe(true);
    await flush();
    expect(mute.checked).toBe(true);
    expect(root.textContent).toContain("ORDER-001");
    root.querySelector<HTMLButtonElement>('[data-test="inbox-retry"]')!.click();
    await flush();
    toggle();
    await flush();
    expect(mute.checked).toBe(false);
    expect(root.textContent).not.toContain("ORDER-001");
    expect(save.mock.calls).toEqual(Array.from({ length: 2 }, () =>
      ["company-a", "alerts", 1, { read: [], muted: ["orders"] }]));
  } finally {
    app.unmount();
    vi.restoreAllMocks();
  }
});

it("opens the selected order ID when two alerts have the same order reference", async () => {
  const ids = ["a0000000-0000-4000-8000-000000000021", "a0000000-0000-4000-8000-000000000022"];
  vi.spyOn(api, "inbox").mockResolvedValue(ids.map((record, index) => ({
    id: record + ":imported", view: "orders", record, label: "SAME-ORDER", time: "2027-01-01",
    source: index ? "Seller B · DE" : "Seller A · DE",
  })));
  vi.spyOn(api, "preference").mockResolvedValue({ revision: 1, value: { read: [], muted: [] } });
  const saved = vi.spyOn(api, "savePreference").mockResolvedValue({ revision: 2, value: {} });
  const root = document.createElement("div");
  const company = "a0000000-0000-4000-8000-000000000001";
  const app = createApp(Inbox, { company, views: ["orders"] });
  const start = location.href;
  try {
    app.mount(root);
    await flush();
    Object.defineProperty(root.querySelector("dialog"), "close", { value: vi.fn(), configurable: true });
    const choices = [...root.querySelectorAll<HTMLButtonElement>("dialog button")].filter(button => button.textContent?.includes("SAME-ORDER"));
    expect(choices).toHaveLength(2);
    expect(choices[0].textContent).toContain("Seller A · DE");
    choices.find(button => button.textContent?.includes("Seller B · DE"))!.click();
    await flush();
    expect(location.hash).toBe(`#/${company}/orders?record=${ids[1]}`);
    expect(saved).toHaveBeenCalledExactlyOnceWith(company, "alerts", 1, { read: [ids[1] + ":imported"], muted: [] });
  } finally {
    history.replaceState(null, "", start);
    app.unmount();
    vi.restoreAllMocks();
  }
});
