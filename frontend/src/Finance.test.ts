import { createApp, h, nextTick, ref, type App } from "vue";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, type DatevBatch, type ReceivablesRehearsal, type SupplierPayableSnapshot, toApiError } from "./api";
import { locale } from "./i18n";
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
    vi.spyOn(api, "accountingSettings").mockResolvedValue({
      provider: "datev", country: "DE", tax_template: "", templates: [], delimiter: ",", columns: [],
      base_currency: "EUR", sales_currency: "EUR", purchase_currency: "EUR", currencies: ["EUR"],
    });
    host = document.createElement("div");
    document.body.append(host);
    app = createApp(Finance, { companyId: "company-a" });
  });
  afterEach(() => { app.unmount(); host.remove(); vi.restoreAllMocks(); });

  it.each(["server", "unknown"] as const)("requires the batch list after an unclear %s creation without sending dates again", async code => {
    const read = vi.spyOn(api, "accountingBatches").mockResolvedValueOnce({ batches: [] }).mockRejectedValueOnce(unavailable())
      .mockResolvedValueOnce({ batches: [prepared] });
    vi.spyOn(api, "previewAccounting").mockResolvedValue({ invoice_count: 1, credit_count: 0, totals: [],
      base_total: "0", base_currency: "EUR", skipped: [], issues: [] });
    const create = vi.spyOn(api, "exportAccounting").mockRejectedValueOnce(new ApiError(code, 503, "Fixture result unavailable"));
    app.mount(host);
    await flush();
    enter("start", prepared.period_start);
    enter("end", prepared.period_end);
    await flush();
    field("create").click();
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
    expect(create).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ company_id: "company-a",
      period_start: prepared.period_start, period_end: prepared.period_end, provider: "datev" }));
    expect(field("outcome-unclear")).toBeNull();
    expect(field("batch")).not.toBeNull();
  });

  it("opens a specific older batch and never substitutes a different response", async () => {
    const oldId = "10000000-0000-4000-8000-000000000001";
    const older = { ...accepted, batch_id: oldId };
    const read = vi.spyOn(api, "accountingBatches").mockResolvedValueOnce({ batches: [prepared] })
      .mockResolvedValueOnce({ batches: [prepared] }).mockResolvedValueOnce({ batches: [older] })
      .mockResolvedValueOnce({ batches: [prepared] });
    const decide = vi.spyOn(api, "decideAccounting");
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

  it.each(["server", "unknown"] as const)("reads an off-page %s import decision without sending acceptance twice", async code => {
    const read = vi.spyOn(api, "accountingBatches").mockResolvedValueOnce({ batches: [prepared] })
      .mockResolvedValueOnce({ batches: [] }).mockResolvedValueOnce({ batches: [accepted] });
    const decide = vi.spyOn(api, "decideAccounting").mockRejectedValueOnce(new ApiError(code, 503, "Fixture result unavailable"));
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
    expect(field("batch-id").textContent).toBe(prepared.batch_id);
    expect(read.mock.calls).toEqual([["company-a"], ["company-a"], ["company-a", prepared.batch_id]]);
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

  it.each(["snapshot", "review", "unavailable"])("ignores an older %s reply after refining search for the identical scope", async reply => {
    enabled.value = true;
    const baseOptions = {
      company_id: company, business_date: cutoff, has_more: false,
      customers: [{ customer_id: "A", display_name: "Fixture A" }],
    };
    vi.spyOn(api, "receivablesRehearsalOptions")
      .mockResolvedValueOnce({ ...baseOptions, search: "" })
      .mockResolvedValueOnce({ ...baseOptions, search: "Fixture A" });
    let release!: (snapshot: ReceivablesRehearsal) => void;
    let fail!: (reason: ApiError) => void;
    const slow = new Promise<ReceivablesRehearsal>((resolve, reject) => { release = resolve; fail = reject; });
    const read = vi.spyOn(api, "receivablesRehearsal")
      .mockReturnValueOnce(slow)
      .mockResolvedValueOnce(payload("A", "45.00"));
    app.mount(host);
    await flush();
    select("A");
    await flush();
    pick("read")!.click();
    await flush();

    const search = pick("search") as HTMLInputElement;
    search.value = "Fixture A";
    search.dispatchEvent(new Event("input"));
    await flush();
    pick("search-submit")!.click();
    await flush();
    expect((pick("customer") as HTMLSelectElement).value).toBe("A");
    expect((pick("date") as HTMLInputElement).value).toBe(cutoff);
    expect(pick("result")).toBeNull();
    expect(read).toHaveBeenCalledTimes(1);

    pick("read")!.click();
    await flush();
    expect(pick("invoice")?.textContent).toContain("45.00 EUR");
    if (reply === "snapshot") release(payload("A", "80.00"));
    else fail(toApiError(reply === "review" ? 409 : 404, { error: {
      code: reply === "review" ? "receivables_unverified" : "receivables_rehearsal_unavailable",
      message: "Older request must not override the current view",
    } }));
    await flush();
    expect(read.mock.calls).toEqual([[company, "A", cutoff], [company, "A", cutoff]]);
    expect(pick("invoice")?.textContent).toContain("45.00 EUR");
    expect(pick("invoice")?.textContent).not.toContain("80.00 EUR");
    expect(pick("error")).toBeNull();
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

describe("fixture-only supplier payable panel", () => {
  const company = "company-a", cutoff = "2026-12-19";
  const choices = { company_id: company, search: "", business_date: cutoff, has_more: false,
    suppliers: [{ supplier_id: "S1", display_name: "Fixture supplier" }, { supplier_id: "S2", display_name: "Other supplier" }] };
  const amounts = (supplier_id: string, billed = "90", outstanding = "60"): SupplierPayableSnapshot => ({
    company_id: company, supplier_id, as_of: cutoff,
    invoices: [{ voucher: "PINV-" + supplier_id, currency: "EUR", due_date: cutoff, billed,
      allocated_payments: "30", allocated_credits: "0", outstanding }],
    unallocated_advances: [{ voucher: "ADV-" + supplier_id, currency: "EUR", unused: "15" }],
    unallocated_credit_notes: [],
  });

  let host: HTMLDivElement;
  let page: App;
  let enabled: ReturnType<typeof ref<boolean>>;
  const field = <T extends HTMLElement = HTMLElement>(name: string) =>
    host.querySelector<T>(`[data-test="payables-${name}"]`);
  async function select(id: string) {
    const picker = field<HTMLSelectElement>("supplier")!;
    picker.value = id;
    picker.dispatchEvent(new Event("change"));
    await flush();
  }
  beforeEach(() => {
    host = document.createElement("div");
    document.body.append(host);
    enabled = ref(false);
    page = createApp({ render: () => h(Finance, { companyId: company, payablesRehearsal: enabled.value }) });
    vi.spyOn(api, "datevBatches").mockResolvedValue({ batches: [] });
  });
  afterEach(() => { page.unmount(); host.remove(); vi.restoreAllMocks(); });

  it("checks the latest fixture opt-in, uses the site cutoff and keeps the advance separate", async () => {
    const get = vi.spyOn(api, "supplierPayablesChoices").mockResolvedValue(choices);
    const read = vi.spyOn(api, "supplierPayablesSnapshot").mockResolvedValue(amounts("S1"));
    page.mount(host);
    await flush();
    expect(host.querySelector('[data-test="supplier-payables-rehearsal"]')).toBeNull();
    expect(get).not.toHaveBeenCalled();
    enabled.value = true;
    await flush();
    expect(get).toHaveBeenCalledExactlyOnceWith(company, "");
    expect(field<HTMLInputElement>("cutoff")?.value).toBe(cutoff);
    await select("S1");
    expect(read).not.toHaveBeenCalled();
    field("read")!.click();
    await flush();
    expect(read).toHaveBeenCalledExactlyOnceWith(company, "S1", cutoff);
    expect(field("invoice")?.textContent).toContain("60 EUR");
    expect(field("advance")?.textContent).toContain("15 EUR");
    expect(field("invoice")?.textContent).not.toContain("15 EUR");
    enabled.value = false;
    await flush();
    expect(field("result")).toBeNull();
  });

  it.each([
    { timeZone: "Asia/Jerusalem", start: "de", next: "ar", expected: "2026-12-20" },
    { timeZone: "Europe/Berlin", start: "ar", next: "de", expected: "2026-12-19" },
  ] as const)("preserves the $timeZone supplier cutoff across languages", async ({ timeZone, start, next, expected }) => {
    const instant = new Date("2026-12-19T22:30:00Z");
    const parts = new Intl.DateTimeFormat("en", { timeZone, year: "numeric", month: "2-digit", day: "2-digit" })
      .formatToParts(instant);
    const date = ["year", "month", "day"].map(type => parts.find(part => part.type === type)!.value).join("-");
    expect(date).toBe(expected);
    const names = vi.spyOn(api, "supplierPayablesChoices").mockResolvedValue({ ...choices, business_date: date });
    const request = vi.spyOn(api, "supplierPayablesSnapshot")
      .mockImplementation(async (_company, supplier, as_of) => ({ ...amounts(supplier), as_of }));
    const previousLocale = locale.value;
    try {
      locale.value = start;
      enabled.value = true;
      page.mount(host);
      await flush();
      const fieldDate = field<HTMLInputElement>("cutoff")!;
      expect(fieldDate.value).toBe(expected);
      expect(fieldDate.max).toBe(expected);
      await select("S1");
      field("read")!.click();
      await flush();
      expect(request).toHaveBeenCalledExactlyOnceWith(company, "S1", expected);
      expect(field("result")?.textContent).toContain(expected);

      locale.value = next;
      await flush();
      expect(fieldDate.value).toBe(expected);
      expect(fieldDate.max).toBe(expected);
      expect(field("result")?.textContent).toContain(expected);
      expect(request).toHaveBeenCalledTimes(1);

      fieldDate.value = "2026-12-18";
      fieldDate.dispatchEvent(new Event("input"));
      await flush();
      locale.value = "en";
      await flush();
      expect(fieldDate.value).toBe("2026-12-18");
      expect(fieldDate.max).toBe(expected);
      expect(field("result")).toBeNull();
      expect(request).toHaveBeenCalledTimes(1);
      field("read")!.click();
      await flush();
      expect(request.mock.calls).toEqual([[company, "S1", expected], [company, "S1", "2026-12-18"]]);
      expect(names).toHaveBeenCalledExactlyOnceWith(company, "");
      expect(field("result")?.textContent).toContain("2026-12-18");
    } finally {
      locale.value = previousLocale;
    }
  });

  it("shows an unused credit with the original bill without changing the balance or advance", async () => {
    const older = "2026-12-18";
    const usable = amounts("S1");
    const credit = { voucher: "DEBIT-1", invoice: "PINV-S1", currency: "EUR", unused: "20" };
    const noCreditField = { ...usable } as Partial<SupplierPayableSnapshot>;
    delete noCreditField.unallocated_credit_notes;
    vi.spyOn(api, "supplierPayablesChoices").mockResolvedValue(choices);
    const request = vi.spyOn(api, "supplierPayablesSnapshot")
      .mockResolvedValueOnce(noCreditField as SupplierPayableSnapshot)
      .mockResolvedValueOnce({ ...usable, unallocated_credit_notes: [credit, credit] })
      .mockResolvedValueOnce({ ...usable, unallocated_credit_notes: [credit] })
      .mockResolvedValueOnce({ ...usable, as_of: older });
    enabled.value = true;
    page.mount(host);
    await flush();
    await select("S1");
    for (let i = 0; i < 2; i++) {
      field("read")!.click();
      await flush();
      expect(field("result")).toBeNull();
      expect(field("read-error")).not.toBeNull();
    }
    field("read")!.click();
    await flush();
    expect(field("credit")?.textContent).toContain("DEBIT-1");
    expect(field("credit")?.textContent).toContain("PINV-S1");
    expect(field("credit")?.textContent).toContain("20 EUR");
    expect(field("invoice")?.textContent).toContain("60 EUR");
    expect(field("invoice")?.textContent).not.toContain("20 EUR");
    expect(field("advance")?.textContent).toContain("15 EUR");
    expect(host.querySelector('[data-test="payables-band"] [data-test="payables-credit"]')).toBeNull();

    const date = field<HTMLInputElement>("cutoff")!;
    date.value = older;
    date.dispatchEvent(new Event("input"));
    await flush();
    expect(field("result")).toBeNull();
    expect(request).toHaveBeenCalledTimes(3);
    field("read")!.click();
    await flush();
    expect(request).toHaveBeenLastCalledWith(company, "S1", older);
    expect(field("credit")).toBeNull();
    expect(field("invoice")?.textContent).toContain("60 EUR");
  });

  it("rejects a late older supplier result and does not read a new supplier implicitly", async () => {
    vi.spyOn(api, "supplierPayablesChoices").mockResolvedValue(choices);
    let finish!: (response: SupplierPayableSnapshot) => void;
    const pending = new Promise<SupplierPayableSnapshot>(resolve => { finish = resolve; });
    const read = vi.spyOn(api, "supplierPayablesSnapshot")
      .mockReturnValueOnce(pending).mockResolvedValueOnce(amounts("S2", "110", "80"));
    enabled.value = true;
    page.mount(host);
    await flush();
    await select("S1");
    field("read")!.click();
    await flush();
    await select("S2");
    expect(read).toHaveBeenCalledTimes(1);
    field("read")!.click();
    await flush();
    expect(field("invoice")?.textContent).toContain("PINV-S2");
    finish(amounts("S1"));
    await flush();
    expect(field("invoice")?.textContent).toContain("PINV-S2");
    expect(host.textContent).not.toContain("PINV-S1");
  });

  it.each(["older amount", "unsupported", "unavailable"] as const)(
    "ignores a delayed %s after a narrower search retains the same supplier and date", async (variant) => {
      vi.spyOn(api, "supplierPayablesChoices").mockResolvedValueOnce(choices).mockResolvedValueOnce({
        ...choices, search: "Fixture", suppliers: [choices.suppliers[0]],
      });
      let finish!: (snapshot: SupplierPayableSnapshot) => void;
      let fail!: (reason: ApiError) => void;
      const pending = new Promise<SupplierPayableSnapshot>((resolve, reject) => { finish = resolve; fail = reject; });
      const read = vi.spyOn(api, "supplierPayablesSnapshot")
        .mockReturnValueOnce(pending).mockResolvedValueOnce(amounts("S1", "90", "60"));
      enabled.value = true;
      page.mount(host);
      await flush();
      await select("S1");
      field("read")!.click();
      await flush();

      const search = field<HTMLInputElement>("search")!;
      search.value = "Fixture";
      search.dispatchEvent(new Event("input"));
      field("search-submit")!.click();
      await flush();
      expect(field<HTMLSelectElement>("supplier")?.value).toBe("S1");
      expect(field<HTMLInputElement>("cutoff")?.value).toBe(cutoff);
      expect(field("result")).toBeNull();
      expect(read).toHaveBeenCalledExactlyOnceWith(company, "S1", cutoff);

      field("read")!.click();
      await flush();
      expect(field("invoice")?.textContent).toContain("60 EUR");
      if (variant === "older amount") finish(amounts("S1", "90", "90"));
      else if (variant === "unsupported") fail(new ApiError("payables_cutoff_unverified", 409, "old fixture entry"));
      else fail(new ApiError("payables_cutoff_unavailable", 404, "old fixture unavailable"));
      await flush();

      expect(read.mock.calls).toEqual([[company, "S1", cutoff], [company, "S1", cutoff]]);
      expect(field("invoice")?.textContent).toContain("60 EUR");
      expect(field("advance")?.textContent).toContain("15 EUR");
      expect(field("supplier")).not.toBeNull();
      expect(host.querySelector('[data-test="supplier-payables-rehearsal"] [role="alert"]')).toBeNull();
    },
  );

  it("ages open supplier bills at the chosen cutoff and leaves advances outside every band", async () => {
    const dateAt = (days: number, base: string) =>
      new Date(Date.parse(base + "T00:00:00Z") - days * 86400000).toISOString().slice(0, 10);
    const expected = [["current", [0, 0]], ["days1to30", [1, 30]], ["days31to60", [31, 60]],
      ["days61to90", [61, 90]], ["daysOver90", [91]]] as const;
    const response = amounts("S1");
    const baseBill = response.invoices[0];
    const examples = [-3, 0, 1, 30, 31, 60, 61, 90, 91];
    const invoiceRows = examples.map(age => ({ ...baseBill, voucher: "INVOICE-" + age, due_date: dateAt(age, cutoff) }));
    vi.spyOn(api, "supplierPayablesChoices").mockResolvedValue(choices);
    const request = vi.spyOn(api, "supplierPayablesSnapshot")
      .mockImplementation(async (_company, _supplier, as_of) => ({ ...response, as_of, invoices: invoiceRows }));
    const bands = () => Array.from(host.querySelectorAll<HTMLElement>('[data-test="payables-band"]'))
      .map(band => [band.dataset.band, Array.from(band.querySelectorAll<HTMLElement>('[data-test="payables-days-overdue"]'))
        .map(label => Number(label.dataset.days))]);
    enabled.value = true;
    page.mount(host);
    await flush();
    await select("S1");
    field("read")!.click();
    await flush();
    expect(bands()).toEqual(expected);
    expect(host.querySelector('[data-test="payables-band"] [data-test="payables-advance"]')).toBeNull();
    expect(field("advance")?.textContent).toContain("15 EUR");
    expect(field("advance")?.querySelector('[data-test="payables-days-overdue"]')).toBeNull();

    const input = field<HTMLInputElement>("cutoff")!;
    const earlier = dateAt(1, cutoff);
    input.value = earlier;
    input.dispatchEvent(new Event("input"));
    await flush();
    expect(bands()).toEqual([]);
    expect(request).toHaveBeenCalledTimes(1);

    field("read")!.click();
    await flush();
    expect(request.mock.calls).toEqual([[company, "S1", cutoff], [company, "S1", earlier]]);
    expect(bands()).toEqual([["current", [0, 0, 0]], ["days1to30", [29, 30]],
      ["days31to60", [59, 60]], ["days61to90", [89, 90]]]);
    expect(field("advance")?.textContent).toContain("15 EUR");
  });

  it("never presents wrong-company figures and directs Finance to ERPNext for unsupported rows", async () => {
    vi.spyOn(api, "supplierPayablesChoices").mockResolvedValueOnce(choices).mockResolvedValueOnce({
      ...choices, search: "Fixture", suppliers: choices.suppliers.slice(0, 1),
    });
    const read = vi.spyOn(api, "supplierPayablesSnapshot")
      .mockResolvedValueOnce({ ...amounts("S1"), company_id: "old-company" })
      .mockResolvedValueOnce(amounts("S1"))
      .mockRejectedValueOnce(new ApiError("payables_cutoff_unverified", 409, "diagnostic not meant for operator"));
    enabled.value = true;
    page.mount(host);
    await flush();
    await select("S1");
    field("read")!.click();
    await flush();
    expect(field("result")).toBeNull();
    expect(field("read-error")).not.toBeNull();

    field("read")!.click();
    await flush();
    expect(field("result")).not.toBeNull();
    const search = field<HTMLInputElement>("search")!;
    search.value = "Fixture";
    search.dispatchEvent(new Event("input"));
    field("search-submit")!.click();
    await flush();
    expect(field<HTMLSelectElement>("supplier")?.value).toBe("S1");
    expect(field("result")).toBeNull();
    expect(read).toHaveBeenCalledTimes(2);

    field("read")!.click();
    await flush();
    expect(field("result")).toBeNull();
    expect(field("read-error")?.textContent).toContain("ERPNext");
    expect(host.textContent).not.toContain("diagnostic not meant for operator");
  });
});

describe("profitability rehearsal review", () => {
  const approved = "a0000000-0000-4000-8000-000000000091";
  const chosen = ref<string>();
  const company = ref("company-a");
  const rows = { company_id: "company-a", order_id: approved, currency: "EUR", net_revenue: "40.00",
    net_cogs: "20.00", gross_profit: "20.00", gross_profit_pct: "50.00", net_carrier_cost: null,
    contribution_after_freight: null, contribution_pct: null, missing_sources: ["carrier" as const], rehearsal_only: true as const };
  const element = (name: string) => host.querySelector<HTMLElement>(`[data-test="${name}"]`);
  let previousLocale: typeof locale.value;
  beforeEach(() => {
    previousLocale = locale.value;
    locale.value = "ar";
    company.value = "company-a";
    chosen.value = undefined;
    host = document.createElement("div");
    document.body.append(host);
    vi.spyOn(api, "datevBatches").mockResolvedValue({ batches: [] });
    app = createApp({ render: () => h(Finance, { companyId: company.value, profitabilityOrder: chosen.value }) });
  });
  afterEach(() => { app.unmount(); host.remove(); locale.value = previousLocale; vi.restoreAllMocks(); });

  it("reads only on a deliberate click and distinguishes unknown carrier cost from zero", async () => {
    const read = vi.spyOn(api, "orderProfitabilityRehearsal").mockResolvedValueOnce(rows)
      .mockResolvedValueOnce({ ...rows, net_carrier_cost: "14.00", contribution_after_freight: "6.00",
        contribution_pct: "15.00", missing_sources: [] });
    app.mount(host);
    await flush();
    expect(element("finance-profitability")).toBeNull();
    chosen.value = approved;
    await flush();
    expect(read).not.toHaveBeenCalled();
    element("profitability-read")!.click();
    await flush();
    expect(read).toHaveBeenCalledExactlyOnceWith("company-a", approved);
    expect(element("profitability-gross_profit")?.textContent).toContain("20.00");
    expect(element("profitability-net_carrier_cost")?.textContent).toContain("غير مثبت");
    expect(element("profitability-contribution_after_freight")?.textContent).toContain("غير مثبت");
    expect(element("profitability-missing")?.textContent).toContain("قيود مصروف الناقل ناقصة");
    element("profitability-read")!.click();
    await flush();
    expect(element("profitability-missing")).toBeNull();
    expect(element("profitability-net_revenue")?.textContent).toContain("40.00");
    expect(element("profitability-net_carrier_cost")?.textContent).toContain("14.00");
    expect(element("profitability-contribution_after_freight")?.textContent).toContain("6.00");
    expect(element("profitability-contribution_pct")?.textContent).toContain("15.00");
  });

  it("clears open and pending profitability figures when leaving, without a silent refresh", async () => {
    let resolve!: (value: typeof rows) => void;
    const read = vi.spyOn(api, "orderProfitabilityRehearsal")
      .mockResolvedValueOnce(rows)
      .mockReturnValueOnce(new Promise((done) => { resolve = done; }))
      .mockResolvedValueOnce(rows);
    chosen.value = approved;
    app.mount(host);
    await flush();
    element("profitability-read")!.click();
    await flush();
    expect(element("profitability-gross_profit")?.textContent).toContain("20.00");
    window.dispatchEvent(new Event("pagehide"));
    await flush();
    expect(element("profitability-gross_profit")).toBeNull();
    expect(element("profitability-cleared")).not.toBeNull();

    element("profitability-read")!.click();
    await flush();
    const visible = vi.spyOn(document, "visibilityState", "get");
    visible.mockReturnValue("hidden");
    document.dispatchEvent(new Event("visibilitychange"));
    await flush();
    resolve(rows);
    await flush();
    expect(element("profitability-gross_profit")).toBeNull();
    visible.mockReturnValue("visible");
    document.dispatchEvent(new Event("visibilitychange"));
    await flush();
    expect(read).toHaveBeenCalledTimes(2);
    element("profitability-read")!.click();
    await flush();
    expect(read).toHaveBeenCalledTimes(3);
    expect(element("profitability-gross_profit")?.textContent).toContain("20.00");
    expect(element("profitability-cleared")).toBeNull();
  });

  it("rejects incomplete or contradictory responses and restores valid zero and negative results on request", async () => {
    const incomplete = { ...rows, missing_sources: undefined };
    const blankAmount = { ...rows, net_revenue: "" };
    const number = { ...rows, gross_profit_pct: 50 };
    const falseZero = { ...rows, net_carrier_cost: "0.00" };
    const falseContribution = { ...rows, contribution_after_freight: "5.00" };
    const unexpectedSource = { ...rows, missing_sources: ["shipping-diagnostic"] };
    const currency = { ...rows, currency: "EUR\n" };
    const danglingDecimal = { ...rows, gross_profit: "20.00\n" };
    const missingAggregate = { ...rows, gross_profit: null, gross_profit_pct: null };
    const read = vi.spyOn(api, "orderProfitabilityRehearsal");
    for (const malformed of [incomplete, blankAmount, number, falseZero, falseContribution, unexpectedSource, currency, danglingDecimal, missingAggregate]) {
      read.mockResolvedValueOnce(malformed as unknown as Awaited<ReturnType<typeof api.orderProfitabilityRehearsal>>);
    }
    read.mockResolvedValueOnce({ ...rows, net_cogs: "40.00", gross_profit: "0.00", gross_profit_pct: "0.00",
      net_carrier_cost: "14.00", contribution_after_freight: "-14.00", contribution_pct: "-35.00", missing_sources: [] });
    chosen.value = approved;
    app.mount(host);
    await flush();

    for (let attempt = 0; attempt < 9; attempt++) {
      element("profitability-read")!.click();
      await flush();
      expect(element("profitability-error")).not.toBeNull();
      expect(element("profitability-gross_profit")).toBeNull();
      expect(element("profitability-contribution_after_freight")).toBeNull();
    }
    element("profitability-read")!.click();
    await flush();
    expect(read).toHaveBeenCalledTimes(10);
    expect(element("profitability-error")).toBeNull();
    expect(element("profitability-gross_profit")?.textContent).toContain("0.00");
    expect(element("profitability-contribution_after_freight")?.textContent).toContain("-14.00");
  });

  it("drops the previous company's delayed response and rejects mismatched scope", async () => {
    let resolve!: (value: typeof rows) => void;
    const read = vi.spyOn(api, "orderProfitabilityRehearsal")
      .mockReturnValueOnce(new Promise((done) => { resolve = done; })).mockResolvedValueOnce(rows);
    chosen.value = approved;
    app.mount(host);
    await flush();
    element("profitability-read")!.click();
    company.value = "company-b";
    await flush();
    resolve(rows);
    await flush();
    expect(element("profitability-gross_profit")).toBeNull();
    element("profitability-read")!.click();
    await flush();
    expect(read.mock.calls).toEqual([["company-a", approved], ["company-b", approved]]);
    expect(element("profitability-error")).not.toBeNull();
    expect(element("profitability-gross_profit")).toBeNull();
  });
});
