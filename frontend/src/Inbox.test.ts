import { createApp, nextTick } from "vue";
import { afterEach, expect, it, vi } from "vitest";
import Inbox from "./Inbox.vue";
import { api, ApiError, type InboxEvent } from "./api";
import { applyLocale, t } from "./i18n";
import { relativeTime, summary } from "./inboxText";

const id = "f4db0c70-7b92-4960-9993-88740a1da302";
const time = "2026-12-15T13:08:57.476Z";
const order: InboxEvent = { id, time, label: id, view: "orders", kind: "order", status: "imported" };
const flush = async () => {
  for (let i = 0; i < 6; i++) await Promise.resolve();
  await nextTick();
};

afterEach(() => {
  applyLocale("de");
  vi.restoreAllMocks();
  vi.useRealTimers();
  location.hash = "";
});

it("uses formal Arabic, localized relative times and descriptive fallbacks", () => {
  applyLocale("ar");
  expect(t("countInvalid")).toBe("أدخل رقماً صحيحاً (0 فأكثر) واختر منتجاً ورفاً.");
  const now = Date.parse(time);
  expect(relativeTime(time, now)).toBe("الآن");
  expect(relativeTime(time, now + 300000)).toBe("منذ 5 دقائق");
  expect(relativeTime(time, now + 120000)).toBe("منذ دقيقتين");
  expect(relativeTime("bad", now)).toBe("");
  expect(summary({ ...order, customer: "أحمد علي" })).toBe("تم إنشاء طلب جديد للعميل أحمد علي.");
  expect(summary({ ...order, customer: "أحمد", label: "SO-2026-0104" })).toContain("SO-2026-0104");
  expect(summary({ ...order, kind: "repair", label: "MNT-0042" })).toContain("MNT-0042");
  expect(summary({ ...order, customer: id })).toBe("تم إنشاء طلب جديد.");
  expect(summary({ ...order, status: "shortage" })).toBe(t("portalOrderState.shortage"));
  expect(summary({ ...order, kind: "sync", status: "needs_reconciliation" })).toBe(t("inbox.unclear"));
  expect(summary({ ...order, kind: "sync", reason: "closed_period" })).toContain(t("closedPeriod"));
  expect(summary({ ...order, kind: "sync", start: "2026-12-01", end: "2026-12-15" })).toContain("15/12/2026");
  applyLocale("en");
  expect(relativeTime(time, now + 3600000)).toBe("1 hour ago");
  applyLocale("de");
  expect(relativeTime(time, now + 3600000)).toBe("vor 1 Stunde");
});

it("renders alerts, updates ages, mutes independently and follows links using hidden identifiers", async () => {
  applyLocale("ar");
  vi.useFakeTimers();
  vi.setSystemTime(Date.parse(time) + 300000);
  const events: InboxEvent[] = [
    { ...order, query: id },
    { ...order, id: "a", view: "catalog", kind: "lowStock", product: id, available: "3", minimum: 10 },
    { ...order, id: "b", view: "warehouse", kind: "quarantine", query: "RAM", quantity: "1" },
    { ...order, id: "c", view: "orders", kind: "sync", invoice: "INV-1", query: "SO-2026-0104" },
    { ...order, id: "d", view: "receiving", kind: "receipt", shelf: "s", delivery: id },
  ];
  vi.spyOn(api, "inbox").mockResolvedValue(events);
  vi.spyOn(api, "preference").mockResolvedValue({ revision: 0, value: {} });
  const save = vi.spyOn(api, "savePreference").mockImplementation(async (_, __, revision, value) => ({revision: revision + 1, value}));
  const root = document.createElement("div");
  const app = createApp(Inbox, { company: id, views: ["orders","catalog","warehouse","finance","receiving"] });
  try {
    document.body.append(root);
    app.mount(root);
    await flush();
    root.querySelector("dialog")!.close = vi.fn();
    expect(root.textContent).not.toContain(id);
    expect(root.textContent).not.toContain(time);
    expect(root.textContent).toContain("منذ 5 دقائق");
    await vi.advanceTimersByTimeAsync(60000);
    expect(root.textContent).toContain("منذ 6 دقائق");
    const toggle = [...root.querySelectorAll("label")].find(l => l.textContent?.includes(t("inbox.quarantine")))!;
    toggle.querySelector("input")!.click();
    await flush();
    expect(root.querySelector(".find b")?.textContent).toBe("4");
    const click = async (text: string) => {
      [...root.querySelectorAll("button")].find(b => b.textContent?.includes(text))!.click();
      await flush();
    };
    await click(t("inbox.lowStock"));
    expect(location.hash).toContain("/catalog?reorder=" + id);
    await click(t("inbox.sync"));
    expect(location.hash).toContain("/orders?q=SO-2026-0104&invoice=INV-1");
    await click(t("inbox.receipt"));
    expect(location.hash).toContain("/receiving?delivery=" + id + "&shelf=s");
    await click(t("seenAll"));
    expect(root.querySelector(".find b")).toBeNull();
    expect(save).toHaveBeenLastCalledWith(id, "alerts", 4, { read: ["a","c","d",id], muted: ["quarantine"] });
  } finally {
    app.unmount();
    root.remove();
  }
});

async function flushInbox() {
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
    await flushInbox();
    const markAll = () => root.querySelector<HTMLButtonElement>('[data-test="inbox-mark-all"]')!;
    expect(root.textContent).toContain("ORDER-001");
    expect(markAll().disabled).toBe(false);
    await vi.advanceTimersByTimeAsync(30_000);
    await flushInbox();
    expect(root.textContent).toContain("ORDER-001");
    expect(markAll().disabled).toBe(true);
    markAll().click();
    expect(save).not.toHaveBeenCalled();
    root.querySelector<HTMLButtonElement>('[data-test="inbox-retry"]')!.click();
    await flushInbox();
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
      await flushInbox();
      expect(root.textContent).toContain("STALE-ORDER");
      await vi.advanceTimersByTimeAsync(30_000);
      await flushInbox();
      expect(root.textContent).toContain("STALE-ORDER");
      deny(new ApiError(code, code === "authentication_required" ? 401 : code === "permission_denied" ? 403 : 409, "Access changed"));
      await flushInbox();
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
    await flushInbox();
    const mute = root.querySelector<HTMLInputElement>('[data-test="inbox-mute-orders"]')!;
    const toggle = () => {
      mute.checked = false;
      mute.dispatchEvent(new Event("change"));
    };
    expect(mute.checked).toBe(true);
    toggle();
    expect(mute.checked).toBe(true);
    await flushInbox();
    expect(mute.checked).toBe(true);
    expect(root.textContent).toContain("ORDER-001");
    root.querySelector<HTMLButtonElement>('[data-test="inbox-retry"]')!.click();
    await flushInbox();
    toggle();
    await flushInbox();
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
    await flushInbox();
    Object.defineProperty(root.querySelector("dialog"), "close", { value: vi.fn(), configurable: true });
    const choices = [...root.querySelectorAll<HTMLButtonElement>("dialog button")].filter(button => button.textContent?.includes("SAME-ORDER"));
    expect(choices).toHaveLength(2);
    expect(choices[0].textContent).toContain("Seller A · DE");
    choices.find(button => button.textContent?.includes("Seller B · DE"))!.click();
    await flushInbox();
    expect(location.hash).toBe(`#/${company}/orders?record=${ids[1]}`);
    expect(saved).toHaveBeenCalledExactlyOnceWith(company, "alerts", 1, { read: [ids[1] + ":imported"], muted: [] });
  } finally {
    history.replaceState(null, "", start);
    app.unmount();
    vi.restoreAllMocks();
  }
});
