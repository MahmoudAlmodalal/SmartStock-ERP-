import type { SupplierPriceProposalRequest } from "./api";
import { normalizeDecimalInput } from "./decimal-input";

export function priceProposalKey(company: string, user: string, order: string, product: string) {
  return "smartstock:supplier-price-proposal:" + JSON.stringify([company, user, order, product]);
}

export function isUnitRate(value: unknown): value is string {
  return typeof value === "string" && /^(?:0|[1-9][0-9]{0,8})(?:\.[0-9]{1,4})?$/.test(value) && Number(value) > 0;
}

export function agreedRateFromKeypad(raw: string): string | null {
  const rate = normalizeDecimalInput(raw);
  return rate !== null && isUnitRate(rate) ? rate : null;
}

export function loadPriceProposal(key: string, company: string, order: string, product: string): SupplierPriceProposalRequest | null {
  try {
    const value = JSON.parse(sessionStorage.getItem(key) ?? "null") as SupplierPriceProposalRequest | null;
    if (!value || value.company_id !== company || value.order_id !== order || value.product_id !== product
      || typeof value.operation_reference !== "string" || typeof value.expected_currency !== "string" || !/^[A-Z]{3}$/.test(value.expected_currency)
      || !Number.isInteger(value.expected_open_units) || value.expected_open_units <= 0
      || !Number.isInteger(value.expected_price_revision) || value.expected_price_revision <= 0
      || !isUnitRate(value.expected_unit_rate) || !isUnitRate(value.proposed_unit_rate)
      || typeof value.reason !== "string" || !value.reason.trim()) return null;
    return value;
  } catch { return null; }
}
