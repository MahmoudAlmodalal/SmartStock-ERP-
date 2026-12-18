import { createApp, h, nextTick, ref } from "vue";
import { expect, it, vi } from "vitest";
import Panel from "./PutawayPreviewPanel.vue";
import { type PutawaySelection, type PutawayScope } from "./putaway-preview-state";

const initial = { companyId: "A", warehouseId: "W", locationId: "L", productId: "P", viewerKey: "worker", receiptLineKey: "receipt-a" };
async function flush() { await Promise.resolve(); await nextTick(); }

it("only reads after an explicit refresh, clears the preview and input when the receipt changes, and never submits", async () => {
  const selection = ref<PutawaySelection | null>({ ...initial });
  const read = vi.fn(async (scope: PutawayScope, _signal: AbortSignal) =>
    ({ ...scope, heldQuantity: 4, receiptRemaining: 2, shelfAvailable: 1, sku: "SSD-1", shelfCode: "A-01", warehouseName: "North sample warehouse" }));
  const host = document.createElement("div");
  const app = createApp(() => h(Panel, { selection: selection.value, read }));
  app.mount(host);
  const el = (id: string) => host.querySelector('[data-test="' + id + '"]');
  const refresh = () => (el("putaway-refresh") as HTMLButtonElement).click();
  try {
    expect(read).not.toHaveBeenCalled();
    refresh();
    expect(read).toHaveBeenCalledTimes(1);
    await flush();
    const input = el("putaway-preview-quantity") as HTMLInputElement;
    input.value = "٢";
    input.dispatchEvent(new Event("input"));
    await flush();
    expect(el("putaway-after-shelf")).not.toBeNull();
    expect(host.querySelector('form,button[type="submit"]')).toBeNull();
    expect(read).toHaveBeenCalledTimes(1);
    selection.value = { ...initial };
    await flush();
    expect(el("putaway-after-shelf")).not.toBeNull();
    expect(read).toHaveBeenCalledTimes(1);
    selection.value = { ...initial, receiptLineKey: "receipt-b" };
    await flush();
    expect(el("putaway-preview")).toBeNull();
    expect(read).toHaveBeenCalledTimes(1);
    refresh();
    await flush();
    expect((el("putaway-preview-quantity") as HTMLInputElement).value).toBe("");
    expect(read.mock.calls[1][0].receiptLineKey).toBe("receipt-b");
  } finally { app.unmount(); }
});

it("shows a safe error without native details and can retry the same scope after a failed read", async () => {
  const read = vi.fn(async (scope: PutawayScope, _signal: AbortSignal) =>
    ({ ...scope, heldQuantity: 2, receiptRemaining: 2, shelfAvailable: 0, sku: "SSD-1", shelfCode: "A-01", warehouseName: "North sample warehouse" }));
  read.mockRejectedValueOnce(new Error("raw native receipt id"));
  const host = document.createElement("div");
  const app = createApp(Panel, { selection: initial, read });
  app.mount(host);
  const refresh = () => host.querySelector<HTMLButtonElement>('[data-test="putaway-refresh"]')!.click();
  try {
    refresh();
    await flush();
    expect(host.querySelector('[data-test="putaway-unavailable"]')).not.toBeNull();
    expect(host.textContent).not.toContain("raw native receipt id");
    refresh();
    await flush();
    expect(host.querySelector('[data-test="putaway-preview"]')).not.toBeNull();
    expect(read.mock.calls[0][0].reviewKey).not.toEqual(read.mock.calls[1][0].reviewKey);
  } finally { app.unmount(); }
});
