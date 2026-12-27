export const CATALOG_CSV_COLUMNS = ["sku", "name", "unit_code", "barcode", "approved_rate", "sales_rate", "tracking"] as const;
export type CatalogCsvColumn = typeof CATALOG_CSV_COLUMNS[number];
export const CATALOG_CSV_TEMPLATE = "\uFEFF" + CATALOG_CSV_COLUMNS.join(",") + "\r\n";

export type DraftCatalogRow = Record<"sku" | "name" | "unit_code", string> & Partial<Record<CatalogCsvColumn, string>>;

const required = ["sku", "name", "unit_code"] as const;
const allowed = new Set<string>(CATALOG_CSV_COLUMNS);
const maxBytes = 512 * 1024;
const maxRows = 500;

type SourceRecord = { line: number; cells: string[] };
export type CatalogCsvResult =
  | { rows: DraftCatalogRow[]; sourceLines: number[] }
  | { issue: "fileSize" | "syntax" | "header" | "columns" | "noRows" | "tooManyRows"; line: number };

export function parseCatalogReviewCsv(source: string): CatalogCsvResult {
  // Bound first by code units to avoid allocating unbounded encoded data.
  if (source.length > maxBytes || new TextEncoder().encode(source).length > maxBytes) return { issue: "fileSize", line: 1 };
  const text = source.replace(/^\uFEFF/, "");
  const records: SourceRecord[] = [];
  let current: string[] = [];
  let cell = "";
  let line = 1, recordLine = 1;
  let state: "start" | "plain" | "quoted" | "closed" = "start";
  const finishCell = () => { current.push(cell); cell = ""; state = "start"; };
  const finishRecord = () => {
    const physicallyBlank = state === "start" && current.length === 0;
    finishCell();
    if (!physicallyBlank) records.push({ line: recordLine, cells: current });
    current = [];
  };

  for (let i = 0; i < text.length; i++) {
    const char = text[i];
    if (char === "\0") return { issue: "syntax", line };
    if (char === "\r" || char === "\n") {
      if (char === "\r" && text[i + 1] === "\n") i++;
      if (state === "quoted") cell += "\n";
      else {
        finishRecord();
        if (records.length > maxRows + 1) return { issue: "tooManyRows", line: recordLine };
        recordLine = line + 1;
      }
      line++;
    } else if (state === "quoted") {
      if (char === '"') {
        if (text[i + 1] === '"') { cell += '"'; i++; }
        else state = "closed";
      } else cell += char;
    } else if (char === ",") {
      finishCell();
      if (current.length >= CATALOG_CSV_COLUMNS.length) return { issue: "columns", line: recordLine };
    } else if (char === '"') {
      if (state !== "start") return { issue: "syntax", line };
      state = "quoted";
    } else {
      if (state === "closed") return { issue: "syntax", line };
      cell += char;
      state = "plain";
    }
  }
  if (state === "quoted") return { issue: "syntax", line: recordLine };
  if (state !== "start" || current.length) finishRecord();
  if (records.length > maxRows + 1) return { issue: "tooManyRows", line: recordLine };

  const [header, ...recordsToReview] = records;
  if (!header) return { issue: "noRows", line: 1 };
  const names = header.cells.map(column => column.trim().toLowerCase());
  if (names.some(name => !allowed.has(name)) || new Set(names).size !== names.length || required.some(name => !names.includes(name))) {
    return { issue: "header", line: header.line };
  }
  if (!recordsToReview.length) return { issue: "noRows", line: header.line };
  const rows: DraftCatalogRow[] = [];
  for (const record of recordsToReview) {
    if (record.cells.length !== names.length) return { issue: "columns", line: record.line };
    const fields = names.flatMap((column, index) => {
      const value = record.cells[index];
      return (required as readonly string[]).includes(column) || value.trim() ? [[column, value]] : [];
    });
    rows.push(Object.fromEntries(fields) as DraftCatalogRow);
  }
  return { rows, sourceLines: recordsToReview.map(record => record.line) };
}
