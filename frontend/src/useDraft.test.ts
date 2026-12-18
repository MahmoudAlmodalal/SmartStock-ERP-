import { createApp, h, nextTick, ref } from "vue";
import { expect, it, vi } from "vitest";
import { api, ApiError, type Preference } from "./api";
import { useDraft } from "./useDraft";

const flush = async () => { for (let i = 0; i < 10; i++) await Promise.resolve(); await nextTick(); };
it.each([false, true])("recovers a failed draft read without replacing either draft when a saved version exists (%s)", async existing => {
  vi.useFakeTimers();
  let respond!: (data: Preference) => void;
  const read = vi.spyOn(api, "preference").mockRejectedValueOnce(new ApiError("server", 503, "Read interrupted"))
    .mockReturnValueOnce(new Promise(resolve => { respond = resolve; }));
  const save = vi.spyOn(api, "savePreference").mockResolvedValue({ revision: 1, value: {} });
  const value = ref("");
  let state!: ReturnType<typeof useDraft>;
  const app = createApp({ setup() { state = useDraft("company", "quote", { value }); return () => h("div"); } });
  try {
    app.mount(document.createElement("div"));
    await flush();
    expect(state.canRetryRead.value).toBe(true);
    value.value = "Local draft";
    expect(state.canRetryRead.value).toBe(true);
    state.retryRead();
    state.retryRead();
    respond(existing ? { revision: 4, value: {schema: 1, fields: { value: "Saved draft" }} } : { revision: 0, value: {} });
    await flush();
    expect(value.value).toBe("Local draft");
    expect(read.mock.calls).toEqual([["company", "quote"], ["company", "quote"]]);
    expect(state.canRetryRead.value).toBe(false);
    if (existing) {
      expect(state.status.value).toBe("conflictDraft");
      value.value = "Another local edit";
      await vi.advanceTimersByTimeAsync(600);
      expect(state.status.value).toBe("conflictDraft");
      expect(save).not.toHaveBeenCalled();
    } else {
      expect(state.status.value).toBe("draftSaved");
      expect(save).toHaveBeenCalledExactlyOnceWith("company", "quote", 0, { schema: 1, fields: {value: "Local draft"} });
    }
  } finally {
    app.unmount();
    vi.restoreAllMocks();
    vi.useRealTimers();
  }
});
