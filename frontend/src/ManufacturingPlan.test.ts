import { createApp, nextTick, type App } from "vue";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, type ManufacturingOverview } from "./api";
import Planning from "./ManufacturingPlan.vue";
import { t } from "./i18n";

const work = { work_order: "WO-FIXTURE", sku: "FIXTURE", status: "Not Started", quantity: "1",
  produced_quantity: "0", planned_start: "2027-01-16 10:00:00", planned_end: null,
  planned_material: "20", actual_material: null, planned_labor: "10", actual_labor: "0",
  additional_cost: "0", operations: [] };
const report: ManufacturingOverview = { currency: "EUR", work_orders: [work], capacity: [] };
let app: App;
let host: HTMLDivElement;
const field = <T extends HTMLElement = HTMLElement>(id: string) => host.querySelector<T>(`[data-test="planning-${id}"]`)!;
const flush = async () => { for (let i = 0; i < 8; i++) await Promise.resolve(); await nextTick(); };
const set = (id: string, value: string, event = "input") => {
  const input = field<HTMLInputElement>(id);
  input.value = value;
  input.dispatchEvent(new Event(event));
};

describe("manufacturing planning", () => {
  beforeEach(() => {
    host = document.createElement("div");
    document.body.append(host);
    app = createApp(Planning, { companyId: "company", userLogin: "fixture", businessDate: "2027-01-15", input: "", button: "" });
  });
  afterEach(() => { app.unmount(); host.remove(); sessionStorage.clear(); vi.restoreAllMocks(); });

  it("indicates overloaded and zero-capacity workstation days without changing any work orders", async () => {
    const capacity = [
      ["Normal bench", "30", "480"],
      ["Full bench", "480", "480"],
      ["Overloaded bench", "481", "480"],
      ["No-capacity bench", "30", "0"],
      ["Unused bench", "0", "0"],
    ].map(([workstation, scheduled_minutes, capacity_minutes]) => ({
      workstation, date: "2027-01-15", scheduled_minutes, capacity_minutes,
    }));
    const overview = vi.spyOn(api, "manufacturingOverview").mockResolvedValue({ ...report, capacity });
    const release = vi.spyOn(api, "scheduleBuild");
    app.mount(host);
    field("period-end").closest("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();
    const rows = [...host.querySelectorAll('[data-test="planning-capacity-row"]')];
    expect(rows.map(row => row.querySelector('[data-test="planning-capacity-warning"]')?.textContent)).toEqual([
      undefined, undefined, t("manufacturingOverDailyCapacity"), t("manufacturingNoDailyCapacity"), undefined,
    ]);
    expect(rows[2].textContent).toContain("Overloaded bench");
    expect(rows[3].textContent).toContain("No-capacity bench");
    expect(overview).toHaveBeenCalledExactlyOnceWith("company", "2027-01-01", "2027-01-15");
    expect(release).not.toHaveBeenCalled();
  });

  it("filters only the displayed period by order or SKU and leaves the workstation totals unchanged", async () => {
    const other = { ...work, work_order: "WO-SECOND", sku: "PC-DESK" };
    const overview = vi.spyOn(api, "manufacturingOverview").mockResolvedValue({ ...report, work_orders: [work, other],
      capacity: [{ workstation: "Shared bench", date: "2027-01-15", scheduled_minutes: "90", capacity_minutes: "60" }] });
    const release = vi.spyOn(api, "scheduleBuild");
    app.mount(host);
    field("period-end").closest("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();
    expect(host.textContent).toContain(other.work_order);
    const capacity = field("capacity-row").textContent;
    set("work-filter", "  pc-desk ");
    await flush();
    expect(host.textContent).toContain(other.work_order);
    expect(host.textContent).not.toContain(work.work_order);
    set("work-filter", "wo-fix");
    await flush();
    expect(host.textContent).toContain(work.work_order);
    expect(host.textContent).not.toContain(other.work_order);
    set("work-filter", "no matching row");
    await flush();
    expect(field("work-filter-empty")?.textContent).toBe(t("manufacturingWorkNoMatches"));
    expect(field("capacity-row").textContent).toBe(capacity);
    expect(field("applied-period").textContent).toContain("2027-01-01 – 2027-01-15");
    set("work-filter", "");
    await flush();
    expect(field("work-filter-empty")).toBeNull();
    expect(host.textContent).toContain(other.work_order);
    expect(overview).toHaveBeenCalledExactlyOnceWith("company", "2027-01-01", "2027-01-15");
    expect(release).not.toHaveBeenCalled();
  });

  it("clears cached plan data and the release form only when a refresh is refused", async () => {
    const cached = { ...report, capacity: [{ workstation: "Previous station", date: "2027-01-15",
      scheduled_minutes: "90", capacity_minutes: "60" }] };
    const overview = vi.spyOn(api, "manufacturingOverview").mockResolvedValueOnce(cached)
      .mockRejectedValueOnce(new ApiError("server", 503, "Temporary failure"))
      .mockRejectedValueOnce(new ApiError("permission_denied", 403, "Access revoked"))
      .mockResolvedValueOnce({ ...report, work_orders: [{ ...work, work_order: "WO-CURRENT" }] });
    vi.spyOn(api, "manufacturingBoms").mockResolvedValue({ boms: [{ name: "BOM-FIXTURE", item_name: "Synthetic assembly" }] });
    const release = vi.spyOn(api, "scheduleBuild");
    app.mount(host);
    const submit = () => field("period-end").closest("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    submit();
    await flush();
    field("schedule-open").click();
    await flush();
    set("bom", "BOM-FIXTURE", "change");
    submit();
    await flush();
    expect(host.textContent).toContain(work.work_order);
    expect(host.textContent).toContain("Previous station");
    expect(field<HTMLSelectElement>("bom").value).toBe("BOM-FIXTURE");
    submit();
    await flush();
    expect(host.textContent).not.toContain(work.work_order);
    expect(host.textContent).not.toContain("Previous station");
    expect(field("applied-period")).toBeNull();
    expect(field("bom")).toBeNull();
    expect(field<HTMLButtonElement>("schedule-open").disabled).toBe(true);
    expect(host.querySelector('[role="alert"]')?.textContent).toBe(t("errors.permission_denied"));
    submit();
    await flush();
    expect(host.textContent).toContain("WO-CURRENT");
    expect(field<HTMLButtonElement>("schedule-open").disabled).toBe(false);
    expect(overview).toHaveBeenCalledTimes(4);
    expect(release).not.toHaveBeenCalled();
  });

  it.each([
    { company_id: "different-company" },
    { period_start: "2027-01-15" },
    { period_end: "2027-01-17" },
  ])("holds an acknowledged work order when its planning reply has the wrong scope (%j)", async mismatch => {
    const key = "smartstock:pending-build:company:fixture";
    const saved = JSON.stringify({
      request: { company_id: "company", bom: "BOM-FIXTURE", planned_start: "2027-01-16T10:00",
        quantity: 1, operation_reference: "fixture-operation" },
      label: "Synthetic assembly",
      released: { start: "2027-01-16", end: "2027-01-16", work: work.work_order },
    });
    const verified = { ...report, company_id: "company", period_start: "2027-01-16", period_end: "2027-01-16" };
    const response = (message: unknown) => ({ ok: true, status: 200, json: async () => ({ message }) });
    const read = vi.fn().mockResolvedValueOnce(response({ ...verified, ...mismatch })).mockResolvedValueOnce(response(verified));
    vi.stubGlobal("fetch", read);
    sessionStorage.setItem(key, saved);
    try {
      app.mount(host);
      await flush();
      field("reload-released").click();
      await flush();
      expect(field("release-readback")).not.toBeNull();
      expect(field("applied-period")).toBeNull();
      expect(sessionStorage.getItem(key)).toBe(saved);
      expect(field<HTMLButtonElement>("schedule-open").disabled).toBe(true);
      field("reload-released").click();
      await flush();
      expect(field("release-readback")).toBeNull();
      expect(field("applied-period").textContent).toContain("2027-01-16 – 2027-01-16");
      expect(sessionStorage.getItem(key)).toBeNull();
      expect(read).toHaveBeenCalledTimes(2);
      for (const [url, options] of read.mock.calls) {
        expect(url).toBe("/api/method/smartstock.api.v1.manufacturing_overview?company_id=company&period_start=2027-01-16&period_end=2027-01-16");
        expect(options).toMatchObject({ method: "GET", cache: "no-store", body: undefined });
      }
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("keeps acknowledged recovery read-only while planning access is refused", async () => {
    const key = "smartstock:pending-build:company:fixture";
    const saved = JSON.stringify({
      request: { company_id: "company", bom: "BOM-FIXTURE", planned_start: "2027-01-16T10:00",
        quantity: 1, operation_reference: "fixture-operation" },
      label: "Synthetic assembly",
      released: { start: "2027-01-16", end: "2027-01-16", work: work.work_order },
    });
    sessionStorage.setItem(key, saved);
    const overview = vi.spyOn(api, "manufacturingOverview")
      .mockRejectedValueOnce(new ApiError("authentication_required", 401, "Access refused"))
      .mockResolvedValueOnce(report);
    const release = vi.spyOn(api, "scheduleBuild");
    app.mount(host);
    await flush();
    expect(field("release-readback").textContent).toContain(work.work_order);
    field("reload-released").click();
    await flush();
    expect(host.textContent).not.toContain(work.work_order);
    expect(field("reload-released")).not.toBeNull();
    expect(sessionStorage.getItem(key)).toBe(saved);
    expect(field<HTMLButtonElement>("schedule-open").disabled).toBe(true);
    field("reload-released").click();
    await flush();
    expect(host.textContent).toContain(work.work_order);
    expect(field("reload-released")).toBeNull();
    expect(sessionStorage.getItem(key)).toBeNull();
    expect(overview.mock.calls).toEqual([["company", "2027-01-16", "2027-01-16"], ["company", "2027-01-16", "2027-01-16"]]);
    expect(release).not.toHaveBeenCalled();
  });

  it("keeps the acknowledgement, requires the exact work order, and retries only the correct date read", async () => {
    vi.spyOn(api, "manufacturingBoms").mockResolvedValue({ boms: [{ name: "BOM-FIXTURE", item_name: "Synthetic assembly" }] });
    const release = vi.spyOn(api, "scheduleBuild").mockResolvedValue({ work_order: work.work_order, status: "released", shortages: [] });
    const read = vi.spyOn(api, "manufacturingOverview")
      .mockRejectedValueOnce(new ApiError("server", 503, "Temporary fixture read failure"))
      .mockResolvedValueOnce({ ...report, work_orders: [{ ...work, work_order: "OTHER-WORK" }] })
      .mockResolvedValueOnce(report);
    app.mount(host);
    field("schedule-open").click();
    await flush();
    set("bom", "BOM-FIXTURE", "change");
    set("time", "2027-01-16T10:00");
    const submit = () => field("time").closest("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    for (const invalid of ["١٫٥", "٠", "١٠٠٠٠", "١٬٠٠٠"]) {
      set("quantity", invalid);
      await flush();
      expect(field<HTMLButtonElement>("release").disabled).toBe(true);
      submit();
      expect(release).not.toHaveBeenCalled();
      expect(sessionStorage.length).toBe(0);
    }
    set("quantity", "۱");
    await flush();
    expect(field<HTMLButtonElement>("release").disabled).toBe(false);
    submit();
    await flush();
    expect(release).toHaveBeenCalledWith(expect.objectContaining({ quantity: 1 }));
    expect(host.textContent).toContain(work.work_order);
    expect(field("pending")).toBeNull();
    expect(field<HTMLButtonElement>("schedule-open").disabled).toBe(true);
    field("reload-released").click();
    await flush();
    expect(field("release-readback")).not.toBeNull();
    expect(host.textContent).not.toContain("OTHER-WORK");
    field("reload-released").click();
    await flush();
    expect(field("release-readback")).toBeNull();
    expect(field<HTMLButtonElement>("schedule-open").disabled).toBe(false);
    expect(host.querySelector("table")).not.toBeNull();
    expect(field("applied-period").textContent).toContain("2027-01-16 – 2027-01-16");
    expect(read.mock.calls).toEqual(Array.from({ length: 3 }, () => ["company", "2027-01-16", "2027-01-16"]));
    expect(release).toHaveBeenCalledOnce();
  });

  it.each(["different reference", "different company", "wrong shortage"])(
    "keeps the exact pending build after an acknowledgement with %s", async mismatch => {
      const key = "smartstock:pending-build:company:fixture";
      vi.spyOn(api, "manufacturingBoms").mockResolvedValue({ boms: [{ name: "BOM-FIXTURE", item_name: "Synthetic assembly" }] });
      vi.spyOn(api, "manufacturingOverview").mockResolvedValue(report);
      const requests: Record<string, unknown>[] = [];
      const send = vi.fn().mockImplementation(async (_url: string, options: RequestInit) => {
        const request = JSON.parse(String(options.body));
        requests.push(request);
        const exact = { ...request, work_order: work.work_order, status: "released", shortages: [] };
        const bad = requests.length === 1 ? (mismatch === "different company" ? { company_id: "another-company" } :
          { operation_reference: "different-reference", ...(mismatch === "wrong shortage" ? { status: "awaiting_stock", work_order: null } : {}) }) : {};
        return { ok: true, status: 200, json: async () => ({ message: { ...exact, ...bad } }) };
      });
      vi.stubGlobal("fetch", send);
      try {
        app.mount(host);
        field("schedule-open").click();
        await flush();
        set("bom", "BOM-FIXTURE", "change");
        set("time", "2027-01-16T10:00");
        field("time").closest("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
        await flush();
        expect(field("pending")).not.toBeNull();
        expect(field("release-readback")).toBeNull();
        expect(JSON.parse(sessionStorage.getItem(key)!).request).toEqual(requests[0]);
        expect(field<HTMLButtonElement>("schedule-open").disabled).toBe(true);
        field("retry").click();
        await flush();
        expect(requests).toHaveLength(2);
        expect(requests[1]).toEqual(requests[0]);
        expect(field("pending")).toBeNull();
        expect(sessionStorage.getItem(key)).toBeNull();
        expect(field("applied-period")).not.toBeNull();
      } finally {
        vi.unstubAllGlobals();
      }
    },
  );

  it("restores an acknowledged work order after reload and retries only its saved readback", async () => {
    vi.spyOn(api, "manufacturingBoms").mockResolvedValue({ boms: [{ name: "BOM-FIXTURE", item_name: "Synthetic assembly" }] });
    const release = vi.spyOn(api, "scheduleBuild").mockResolvedValue({ work_order: work.work_order, status: "released", shortages: [] });
    const read = vi.spyOn(api, "manufacturingOverview")
      .mockRejectedValueOnce(new ApiError("server", 503, "Readback not available"))
      .mockResolvedValueOnce(report);
    app.mount(host);
    field("schedule-open").click();
    await flush();
    set("bom", "BOM-FIXTURE", "change");
    set("time", "2027-01-16T10:00");
    field("time").closest("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();
    expect(field("release-readback")).not.toBeNull();
    expect(host.textContent).toContain(work.work_order);
    expect(release).toHaveBeenCalledTimes(1);
    expect(sessionStorage.length).toBe(1);
    app.unmount();
    app = createApp(Planning, { companyId: "company", userLogin: "fixture", businessDate: "2027-01-15", input: "", button: "" });
    app.mount(host);
    await flush();
    expect(field("release-readback").textContent).toContain(work.work_order);
    expect(field("pending")).toBeNull();
    expect(field<HTMLButtonElement>("schedule-open").disabled).toBe(true);
    expect(read).toHaveBeenCalledTimes(1);
    field("reload-released").click();
    await flush();
    expect(field("release-readback")).toBeNull();
    expect(field("applied-period").textContent).toContain("2027-01-16 – 2027-01-16");
    expect(read.mock.calls).toEqual([["company", "2027-01-16", "2027-01-16"], ["company", "2027-01-16", "2027-01-16"]]);
    expect(release).toHaveBeenCalledTimes(1);
    expect(sessionStorage.length).toBe(0);
  });

  it("keeps the original release reference if saving the acknowledgement is blocked", async () => {
    vi.spyOn(api, "manufacturingBoms").mockResolvedValue({ boms: [{ name: "BOM-FIXTURE", item_name: "Synthetic assembly" }] });
    const release = vi.spyOn(api, "scheduleBuild")
      .mockResolvedValue({ work_order: work.work_order, status: "released", shortages: [] });
    const read = vi.spyOn(api, "manufacturingOverview")
      .mockRejectedValueOnce(new ApiError("server", 503, "Readback not available"))
      .mockResolvedValueOnce(report);
    const key = "smartstock:pending-build:company:fixture";
    const save = Storage.prototype.setItem;
    const storage = vi.spyOn(Storage.prototype, "setItem").mockImplementation(function (this: Storage, name, value) {
      if (name === key && JSON.parse(value)?.released) throw new DOMException("Storage blocked", "QuotaExceededError");
      return save.call(this, name, value);
    });
    app.mount(host);
    field("schedule-open").click();
    await flush();
    set("bom", "BOM-FIXTURE", "change");
    set("time", "2027-01-16T10:00");
    field("time").closest("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();
    const original = release.mock.calls[0][0];
    expect(JSON.parse(sessionStorage.getItem(key)!)).toEqual({ request: original, label: "Synthetic assembly" });
    expect(host.textContent).toContain(work.work_order);
    expect(field("release-readback")).not.toBeNull();

    storage.mockRestore();
    app.unmount();
    app = createApp(Planning, { companyId: "company", userLogin: "fixture", businessDate: "2027-01-15", input: "", button: "" });
    app.mount(host);
    await flush();
    expect(field("pending")).not.toBeNull();
    expect(field<HTMLButtonElement>("schedule-open").disabled).toBe(true);
    expect(release).toHaveBeenCalledExactlyOnceWith(original);
    expect(read).toHaveBeenCalledTimes(1);
    field("retry").click();
    await flush();
    expect(release.mock.calls).toEqual([[original], [original]]);
    expect(read.mock.calls).toEqual([["company", "2027-01-16", "2027-01-16"], ["company", "2027-01-16", "2027-01-16"]]);
    expect(field("applied-period").textContent).toContain("2027-01-16 – 2027-01-16");
    expect(sessionStorage.getItem(key)).toBeNull();
  });

  it.each(["response", "failure"] as const)("ignores an old BOM search %s without resetting the next query", async outcome => {
    const prior = { name: "BOM-OLD", item_name: "Old assembly" };
    const next = { name: "BOM-NEXT", item_name: "Current assembly" };
    type BomResult = Awaited<ReturnType<typeof api.manufacturingBoms>>;
    let resolve!: (data: BomResult) => void;
    let reject!: (reason: ApiError) => void;
    const previousSearch = new Promise<BomResult>((ok, fail) => { resolve = ok; reject = fail; });
    const find = vi.spyOn(api, "manufacturingBoms").mockReturnValueOnce(previousSearch).mockResolvedValue({ boms: [next] });
    const release = vi.spyOn(api, "scheduleBuild");
    app.mount(host);
    field("schedule-open").click();
    expect(find).toHaveBeenCalledExactlyOnceWith("company", "");
    await flush();
    set("bom-query", "assembly next");
    if (outcome === "response") resolve({ boms: [prior] });
    else reject(new ApiError("network", 0, "Outdated search"));
    await flush();
    expect(field<HTMLInputElement>("bom-query").value).toBe("assembly next");
    expect(field("bom").textContent).not.toContain(prior.name);
    expect(host.querySelector("[role=alert]")).toBeNull();
    field("bom-query").closest("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();
    expect(find).toHaveBeenLastCalledWith("company", "assembly next");
    expect(field("bom").textContent).toContain(next.name);
    expect(field("bom").textContent).not.toContain(prior.name);
    expect(release).not.toHaveBeenCalled();
  });

  it("clears a previously selected BOM if access is lost, despite edits made during the read", async () => {
    const item = { name: "BOM-FIXTURE", item_name: "Synthetic assembly" };
    let deny!: (reason: ApiError) => void;
    const pending = new Promise<Awaited<ReturnType<typeof api.manufacturingBoms>>>((_, reject) => { deny = reject; });
    const search = vi.spyOn(api, "manufacturingBoms").mockResolvedValueOnce({ boms: [item] })
      .mockReturnValueOnce(pending).mockResolvedValueOnce({ boms: [item] });
    const release = vi.spyOn(api, "scheduleBuild");
    app.mount(host);
    field("schedule-open").click();
    await flush();
    set("bom", item.name, "change");
    set("time", "2027-01-16T10:00");
    await flush();
    expect(field<HTMLButtonElement>("release").disabled).toBe(false);
    set("bom-query", "old search");
    field("bom-query").closest("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    set("bom-query", "new search");
    deny(new ApiError("permission_denied", 403, "No longer authorized"));
    await flush();
    expect(host.querySelector("[role=alert]")).not.toBeNull();
    expect(field("bom").textContent).not.toContain(item.name);
    expect(field<HTMLSelectElement>("bom").value).toBe("");
    expect(field<HTMLButtonElement>("release").disabled).toBe(true);
    field("time").closest("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    expect(release).not.toHaveBeenCalled();
    field("bom-query").closest("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();
    expect(search).toHaveBeenLastCalledWith("company", "new search");
    expect(field("bom").textContent).toContain(item.name);
    expect(field<HTMLButtonElement>("release").disabled).toBe(true);
  });

  it("labels the last verified period when reading a new range fails or the date fields change", async () => {
    let resolve!: (value: ManufacturingOverview) => void;
    const later = new Promise<ManufacturingOverview>(done => { resolve = done; });
    const read = vi.spyOn(api, "manufacturingOverview").mockResolvedValueOnce(report)
      .mockRejectedValueOnce(new ApiError("server", 503, "Planning read temporarily unavailable"))
      .mockReturnValueOnce(later);
    const release = vi.spyOn(api, "scheduleBuild");
    app.mount(host);
    const apply = () => field("period-start").closest("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    expect(field("applied-period")).toBeNull();

    apply();
    await flush();
    expect(field("applied-period").textContent).toContain("2027-01-01 – 2027-01-15");
    expect(host.textContent).toContain(work.work_order);

    set("period-start", "2027-02-01");
    set("period-end", "2027-02-07");
    apply();
    await flush();
    expect(host.querySelector('[role="alert"]')).not.toBeNull();
    expect(field("applied-period").textContent).toContain("2027-01-01 – 2027-01-15");
    expect(host.textContent).toContain(work.work_order);

    apply();
    set("period-end", "2027-02-10");
    resolve({ ...report, work_orders: [] });
    await flush();
    expect(field("applied-period").textContent).toContain("2027-02-01 – 2027-02-07");
    expect(field<HTMLInputElement>("period-end").value).toBe("2027-02-10");
    expect(host.textContent).not.toContain(work.work_order);
    expect(read.mock.calls).toEqual([
      ["company", "2027-01-01", "2027-01-15"],
      ["company", "2027-02-01", "2027-02-07"],
      ["company", "2027-02-01", "2027-02-07"],
    ]);
    expect(release).not.toHaveBeenCalled();
  });
});
