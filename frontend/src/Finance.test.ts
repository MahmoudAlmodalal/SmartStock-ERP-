import { createApp, h, nextTick, ref, type App } from "vue";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, type DatevBatch, type ReceivablesRehearsal, toApiError } from "./api";
import Finance from "./Finance.vue";

vi.mock("./useDraft", () => ({ useDraft: () => ({ status: null, canRetryRead: false }) }));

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
    field("create").closest("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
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

  it("opens a specific older batch and never substitutes a different response", async () => {
    const oldId = "10000000-0000-4000-8000-000000000001";
    const older = { ...accepted, batch_id: oldId };
    const read = vi.spyOn(api, "datevBatches").mockResolvedValueOnce({ batches: [prepared] })
      .mockResolvedValueOnce({ batches: [prepared] }).mockResolvedValueOnce({ batches: [older] })
      .mockResolvedValueOnce({ batches: [prepared] });
    const decide = vi.spyOn(api, "decideDatevBatch");
    app.mount(host);
    await flush();
    enter("batch-search", oldId);
    await flush();
    field("batch-find").click();
    await flush();
    expect(field("batch")).toBeNull();
    expect(field("create")).toBeNull();
    field("reload").click();
    await flush();
    expect(field("batch-id").textContent).toBe(oldId);
    expect(field("accept")).toBeNull();
    field("batch-recent").click();
    await flush();
    expect(field("batch-id").textContent).toBe(prepared.batch_id);
    expect(read.mock.calls).toEqual([["company-a"], ["company-a", oldId], ["company-a", oldId], ["company-a"]]);
    expect(decide).not.toHaveBeenCalled();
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

describe("fixture-only Finance receivables panel", () => {
  const company = "company-a", cutoff = "2026-12-05";
  const payload = (customer_id: string, value: string): ReceivablesRehearsal => ({
    company_id: company, customer_id, as_of: cutoff,
    invoices: [{ voucher: "Invoice-" + customer_id, currency: "EUR", due_date: cutoff, billed: value,
      allocated_payments: "0", allocated_credits: "0", outstanding: value }],
    unallocated_receipts: [{ voucher: "fixture-receipt", currency: "EUR", unused: "25" }],
    unallocated_credit_notes: [{ voucher: "fixture-credit", invoice: "Invoice-" + customer_id, currency: "EUR", unused: "110" }],
  });
  let enabled: ReturnType<typeof ref<boolean>>;
  let pick: (name: string) => HTMLElement | null;
  let select: (customer: string) => void;
  beforeEach(() => {
    host = document.createElement("div");
    document.body.append(host);
    enabled = ref(false);
    app = createApp({ render: () => h(Finance, { companyId: company, receivablesRehearsal: enabled.value }) });
    pick = name => host.querySelector(`[data-test="receivables-rehearsal-${name}"]`);
    select = customer => {
      const input = pick("customer") as HTMLSelectElement;
      input.value = customer;
      input.dispatchEvent(new Event("change"));
    };
    vi.spyOn(api, "datevBatches").mockResolvedValue({ batches: [] });
  });
  afterEach(() => { app.unmount(); host.remove(); vi.restoreAllMocks(); });

  it("does not read customers or show the panel without the flag", async () => {
    const list = vi.spyOn(api, "receivablesRehearsalOptions");
    const read = vi.spyOn(api, "receivablesRehearsal");
    app.mount(host);
    await flush();
    expect(host.querySelector('[data-test="finance-rehearsal"]')).toBeNull();
    expect(list).not.toHaveBeenCalled();
    expect(read).not.toHaveBeenCalled();
  });

  it("uses the site day and removes a late previous customer result", async () => {
    enabled.value = true;
    vi.spyOn(api, "receivablesRehearsalOptions").mockResolvedValue({ company_id: company, search: "", business_date: cutoff, has_more: false, customers: [
      { customer_id: "A", display_name: "Fixture A" },
      { customer_id: "B", display_name: "Fixture B" },
    ] });
    let release!: (value: ReceivablesRehearsal) => void;
    const delayed = new Promise<ReceivablesRehearsal>(resolve => { release = resolve; });
    const read = vi.spyOn(api, "receivablesRehearsal").mockReturnValueOnce(delayed)
      .mockResolvedValueOnce(payload("B", "80.00"));
    app.mount(host);
    await flush();
    expect((pick("date") as HTMLInputElement).value).toBe(cutoff);
    select("A");
    await flush();
    pick("read")!.click();
    select("B");
    await flush();
    pick("read")!.click();
    await flush();
    release(payload("A", "123.00"));
    await flush();
    expect(read.mock.calls).toEqual([[company, "A", cutoff], [company, "B", cutoff]]);
    expect(pick("invoice")?.textContent).toContain("Invoice-B");
    expect(pick("invoice")?.querySelectorAll("dt")).toHaveLength(4);
    expect(pick("invoice")?.querySelector("dd")?.textContent).toBe("80.00 EUR");
    expect(pick("result")?.textContent).not.toContain("Invoice-A");
    expect(pick("receipt")?.textContent).toContain("25 EUR");
    expect(pick("credit")?.textContent).toContain("110 EUR");
    enabled.value = false;
    await flush();
    expect(host.querySelector('[data-test="finance-rehearsal"]')).toBeNull();
  });

  it("searches scoped customer labels without reading quote data or changing the cutoff", async () => {
    enabled.value = true;
    const choices = vi.spyOn(api, "receivablesRehearsalOptions").mockResolvedValueOnce({
      company_id: company, search: "", business_date: cutoff, has_more: true,
      customers: [{ customer_id: "A", display_name: "Fixture A" }],
    }).mockResolvedValueOnce({
      company_id: company, search: "Nearby", business_date: cutoff, has_more: false,
      customers: [{ customer_id: "B", display_name: "Nearby Fixture B" }],
    });
    const quotes = vi.spyOn(api, "sales");
    app.mount(host);
    await flush();
    const day = pick("date") as HTMLInputElement;
    day.value = "2026-12-01";
    day.dispatchEvent(new Event("input"));
    const search = pick("search") as HTMLInputElement;
    search.value = "Nearby";
    search.dispatchEvent(new Event("input"));
    await flush();
    pick("search-submit")!.click();
    await flush();
    expect(choices.mock.calls).toEqual([[company, ""], [company, "Nearby"]]);
    expect(quotes).not.toHaveBeenCalled();
    expect(pick("customer")?.textContent).toContain("Nearby Fixture B");
    expect(pick("customer")?.textContent).not.toContain("Fixture A");
    expect(day.value).toBe("2026-12-01");
  });

  it("keeps a matching customer after refining search without keeping the old figures", async () => {
    enabled.value = true;
    const selected = { customer_id: "A", display_name: "Fixture A" };
    const searchResult = (search: string, customers: typeof selected[]) => ({
      company_id: company, search, business_date: cutoff, has_more: false, customers,
    });
    vi.spyOn(api, "receivablesRehearsalOptions")
      .mockResolvedValueOnce(searchResult("", [selected]))
      .mockResolvedValueOnce(searchResult("Fixture A", [selected]))
      .mockResolvedValueOnce(searchResult("Fixture B", [{ customer_id: "B", display_name: "Fixture B" }]));
    const read = vi.spyOn(api, "receivablesRehearsal").mockResolvedValue(payload("A", "80.00"));
    const refine = async (value: string) => {
      const field = pick("search") as HTMLInputElement;
      field.value = value;
      field.dispatchEvent(new Event("input"));
      await flush();
      pick("search-submit")!.click();
      await flush();
    };
    app.mount(host);
    await flush();
    select("A");
    const day = pick("date") as HTMLInputElement;
    day.value = "2026-12-01";
    day.dispatchEvent(new Event("input"));
    read.mockResolvedValue({ ...payload("A", "80.00"), as_of: "2026-12-01" });
    await flush();
    pick("read")!.click();
    await flush();
    expect(pick("result")).not.toBeNull();

    await refine("Fixture A");
    expect((pick("customer") as HTMLSelectElement).value).toBe("A");
    expect(day.value).toBe("2026-12-01");
    expect(pick("result")).toBeNull();
    expect(read).toHaveBeenCalledTimes(1);
    expect((pick("read") as HTMLButtonElement).disabled).toBe(false);
    pick("read")!.click();
    await flush();
    expect(read.mock.calls).toEqual([[company, "A", day.value], [company, "A", day.value]]);
    expect(pick("result")).not.toBeNull();

    await refine("Fixture B");
    expect((pick("customer") as HTMLSelectElement).value).toBe("");
    expect((pick("read") as HTMLButtonElement).disabled).toBe(true);
    expect(pick("result")).toBeNull();
    expect(read).toHaveBeenCalledTimes(2);
  });

  it("preserves the server's review and unavailable responses and clears the preview", async () => {
    enabled.value = true;
    vi.spyOn(api, "receivablesRehearsalOptions").mockResolvedValue({
      company_id: company, search: "", business_date: cutoff, has_more: false,
      customers: [{ customer_id: "A", display_name: "Fixture A" }],
    });
    const review = toApiError(409, { error: { code: "receivables_unverified", message: "Untrusted native receipt" } });
    const closed = toApiError(404, { error: { code: "receivables_rehearsal_unavailable", message: "Fixture closed" } });
    expect(review.code).toBe("receivables_unverified");
    expect(closed.code).toBe("receivables_rehearsal_unavailable");
    vi.spyOn(api, "receivablesRehearsal").mockResolvedValueOnce(payload("A", "80.00"))
      .mockRejectedValueOnce(review).mockRejectedValueOnce(closed);
    app.mount(host);
    await flush();
    select("A");
    await flush();
    pick("read")!.click();
    await flush();
    expect(pick("result")).not.toBeNull();
    pick("read")!.click();
    await flush();
    expect(pick("result")).toBeNull();
    expect(pick("error")?.textContent).toContain("ERPNext");
    expect(pick("error")?.textContent).not.toContain("Untrusted native receipt");
    pick("read")!.click();
    await flush();
    expect(pick("customer")).toBeNull();
    expect(pick("result")).toBeNull();
    expect(host.querySelector('[data-test="finance-rehearsal"] [role="alert"]')).not.toBeNull();
  });

  it("groups invoice ages from the selected site cutoff, including exact bucket boundaries", async () => {
    enabled.value = true;
    vi.spyOn(api, "receivablesRehearsalOptions").mockResolvedValue({
      company_id: company, search: "", business_date: cutoff, has_more: false,
      customers: [{ customer_id: "A", display_name: "Fixture A" }],
    });
    const days = [91, 30, 0, 61, 1, 31, 60, 90, -1];
    const base = payload("A", "80.00");
    const invoices = days.map(day => ({ ...base.invoices[0], voucher: `Invoice-${day}`,
      currency: day === 31 ? "USD" : "EUR",
      due_date: new Date(Date.parse(cutoff + "T00:00:00Z") - day * 86_400_000).toISOString().slice(0, 10) }));
    const older = "2026-12-04";
    const read = vi.spyOn(api, "receivablesRehearsal")
      .mockResolvedValueOnce({ ...base, invoices })
      .mockResolvedValueOnce({ ...base, invoices, as_of: older });
    app.mount(host);
    await flush();
    select("A");
    await flush();
    pick("read")!.click();
    await flush();

    const groups = () => [...host.querySelectorAll<HTMLElement>('[data-test="receivables-rehearsal-band"]')];
    const byGroup = () => groups().map(group => [group.dataset.band,
      [...group.querySelectorAll('[data-test="receivables-rehearsal-invoice"] p > bdi')].map(text => text.textContent)]);
    expect(byGroup()).toEqual([
      ["current", ["Invoice-0", "Invoice--1"]], ["days1to30", ["Invoice-30", "Invoice-1"]],
      ["days31to60", ["Invoice-31", "Invoice-60"]], ["days61to90", ["Invoice-61", "Invoice-90"]],
      ["daysOver90", ["Invoice-91"]],
    ]);
    expect(groups()[2].textContent).toContain("80.00 USD");
    expect(groups()[4].querySelector('[data-test="receivables-rehearsal-days-overdue"]')?.textContent).toContain("91");
    expect(pick("receipt")?.closest('[data-test="receivables-rehearsal-band"]')).toBeNull();
    expect(pick("credit")?.closest('[data-test="receivables-rehearsal-band"]')).toBeNull();

    const date = pick("date") as HTMLInputElement;
    date.value = older;
    date.dispatchEvent(new Event("input"));
    await flush();
    pick("read")!.click();
    await flush();
    expect(read).toHaveBeenLastCalledWith(company, "A", older);
    expect(byGroup().find(([band]) => band === "daysOver90")).toBeUndefined();
    expect(byGroup().find(([band]) => band === "days61to90")?.[1]).toContain("Invoice-91");
  });

  it.each(["amount", "company", "due date"])("does not display a mismatched financial %s as a match", async invalid => {
    enabled.value = true;
    vi.spyOn(api, "receivablesRehearsalOptions").mockResolvedValue({ company_id: company, search: "", business_date: cutoff, has_more: false, customers: [
      { customer_id: "A", display_name: "Fixture A" },
    ] });
    const malformed = invalid === "company" ? { ...payload("A", "81.00"), company_id: "company-b" }
      : invalid === "due date" ? payload("A", "81.00") : payload("A", "not an amount");
    if (invalid === "due date") malformed.invoices[0].due_date = "2026-02-30";
    vi.spyOn(api, "receivablesRehearsal").mockResolvedValue(malformed);
    app.mount(host);
    await flush();
    select("A");
    await flush();
    pick("read")!.click();
    await flush();
    expect(pick("result")).toBeNull();
    expect(host.querySelector('[data-test="finance-rehearsal"] [role="alert"]')).not.toBeNull();
  });
});
