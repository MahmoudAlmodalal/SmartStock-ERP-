import { createApp, nextTick } from "vue";
import { afterEach, expect, it, vi } from "vitest";
import Inbox from "./Inbox.vue";
import { api, type InboxEvent } from "./api";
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
