import { createApp, nextTick } from "vue";
import { expect, it, vi } from "vitest";
import { api } from "./api";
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
