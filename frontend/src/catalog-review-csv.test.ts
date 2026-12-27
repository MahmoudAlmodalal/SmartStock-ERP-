import { expect, it } from "vitest";
import { CATALOG_CSV_TEMPLATE, parseCatalogReviewCsv } from "./catalog-review-csv";

it("preserves textual values, leading zeros, commas and escaped quotes", () => {
  const result = parseCatalogReviewCsv('\uFEFFsku,Name,unit_code,barcode,sales_rate\r\n007,"Cable, ""USB"" lead",pcs,00042,12.50\r\n');
  expect(result).toEqual({ rows: [{ sku: "007", name: 'Cable, "USB" lead', unit_code: "pcs", barcode: "00042", sales_rate: "12.50" }], sourceLines: [2] });
});

it("preserves the original line number when quoted text spans lines", () => {
  const result = parseCatalogReviewCsv('sku,name,unit_code\r\nA,"Cable\r\nUSB",pcs\r\n\r\nB,Adapter,pcs');
  expect(result).toEqual({ rows: [
    { sku: "A", name: "Cable\nUSB", unit_code: "pcs" }, { sku: "B", name: "Adapter", unit_code: "pcs" },
  ], sourceLines: [2, 5] });
});

it.each([
  ["sku,name,unit_code,sku\nA,X,pcs,B", "header", 1],
  ["sku,name,carton_size\nA,X,20", "header", 1],
  ["sku,name,unit_code\nA,X", "columns", 2],
  ['sku,name,unit_code\n""\nA,X,pcs', "columns", 2],
  ['sku,name,unit_code\nA,"unfinished', "syntax", 2],
  ['sku,name,unit_code\nA,"ok" junk,pcs', "syntax", 2],
  ['sku,name,unit_code\nA,un"quoted,pcs', "syntax", 2],
  ["sku,name,unit_code\n", "noRows", 1],
])("refuses ambiguous input without producing partial rows (%#)", (input, issue, line) => {
  expect(parseCatalogReviewCsv(input)).toEqual({ issue, line });
});

it("bounds real UTF-8 bytes and counts only complete data rows", () => {
  expect(parseCatalogReviewCsv("ش".repeat(300_000))).toEqual({ issue: "fileSize", line: 1 });
  expect(parseCatalogReviewCsv("sku,name,unit_code\n" + "A,Cable,pcs\n".repeat(500))).toHaveProperty("rows.length", 500);
  expect(parseCatalogReviewCsv("sku,name,unit_code\n" + "A,Cable,pcs\n".repeat(501))).toEqual({ issue: "tooManyRows", line: 502 });
});

it("checks a blank template locally and omits only unused optional cells when filled", () => {
  expect(parseCatalogReviewCsv(CATALOG_CSV_TEMPLATE)).toEqual({ issue: "noRows", line: 1 });
  expect(parseCatalogReviewCsv(CATALOG_CSV_TEMPLATE + "007,Cable,pcs,00042,, ,\r\n")).toEqual({
    rows: [{ sku: "007", name: "Cable", unit_code: "pcs", barcode: "00042" }], sourceLines: [2],
  });
  expect(parseCatalogReviewCsv(CATALOG_CSV_TEMPLATE + ",Cable,pcs,,,,none")).toEqual({
    rows: [{ sku: "", name: "Cable", unit_code: "pcs", tracking: "none" }], sourceLines: [2],
  });
});
