import { ApiError, call } from "./api";
import { normalizeDecimalInput } from "./decimal-input";

export interface Register {
  can_review?: boolean;
  register_id: string;
  branch: string;
  warehouse_id: string;
  currency: string;
}
type Scope = { company_id: string; register_id: string };
export type Variance = {
  close_ref: string; cashier: string; shift_id: string; difference: string;
  counted_cash: string; card_difference: string | null; counted_card: string | null;
};
export type Resolution = Scope & { close_ref: string; operation_ref: string; resolution: string };
export type PosShift = Scope & {
  shift_id: string | null;
  status: "open" | "closed" | "idle";
  opening_float: string;
  expected_cash: string;
  counted_cash: string | null;
  counted_card?: string;
  card_difference?: string;
  difference: string | null;
  cash_sales: string;
  card_sales: string;
  paid_in: string;
  paid_out: string;
  review_required: boolean;
  reviewed?: boolean;
  operation_ref?: string;
  checkouts: (Basket & { operation_ref: string; cash: string; card: string; payment_entries: string[] })[];
};
export type Basket = { order_id: string; external_order_id: string; currency: string; outstanding_amount: string;
  lines: { sku: string; quantity: number }[] };
export type Action =
  | { method: "complete_checkout"; shift_id: string; order_id: string; cash: string; card: string;
      terminal_reference?: string; terminal_confirmed?: true }
  | { method: "open_pos_shift"; opening_float: string }
  | { method: "record_pos_movement"; shift_id: string; kind: "paid_in" | "paid_out"; amount: string; reason: string }
  | { method: "close_pos_shift"; shift_id: string; counted_cash: string; counted_card?: string };
export type Submission = Action & Scope & { operation_ref: string };

export function amount(input: string): string | null {
  const parsed = normalizeDecimalInput(input);
  if (!parsed || !/^\d{1,14}(\.\d{1,2})?$/.test(parsed)) return null;
  const [whole, fraction = ""] = parsed.split(".");
  return BigInt(whole).toString() + "." + fraction.padEnd(2, "0");
}

function checked(data: PosShift, scope: Scope, ref?: string) {
  if (data.company_id !== scope.company_id || data.register_id !== scope.register_id ||
      (ref && data.operation_ref !== ref) || !["closed", "idle", "open"].includes(data.status) ||
      (data.status !== "idle" && !data.shift_id) || !Array.isArray(data.checkouts))
    throw new ApiError("operation_unconfirmed", 502, "Unexpected POS response");
  return data;
}

export const pos = {
  variances: (scope: Scope) =>
    call<Scope & { currency: string; pending: Variance[] }>("GET", "pos_variances", scope, "no-store").then(r => r.data),
  resolve: (body: Resolution) =>
    call<Variance & { operation_ref: string; reviewer: string; resolution: string }>(
      "POST", "resolve_pos_variance", body).then(r => r.data),
  basket: (scope: Scope, order_reference: string) =>
    call<Basket>("GET", "pos_basket", { ...scope, order_reference }, "no-store").then(r => r.data),
  result: (scope: Scope, operation_ref: string) =>
    call<PosShift>("GET", "pos_result", { ...scope, operation_ref }, "no-store")
      .then(r => checked(r.data, scope, operation_ref)),
  registers: (company_id: string) =>
    call<{ registers: Register[] }>("GET", "pos_registers", { company_id }, "no-store").then(r => r.data.registers),
  shift: (scope: Scope) =>
    call<PosShift>("GET", "pos_shift", scope, "no-store").then(r => checked(r.data, scope)),
  submit: ({ method, ...body }: Submission) =>
    call<PosShift>("POST", method, body).then(r => checked(r.data, body, body.operation_ref)),
};

// Refuse to replay a damaged or unrelated operation. A stored value may
// never select an arbitrary whitelisted method.
export function pending(key: string, scope: Scope): Submission | null {
  const raw = localStorage.getItem(key);
  if (raw === null) return null;
  const value = JSON.parse(raw);
  if (value?.company_id !== scope.company_id || value?.register_id !== scope.register_id ||
      !["open_pos_shift", "record_pos_movement", "complete_checkout", "close_pos_shift"].includes(value.method) ||
      typeof value.operation_ref !== "string" || !/^[a-f0-9-]{36}$/i.test(value.operation_ref))
    throw new Error("Unreadable register operation");
  return value;
}
