import { createApp, h, nextTick, ref } from "vue";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, type ReorderRule } from "./api";
import Replenishment from "./Replenishment.vue";
import { locale } from "./i18n";

const rule = (incoming: number): ReorderRule => ({
  product_id: "A", sku: "A", supplier_id: "supplier", supplier: "Fixture",
  minimum: 8, target: 12, lead_days: 3, available: "3", incoming, suggested: 9 - incoming,
});
const flush = async () => {
  for (let i = 0; i < 10; ++i) await Promise.resolve();
  await nextTick();
};
function setup() {
  const revision = ref(0);
  const root = document.createElement("div");
  const app = createApp({ setup: () => () => h(Replenishment, {
    companyId: "company", userLogin: "admin", coverageRevision: revision.value, products: [], suppliers: [], input: "", button: "",
  }) });
  app.mount(root);
  const toggle = () => root.querySelector<HTMLButtonElement>("button")!.click();
  const coverage = () => root.querySelector('[data-test="replenishment-coverage"]')?.textContent;
  const reload = async () => { ++revision.value; await flush(); };
  return { app, root, toggle, coverage, reload };
}

describe("replenishment coverage", () => {
  beforeEach(() => { locale.value = "en"; });
  afterEach(() => { locale.value = "de"; vi.restoreAllMocks(); });

  it("ignores an older coverage reply after the supplier order changes", async () => {
    let resolve!: (value: { rules: ReorderRule[] }) => void;
    const earlier = new Promise<{ rules: ReorderRule[] }>(callback => { resolve = callback; });
    vi.spyOn(api, "reorderRules").mockReturnValueOnce(earlier).mockResolvedValue({ rules: [rule(3)] });
    const panel = setup();
    try {
      panel.toggle();
      await panel.reload();
      expect(panel.coverage()).toContain("Incoming: 3");
      resolve({ rules: [rule(0)] });
      await flush();
      expect(panel.coverage()).toContain("Incoming: 3");
    } finally {
      panel.app.unmount();
    }
  });

  it("hides a stale suggestion on read failure and only reads when retrying", async () => {
    const read = vi.spyOn(api, "reorderRules").mockResolvedValueOnce({ rules: [rule(0)] })
      .mockRejectedValueOnce(new ApiError("network", 0, "offline")).mockResolvedValue({ rules: [rule(3)] });
    const create = vi.spyOn(api, "createReorderDraft");
    const panel = setup();
    try {
      panel.toggle();
      await flush();
      expect(panel.coverage()).toContain("Incoming: 0");
      await panel.reload();
      expect(panel.coverage()).toBeUndefined();
      panel.root.querySelector<HTMLButtonElement>('[data-test="replenishment-retry"]')!.click();
      await flush();
      expect(panel.coverage()).toContain("Incoming: 3");
      expect(read).toHaveBeenCalledTimes(3);
      expect(create).not.toHaveBeenCalled();
    } finally {
      panel.app.unmount();
    }
  });
});
