import { createApp, h, nextTick, reactive, type App } from "vue";
import { afterEach, expect, it, vi } from "vitest";
import CatalogImportReview from "./CatalogImportReview.vue";
import { api, type CatalogImportReview as Review } from "./api";
import { t } from "./i18n";
import { CATALOG_CSV_TEMPLATE } from "./catalog-review-csv";

const props = reactive({ companyId: "company-a" });
const example = 'sku,name,unit_code,barcode\n007,"Cable\nUSB",pcs,00042\n008,Adapter,box,00043';
const review: Review = { rows: 2, valid: 1, errors: [{ row: 2, field: "unit_code", message: "Choose an approved unit." }] };
let app: App | undefined, host: HTMLElement;
const find = (id: string) => host.querySelector<HTMLButtonElement>(`[data-test="${id}"]`);
async function settle() { for (let tick = 0; tick < 6; tick++) await nextTick(); }
function mount() {
  host = document.createElement("div");
  document.body.append(host);
  app = createApp({ render: () => h(CatalogImportReview, { ...props }) });
  app.mount(host);
}
function choose(content: string, name = "parts.csv", size?: number) {
  const bytes = new TextEncoder().encode(content);
  const input = find("catalog-review-file") as unknown as HTMLInputElement;
  Object.defineProperty(input, "files", { configurable: true, value: [{ name, size: size ?? bytes.length, arrayBuffer: async () => bytes.buffer }] });
  input.dispatchEvent(new Event("change"));
}
afterEach(() => { app?.unmount(); app = undefined; host?.remove(); props.companyId = "company-a"; vi.useRealTimers(); vi.restoreAllMocks(); });

it("reads locally first, explicitly checks the chosen company and maps errors to physical file lines", async () => {
  const check = vi.spyOn(api, "validateCatalogImport").mockResolvedValue(review);
  mount();
  choose(example);
  await settle();
  expect(check).not.toHaveBeenCalled();
  find("catalog-review-submit")!.click();
  await settle();
  const [company, rows] = check.mock.calls[0];
  expect(company).toBe("company-a");
  expect(rows[0]).toMatchObject({ sku: "007", barcode: "00042" });
  expect(find("catalog-review-row-error")?.textContent).toContain(t("catalogImport.line", { line: "4" }));
  expect(find("catalog-review-result")?.textContent).toContain(t("catalogImport.result", { valid: "1", total: "2" }));
});

it("aborts and discards review if the selected company changes", async () => {
  let finish!: (value: Review) => void;
  const check = vi.spyOn(api, "validateCatalogImport").mockReturnValue(new Promise(done => { finish = done; }));
  mount();
  choose(example);
  await settle();
  find("catalog-review-submit")!.click();
  props.companyId = "company-b";
  await settle();
  expect(check.mock.calls[0][2]?.aborted).toBe(true);
  finish(review);
  await settle();
  expect(find("catalog-review-result")).toBeNull();
  expect(find("catalog-review-submit")).toBeNull();
  expect(host.textContent).not.toContain("parts.csv");
});

it("refuses incorrect file formats and unsafe sizes locally", async () => {
  const check = vi.spyOn(api, "validateCatalogImport");
  mount();
  choose(example, "parts.xlsx");
  await settle();
  expect(find("catalog-review-issue")?.textContent).toContain(t("catalogImport.fileType"));
  choose(example, "parts.csv", 512 * 1024 + 1);
  await settle();
  expect(find("catalog-review-issue")?.textContent).toContain(t("catalogImport.fileSize"));
  expect(find("catalog-review-submit")).toBeNull();
  expect(check).not.toHaveBeenCalled();
});

it("offers a local blank template without making a review request", () => {
  const check = vi.spyOn(api, "validateCatalogImport");
  mount();
  const link = find("catalog-review-template") as unknown as HTMLAnchorElement;
  expect(link.download).toBe("smartstock-catalog-template.csv");
  expect(decodeURIComponent(link.href.slice(link.href.indexOf(",") + 1))).toBe(CATALOG_CSV_TEMPLATE);
  expect(check).not.toHaveBeenCalled();
});


it("localizes a repeated barcode using the earlier physical CSV line", async () => {
  vi.spyOn(api, "validateCatalogImport").mockResolvedValue({ rows: 2, valid: 1, errors: [
    { row: 2, field: "barcode", message: "Repeats row 1.", reason: "repeated_value", related_row: 1 },
  ] });
  mount();
  choose(example);
  await settle();
  find("catalog-review-submit")!.click();
  await settle();
  const row = find("catalog-review-row-error");
  expect(row?.textContent).toContain(t("catalogImport.line", { line: "4" }));
  expect(row?.textContent).toContain(t("catalogImport.reasons.repeated_value", { line: "2" }));
  expect(row?.textContent).not.toContain("Repeats row 1.");
});

it("times out a stalled review, keeps the file for explicit retry and ignores the late reply", async () => {
  vi.useFakeTimers();
  let finish!: (value: Review) => void;
  const call = vi.spyOn(api, "validateCatalogImport")
    .mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }))
    .mockResolvedValueOnce(review);
  mount();
  choose(example);
  await settle();
  const button = find("catalog-review-submit")!;
  button.click();
  await settle();
  await vi.advanceTimersByTimeAsync(19_999);
  expect(button.disabled).toBe(true);
  await vi.advanceTimersByTimeAsync(1);
  await settle();
  expect(call.mock.calls[0][2]?.aborted).toBe(true);
  expect(find("catalog-review-issue")?.textContent).toContain(t("catalogImport.reviewTimedOut"));
  expect(button.disabled).toBe(false);
  expect(call).toHaveBeenCalledTimes(1);
  button.click();
  await settle();
  finish({ rows: 2, valid: 2, errors: [] });
  await settle();
  expect(call).toHaveBeenCalledTimes(2);
  expect(call.mock.calls[1].slice(0, 2)).toEqual(call.mock.calls[0].slice(0, 2));
  expect(find("catalog-review-row-error")).not.toBeNull();
  expect(vi.getTimerCount()).toBe(0);
});
