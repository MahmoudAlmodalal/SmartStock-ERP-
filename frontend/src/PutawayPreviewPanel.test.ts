import { createApp, h, nextTick, ref } from "vue";
import { expect, it, vi } from "vitest";
import Panel from "./PutawayPreviewPanel.vue";
import { PutawayIdentityReviewRequired, type PutawaySelection, type PutawayScope, type PutawaySourceScope, type PutawaySourceBundle } from "./putaway-preview-state";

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

const sourceScope: PutawaySourceScope = {
  companyId: "A", warehouseId: "W", locationId: "L", productId: "P", viewerKey: "worker",
};
const distinctLines = [
  { receiptLineKey: "receipt-a", productId: "P", sku: "SSD-1" },
  { receiptLineKey: "receipt-b", productId: "P", sku: "SSD-1" },
];

it("reads eligible sources only on request and never guesses a line for identical SKUs", async () => {
  const chosen = ref(sourceScope);
  const readSources = vi.fn(async (scope: PutawaySourceScope, _signal: AbortSignal) => ({
    ...scope, choices: distinctLines,
  }));
  const read = vi.fn(async (scope: PutawayScope, _signal: AbortSignal) =>
    ({ ...scope, heldQuantity: 4, receiptRemaining: 2, shelfAvailable: 1, sku: "SSD-1", shelfCode: "A-01", warehouseName: "North sample warehouse" }));
  const host = document.createElement("div");
  const app = createApp(() => h(Panel, { selection: null, sourceScope: chosen.value, readSources, read }));
  const el = <T extends HTMLElement>(key: string) => host.querySelector<T>(`[data-test="${key}"]`);
  app.mount(host);
  try {
    expect(readSources).not.toHaveBeenCalled();
    el<HTMLButtonElement>("putaway-source-refresh")!.click();
    await flush();
    const sources = el<HTMLSelectElement>("putaway-source-line")!;
    expect([...sources.options].map(option => option.value)).toEqual(["", "receipt-a", "receipt-b"]);
    expect(el("putaway-refresh")).toBeNull();
    expect(read).not.toHaveBeenCalled();
    sources.value = "receipt-b";
    sources.dispatchEvent(new Event("change"));
    await flush();
    expect(read).not.toHaveBeenCalled();
    el<HTMLButtonElement>("putaway-refresh")!.click();
    await flush();
    expect(read.mock.calls[0]![0].receiptLineKey).toBe("receipt-b");
    expect(el("putaway-preview")).not.toBeNull();
    expect(host.querySelector('form, button[type="submit"]')).toBeNull();
    chosen.value = { ...sourceScope, warehouseId: "another-warehouse" };
    await flush();
    expect(el("putaway-source-line")).toBeNull();
    expect(el("putaway-preview")).toBeNull();
    expect(read).toHaveBeenCalledTimes(1);
  } finally { app.unmount(); }
});

it("rejects duplicate or wrong-product choices, and a late response cannot populate the new viewer's selector", async () => {
  let resolve!: (choice: PutawaySourceBundle) => void;
  const delayed = new Promise<PutawaySourceBundle>(done => { resolve = done; });
  const selected = ref(sourceScope);
  const list = vi.fn<(scope: PutawaySourceScope, signal: AbortSignal) => Promise<PutawaySourceBundle>>()
    .mockReturnValueOnce(delayed)
    .mockResolvedValueOnce({ ...sourceScope, viewerKey: "new-worker", choices: [distinctLines[0]!, distinctLines[0]!] })
    .mockResolvedValueOnce({ ...sourceScope, viewerKey: "new-worker", choices: [{ ...distinctLines[0]!, productId: "other" }] })
    .mockResolvedValueOnce({ ...sourceScope, viewerKey: "new-worker", choices: [] });
  const read = vi.fn();
  const host = document.createElement("div");
  const app = createApp(() => h(Panel, { selection: null, sourceScope: selected.value, readSources: list, read }));
  app.mount(host);
  const query = (key: string) => host.querySelector(`[data-test="${key}"]`);
  const refresh = () => (query("putaway-source-refresh") as HTMLButtonElement).click();
  try {
    refresh();
    selected.value = { ...sourceScope, viewerKey: "new-worker" };
    await flush();
    expect(list.mock.calls[0]![1].aborted).toBe(true);
    resolve({ ...sourceScope, choices: distinctLines });
    await flush();
    expect(query("putaway-source-line")).toBeNull();
    for (let i = 0; i < 2; i++) {
      refresh();
      await flush();
      expect(query("putaway-source-unavailable")).not.toBeNull();
      expect(query("putaway-source-line")).toBeNull();
    }
    refresh();
    await flush();
    expect(query("putaway-source-empty")).not.toBeNull();
    expect(read).not.toHaveBeenCalled();
  } finally { app.unmount(); }
});

it("shows a scoped tracking review message and discards a late message for a previous selection", async () => {
  const chosen = ref(sourceScope);
  let blocked!: (error: Error) => void;
  const late = new Promise<PutawaySourceBundle>((_done, reject) => { blocked = reject; });
  const readSources = vi.fn()
    .mockReturnValueOnce(late)
    .mockRejectedValueOnce(new PutawayIdentityReviewRequired("private receipt evidence"))
    .mockRejectedValueOnce(new Error("unexpected server error"));
  const host = document.createElement("div");
  const app = createApp(() => h(Panel, { selection: null, sourceScope: chosen.value, readSources, read: vi.fn() }));
  app.mount(host);
  const el = (key: string) => host.querySelector<HTMLElement>(`[data-test="${key}"]`);
  try {
    el("putaway-source-refresh")!.click();
    chosen.value = { ...sourceScope, productId: "different" };
    blocked(new PutawayIdentityReviewRequired());
    await flush();
    expect(el("putaway-source-identity-review")).toBeNull();
    el("putaway-source-refresh")!.click();
    await flush();
    expect(el("putaway-source-identity-review")).not.toBeNull();
    expect(host.textContent).not.toContain("private receipt evidence");
    expect(el("putaway-source-line")).toBeNull();
    el("putaway-source-refresh")!.click();
    await flush();
    expect(el("putaway-source-identity-review")).toBeNull();
    expect(el("putaway-source-unavailable")).not.toBeNull();
  } finally { app.unmount(); }
});

it("removes quantity and shows the same tracking-review advice for an exact receipt preview", async () => {
  const read = vi.fn().mockRejectedValueOnce(new PutawayIdentityReviewRequired("hidden native detail"));
  const host = document.createElement("div");
  const app = createApp(Panel, { selection: initial, read });
  app.mount(host);
  try {
    host.querySelector<HTMLButtonElement>('[data-test="putaway-refresh"]')!.click();
    await flush();
    expect(host.querySelector('[data-test="putaway-identity-review"]')).not.toBeNull();
    expect(host.querySelector('[data-test="putaway-preview-quantity"]')).toBeNull();
    expect(host.querySelector('[data-test="putaway-projection"]')).toBeNull();
    expect(host.textContent).not.toContain("hidden native detail");
  } finally { app.unmount(); }
});
