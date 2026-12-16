import { createApp, nextTick, type App } from "vue";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, type DatevBatch } from "./api";
import Finance from "./Finance.vue";

vi.mock("./useDraft", () => ({ useDraft: () => null }));

const prepared: DatevBatch = { batch_id: "fixture-batch", period_start: "2026-12-01", period_end: "2026-12-31",
  status: "prepared", decision_reference: null, row_count: 1, file_sha256: "fixture" };
const accepted: DatevBatch = { ...prepared, status: "accepted", decision_reference: "FIXTURE-IMPORT" };
const unavailable = () => new ApiError("server", 503, "Fixture result unavailable");
let app: App;
let host: HTMLDivElement;
const field = <T extends HTMLElement = HTMLElement>(id: string) => host.querySelector<T>(`[data-test="datev-${id}"]`)!;
const flush = async () => { for (let i = 0; i < 8; i++) await Promise.resolve(); await nextTick(); };
function enter(id: string, value: string) {
  const input = field<HTMLInputElement>(id);
  input.value = value;
  input.dispatchEvent(new Event("input"));
}

describe("DATEV readback after an unclear write", () => {
  beforeEach(() => {
    host = document.createElement("div");
    document.body.append(host);
    app = createApp(Finance, { companyId: "company-a" });
  });
  afterEach(() => { app.unmount(); host.remove(); vi.restoreAllMocks(); });

  it("requires the batch list after an unclear creation and does not submit the dates again", async () => {
    const read = vi.spyOn(api, "datevBatches").mockResolvedValueOnce({ batches: [] }).mockRejectedValueOnce(unavailable())
      .mockResolvedValueOnce({ batches: [prepared] });
    const create = vi.spyOn(api, "createDatevBatch").mockRejectedValueOnce(unavailable());
    app.mount(host);
    await flush();
    enter("start", prepared.period_start);
    enter("end", prepared.period_end);
    await flush();
    field("create").click();
    await flush();
    expect(field("outcome-unclear")).not.toBeNull();
    expect(field<HTMLButtonElement>("create").disabled).toBe(true);
    host.querySelector("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    field("reload").click();
    await flush();
    expect(field<HTMLButtonElement>("create").disabled).toBe(true);
    expect(field("batch")).toBeNull();
    field("reload").click();
    await flush();
    expect(read.mock.calls).toEqual([["company-a"], ["company-a"], ["company-a"]]);
    expect(create).toHaveBeenCalledExactlyOnceWith({ company_id: "company-a",
      period_start: prepared.period_start, period_end: prepared.period_end });
    expect(field("outcome-unclear")).toBeNull();
    expect(field("batch")).not.toBeNull();
  });

  it("reads a saved import decision and never sends the acceptance twice", async () => {
    vi.spyOn(api, "datevBatches").mockResolvedValueOnce({ batches: [prepared] })
      .mockResolvedValueOnce({ batches: [accepted] });
    const decide = vi.spyOn(api, "decideDatevBatch").mockRejectedValueOnce(unavailable());
    app.mount(host);
    await flush();
    enter("reference", accepted.decision_reference!);
    await flush();
    field("accept").click();
    await flush();
    expect(field<HTMLButtonElement>("accept").disabled).toBe(true);
    expect(field<HTMLButtonElement>("reject").disabled).toBe(true);
    expect(field<HTMLButtonElement>("download").disabled).toBe(true);
    field("reload").click();
    await flush();
    expect(field("accept")).toBeNull();
    expect(field("batch").textContent).toContain("FIXTURE-IMPORT");
    expect(decide).toHaveBeenCalledExactlyOnceWith({
      company_id: "company-a", batch_id: prepared.batch_id, status: "accepted", reference: "FIXTURE-IMPORT",
    });
  });
});
