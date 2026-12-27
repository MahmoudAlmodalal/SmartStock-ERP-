import { createApp, nextTick, type App } from "vue";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, type DeliveryLine, type DeliveryScope, type Location, type Product } from "./api";
import type { Mutation } from "./draftQueue";
import Delivery from "./Delivery.vue";
import { t } from "./i18n";

const queueMocks = vi.hoisted(() => ({
  list: vi.fn<() => Promise<{ id: string; scope: DeliveryScope; body: Mutation }[]>>(),
  remove: vi.fn<(id: string) => Promise<void>>(),
}));
vi.mock("./draftQueue", () => ({ draftQueue: async () => queueMocks }));

const scope = { company_id: "company", warehouse: "warehouse", delivery: "delivery" };
const caller = "worker@example.invalid";
const products: Product[] = ["tracked-a", "tracked-b", "plain"].map(product_id => ({
  product_id, sku: product_id, name: product_id, unit_code: "pcs", active: true,
  tracking: product_id === "plain" ? "none" : "serial_batch",
}));
const locations: Location[] = ["shelf-a", "shelf-b"].map(location_id => ({
  location_id, location_code: location_id, label: "", warehouse_id: "warehouse", warehouse_name: "Fixture", active: true,
}));
const old: DeliveryLine = { id: "line", revision: 7, assignee: caller, history: [], result: null, request: {
  company_id: "company", warehouse_id: "warehouse", operation_ref: "ref", location_id: "shelf-b",
  product_id: "tracked-a", expected_unit_code: "pcs", quantity: "2", serial_numbers: ["OLD-1", "OLD-2"], batch_number: "OLD-BATCH",
} };
let app: App;
let host: HTMLDivElement;
const field = <T extends HTMLElement = HTMLInputElement>(key: string) =>
  host.querySelector<T>(`[data-test="delivery-${key}"]`)!;
