import { createApp, nextTick, type App } from "vue";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "./api";
import { locale, t } from "./i18n";
import Reports from "./Reports.vue";

let root: HTMLDivElement;
let app: App | undefined;
const createObjectURL = vi.fn(() => "blob:stock-ageing");
const revokeObjectURL = vi.fn();
const report = { company_id: "company-a", as_of: "2026-12-12", filename: "stock-ageing-2026-12-12.csv", csv: "sku,on_hand\nSAMPLE,3\n", rows: 1 };

async function mount(canSchedule = false) {
  root = document.createElement("div");
  app = createApp(Reports, { companyId: "company-a", canSchedule });
  app.mount(root);
  await flush();
}

async function flush() {
  for (let i = 0; i < 4; i++) await Promise.resolve();
  await nextTick();
}

const download = () => [...root.querySelectorAll("button")].find(
  button => button.textContent?.trim() === t("reportDownloadAgeing"),
)!;

describe("stock ageing report download", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    createObjectURL.mockClear();
    revokeObjectURL.mockClear();
    vi.stubGlobal("URL", class extends URL {
      static createObjectURL = createObjectURL;
      static revokeObjectURL = revokeObjectURL;
    });
    vi.spyOn(api, "operationsSummary").mockResolvedValue({
      company_id: "company-a", business_date: "2026-12-12", period_start: "2026-12-01", period_end: "2026-12-12",
      sales: [], purchases: [], orders_waiting: 0, supplier_orders_waiting: 0,
      stock: { on_hand: "3", reserved: "0", unavailable: "0", value: null, currency: "" },
    });
    vi.spyOn(api, "operationsAudit").mockResolvedValue({ company_id: "company-a", rows: [], total: 0, page: 1, page_size: 20 });
  });

  afterEach(() => {
    app?.unmount();
    app = undefined;
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it("compares the initial period before any manual date changes", async () => {
    await mount();
    const compare = [...root.querySelectorAll("button")].find(
      button => button.textContent?.trim().startsWith(t("compare")),
    )!;
    compare.click();
    await flush();
    expect(api.operationsSummary).toHaveBeenLastCalledWith("company-a", "2026-11-19", "2026-11-30");
    expect(root.querySelector(".comparison")).not.toBeNull();
  });

  it.each([
    { company_id: "not-the-selected-company" },
    { as_of: "2026-12-11" },
    { filename: "wrong.csv" },
  ])("refuses an ageing export outside the selected scope (%j)", async mismatch => {
    const load = vi.spyOn(api, "stockAgeing").mockResolvedValueOnce({ ...report, ...mismatch }).mockResolvedValueOnce(report);
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    await mount();
    download().click();
    await flush();
    expect(createObjectURL).not.toHaveBeenCalled();
    expect(click).not.toHaveBeenCalled();
    download().click();
    await flush();
    expect(load.mock.calls).toEqual([["company-a", "2026-12-12"], ["company-a", "2026-12-12"]]);
    expect(click).toHaveBeenCalledTimes(1);
  });

  it("does not download a late report after leaving the reports view", async () => {
    let resolve!: (file: typeof report) => void;
    const pending = new Promise<typeof report>(done => { resolve = done; });
    const request = vi.spyOn(api, "stockAgeing").mockReturnValue(pending);
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    await mount();
    download().click();
    expect(request.mock.calls[0]?.[0]).toBe("company-a");
    app!.unmount();
    app = undefined;
    resolve(report);
    await flush();
    expect(createObjectURL).not.toHaveBeenCalled();
    expect(click).not.toHaveBeenCalled();
  });

  it.each([
    ["permission_denied", 403], ["authentication_required", 401], ["company_inactive", 409],
  ] as const)("clears the previous summary and comparison after %s", async (code, status) => {
    const operations = vi.mocked(api.operationsSummary);
    const base = { company_id: "company-a", business_date: "2026-12-12", period_start: "2026-12-01", period_end: "2026-12-12",
      sales: [{ currency: "EUR", total: "501" }], purchases: [], orders_waiting: 0, supplier_orders_waiting: 0,
      stock: { on_hand: "3", reserved: "0", unavailable: "0", value: null, currency: "" } };
    operations.mockResolvedValueOnce(base)
      .mockResolvedValueOnce({ ...base, sales: [{ currency: "EUR", total: "702" }] })
      .mockRejectedValueOnce(new ApiError(code, status, "The report is no longer available."));
    vi.spyOn(api, "backlog").mockResolvedValue([]);
    await mount();
    const compare = [...root.querySelectorAll("button")].find(b => b.textContent?.includes(t("priorPeriod")))!;
    compare.click();
    await flush();
    expect(root.textContent).toContain("501 EUR");
    expect(root.textContent).toContain("702");
    root.querySelector('[data-test="reports-summary-period"]')!.dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();
    expect(root.textContent).not.toContain("501 EUR");
    expect(root.textContent).not.toContain("702");
    expect(root.querySelector('[data-test="reports-summary-period"]')).toBeNull();
    expect(root.querySelector('[data-test="reports-summary-access-error"]')?.textContent).toBe(t("errors." + code));
    expect(root.querySelector('[data-test="reports-summary-retry"]')).toBeNull();
    expect(root.querySelector('[data-test="reports-backlog-history"]')).not.toBeNull();
    expect(operations).toHaveBeenCalledTimes(3);
    expect(createObjectURL).not.toHaveBeenCalled();
  });

  it("keeps the last verified period visible during a temporary summary failure", async () => {
    vi.mocked(api.operationsSummary).mockRejectedValueOnce(new ApiError("network", 0, "Temporary"));
    await mount();
    root.querySelector<HTMLButtonElement>('[data-test="reports-summary-retry"]')!.click();
    await flush();
    vi.mocked(api.operationsSummary).mockRejectedValueOnce(new ApiError("server", 503, "Temporary"));
    root.querySelector('[data-test="reports-summary-period"]')!.dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();
    expect(root.textContent).toContain("2026-12-01 – 2026-12-12");
    expect(root.querySelector('[role="alert"]')?.textContent).toBe(t("loadFailed"));
    expect(root.querySelector('[data-test="reports-summary-access-error"]')).toBeNull();
    expect(download()).toBeDefined();
  });

  it.each(["response", "network error"] as const)("does not start or surface an outdated ageing download after a %s", async outcome => {
    vi.spyOn(api, "backlog").mockResolvedValue([]);
    let resolve!: (file: typeof report) => void;
    let reject!: (failure: ApiError) => void;
    const first = new Promise<typeof report>((ok, fail) => { resolve = ok; reject = fail; });
    const request = vi.spyOn(api, "stockAgeing").mockReturnValueOnce(first)
      .mockResolvedValue({ ...report, as_of: "2026-12-10", filename: "stock-ageing-2026-12-10.csv" });
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    await mount();
    download().click();
    expect(request).toHaveBeenCalledExactlyOnceWith("company-a", "2026-12-12");
    const end = root.querySelectorAll<HTMLInputElement>('input[type="date"]')[1];
    end.value = "2026-12-10";
    end.dispatchEvent(new Event("input"));
    await nextTick();
    expect(root.querySelector('[data-test="reports-ageing-date-changed"]')?.textContent).toContain(t("reportAgeingDateChanged"));
    if (outcome === "response") resolve(report);
    else reject(new ApiError("network", 0, "Old request failed"));
    await flush();
    expect(createObjectURL).not.toHaveBeenCalled();
    expect(click).not.toHaveBeenCalled();
    expect(root.querySelector('[role="alert"]')).toBeNull();
    download().click();
    await flush();
    expect(request).toHaveBeenLastCalledWith("company-a", "2026-12-10");
    expect((click.mock.contexts[0] as HTMLAnchorElement).download).toBe("stock-ageing-2026-12-10.csv");
    expect(root.querySelector('[data-test="reports-ageing-date-changed"]')).toBeNull();
  });

  it("uses the site date and month even when the browser still shows December", async () => {
    vi.setSystemTime(new Date("2026-12-31T22:30:00Z"));
    const summary = {
      company_id: "company-a", business_date: "2027-01-01", period_start: "2027-01-01", period_end: "2027-01-01",
      sales: [], purchases: [], orders_waiting: 0, supplier_orders_waiting: 0,
      stock: { on_hand: "3", reserved: "0", unavailable: "0", value: null, currency: "" },
    };
    const load = vi.spyOn(api, "operationsSummary").mockResolvedValue(summary);
    const request = vi.spyOn(api, "stockAgeing").mockResolvedValue({ ...report, as_of: "2027-01-01", filename: "stock-ageing-2027-01-01.csv" });
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    await mount();
    const dates = [...root.querySelectorAll<HTMLInputElement>('input[type="date"]')];
    expect(dates.map(input => input.value)).toEqual(["2027-01-01", "2027-01-01"]);
    expect(load.mock.calls[0]).toEqual(["company-a"]);
    expect(download().disabled).toBe(false);
    download().click();
    await flush();
    expect(request).toHaveBeenCalledWith("company-a", "2027-01-01");
    expect((click.mock.contexts[0] as HTMLAnchorElement).download).toBe("stock-ageing-2027-01-01.csv");
    dates[1].value = "2027-01-02";
    dates[1].dispatchEvent(new Event("input"));
    await nextTick();
    expect(download().disabled).toBe(true);

    // Applying an explicit range can refresh the site day without replacing the chosen dates.
    load.mockResolvedValue({ ...summary, business_date: "2027-01-03" });
    root.querySelector("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();
    expect(load).toHaveBeenLastCalledWith("company-a", "2027-01-01", "2027-01-02");
    expect(dates.map(input => input.value)).toEqual(["2027-01-01", "2027-01-02"]);
    expect(download().disabled).toBe(false);
  });

  it.each([
    { site: "Asia/Jerusalem", initial: "de", next: "ar", expected: "2026-12-20" },
    { site: "Europe/Berlin", initial: "ar", next: "de", expected: "2026-12-19" },
  ] as const)("keeps the $site cutoff independent of the operator language", async ({ site, initial, next, expected }) => {
    const instant = new Date("2026-12-19T22:30:00Z");
    vi.setSystemTime(instant);
    const parts = new Intl.DateTimeFormat("en", {
      timeZone: site, year: "numeric", month: "2-digit", day: "2-digit",
    }).formatToParts(instant);
    const businessDate = ["year", "month", "day"].map(type => parts.find(part => part.type === type)!.value).join("-");
    expect(businessDate).toBe(expected);
    vi.mocked(api.operationsSummary).mockResolvedValue({
      company_id: "company-a", business_date: businessDate, period_start: "2026-12-01", period_end: businessDate,
      sales: [], purchases: [], orders_waiting: 0, supplier_orders_waiting: 0,
      stock: { on_hand: "3", reserved: "0", unavailable: "0", value: null, currency: "" },
    });
    const request = vi.spyOn(api, "stockAgeing").mockResolvedValue(report);
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    const previousLocale = locale.value;
    try {
      locale.value = initial;
      await mount();
      const dates = [...root.querySelectorAll<HTMLInputElement>('input[type="date"]')];
      expect(dates.map(input => input.value)).toEqual(["2026-12-01", expected]);
      download().click();
      await flush();
      expect(request).toHaveBeenLastCalledWith("company-a", expected);

      dates[1].value = "2026-12-18";
      dates[1].dispatchEvent(new Event(initial === "ar" ? "change" : "input"));
      await flush();
      for (const language of [next, "en", initial] as const) {
        locale.value = language;
        await flush();
        expect([...root.querySelectorAll<HTMLInputElement>('input[type="date"]')].map(input => input.value)).toEqual(["2026-12-01", "2026-12-18"]);
        expect(vi.mocked(api.operationsSummary)).toHaveBeenCalledTimes(1);
      }
      download().click();
      await flush();
      expect(request.mock.calls).toEqual([["company-a", expected], ["company-a", "2026-12-18"]]);
    } finally {
      locale.value = previousLocale;
    }
  });

  it("starts manufacturing on the site month and preserves a manually chosen period", async () => {
    vi.setSystemTime(new Date("2026-12-31T22:30:00Z"));
    const summary = {
      company_id: "company-a", business_date: "2027-01-01", period_start: "2027-01-01", period_end: "2027-01-01",
      sales: [], purchases: [], orders_waiting: 0, supplier_orders_waiting: 0,
      stock: { on_hand: "3", reserved: "0", unavailable: "0", value: null, currency: "" },
    };
    const summaryRequest = vi.spyOn(api, "operationsSummary").mockResolvedValue(summary);
    const overview = vi.spyOn(api, "manufacturingOverview").mockResolvedValue({
      currency: "EUR", work_orders: [], capacity: [],
    });
    await mount(true);
    const plan = root.querySelector('[data-test="manufacturing-plan"]')!;
    const from = plan.querySelector<HTMLInputElement>('[data-test="planning-period-start"]')!;
    const to = plan.querySelector<HTMLInputElement>('[data-test="planning-period-end"]')!;
    expect([from.value, to.value]).toEqual(["2027-01-01", "2027-01-01"]);
    await flush();
    to.value = "2027-01-05";
    to.dispatchEvent(new Event("input"));
    summaryRequest.mockResolvedValue({ ...summary, business_date: "2027-01-02" });
    root.querySelector("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();
    expect([from.value, to.value]).toEqual(["2027-01-01", "2027-01-05"]);
    plan.querySelector("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();
    expect(overview).toHaveBeenLastCalledWith("company-a", "2027-01-01", "2027-01-05");
  });

  it("announces only the pending summary while an initial retry leaves audit rows usable", async () => {
    const summary = {
      company_id: "company-a", business_date: "2026-12-12", period_start: "2026-12-01", period_end: "2026-12-12",
      sales: [], purchases: [], orders_waiting: 0, supplier_orders_waiting: 0,
      stock: { on_hand: "3", reserved: "0", unavailable: "0", value: null, currency: "" },
    };
    let resolve!: (result: typeof summary) => void;
    const pending = new Promise<typeof summary>(done => { resolve = done; });
    const summaryRead = vi.mocked(api.operationsSummary).mockRejectedValueOnce(new Error("Offline")).mockReturnValueOnce(pending);
    const auditRead = vi.mocked(api.operationsAudit).mockResolvedValueOnce({
      company_id: "company-a", rows: [{ name: "audit-1", creation: "2026-12-12 10:00:00", action: "Existing audit action", actor: "operator", target_user: "warehouse" }],
      total: 1, page: 1, page_size: 20,
    });
    const backlogRead = vi.spyOn(api, "backlog").mockResolvedValue([]);
    await mount();
    const loading = () => root.querySelector('[data-test="reports-summary-loading"]');
    const retry = root.querySelector<HTMLButtonElement>('[data-test="reports-summary-retry"]')!;
    expect(loading()).toBeNull();
    retry.click();
    await flush();
    expect(loading()?.getAttribute("role")).toBe("status");
    expect(loading()?.textContent).toBe(t("reportLoadingSummary"));
    expect(root.textContent).toContain("Existing audit action");
    expect(auditRead).toHaveBeenCalledTimes(1);
    expect(backlogRead).toHaveBeenCalledTimes(1);
    resolve(summary);
    await flush();
    expect(loading()).toBeNull();
    expect(download().disabled).toBe(false);
    expect(summaryRead.mock.calls).toEqual([["company-a"], ["company-a"]]);
  });

  it.each([
    ["permission_denied", 403], ["authentication_required", 401], ["company_inactive", 409],
  ] as const)("shows a backlog access refusal without advertising another retry (%s)", async (code, status) => {
    const read = vi.spyOn(api, "backlog")
      .mockRejectedValueOnce(new ApiError("server", 503, "Backlog temporarily unavailable"))
      .mockRejectedValueOnce(new ApiError(code, status, "Backlog access refused"));
    await mount();
    const panel = root.querySelector('[data-test="reports-backlog-history"]')!;
    const retry = () => panel.querySelector<HTMLButtonElement>('[data-test="reports-backlog-retry"]');
    retry()!.click();
    await flush();
    expect(panel.querySelector('[role="alert"]')?.textContent).toBe(t("errors." + code));
    expect(retry()).toBeNull();
    expect(panel.querySelector("table")).toBeNull();
    expect(read.mock.calls).toEqual([["company-a"], ["company-a"]]);
    expect(root.querySelector('[data-test="reports-summary-period"]')).not.toBeNull();
    expect(root.querySelector('[data-test="reports-audit"]')).not.toBeNull();
  });

  it("keeps the displayed audit page on failure and retries the requested page without touching other reports", async () => {
    const summaryRead = vi.mocked(api.operationsSummary);
    const backlogRead = vi.spyOn(api, "backlog").mockResolvedValue([]);
    const row = (name: string) => ({
      name, creation: "2026-12-12 10:00:00", action: name, actor: "operator", target_user: "warehouse",
    });
    const first = { company_id: "company-a", rows: [row("Newest audit action")], total: 21, page: 1, page_size: 20 };
    const second = { ...first, rows: [row("Earlier audit action")], page: 2 };
    const auditRead = vi.mocked(api.operationsAudit).mockResolvedValueOnce(first)
      .mockRejectedValueOnce(new Error("Temporary read failure")).mockResolvedValueOnce(second);
    await mount();
    const panel = root.querySelector('[data-test="reports-audit"]')!;
    const pager = () => panel.querySelector('[data-test="reports-audit-page"]');
    const action = (label: string) => [...panel.querySelectorAll("button")].find(button => button.textContent?.trim() === t(label))!;
    expect(pager()?.textContent).toBe(t("ordersPage", { page: 1, pages: 2 }));
    expect(action("reportPrevious").disabled).toBe(true);
    action("reportNext").click();
    await flush();
    expect(panel.textContent).toContain("Newest audit action");
    expect(pager()?.textContent).toBe(t("ordersPage", { page: 1, pages: 2 }));
    action("reportRetryAudit").click();
    await flush();
    expect(panel.textContent).not.toContain("Newest audit action");
    expect(panel.textContent).toContain("Earlier audit action");
    expect(pager()?.textContent).toBe(t("ordersPage", { page: 2, pages: 2 }));
    expect(action("reportNext").disabled).toBe(true);
    expect(auditRead.mock.calls).toEqual([["company-a", 1], ["company-a", 2], ["company-a", 2]]);
    expect(summaryRead).toHaveBeenCalledTimes(1);
    expect(backlogRead).toHaveBeenCalledTimes(1);
  });

  it.each([
    ["permission_denied", 403, "permission_denied"],
    ["authentication_required", 401, "authentication_required"],
    ["company_inactive", 409, "company_inactive"],
    ["unknown", 403, "permission_denied"],
  ] as const)("clears the previous audit page and stops retry on access refusal (%s)", async (code, status, label) => {
    const backlogRead = vi.spyOn(api, "backlog").mockResolvedValue([]);
    const auditRead = vi.mocked(api.operationsAudit).mockResolvedValueOnce({
      company_id: "company-a", rows: [{ name: "audit-1", creation: "2026-12-12 10:00:00", action: "Prior audit event", actor: "operator", target_user: "warehouse" }],
      total: 21, page: 1, page_size: 20,
    }).mockRejectedValueOnce(new ApiError(code, status, "Audit unavailable"));
    await mount();
    const panel = root.querySelector('[data-test="reports-audit"]')!;
    expect(panel.textContent).toContain("Prior audit event");
    const next = [...panel.querySelectorAll("button")].find(button => button.textContent?.trim() === t("reportNext"))!;
    next.click();
    await flush();
    expect(panel.textContent).not.toContain("Prior audit event");
    expect(panel.querySelector('[role="alert"]')?.textContent).toBe(t("errors." + label));
    expect(panel.querySelector("button")).toBeNull();
    expect(panel.querySelector('[data-test="reports-audit-page"]')).toBeNull();
    expect(download().disabled).toBe(false);
    expect(vi.mocked(api.operationsSummary)).toHaveBeenCalledTimes(1);
    expect(backlogRead).toHaveBeenCalledTimes(1);
    expect(auditRead.mock.calls).toEqual([["company-a", 1], ["company-a", 2]]);
  });

  it("downloads the file and releases its URL while the view remains active", async () => {
    vi.spyOn(api, "stockAgeing").mockResolvedValue(report);
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    await mount();
    download().click();
    await flush();
    expect(click).toHaveBeenCalledTimes(1);
    expect((click.mock.contexts[0] as HTMLAnchorElement).download).toBe("stock-ageing-2026-12-12.csv");
    await vi.advanceTimersByTimeAsync(1000);
    expect(revokeObjectURL).toHaveBeenCalledWith("blob:stock-ageing");
  });
});