function change(key: string, value: string, event = "input") {
  field(key).value = value;
  field(key).dispatchEvent(new Event(event));
}
const flush = async () => { for (let i = 0; i < 6; i++) await Promise.resolve(); await nextTick(); };
const submit = () => field("save").closest("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
const canSave = () => !field<HTMLButtonElement>("save").disabled;

describe("shared receiving draft identity", () => {
  beforeEach(() => {
    queueMocks.list.mockReset().mockResolvedValue([]);
    queueMocks.remove.mockReset().mockResolvedValue(undefined);
    host = document.createElement("div");
    document.body.append(host);
    app = createApp(Delivery, { company: "company", delivery: "delivery", initialShelf: "shelf-a",
      login: caller, products, locations, blocked: false });
  });
  afterEach(() => { app.unmount(); host.remove(); vi.restoreAllMocks(); vi.useRealTimers(); });

  it("unlocks after all queued drafts for the open delivery appear, without waiting for another delivery", async () => {
    const request = { product_id: "plain", location_id: "shelf-a", quantity: "1", expected_unit_code: "pcs" };
    const otherScope = { ...scope, delivery: "other-delivery" };
    const entries = [scope, scope, otherScope].map((entryScope, i) => ({
      id: `local-${i}`, scope: entryScope, body: { action: "add" as const, reference: `operation-${i}`, request },
    }));
    const lines = entries.map(({ id, scope: entryScope, body }) => ({
      ...old, id, revision: 1, request: { ...request, operation_ref: body.reference,
        company_id: entryScope.company_id, warehouse_id: entryScope.warehouse },
    }));
    queueMocks.list.mockResolvedValue(entries);
    const read = vi.spyOn(api, "delivery")
      .mockResolvedValueOnce({ supervisor: false, lines: [] })
      .mockResolvedValueOnce({ supervisor: false, lines: [lines[0]!] })
      .mockResolvedValueOnce({ supervisor: false, lines: [lines[0]!, lines[1]!] });
    const write = vi.spyOn(api, "changeLine");
    lines.forEach(line => write.mockResolvedValueOnce(line));
    app.mount(host);
    await flush();
    expect(host.querySelector('[data-test="queued-scans"]')).not.toBeNull();
    window.dispatchEvent(new Event("online"));
    await vi.waitFor(() => expect(field("saved-readback")?.textContent).toContain(t("deliverySavedReadback")));
    expect(field<HTMLButtonElement>("confirm-mine").disabled).toBe(true);
    expect(host.querySelector('[data-test="queued-scans"]')).toBeNull();
    expect(write.mock.calls.map(([entryScope, command]) => [entryScope.delivery, command.reference])).toEqual([
      ["delivery", "operation-0"], ["delivery", "operation-1"], ["other-delivery", "operation-2"],
    ]);
    expect(queueMocks.remove.mock.calls).toEqual([["local-0"], ["local-1"], ["local-2"]]);
    field<HTMLButtonElement>("saved-read-retry").click();
    await vi.waitFor(() => expect(field("saved-readback")).toBeNull());
    expect(field<HTMLButtonElement>("confirm-mine").textContent).toContain("(2)");
    expect(read.mock.calls).toEqual([[scope], [scope], [scope]]);
    expect(write).toHaveBeenCalledTimes(3);
  });

  it.each([true, false])("requires the sent reference after a new line save, even if its acknowledgement is mismatched (valid reply: %s)", async validReply => {
    let recorded!: DeliveryLine;
    const wrongReference = "unrelated-operation";
    const read = vi.spyOn(api, "delivery")
      .mockResolvedValueOnce({ supervisor: false, lines: [] })
      .mockImplementationOnce(async () => ({ supervisor: false, lines: [{
        ...recorded, request: { ...recorded.request, operation_ref: wrongReference },
      }] }))
      .mockImplementationOnce(async () => ({ supervisor: false, lines: [recorded] }));
    const write = vi.spyOn(api, "changeLine").mockImplementationOnce(async (_scope, command) => {
      recorded = { ...old, id: "received-line", revision: 1,
        request: { ...old.request, operation_ref: command.reference as string, product_id: "plain", quantity: "1" },
      };
      return validReply ? recorded : { ...recorded, revision: 9,
        request: { ...recorded.request, operation_ref: wrongReference },
      };
    });

    app.mount(host);
    await flush();
    change("product", "plain", "change");
    await flush();
    submit();
    await flush();
    expect(field("saved-readback")?.textContent).toContain(t("deliverySavedReadback"));
    expect(field<HTMLButtonElement>("confirm-mine").disabled).toBe(true);
    expect(write).toHaveBeenCalledTimes(1);

    field<HTMLButtonElement>("saved-read-retry").click();
    await flush();
    expect(field("saved-readback")).toBeNull();
    expect(field<HTMLButtonElement>("confirm-mine").disabled).toBe(false);
    expect(read.mock.calls).toEqual([[scope], [scope], [scope]]);
    expect(write).toHaveBeenCalledTimes(1);
  });

  it("lets a supervisor check the exact posted receipt without selecting its identical pending twin or sending a write", async () => {
    const firstRef = "a0000000-0000-4000-8000-000000000001";
    const twinRef = "a0000000-0000-4000-8000-000000000002";
    const first = { ...old, request: { ...old.request, operation_ref: firstRef } };
    const twin = { ...old, id: "twin", request: { ...old.request, operation_ref: twinRef } };
    const posted = { ...first, revision: old.revision + 1, result: {
      movement_id: "receipt-entry", operation_ref: firstRef, product_id: first.request.product_id,
      warehouse_id: first.request.warehouse_id, location_id: first.request.location_id,
      quantity: first.request.quantity, unit: first.request.expected_unit_code, posted_at: "2026-12-20",
    } };
    const mismatched = { ...posted, result: { ...posted.result, location_id: "another-shelf" } };
    const read = vi.spyOn(api, "delivery")
      .mockResolvedValueOnce({ supervisor: true, lines: [first, twin] })
      .mockResolvedValueOnce({ supervisor: true, lines: [posted, twin] })
      .mockResolvedValueOnce({ supervisor: true, lines: [posted, twin] })
      .mockResolvedValueOnce({ supervisor: true, lines: [mismatched, twin] });
    const write = vi.spyOn(api, "changeLine");
    app.mount(host);
    await flush();
    const button = field<HTMLButtonElement>("supervisor-submit");
    expect(button.disabled).toBe(true);
    change("supervisor-reference", ` ${firstRef.toUpperCase()} `);
    await flush();
    button.click();
    await flush();
    expect(field("supervisor-movement")?.textContent).toBe("receipt-entry");
    expect(field("supervisor-movement")?.dir).toBe("ltr");
    expect(field("supervisor-unresolved")).toBeNull();
    change("supervisor-reference", twinRef);
    await flush();
    expect(field("supervisor-result")).toBeNull();
    button.click();
    await flush();
    expect(field("supervisor-unresolved")?.textContent).toContain(t("deliverySupervisorUnresolved"));
    expect(field("supervisor-result")).toBeNull();
    change("supervisor-reference", firstRef);
    await flush();
    button.click();
    await flush();
    expect(field("supervisor-unresolved")).not.toBeNull();
    expect(field("supervisor-result")).toBeNull();
    expect(read.mock.calls).toEqual([[scope], [scope, "no-store"], [scope, "no-store"], [scope, "no-store"]]);
    expect(write).not.toHaveBeenCalled();
  });

  it("does not show a supervisor result after the reference changes or authorization is revoked", async () => {
    const before = "a0000000-0000-4000-8000-000000000001";
    const after = "a0000000-0000-4000-8000-000000000002";
    const row = { ...old, request: { ...old.request, operation_ref: before }, result: {
      movement_id: "old-receipt-entry", operation_ref: before, product_id: old.request.product_id,
      warehouse_id: old.request.warehouse_id, location_id: old.request.location_id,
      quantity: old.request.quantity, unit: old.request.expected_unit_code, posted_at: "2026-12-20",
    } };
    let finish!: (value: { supervisor: boolean; lines: DeliveryLine[] }) => void;
    vi.spyOn(api, "delivery").mockResolvedValueOnce({ supervisor: true, lines: [row] })
      .mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }))
      .mockResolvedValueOnce({ supervisor: false, lines: [row] });
    const write = vi.spyOn(api, "changeLine");
    app.mount(host);
    await flush();
    change("supervisor-reference", before);
    await flush();
    field<HTMLButtonElement>("supervisor-submit").click();
    await flush();
    change("supervisor-reference", after);
    await flush();
    finish({ supervisor: true, lines: [row] });
    await flush();
    expect(field("supervisor-result")).toBeNull();
    field<HTMLButtonElement>("supervisor-submit").click();
    await flush();
    expect(field("supervisor-check")).toBeNull();
    expect(field("supervisor-result")).toBeNull();
    expect(write).not.toHaveBeenCalled();
  });

  it.each([false, true])("keeps a fresh supervisor check over an older poll and clears it on a later bad read (network error: %s)", async unavailable => {
    vi.useFakeTimers();
    vi.spyOn(document, "hidden", "get").mockReturnValue(false);
    const operation_ref = "a0000000-0000-4000-8000-000000000001";
    const line = { ...old, request: { ...old.request, operation_ref } };
    const posted = { ...line, revision: line.revision + 1, result: {
      movement_id: "recorded-id", operation_ref, product_id: line.request.product_id,
      warehouse_id: line.request.warehouse_id, location_id: line.request.location_id,
      quantity: line.request.quantity, unit: line.request.expected_unit_code, posted_at: "2026-12-20",
    } };
    const wrong = { ...posted, result: { ...posted.result, movement_id: "wrong-id" } };
    let finish!: (data: { supervisor: boolean; lines: DeliveryLine[] }) => void;
    const read = vi.spyOn(api, "delivery")
      .mockResolvedValueOnce({ supervisor: true, lines: [line] })
      .mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }))
      .mockResolvedValueOnce({ supervisor: true, lines: [posted] });
    if (unavailable) read.mockRejectedValueOnce(new ApiError("network", 0, "Read interrupted"));
    else read.mockResolvedValueOnce({ supervisor: true, lines: [wrong] });
    const write = vi.spyOn(api, "changeLine");
    app.mount(host);
    await flush();
    await vi.advanceTimersByTimeAsync(3000);
    change("supervisor-reference", operation_ref);
    await flush();
    field<HTMLButtonElement>("supervisor-submit").click();
    await flush();
    expect(field("supervisor-movement")?.textContent).toBe("recorded-id");
    finish({ supervisor: true, lines: [wrong] });
    await flush();
    expect(field("supervisor-movement")?.textContent).toBe("recorded-id");
    await vi.advanceTimersByTimeAsync(3000);
    await flush();
    expect(field("supervisor-unresolved")).not.toBeNull();
    expect(field("supervisor-result")).toBeNull();
    expect(read.mock.calls).toEqual([[scope], [scope], [scope, "no-store"], [scope]]);
    expect(write).not.toHaveBeenCalled();
  });

  it("keeps line editing closed until the selected delivery is read successfully", async () => {
    const load = vi.spyOn(api, "delivery")
      .mockRejectedValueOnce(new ApiError("network", 0, "Read unavailable"))
      .mockResolvedValueOnce({ supervisor: false, lines: [old] });
    const save = vi.spyOn(api, "changeLine");
    app.mount(host);
    await flush();
    expect(load).toHaveBeenCalledExactlyOnceWith(scope);
    expect(field("product")).toBeNull();
    expect(field("confirm-mine")).toBeNull();
    field<HTMLButtonElement>("read-retry").click();
    await flush();
    expect(load).toHaveBeenCalledTimes(2);
    expect(load).toHaveBeenLastCalledWith(scope);
    expect(field("product")).not.toBeNull();
    expect(field("confirm-mine")).not.toBeNull();
    expect(save).not.toHaveBeenCalled();
  });

  it("keeps the delivery closed when quantity, receipt reference, or requested shelf scope is invalid", async () => {
    const wrong = { ...old, request: { ...old.request, warehouse_id: "different" } };
    const incomplete = { ...old, request: { ...old.request, quantity: "" } };
    const noReference = { ...old, request: { ...old.request, operation_ref: " " } };
    const read = vi.spyOn(api, "delivery").mockResolvedValueOnce({ supervisor: true, lines: [wrong] })
      .mockResolvedValueOnce({ supervisor: true, lines: [incomplete] })
      .mockResolvedValueOnce({ supervisor: true, lines: [noReference] })
      .mockResolvedValueOnce({ supervisor: false, lines: [old] });
    const changeLine = vi.spyOn(api, "changeLine");
    app.mount(host);
    await flush();

    for (let attempt = 0; attempt < 3; attempt++) {
      expect(field("product")).toBeNull();
      expect(field("confirm-mine")).toBeNull();
      expect(host.querySelector("article")).toBeNull();
      field<HTMLButtonElement>("read-retry").click();
      await flush();
    }
    expect(read.mock.calls).toEqual([[scope], [scope], [scope], [scope]]);
    expect(field("product")).not.toBeNull();
    expect(host.querySelector("article")?.textContent).toContain("tracked-a");
    expect(changeLine).not.toHaveBeenCalled();
  });

  it("keeps unsent edits visible but blocks saving after the same line is updated by a fresh list", async () => {
    vi.useFakeTimers();
    vi.spyOn(document, "hidden", "get").mockReturnValue(false);
    const updated = { ...old, revision: old.revision + 1, request: { ...old.request, quantity: "3" } };
    const load = vi.spyOn(api, "delivery").mockResolvedValueOnce({ supervisor: false, lines: [old] })
      .mockResolvedValue({ supervisor: false, lines: [updated] });
    const save = vi.spyOn(api, "changeLine");
    app.mount(host);
    await flush();
    host.querySelector<HTMLButtonElement>("article button")!.click();
    await flush();
    change("quantity", "4");
    change("serials", "ONE\nTWO\nTHREE\nFOUR");
    await flush();
    expect(canSave()).toBe(true);
    await vi.advanceTimersByTimeAsync(3000);
    expect(load).toHaveBeenCalledTimes(2);
    expect(field("stale-edit")).not.toBeNull();
    expect(field("quantity").value).toBe("4");
    expect(canSave()).toBe(false);
    submit();
    await flush();
    expect(save).not.toHaveBeenCalled();
    field<HTMLButtonElement>("cancel-edit").click();
    await flush();
    host.querySelector<HTMLButtonElement>("article button")!.click();
    await flush();
    expect(field("stale-edit")).toBeNull();
    expect(field("quantity").value).toBe("3");
  });

  it("acknowledges a saved line and retries only reading before more changes", async () => {
    let saved!: DeliveryLine;
    const load = vi.spyOn(api, "delivery").mockResolvedValueOnce({ supervisor: false, lines: [] })
      .mockRejectedValueOnce(new ApiError("network", 0, "Read unavailable"))
      .mockImplementationOnce(async () => ({ supervisor: false, lines: [saved] }));
    const save = vi.spyOn(api, "changeLine").mockImplementationOnce(async (_scope, body) => {
      saved = { ...old, request: { ...old.request, operation_ref: body.reference as string, product_id: "plain", quantity: "1" } };
      return saved;
    });
    app.mount(host);
    await flush();
    change("product", "plain", "change");
    await flush();
    submit();
    await flush();
    expect(save).toHaveBeenCalledOnce();
    expect(field("saved-readback")).not.toBeNull();
    expect(field<HTMLButtonElement>("confirm-mine").disabled).toBe(true);
    expect(field<HTMLSelectElement>("product").disabled).toBe(true);
    change("product", "plain", "change");
    await flush();
    submit();
    expect(save).toHaveBeenCalledOnce();
    field<HTMLButtonElement>("saved-read-retry").click();
    await flush();
    expect(load.mock.calls).toEqual([[scope], [scope], [scope]]);
    expect(save).toHaveBeenCalledOnce();
    expect(field("saved-readback")).toBeNull();
    expect(field<HTMLSelectElement>("product").disabled).toBe(false);
    expect(host.querySelector("article")?.textContent).toContain("plain");
  });

  it("waits until the acknowledged edit is visible instead of trusting an older or empty list", async () => {
    const acknowledged = { ...old, revision: old.revision + 1 };
    const newer = { ...acknowledged, revision: acknowledged.revision + 1 };
    const read = vi.spyOn(api, "delivery")
      .mockResolvedValueOnce({ supervisor: false, lines: [old] })
      .mockResolvedValueOnce({ supervisor: false, lines: [old] })
      .mockResolvedValueOnce({ supervisor: false, lines: [] })
      .mockResolvedValueOnce({ supervisor: false, lines: [newer] });
    const write = vi.spyOn(api, "changeLine").mockResolvedValueOnce(acknowledged);
    app.mount(host);
    await flush();
    host.querySelector<HTMLButtonElement>("article button")!.click();
    await flush();
    submit();
    await flush();

    for (let attempt = 0; attempt < 2; attempt++) {
      expect(field("saved-readback")).not.toBeNull();
      expect(field<HTMLButtonElement>("confirm-mine").disabled).toBe(true);
      expect(canSave()).toBe(false);
      expect(write).toHaveBeenCalledTimes(1);
      field<HTMLButtonElement>("saved-read-retry").click();
      await flush();
    }
    expect(field("saved-readback")).toBeNull();
    expect(field<HTMLSelectElement>("product").disabled).toBe(false);
    expect(read.mock.calls).toEqual([[scope], [scope], [scope], [scope]]);
    expect(write).toHaveBeenCalledExactlyOnceWith(scope, expect.objectContaining({ action: "edit", id: old.id, revision: 7 }));
  });

  it("accepts Arabic keypad digits for shared receiving and posts a canonical positive whole quantity", async () => {
    vi.spyOn(api, "delivery").mockResolvedValue({ supervisor: false, lines: [] });
    const save = vi.spyOn(api, "changeLine").mockResolvedValue(old);
    app.mount(host);
    await flush();
    change("product", "plain", "change");
    await flush();
    for (const invalid of ["٠", "١٫٥", "١٬٠٠٠", "١٠٠٠٠٠٠"]) {
      const input = host.querySelector<HTMLInputElement>('form input[inputmode="numeric"], form input[type="number"]')!;
      input.value = invalid;
      input.dispatchEvent(new Event("input"));
      await flush();
      expect(canSave()).toBe(false);
      submit();
    }
    expect(save).not.toHaveBeenCalled();
    const count = host.querySelector<HTMLInputElement>('form input[inputmode="numeric"], form input[type="number"]')!;
    count.value = "٢۳";
    count.dispatchEvent(new Event("input"));
    await flush();
    expect(canSave()).toBe(true);
    submit();
    await flush();
    expect(save).toHaveBeenCalledExactlyOnceWith(scope, expect.objectContaining({
      action: "add", request: expect.objectContaining({ product_id: "plain", quantity: "23" }),
    }));
  });

  it("discards serials and batch when a different product or shelf is selected", async () => {
    vi.spyOn(api, "delivery").mockResolvedValue({ supervisor: false, lines: [] });
    const save = vi.spyOn(api, "changeLine").mockResolvedValue(old);
    app.mount(host);
    await flush();
    change("product", "tracked-a", "change");
    await flush();
    change("batch", "WRONG-BATCH");
    change("serials", "WRONG-SERIAL");
    await flush();
    expect(canSave()).toBe(true);
    change("product", "tracked-b", "change");
    await flush();
    expect(field("batch").value).toBe("");
    expect(field("serials").value).toBe("");
    expect(canSave()).toBe(false);
    submit();
    expect(save).not.toHaveBeenCalled();
    change("batch", "BATCH-B");
    change("serials", "SERIAL-B");
    await flush();
    change("shelf", "shelf-b", "change");
    await flush();
    expect(field("batch").value).toBe("");
    expect(field("serials").value).toBe("");
    expect(canSave()).toBe(false);
    change("batch", "BATCH-ON-B");
    change("serials", "SERIAL-ON-B");
    await flush();
    submit();
    await flush();
    expect(save).toHaveBeenCalledExactlyOnceWith(scope, expect.objectContaining({ request: {
      product_id: "tracked-b", location_id: "shelf-b", expected_unit_code: "pcs",
      quantity: "1", batch_number: "BATCH-ON-B", serial_numbers: ["SERIAL-ON-B"],
    } }));
  });

  it("verifies the exact posted line before offering another confirmation", async () => {
    const posted = { ...old, revision: old.revision + 1, result: {
      movement_id: "receipt-entry", operation_ref: old.request.operation_ref, product_id: old.request.product_id,
      warehouse_id: old.request.warehouse_id, location_id: old.request.location_id, quantity: old.request.quantity,
      unit: old.request.expected_unit_code, posted_at: "2026-12-20",
    } };
    const otherRef = "another-operation";
    const wrongOperation = {
      ...posted, request: { ...posted.request, operation_ref: otherRef },
      result: { ...posted.result, operation_ref: otherRef },
    };
    const wrongMovement = { ...posted, result: { ...posted.result, movement_id: "another-movement" } };
    const read = vi.spyOn(api, "delivery")
      .mockResolvedValueOnce({ supervisor: false, lines: [old] })
      .mockResolvedValueOnce({ supervisor: false, lines: [old] })
      .mockResolvedValueOnce({ supervisor: false, lines: [wrongOperation] })
      .mockResolvedValueOnce({ supervisor: false, lines: [wrongMovement] })
      .mockResolvedValueOnce({ supervisor: false, lines: [posted] });
    const write = vi.spyOn(api, "changeLine").mockResolvedValueOnce(posted);
    vi.spyOn(window, "confirm").mockReturnValue(true);
    app.mount(host);
    await flush();
    expect(field("receipt-reference")).toBeNull();
    field<HTMLButtonElement>("confirm-mine").click();
    await flush();
    expect(field("saved-readback")?.textContent).toContain(t("deliveryPostedReadback"));
    expect(field<HTMLButtonElement>("confirm-mine").disabled).toBe(true);
    expect(write).toHaveBeenCalledTimes(1);
    for (let check = 0; check < 2; check++) {
      field<HTMLButtonElement>("saved-read-retry").click();
      await flush();
      expect(field("saved-readback")?.textContent).toContain(t("deliveryPostedReadback"));
      expect(field<HTMLButtonElement>("confirm-mine").disabled).toBe(true);
      expect(field<HTMLButtonElement>("save").disabled).toBe(true);
      expect(field("receipt-reference")).toBeNull();
    }
    field<HTMLButtonElement>("saved-read-retry").click();
    await flush();
    expect(field("saved-readback")).toBeNull();
    expect(field("receipt-reference")?.textContent).toBe(posted.result.movement_id);
    expect(field("receipt-reference")?.dir).toBe("ltr");
    expect(field<HTMLButtonElement>("confirm-mine").disabled).toBe(true);
    expect(read.mock.calls).toEqual([[scope], [scope], [scope], [scope], [scope]]);
    expect(write).toHaveBeenCalledTimes(1);
  });

  it("checks an uncertain stock confirmation without resending it or auto-confirming the remaining line", async () => {
    const next = { ...old, id: "next-line", request: { ...old.request, operation_ref: "next-ref" } };
    const posted = { ...old, revision: old.revision + 1, result: {
      movement_id: "receipt-entry", operation_ref: old.request.operation_ref, product_id: old.request.product_id,
      warehouse_id: old.request.warehouse_id, location_id: old.request.location_id, quantity: old.request.quantity,
      unit: old.request.expected_unit_code, posted_at: "2026-12-20",
    } };
    const read = vi.spyOn(api, "delivery")
      .mockResolvedValueOnce({ supervisor: false, lines: [old, next] })
      .mockResolvedValueOnce({ supervisor: false, lines: [old, next] })
      .mockResolvedValueOnce({ supervisor: false, lines: [old, next] })
      .mockResolvedValueOnce({ supervisor: false, lines: [posted, next] });
    const write = vi.spyOn(api, "changeLine").mockRejectedValueOnce(new ApiError("network", 0, "Reply lost"));
    vi.spyOn(window, "confirm").mockReturnValue(true);
    app.mount(host);
    await flush();
    const confirm = field<HTMLButtonElement>("confirm-mine");
    confirm.click();
    await flush();
    expect(field("saved-readback")?.textContent).toContain(t("deliveryUncertainReadback"));
    expect(field("saved-readback")?.textContent).not.toContain(t("deliveryPostedReadback"));
    expect(confirm.disabled).toBe(true);
    expect(canSave()).toBe(false);
    expect(field("receipt-reference")).toBeNull();
    expect(field("uncertain-reference")?.textContent).toBe(old.request.operation_ref);
    expect(field("uncertain-reference")?.dir).toBe("ltr");
    expect(write).toHaveBeenCalledExactlyOnceWith(scope, {
      action: "confirm", id: old.id, revision: old.revision, expected_actor: caller,
    });
    field<HTMLButtonElement>("saved-read-retry").click();
    await flush();
    expect(field("saved-readback")?.textContent).toContain(t("deliveryUncertainReadback"));
    expect(confirm.disabled).toBe(true);
    expect(write).toHaveBeenCalledTimes(1);
    field<HTMLButtonElement>("saved-read-retry").click();
    await flush();
    expect(field("saved-readback")).toBeNull();
    expect(field("receipt-reference")?.textContent).toBe(posted.result.movement_id);
    expect(field("uncertain-reference")).toBeNull();
    expect(confirm.disabled).toBe(false);
    expect(confirm.textContent).toContain("(1)");
    expect(read.mock.calls).toEqual([[scope], [scope], [scope], [scope]]);
    expect(write).toHaveBeenCalledTimes(1);
  });

  it("requires both the acknowledged and the uncertain receipts before proceeding with a partial batch", async () => {
    const known = { ...old, id: "known-line", request: { ...old.request, operation_ref: "known-ref" } };
    const next = { ...old, id: "next-line", request: { ...old.request, operation_ref: "next-ref" } };
    const withReceipt = (line: DeliveryLine, movement_id: string): DeliveryLine => ({
      ...line, revision: line.revision + 1, result: {
        movement_id, operation_ref: line.request.operation_ref, product_id: line.request.product_id,
        warehouse_id: line.request.warehouse_id, location_id: line.request.location_id, quantity: line.request.quantity,
        unit: line.request.expected_unit_code, posted_at: "2026-12-20",
      },
    });
    const knownPosted = withReceipt(known, "acknowledged-stock-entry");
    const uncertainPosted = withReceipt(old, "checked-stock-entry");
    vi.spyOn(api, "delivery")
      .mockResolvedValueOnce({ supervisor: false, lines: [known, old, next] })
      .mockResolvedValueOnce({ supervisor: false, lines: [knownPosted, old, next] })
      .mockResolvedValueOnce({ supervisor: false, lines: [known, uncertainPosted, next] })
      .mockResolvedValueOnce({ supervisor: false, lines: [knownPosted, uncertainPosted, next] });
    const write = vi.spyOn(api, "changeLine").mockResolvedValueOnce(knownPosted)
      .mockRejectedValueOnce(new ApiError("server", 502, "Reply could not be read"));
    vi.spyOn(window, "confirm").mockReturnValue(true);
    app.mount(host);
    await flush();
    field<HTMLButtonElement>("confirm-mine").click();
    await flush();
    expect(field("saved-readback").textContent).toContain(t("deliveryUncertainReadback"));
    field<HTMLButtonElement>("saved-read-retry").click();
    await flush();
    expect(field("saved-readback").textContent).toContain(t("deliveryUncertainReadback"));
    expect(field<HTMLButtonElement>("confirm-mine").disabled).toBe(true);
    field<HTMLButtonElement>("saved-read-retry").click();
    await flush();
    expect(field("saved-readback")).toBeNull();
    expect(field<HTMLButtonElement>("confirm-mine").textContent).toContain("(1)");
    expect(write.mock.calls.map(([, command]) => command.id)).toEqual([known.id, old.id]);
  });

  it("does not send other lines after the delivery panel closes during confirmation", async () => {
    vi.spyOn(api, "delivery").mockResolvedValue({
      supervisor: false, lines: [old, { ...old, id: "next-line" }],
    });
    vi.spyOn(window, "confirm").mockReturnValue(true);
    let release!: (line: DeliveryLine) => void;
    const save = vi.spyOn(api, "changeLine").mockImplementationOnce(() =>
      new Promise(resolve => { release = resolve; }));
    app.mount(host);
    await flush();
    const confirm = field<HTMLButtonElement>("confirm-mine");
    expect(confirm.disabled).toBe(false);
    confirm.click();
    expect(save).toHaveBeenCalledExactlyOnceWith(scope, {
      action: "confirm", id: old.id, revision: old.revision, expected_actor: caller,
    });
    const details = host.querySelector<HTMLDetailsElement>("details.delivery")!;
    details.open = false;
    details.dispatchEvent(new Event("toggle"));
    await flush();
    expect(field("confirm-mine")).toBeNull();
    const openButton = details.querySelector<HTMLButtonElement>("button")!;
    expect(openButton.disabled).toBe(true);
    release(old);
    await flush();
    expect(save).toHaveBeenCalledOnce();
    expect(openButton.disabled).toBe(false);
  });

  it("restores the selected row for editing and rejects duplicate or excess serials", async () => {
    vi.spyOn(api, "delivery").mockResolvedValue({ supervisor: false, lines: [old] });
    const save = vi.spyOn(api, "changeLine").mockResolvedValue(old);
    app.mount(host);
    await flush();
    host.querySelector<HTMLButtonElement>("article button")!.click();
    await flush();
    expect(field("shelf").value).toBe("shelf-b");
    expect(field("batch").value).toBe("OLD-BATCH");
    expect(field("serials").value).toBe("OLD-1\nOLD-2");
    change("serials", "FIRST\nfirst");
    await flush();
    expect(canSave()).toBe(false);
    change("serials", "FIRST\nSECOND\nTHIRD");
    await flush();
    expect(canSave()).toBe(false);
    submit();
    expect(save).not.toHaveBeenCalled();
    change("serials", "FIRST\nSECOND");
    await flush();
    expect(canSave()).toBe(true);
    submit();
    await flush();
    expect(save).toHaveBeenCalledExactlyOnceWith(scope, expect.objectContaining({
      id: "line", revision: 7, action: "edit",
      request: expect.objectContaining({ serial_numbers: ["FIRST", "SECOND"], batch_number: "OLD-BATCH" }),
    }));
  });
});
