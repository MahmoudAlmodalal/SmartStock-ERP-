import { locale } from "./i18n";
import type { DraftCatalogRow } from "./catalog-review-csv";

export type ApiErrorCode =
  | "receivables_configuration" | "advance_active"
  | "exchange_rate_missing" | "exchange_rate_changed" | "accounting_conflict" | "accounting_review"
  | "authentication_required"
  | "permission_denied"
  | "company_inactive"
  | "import_empty_rows"
  | "validation_error"
  | "product_not_found"
  | "location_not_found"
  | "serial_not_found"
  | "zero_cost_forbidden"
  | "valuation_mismatch"
  | "receipt_rate_missing"
  | "receipt_exceeds_order"
  | "supplier_order_changed"
  | "pick_reservation_changed"
  | "supplier_credit_review_required"
  | "stale_price_proposal"
  | "stale_company_profile"
  | "supplier_price_proposal_exists"
  | "stock_in_use"
  | "unit_mismatch"
  | "idempotency_conflict"
  | "invalid_login"
  | "last_owner"
  | "member_not_found"
  | "already_member"
  | "invitation_invalid"
  | "invitation_not_found"
  | "duplicate_product"
  | "duplicate_location"
  | "unit_locked"
  | "location_not_empty"
  | "network"
  | "invoice_rate_missing"
  | "invoice_billing_review"
  | "order_state"
  | "shipment_not_found"
  | "carrier_configuration"
  | "carrier_quote_expired"
  | "carrier_unavailable"
  | "carrier_review"
  | "tracking_setup"
  | "portal_not_found"
  | "repair_not_found"
  | "repair_state"
  | "repair_parts_available"
  | "repair_invoice_setup"
  | "repair_diagnosis_only"
  | "repair_approval_required"
  | "repair_approval_chronology"
  | "repair_charge_approval_required"
  | "reorder_changed"
  | "marketplace_hold"
  | "quote_not_found"
  | "quote_expired"
  | "invoice_not_found"
  | "count_below_reserved"
  | "count_rate_missing"
  | "count_review_required"
  | "count_discrepancy_pending"
  | "count_lease_busy"
  | "count_lease_expired"
  | "count_lease_required"
  | "count_lease_closed"
  | "count_lease_clock"
  | "count_baseline_changed"
  | "count_baseline_superseded"
  | "count_attempt_exists"
  | "count_recount_unavailable"
  | "count_recount_conflict"
  | "count_guard_configuration"
  | "count_reservation_blocked"
  | "transfer_not_found"
  | "transfer_not_retryable"
  | "transfer_rehearsal_disabled"
  | "bom_not_found"
  | "bom_mismatch"
  | "bom_not_approved"
  | "work_order_state"
  | "build_return_changed"
  | "build_serial_unsupported"
  | "assembly_inspection_state"
  | "assembly_inspection_serial"
  | "assembly_dispatch_inspection"
  | "assembly_dispatch_serial"
  | "work_order_not_found"
  | "review_not_found"
  | "datev_batch_not_found"
  | "datev_configuration"
  | "datev_file_integrity"
  | "pos_result_not_found" | "pos_shift_conflict" | "pos_payment_mismatch" | "pos_basket_unavailable" | "pos_order_ambiguous" | "order_not_found"
  | "terminal_duplicate"
  | "warehouse_expansion_restricted"
  | "datev_empty"
  | "receivables_rehearsal_unavailable"
  | "payables_cutoff_unavailable"
  | "profitability_rehearsal_unavailable"
  | "order_cost_rehearsal_unavailable"
  | "payables_cutoff_unverified"
  | "receivables_unverified"
  | "return_quantity_conflict"
  | "return_quarantine_unavailable"
  | "payables_configuration"
  | "receipt_unconfirmed"
  | "operation_unconfirmed"
  | "change_unconfirmed"
  | "supplier_payment_draft_mismatch"
  | "supplier_payment_invoice_changed"
  | "server"
  | "unknown";

export class ApiError extends Error {
  constructor(
    public code: ApiErrorCode,
    public status: number,
    message: string,
    public fields?: Record<string, string>,
  ) {
    super(message);
  }
  /** After these the server state is unknown, so the submission stays pending. */
  get uncertain(): boolean {
    return this.code === "network" || this.code === "server" || this.code === "receipt_unconfirmed"
      || this.code === "operation_unconfirmed" || this.code === "change_unconfirmed";
  }
}

const KNOWN: ApiErrorCode[] = [
  "receivables_configuration", "advance_active",
  "exchange_rate_missing", "exchange_rate_changed", "accounting_conflict", "accounting_review",
  "receivables_rehearsal_unavailable",
  "payables_cutoff_unavailable",
  "profitability_rehearsal_unavailable",
  "order_cost_rehearsal_unavailable",
  "payables_cutoff_unverified",
  "receivables_unverified",
  "stale_price_proposal",
  "stale_company_profile",
  "supplier_price_proposal_exists",
  "invoice_rate_missing",
  "invoice_billing_review",
  "order_state",
  "shipment_not_found",
  "carrier_configuration",
  "carrier_quote_expired",
  "carrier_unavailable",
  "carrier_review",
  "tracking_setup",
  "portal_not_found",
  "repair_not_found",
  "repair_state",
  "repair_parts_available",
  "repair_invoice_setup",
  "repair_diagnosis_only",
  "repair_approval_required",
  "repair_approval_chronology",
  "repair_charge_approval_required",
  "reorder_changed",
  "marketplace_hold",
  "quote_not_found",
  "quote_expired",
  "invoice_not_found",
  "count_below_reserved",
  "count_rate_missing",
  "count_review_required",
  "count_discrepancy_pending",
  "count_lease_busy",
  "count_lease_expired",
  "count_lease_required",
  "count_lease_closed",
  "count_lease_clock",
  "count_baseline_changed",
  "count_baseline_superseded",
  "count_attempt_exists",
  "count_recount_unavailable",
  "count_recount_conflict",
  "count_guard_configuration",
  "count_reservation_blocked",
  "transfer_not_found",
  "transfer_not_retryable",
  "transfer_rehearsal_disabled",
  "bom_not_found",
  "bom_mismatch",
  "bom_not_approved",
  "work_order_state",
  "build_return_changed",
  "build_serial_unsupported",
  "assembly_inspection_state",
  "assembly_inspection_serial",
  "assembly_dispatch_inspection",
  "assembly_dispatch_serial",
  "work_order_not_found",
  "review_not_found",
  "datev_batch_not_found",
  "datev_configuration",
  "datev_file_integrity",
  "pos_result_not_found", "pos_shift_conflict", "pos_payment_mismatch", "pos_basket_unavailable", "pos_order_ambiguous", "order_not_found",
  "terminal_duplicate",
  "warehouse_expansion_restricted",
  "datev_empty",
  "return_quantity_conflict",
  "return_quarantine_unavailable",
  "payables_configuration",
  "supplier_payment_draft_mismatch",
  "supplier_payment_invoice_changed",
  "authentication_required",
  "permission_denied",
  "company_inactive",
  "import_empty_rows",
  "validation_error",
  "product_not_found",
  "location_not_found",
  "serial_not_found",
  "zero_cost_forbidden",
  "valuation_mismatch",
  "receipt_rate_missing",
  "receipt_exceeds_order",
  "supplier_order_changed",
  "pick_reservation_changed",
  "supplier_credit_review_required",
  "stock_in_use",
  "unit_mismatch",
  "idempotency_conflict",
  "last_owner",
  "member_not_found",
  "already_member",
  "invitation_invalid",
  "invitation_not_found",
  "duplicate_product",
  "duplicate_location",
  "unit_locked",
  "location_not_empty",
];

const BASE = "/api/method/smartstock.api.v1.";

function csrfToken(): string {
  const win = window as unknown as { csrf_token?: string };
  return win.csrf_token && win.csrf_token !== "{{ csrf_token }}" ? win.csrf_token : "";
}

/** Normalize Frappe's envelope and framework-originated auth and CSRF errors. */
export function toApiError(status: number, body: any): ApiError {
  const error = body?.error;
  if (error?.code && KNOWN.includes(error.code)) {
    return new ApiError(error.code, status, error.message ?? "", error.fields);
  }
  if (status === 401 || status === 403) {
    return new ApiError("authentication_required", status, "Sign in to continue.");
  }
  if (status >= 500) return new ApiError("server", status, "Server error.");
  return new ApiError("unknown", status, "Request failed.");
}

/** A few queries use POST to keep request data out of the URL. They never need a posting retry. */
function serviceFailure(method: "GET" | "POST", name: string, params: Record<string, unknown>, status: number): ApiError {
  if (method === "GET" || ["preview_accounting_batch", "preview_supplier_bill", "export_products",
    "receiving_draft_key", "quote_carrier_label"].includes(name)
    || (name === "import_orders" && ["1", "true"].includes(String(params.dry_run).trim().toLowerCase()))
    || (name === "receiving_supervisors" && params.enabled === undefined)) {
    return status === 0 ? new ApiError("network", status, "Network error.") : new ApiError("server", status, "Server error.");
  }
  if (name === "post_receipt" || (name === "receive_supplier_order" && params.reference)) {
    return new ApiError("receipt_unconfirmed", status, "Receipt not confirmed.");
  }
  const code = params.operation_reference || params.operation_ref ? "operation_unconfirmed" : "change_unconfirmed";
  return new ApiError(code, status, "Submission not confirmed.");
}

export async function call<T>(method: "GET" | "POST", name: string, params: Record<string, unknown>, cache?: RequestCache, signal?: AbortSignal): Promise<{ status: number; data: T }> {
  const clean = Object.fromEntries(
    Object.entries(params).filter(([, v]) => v !== undefined && v !== null && v !== ""),
  );
  const query = method === "GET" ? "?" + new URLSearchParams(clean as Record<string, string>) : "";
  let response: Response;
  try {
    response = await fetch(BASE + name + query, {
      method,
      credentials: "same-origin",
      cache,
      ...(signal ? { signal } : {}),
      headers: {
        Accept: "application/json",
        ...(method === "POST"
          ? { "Content-Type": "application/json", "X-Frappe-CSRF-Token": csrfToken() }
          : {}),
      },
      body: method === "POST" ? JSON.stringify(clean) : undefined,
    });
  } catch {
    throw serviceFailure(method, name, clean, 0);
  }
  let body: any = null;
  try {
    body = await response.json();
  } catch {
    // A non-JSON body falls through to the status mapping.
  }
  if (!response.ok || body?.error) {
    const failure = toApiError(response.status, body);
    if (!failure.uncertain) throw failure;
    throw serviceFailure(method, name, clean, response.status);
  }
  // A truncated or non-JSON success cannot acknowledge a write. Keep its pending reference.
  if (body?.message == null) throw serviceFailure(method, name, clean, response.status);
  return { status: response.status, data: body.message as T };
}

const CATALOG_REVIEW_REASONS = ["invalid_row", "unknown_field", "invalid_field", "existing_value", "repeated_value"] as const;
export interface CatalogImportReview {
  rows: number;
  valid: number;
  errors: { row: number; field: string; message: string; reason?: typeof CATALOG_REVIEW_REASONS[number]; related_row?: number }[];
}

function readCatalogImportReview(data: unknown, expectedRows: number): CatalogImportReview {
  const invalid = () => new ApiError("server", 502, "Invalid catalog review response.");
  const result = data as Partial<CatalogImportReview> | null | undefined;
  if (!result || result.rows !== expectedRows || typeof result.valid !== "number" ||
      !Number.isInteger(result.valid) || result.valid < 0 || result.valid > expectedRows ||
      !Array.isArray(result.errors) || result.errors.length > expectedRows * 7) throw invalid();
  const invalidRows = new Set<number>();
  const errors: CatalogImportReview["errors"] = result.errors.map(entry => {
    if (!entry || !Number.isInteger(entry.row) || entry.row < 1 || entry.row > expectedRows ||
        typeof entry.field !== "string" || !entry.field.trim() || entry.field.length > 64 ||
        typeof entry.message !== "string" || !entry.message.trim() || entry.message.length > 240) throw invalid();
    if (entry.reason !== undefined && !CATALOG_REVIEW_REASONS.includes(entry.reason)) throw invalid();
    if (entry.reason === "repeated_value") {
      if (typeof entry.related_row !== "number" || !Number.isInteger(entry.related_row) ||
          entry.related_row < 1 || entry.related_row >= entry.row) throw invalid();
    } else if (entry.related_row !== undefined) throw invalid();
    invalidRows.add(entry.row);
    return { row: entry.row, field: entry.field, message: entry.message,
      ...(entry.reason !== undefined ? { reason: entry.reason } : {}),
      ...(entry.related_row !== undefined ? { related_row: entry.related_row } : {}) };
  });
  if (invalidRows.size !== expectedRows - result.valid) throw invalid();
  return { rows: expectedRows, valid: result.valid, errors };
}

export interface Capabilities { company_id: string; capabilities: string[] }
export interface Context {
  site_timezone?: string;
  receivables_rehearsal?: true;
  payables_cutoff_rehearsal?: true;
  profitability_rehearsal_order_id?: string;
  order_fulfillment_rehearsal?: true;
  user: { login: string; name: string };
  companies: { company_id: string; name: string; role: string }[];
  company_id?: string;
  capabilities?: string[];
  dashboard_view?: string;
  sales_billing_required?: boolean;
  blind_count_workspace?: boolean;
  pos_enabled?: boolean;
  stock_document_export?: boolean;
  interwarehouse_transfers?: boolean;
  putaway_warehouses?: string[];
  blind_count_review?: boolean;
  assigned_pick_preview?: boolean;
  assigned_pick_reference_issuance?: boolean;
  supplier_price_review?: boolean;
}
export interface AssignedPickLine { sku: string; shelf: string; quantity: number }
export interface AssignedPickPreview { order_id: string; lines: AssignedPickLine[] }
export interface AssignedPickReferenceResult { reference: string; lines: AssignedPickLine[] }
export interface Member { user: string; name: string; role: string; active: boolean; can_receive: boolean; configure_pc?: boolean; assemble_pc?: boolean; pick_orders?: boolean; dispatch_orders?: boolean; enabled: boolean }
export interface CompanyProfile { company_id: string; name: string; legal_name: string; contact_email: string; address: string; notify_dispatch: boolean; max_line_quantity: number; profile_revision: string }
export interface Invitation { invitation_id: string; email: string; role: string; can_receive: boolean; expires_at: string }
export type TrackingMode = "none" | "serial" | "batch" | "serial_batch";
export interface Carton { barcode: string; units: number }
export interface Product { revision?:string; product_id: string; sku: string; name: string; unit_code: string; active: boolean; barcode?: string; tracking?: TrackingMode; carton?: Carton }
export interface OriginalAssembly {
  work_order: string;
  stock_entry: string;
  components: {
    item_code: string;
    warehouse: string;
    quantity: string;
    serial_numbers: string[];
    batch_numbers: string[];
  }[];
}
export interface RepairComponentCheckRequest {
  company_id: string; repair_id: string; host_product_id: string; device_serial: string;
  operation_reference: string; evidence_reference: string; physical_check_confirmed: true;
  components: { slot: string; product_id: string; part_serial: string }[];
}
export interface ObservedComponentSlots {
  display_code?: string;
  component_check_id: string;
  repair_id: string;
  checked_at: string;
  observed_slots: { slot: string; product_id: string; sku: string | null; part_serial: string }[];
}
export interface InventoryTrace {
  product_id: string; kind: "serial" | "batch";
  sku: string; identifier: string; warranty_expiry: string | null; page: number; has_more: boolean;
  original_assembly?: OriginalAssembly | null;
  latest_component_check?: ObservedComponentSlots | null;
  repair_history?: { visits: { repair_id: string; display_code?: string; received_date: string; status: Repair["status"] }[]; has_more: boolean } | null;
  installation_history?: { checks: (Pick<RepairInstallation, "installation_id" | "part_serial" | "stock_entry" | "stock_issue_state"> & { repair_id: string; display_code?: string; recorded_date: string })[];
    has_more: boolean } | null;
  next_after_movement?: string | null;
  movements: { movement_id: string; posting_date: string; posting_datetime?: string | null; warehouse: string; voucher_type: string; voucher_no: string; quantity: string; invoices: string[]; work_order: string | null }[];
}
export interface PortalAccount { account_id: string; company: string; customer: string }
export interface PortalShipment { shipment_id: string | null; delivery_note: string; invoice: string | null; status: string }
export interface PortalOrder { order_id: string; display_code?: string; reference: string; status: string; lines: { sku: string; quantity: number }[]; shipments: PortalShipment[]; return_requests: { request_id: string; delivery_note: string; status: string }[] }
export interface PortalContact { grant_id: string; user: string; active: boolean }
export interface PortalReturn { name: string; delivery_note: string; reason: string; status: string }
export interface Repair { display_code?: string; repair_id: string; customer_id: string; device: string; serial_number: string; intake_condition: string; diagnosis: string | null; status: "received" | "in_repair" | "ready" | "returned"; invoice: string | null }
export type RepairApprovalRequest = {
  company_id: string;
  repair_id: string;
  operation_reference: string;
  approved_at: string;
  channel: "in_person" | "phone" | "email" | "written";
  evidence_reference: string;
  currency: string;
  max_gross: string;
  parts: { product_id: string; quantity: number }[];
};
export interface RepairApprovalSummary {
  approval_id: string;
  max_gross: string;
  currency: string;
  parts: { product_id: string; sku: string | null; quantity: number }[];
}
export interface RepairInstallation {
  installation_id: string; issue_activity_id: string; stock_entry: string; device_serial: string;
  part_serial: string; evidence_reference: string; recorded_by: string; recorded_at: string;
  stock_issue_state: "posted" | "cancelled" | "unverified";
}
export interface RepairInstallationRequest {
  company_id: string; repair_id: string; issue_activity_id: string; operation_reference: string;
  part_serial: string; evidence_reference: string; physical_check_confirmed: true;
}
export interface RepairReplacementCandidate {
  slot: string; observed_before_serial: string; installed_serial: string;
  before_check_id: string; after_check_id: string;
}
export interface RepairReplacementRequest {
  company_id: string; repair_id: string; installation_id: string; before_check_id: string; after_check_id: string;
  operation_reference: string; slot: string; removed_serial: string; evidence_reference: string;
  physical_replacement_confirmed: true;
}
export interface RepairReplacement {
  replacement_id: string; installation_id: string; before_check_id: string; after_check_id: string;
  slot: string; removed_serial: string; installed_serial: string; evidence_reference: string;
  recorded_by: string; recorded_at: string; stock_issue_state: RepairInstallation["stock_issue_state"];
}
export type RepairDetail = Repair & { customer_phone?: string | null; invoice_summary?: (SaleTotal & {items: {name: string; quantity: number}[]}) | null; replacements?: RepairReplacement[]; installations?: RepairInstallation[]; requires_approval: boolean; current_approval: RepairApprovalSummary | null; parts_cost: string; labor_cost: string; currency: string; activities: ({ activity_id: string; kind: "parts"; stock_entry: string; product_id: string; sku?: string | null; quantity: number; stock_issue_state?: "posted" | "cancelled" | "unverified"; part_serial?: string } | { activity_id: string; kind: "labor"; minutes: number; hourly_cost: string })[] };
type PortalScope = { account_id: string; order_id: string; shipment_id?: string };
export interface SupplierPayableChoices {
  company_id: string; search: string; business_date: string; has_more: boolean;
  suppliers: { supplier_id: string; display_name: string }[];
}
export interface SupplierPayableSnapshot {
  company_id: string; supplier_id: string; as_of: string;
  invoices: { voucher: string; currency: string; due_date: string; billed: string;
    allocated_payments: string; allocated_credits: string; outstanding: string }[];
  unallocated_advances: { voucher: string; currency: string; unused: string }[];
  unallocated_credit_notes: { voucher: string; invoice: string; currency: string; unused: string }[];
}

export interface OrderProfitabilityRehearsal {
  company_id: string;
  order_id: string;
  currency: string;
  net_revenue: string | null;
  net_cogs: string | null;
  gross_profit: string | null;
  gross_profit_pct: string | null;
  net_carrier_cost: string | null;
  contribution_after_freight: string | null;
  contribution_pct: string | null;
  missing_sources: ("revenue" | "cost" | "carrier")[];
  rehearsal_only: true;
}

export interface ReceivablesRehearsal {
  company_id: string;
  as_of: string;
  customer_id: string;
  invoices: { voucher: string; currency: string; due_date: string; billed: string; allocated_payments: string;
    allocated_credits: string; outstanding: string }[];
  unallocated_receipts: { voucher: string; currency: string; unused: string }[];
  unallocated_credit_notes: { voucher: string; invoice: string; currency: string; unused: string }[];
}
export interface SalesCustomer { phone?: string | null; customer_id: string; display_name: string; destination_country: string }
export interface SalesPriceList { price_list_id: string; revision?: string; title: string; prices: Record<string, string>; product_skus?: Record<string, string>; archived_product_ids?: string[] }
export type QuoteSubmission = {
  currency?:string;
  company_id: string;
  customer_id: string;
  valid_until: string;
  price_list_id?: string;
  operation_ref?: string;
  lines: { product_id: string; quantity: number }[];
};
export interface SalesQuote { locked_rate?: string | null; base_currency?: string; display_code?: string | null; quote_id: string; customer_id: string; price_list_id: string | null; valid_until: string; currency: string; order_id: string | null; total: string; lines: { product_id: string; sku: string; quantity: number; unit_price: string }[] }
export type AssemblyInspectionCheck = { check: string; result: "pass" | "fail"; evidence_reference: string };
export type AssemblyInspectionRequest = {
  company_id: string;
  order_id: string;
  operation_reference: string;
  device_serial: string;
  checks: AssemblyInspectionCheck[];
};
export interface AssemblyInspection {
  work_order: string | null;
  can_record: boolean;
  latest: null | {
    inspection_id: string;
    device_serial: string;
    passed: boolean;
    serial_status?: "matched" | "mismatch" | "unverified";
    recorded_at: string;
    checks: AssemblyInspectionCheck[];
  };
}
export interface Build {
  work_order: string;
  status: "released" | "picked" | "paused" | "return_pending" | "completed" | "cancelled";
  can_cancel: boolean;
  return_revision?: string;
  skus?: Record<string, string>;
  finished_sku?: string;
  finished_serials?: string[];
  reserved_serials?: string[];
  replacement?: { shelf: string; serial: string } | null;
  required_parts?: { sku: string; quantity: number; serials: string[] }[];
  components: { item_code: string; quantity: number; serials: string[] }[];
  shortages: { item_code: string; missing: number }[];
  failures: { item_code: string; serial: string; reason: string; replacement_serial: string | null }[];
}
type BuildRequest = { company_id: string; work_order: string };
type ComponentAction = BuildRequest & { item_code: string; serial: string; operation_reference: string };

export interface SaleTotal { total: string; currency: string }
export interface Order extends PaymentBalance { sale?: SaleTotal | null; ready_for_pickup?: boolean; display_code?: string; order_source?:string; recipient_name?:string; customer_phone?:string; notes?:string; currency?:string; order_id: string; channel?: string; external_order_id: string; seller_account: string; marketplace: string; status: string; marketplace_hold?: string | null; sales_order: string | null; build?: Build | null; work_order?: string | null; sales_invoice?: string | null; credit_note?: string | null; delivery_return?: string | null; partial_return_id?: string | null; shipments?: OrderShipment[]; shortages: { seller_sku: string; missing: number }[]; lines: { seller_sku: string; quantity: number }[] }
export interface FulfillmentRehearsalLine {
  line_number: number;
  sku: string;
  ordered: number;
  shelf_reserved: number;
  staged: number;
  shipped: number;
  unclassified: number;
}
export interface FulfillmentRehearsal {
  company_id: string;
  order_id: string;
  lines: FulfillmentRehearsalLine[];
}

function readFulfillmentRehearsal(data: unknown, company_id: string, order_id: string): FulfillmentRehearsal {
  const invalid = () => new ApiError("server", 502, "The fulfillment snapshot could not be verified.");
  const snapshot = data as Partial<FulfillmentRehearsal> | null | undefined;
  if (snapshot?.company_id !== company_id || snapshot.order_id !== order_id ||
      !Array.isArray(snapshot.lines) || snapshot.lines.length < 1 || snapshot.lines.length > 100) throw invalid();
  const whole = (value: unknown): value is number =>
    typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
  const lines = snapshot.lines.map((row, index) => {
    if (!row || typeof row !== "object") throw invalid();
    const { line_number, sku, ordered, shelf_reserved, staged, shipped, unclassified } = row;
    if (line_number !== index + 1 || typeof sku !== "string" || !sku.trim() ||
        !whole(ordered) || ordered === 0 || !whole(shelf_reserved) || !whole(staged) ||
        !whole(shipped) || !whole(unclassified)) throw invalid();
    // Subtract only verified whole units from a non-negative balance.
    let remainder = ordered;
    for (const units of [shelf_reserved, staged, shipped, unclassified]) {
      if (units > remainder) throw invalid();
      remainder -= units;
    }
    if (remainder !== 0) throw invalid();
    return { line_number, sku, ordered, shelf_reserved, staged, shipped, unclassified };
  });
  return { company_id, order_id, lines };
}

export interface OrderShipment { shipment_id: string; delivery_note: string; sales_invoice: string | null; status: string; return_id: string | null; delivery_return: string | null; lines: (ReturnLine & { sku: string })[] }
export interface CarrierLabel { carrier: string; quote_expired?: boolean; status: "quoted" | "requesting" | "needs_review" | "rejected" | "ready"; rate_id: string; amount: string; currency: string; service: string; reference: string | null; transaction_id: string | null; tracking_number: string | null }
type ShipmentScope = { company_id: string; order_id: string; shipment_id?: string };
export interface ReturnLine { item_code: string; quantity: number; serial_numbers?: string[]; batches?: Record<string, number> }
export interface ReturnOption {
  item_code: string; sku: string; quantity: number; tracking?: "serial" | "batch"; serial_numbers?: string[];
  batches?: { batch_id: string; batch_number: string; quantity: number }[];
}
export type ReturnInspectionAcknowledgement = {
  status: string; order_id: string; return_id: string | null; delivery_return: string;
  disposition: "restock" | "scrap"; credit_note: string | null;
};
export interface ShipmentReturn { return_id: string | null; delivery_return: string; posting_date: string; credit_note: string | null; disposition: "restock" | "scrap" | null; stock_entry: string | null; lines: { sku: string; quantity: number; serial_numbers?: string[]; batch_numbers?: string[] }[] }
export interface BillingDetails { country: string; buyer_type: "b2b" | "b2c"; name: string; vat_id?: string; verification_reference?: string }
export interface InboxEvent {
  id: string;
  view: "receiving" | "orders" | "catalog" | "repairs" | "finance" | "warehouse";
  kind?: "order" | "repair" | "purchase" | "receipt" | "export" | "lowStock" | "quarantine" | "sync";
  label: string;
  time: string;
  status?: string;
  customer?: string | null;
  sku?: string;
  delivery?: string;
  shelf?: string;
  record?: string;
  query?: string;
  product?: string;
  available?: string;
  minimum?: number;
  quantity?: string;
  invoice?: string;
  reason?: string | null;
  start?: string;
  end?: string;
  source?: string;
}
export interface Invoice extends PaymentBalance { base_currency?:string; base_total?:string; exchange_rate?:string; order_id: string; shipment_id?: string | null; invoice: string; delivery_note: string; currency: string; total: string; net_total?: string; tax_total?: string; billing?: BillingDetails | null; synchronization: InvoiceSync; lines: { item_code: string; quantity: number; rate: string; amount: string; serial_numbers?: string[]; batch_numbers?: string[] }[] }
export interface InvoiceSync { status: string; destination: string; external_reference?: string | null; last_failure_code?: string | null }
export interface Invoice extends PaymentBalance { base_currency?:string; base_total?:string; exchange_rate?:string; order_id: string; invoice: string; delivery_note: string; currency: string; total: string; net_total?: string; tax_total?: string; billing?: BillingDetails | null; synchronization: InvoiceSync; lines: { item_code: string; quantity: number; rate: string; amount: string; serial_numbers?: string[]; batch_numbers?: string[] }[] }
export interface CurrencyInfo {base_currency:string; sales_currency:string; purchase_currency:string; currencies:string[]; rate?:string}
export interface CommerceSettings extends CurrencyInfo {provider:string; country:string; tax_template:string; templates:string[]; delimiter:string; columns:{key:string; title:string; enabled:boolean}[]}
export interface BatchSummary {invoice_count:number; credit_count:number; totals:{currency:string;net:string;tax:string;total:string}[]; base_total:string; base_currency:string; skipped:string[]; issues:{invoice:string;field:string;options:string[]}[]}
export interface QuickProduct {product_id:string;sku:string;name:string;unit_price:string|null;shelves:{warehouse:string;code:string;available:number}[]}
export interface QuickCustomer {customer_id:string;display_name:string;phone:string}
export interface DatevBatch { provider?:string; file_format?:string; summary?:BatchSummary; batch_id: string; period_start: string; period_end: string; status: "prepared" | "accepted" | "rejected" | "voided"; decision_reference: string | null; row_count: number; file_sha256: string }
export interface OperationsSummary { company_id: string; business_date: string; period_start: string; period_end: string; sales: { currency: string; total: string; base_total?:string; base_currency?:string }[]; purchases: { currency: string; total: string; base_total?:string; base_currency?:string }[]; orders_waiting: number; supplier_orders_waiting: number; stock: { on_hand: string; reserved: string; unavailable: string; value: string | null; currency: string } }
export interface ManufacturingOverview {
  currency: string;
  work_orders: {
    work_order: string; sku: string; status: string; quantity: string; produced_quantity: string;
    planned_start: string | null; planned_end: string | null; planned_material: string | null; actual_material: string | null;
    planned_labor: string; actual_labor: string; additional_cost: string;
    operations: { job_card: string; operation: string; workstation: string; from_time: string; to_time: string }[];
  }[];
  capacity: { workstation: string; date: string; scheduled_minutes: string; capacity_minutes: string }[];
}
export interface AuditRow { name: string; creation: string; action: string; actor: string; target_user: string }
export interface PickLine { reservation_id?: string; sku: string; name: string; location_code: string; location_id: string; quantity: number; requires_serials?: boolean; serial_numbers?: string[] }
export interface ImportResult { dry_run: boolean; rows: number; orders_new: number; orders_duplicate: number; orders_review: number; preview_missing_order_refs?: string[]; problems_total?: number; problems: { row: number; reason: string; detail?: string; order_id?: string }[] }
export interface ImportReview { review_id: string; external_order_id: string; row: number; reason: string; detail: string; source_ref: string }
export interface Supplier { supplier_id: string; name: string; email: string; active: boolean }
export interface ReorderRule { product_id: string; sku: string; supplier_id: string; supplier: string | null; minimum: number; target: number; lead_days: number; available: string; incoming: number; suggested: number }
export interface SupplierReceipt { location_id?: string | null; stock_entry: string; reference: string | null; warehouse_name: string | null; location_code: string | null;
  posted_cost?: { amount: string; currency: string }; posted_cost_unavailable?: true;
  bill_preview_lines?: { receipt_line_id: string; quantity: number; unit_rate: string; sku?: string | null }[];
  lines: { product_id: string; sku: string | null; quantity: number; serial_numbers?: string[] }[] }
export interface SupplierBillPreview { order_id: string; currency: string; receipt_subtotal: string; posted: false;
  lines: { receipt_line_id: string; stock_entry: string; quantity: number; unit_rate: string; subtotal: string }[] }
export type SupplierInvoiceLotEvidence = { order_id: string; scope: "linked_invoice_only" } & (
  { status: "unverified" | "no_native_invoice" }
  | { status: "verified"; purchase_invoice: string; currency: string;
      lines: { receipt_line_id: string; stock_entry: string; item_code: string; sku?: string | null; quantity: number; unit_rate: string;
        posted_on?: string | null; shelf_code?: string | null }[] });
export interface SupplierPriceSnapshot { order_id: string; product_id: string; currency: string; open_units: number; unit_rate: string; price_revision: number; pending_proposal_id?: string; }
export interface SupplierPriceProposalRequest { company_id: string; order_id: string; product_id: string; operation_reference: string;
  expected_currency: string; expected_open_units: number; expected_unit_rate: string; expected_price_revision: number;
  proposed_unit_rate: string; reason: string; }
export interface SupplierPriceProposal { proposal_id: string; order_id: string; product_id: string; currency: string; open_units: number;
  current_unit_rate: string; proposed_unit_rate: string; price_revision: number; status: "pending" | "approved"; }
export interface SupplierPriceReview { proposal_id: string; order_id: string; product_id: string; sku?: string | null; currency: string;
  open_units: number; current_unit_rate: string; proposed_unit_rate: string; price_revision: number;
  reason: string; proposed_by: string; state: "pending" | "approved" | "unavailable"; }
export interface SupplierPartialBillReview {
  order_id: string; currency: string; native_preview_available?: true;
  invoices: { purchase_invoice: string; reference: string; amount: string; outstanding_amount: string }[];
  receipt_lines: { receipt_line_id: string; stock_entry: string; product_id: string;
    received_quantity: number; billed_quantity: number; unbilled_quantity: number; unit_rate: string }[];
}
export type SupplierNativeBillPreview = SupplierBillPreview & { native_grand_total: string; posted: false };
export interface SupplierOrder { partial_bill_review_available?: boolean; currency?:string; base_total?:string; base_currency?:string; exchange_rate?:string; order_id: string; supplier_id: string; supplier: string; product_id: string; quantity: number; lines: { product_id: string; quantity: number; has_serial_no?: boolean; has_batch_no?: boolean; received_quantity?: number; remaining_quantity?: number; sku?: string | null; product_name?: string | null; agreed_unit_rate?: string }[]; agreed_currency?: string; agreement_unavailable?: boolean; status: string; location_id: string | null; stock_entry: string | null; return_stock_entry?: string | null; receipt_stock_entries?: string[]; invoice_amount: string | null; invoice_reference: string | null; invoice_voided?: boolean; purchase_invoice?: string | null; purchase_credit?: string | null; payment_entry?: string | null; outstanding_amount?: string | null; payments?: { payment_entry: string; reference: string | null; posting_date: string; amount: string }[] }
export interface Warehouse { warehouse_id: string; name: string; active: boolean; locations: number }
type BlindCountCompany = { company_id: string };
export type BlindCountSelection = BlindCountCompany & { location_id: string; product_id: string };
export type BlindCountBaseline = BlindCountCompany & { baseline_id: string };
export type BlindCountStart = BlindCountSelection & { operation_reference: string };
export type BlindCountSave = BlindCountBaseline & { operation_reference: string; quantity: number };
export type BlindCountState = "active" | "idle_warning" | "expired" | "not_acquired" | "closed" | "changed";
export type BlindCountScope = Omit<BlindCountSelection, "company_id"> & {
  warehouse_id: string; warehouse_name: string; location_code: string; location_label: string; sku: string; unit_code: "pcs";
};
export type BlindRecountReadiness =
  | { state: "required"; scope: BlindCountScope }
  | { state: "not_required" | "recorded" | "changed" | "superseded" };
export type BlindRecountLookup =
  | { state: "required"; scope: BlindCountScope; baseline_id: string }
  | Exclude<BlindRecountReadiness, { state: "required" }>;
export type BlindCountReview =
  | { state: "independent_review" | "investigation_required"; scope: BlindCountScope;
      expected_quantity: number; first_quantity: number; recount_quantity: number; final_quantity?: number; zero_adjustment_rehearsed?: true;
      reservation_context?: { reserved_quantity: number; shortfall_quantity?: number } }
  | { state: "first_count_required" | "recount_required" | "matched" | "baseline_changed" };
export type BlindCountReviewLookup = BlindCountReview | { state: "not_found" };
export interface StockCount { count_id: string; location_id: string; product_id: string; system_quantity: number; counted_quantity: number; difference: number; stock_entry: string | null; replayed: boolean; quantity_now?: number; warehouse_name?: string | null; location_code?: string | null; sku?: string | null }
export interface ShelfRow { location_id: string; warehouse_id: string; location_code: string; label: string; active: boolean }
export interface Location { location_id: string; warehouse_id: string; warehouse_name: string; location_code: string; label: string; active: boolean }
export interface Balance {
  product_id: string; sku: string; unit_code: string; name?: string; total_quantity: string; reserved_quantity: string; available_quantity: string;
  locations: { location_id: string; warehouse_id: string; location_code: string; quantity: string }[];
}
type BalancePage = { balances: Balance[]; page: number; page_size: number; total: number };

export function isStockQuantity(value: unknown): boolean {
  // ERPNext emits decimal text. Never let a blank string become a real zero.
  return typeof value === "string" && value.length <= 64 && value.trim() === value &&
    /^-?\d+(?:\.\d+)?$/.test(value);
}

function verifiedBalancePage(result: BalancePage, requestedPage: number): BalancePage {
  if (result?.page !== requestedPage || !Number.isSafeInteger(result.page_size) || result.page_size < 1 ||
      !Number.isSafeInteger(result.total) || result.total < 0 || !Array.isArray(result.balances) ||
      !result.balances.every(balance => !!balance &&
        [balance.total_quantity, balance.reserved_quantity, balance.available_quantity].every(isStockQuantity) &&
        Array.isArray(balance.locations) && balance.locations.every(location => !!location && isStockQuantity(location.quantity)))) {
    throw new ApiError("server", 502, "Product balances did not match the requested page or quantity format.");
  }
  return result;
}

export interface ShelfItem {
  product_id: string | null; sku: string; name: string; unit_code: string;
  quantity: string; reserved_quantity: string; available_quantity: string;
}
export interface ShelfTotals { lines: number; on_hand: string; reserved: string; available: string }
export interface ShelfContentsRow {
  location_id: string; location_code: string; label: string;
  warehouse_id: string; warehouse_name: string; active: boolean;
  items: ShelfItem[]; totals: ShelfTotals;
}
export interface SupplierRma {
  unit_key: string; sku: string; serial_no?: string; batch_no?: string; quantity: number;
  status: "isolated" | "sent" | "replaced" | "credited";
  receipt?: string; supplier_name?: string;
  options?: { receipt: string; supplier_name: string }[];
}
export interface ShelfContents {
  supplier_rmas?: SupplierRma[];
  shelves: ShelfContentsRow[];
  staging: { warehouse: string; items: ShelfItem[]; totals: ShelfTotals } | null;
  totals: ShelfTotals & { shelves: number; unavailable?: string };
  page: number; page_size: number; total: number;
}
export interface Movement {
  movement_id: string; posted_at: string; posted_at_site?: string; type: string; operation_ref: string | null;
  actor: string | null; product_id: string; sku?: string; warehouse_id: string; warehouse_name?: string;
  location_id: string; location_code?: string; unit: string; quantity: string;
}
export interface Page<K extends string, T> { page: number; page_size: number; total: number; items?: T; [key: string]: unknown }
export interface DeliveryLine {
  id: string; revision: number; assignee: string; request: ReceiptRequest; result: ReceiptResult | null;
  history: { actor: string; target: string; reason: string; time: string; action: string }[];
}
export interface DeliveryScope { company_id: string; warehouse: string; delivery: string }
export interface ReceiptCost {
  unit_cost?: string; purchase_currency?: string; purchase_order?: string; purchase_order_item?: string; confirm_zero_cost?: true;
}
export interface ReceiptRequest extends ReceiptCost {
  company_id: string; product_id: string; warehouse_id: string; location_id: string;
  operation_ref: string; quantity: string; expected_unit_code: string; serial_numbers?: string[]; batch_number?: string;
}
export interface ReceiptResult {
  sku?: string;
  movement_id: string; operation_ref: string; product_id: string; warehouse_id: string;
  location_id: string; quantity: string; unit: string; posted_at: string; serial_numbers?: string[]; batch_number?: string;
}

/** Frappe's logout method ends the site session. Unverified against a live site until CI runs it. */
async function logout(): Promise<void> {
  const response = await fetch("/api/method/logout", {
    method: "POST",
    credentials: "same-origin",
    headers: { Accept: "application/json", "X-Frappe-CSRF-Token": csrfToken() },
  });
  if (!response.ok && response.status!==401) throw new ApiError("server",response.status,"Logout failed");
}

/** Site sign-in. Frappe answers 401 for a wrong password. Reload afterwards so the page carries a CSRF token. */
async function login(usr: string, pwd: string): Promise<void> {
  let response: Response;
  try {
    response = await fetch("/api/method/login", {
      method: "POST",
      credentials: "same-origin",
      headers: { Accept: "application/json", "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({ usr, pwd }),
    });
  } catch {
    throw new ApiError("network", 0, "Network error.");
  }
  if (response.status === 401 || response.status === 403) throw new ApiError("invalid_login", response.status, "Invalid login.");
  if (!response.ok) throw new ApiError("server", response.status, "Server error.");
}

/** Frappe's reset_password emails a link. It is unverified against a live site: the UI never says whether the account exists. */
async function requestReset(user: string): Promise<void> {
  try {
    const response = await fetch("/api/method/frappe.core.doctype.user.user.reset_password", {
      method: "POST",
      credentials: "same-origin",
      headers: { Accept: "application/json", "Content-Type": "application/json" },
      body: JSON.stringify({ user }),
    });
    if (response.status >= 500) throw new ApiError("server", response.status, "Server error.");
  } catch (e) {
    if (e instanceof ApiError) throw e;
    throw new ApiError("network", 0, "Network error.");
  }
}

export interface Preference { revision:number; value:Record<string,unknown> }
export type PCPart = { product_id: string; quantity: number };
export interface PCWorkspace {
  customers: {name:string; display_name:string}[];
  devices: {product_id:string; sku:string; price:number}[];
  base: string;
  products: { product_id: string; sku: string; name: string; available: number; cost?: number | null }[];
  orders: { order_id: string; display_code?: string; reference: string; sku: string; customer: string; price: number; currency: string; locked_rate?: string; base_currency?: string; components: PCPart[]; build?: Build }[];
}
export interface ReceiptTerms {
  base: string; exchange_rate: string; can_confirm: boolean;
  orders: { name: string; row_id: string; supplier: string; remaining: number; unit_cost: number; currency: string; conversion_rate: number }[];
}
export interface Warranty {
  sku: string; device: string; serial: string; returns: string[];
  sales: { name: string; customer_name: string; posting_date: string; expiry?: string; days?: number; coverage: string; delivery: string }[];
  build?: { work_order: string; order_id: string; display_code?: string; components: { sku: string; serial_numbers: string[]; quantity: string }[]; changes: {serial: string; reason?: string}[] };
  repairs?: { visits: { repair_id: string; display_code?: string; received_date: string; status: string }[] };
  installations?: { checks: { part_serial: string }[] };
}
export const api = {
  receiptTerms: (company_id: string, warehouse_id: string, product_id: string, currency?: string) =>
    call<ReceiptTerms>("GET", "receipt_terms", { company_id, warehouse_id, product_id, ...(currency ? { currency } : {}) }).then(r => r.data),
  createPCOrder: (body:{company_id:string;customer_id:string;product_id:string;operation_ref:string}) =>
    call<{order_id:string}>("POST","create_pc_order",body).then(r=>r.data),
  pcWorkspace: (company_id: string) => call<PCWorkspace>("GET", "pc_workspace", { company_id }).then(r => r.data),
  lookupSerial: (company_id: string, serial: string) => call<Warranty>("GET", "lookup_serial", { company_id, serial }).then(r => r.data),
  currencies: (company_id:string,currency?:string) => call<CurrencyInfo>("GET","get_currency_rate",{company_id,currency}).then(r=>r.data),
  quickCustomers: (company_id:string,search:string) => call<{customers:QuickCustomer[]}>("GET","search_sales_customers",{company_id,search}).then(r=>r.data.customers),
  quickProducts: (company_id:string,search:string,currency:string) => call<{products:QuickProduct[];rate:string}>("GET","search_order_products",{company_id,search,currency}).then(r=>r.data),
  directOrder: (body:Record<string,unknown>) => call<Pick<Order,"display_code"|"order_id"|"status"|"sales_order"|"shortages">>("POST","create_direct_order",body).then(r=>r.data),
  accountingSettings: (company_id:string) => call<CommerceSettings>("GET","get_accounting_settings",{company_id}).then(r=>r.data),
  saveAccounting: (body:Record<string,unknown>) => call<CommerceSettings>("POST","save_accounting_settings",body).then(r=>r.data),
  previewAccounting: (body:Record<string,unknown>) => call<BatchSummary>("POST","preview_accounting_batch",body).then(r=>r.data),
  exportAccounting: (body:Record<string,unknown>) => call<DatevBatch>("POST","create_accounting_batch",body).then(r=>r.data),
  accountingBatches: (company_id:string, batch_id?:string) => call<{batches:DatevBatch[]}>("GET","list_accounting_batches",{company_id, batch_id}).then(r=>r.data),
  accountingFile: (company_id:string,batch_id:string) => call<{filename:string;file_base64:string}>("GET","download_accounting_batch",{company_id,batch_id}).then(r=>r.data),
  decideAccounting: (body:Record<string,unknown>) => call<DatevBatch>("POST","decide_accounting_batch",body).then(r=>r.data),
  inbox: (company_id:string) =>
    call<{events:InboxEvent[]}>("GET","inbox",{company_id}).then(r=>r.data.events),
  preference: (company_id:string,category:string) =>
    call<Preference>("GET","workspace_preference",{company_id,category}).then(r=>r.data),
  savePreference: (company_id:string,category:string,revision:number,value:Record<string,unknown>) =>
    call<Preference>("POST","save_workspace",{company_id,category,revision,value}).then(r=>r.data),
  backlog: (company_id: string) =>
    call<{ company_id: string; days: { day: string; orders: number; purchases: number; captured: string }[] }>(
      "GET", "backlog_history", { company_id }, "no-store",
    ).then(({ data }) => {
      if (data?.company_id !== company_id || !Array.isArray(data.days)) {
        throw new ApiError("server", 502, "Backlog history did not match the requested company.");
      }
      return data.days;
    }),
  repairs: (company_id: string, page = 1, serial_number = "", search?:string) =>
    call<{ repairs: Repair[]; page: number; has_more: boolean; diagnosis_only: boolean }>("GET", "list_repairs", { company_id, page, serial_number, search }).then((r) => r.data),
  repairDetail: (company_id: string, repair_id: string) =>
    call<RepairDetail>("GET", "repair_detail", { company_id, repair_id }, "no-store").then((r) => r.data),
  repairIntakeResult: (company_id: string, operation_reference: string) =>
    call<{ repair_id: string | null; display_code?: string }>("GET", "repair_intake_result", { company_id, operation_reference }).then((r) => r.data),
  receiveRepair: (body: { company_id: string; customer_id: string; device: string; serial_number: string; intake_condition: string; operation_reference: string }) =>
    call<Repair>("POST", "receive_repair", body).then((r) => r.data),
  recordRepairApproval: (body: RepairApprovalRequest) =>
    call<{ approval_id: string }>("POST", "record_repair_approval", body).then((r) => r.data),
  updateRepair: (body: { company_id: string; repair_id: string; status: Repair["status"]; diagnosis?: string }) =>
    call<Repair>("POST", "update_repair", body).then((r) => r.data),
  recordRepairComponentCheck: (body: RepairComponentCheckRequest) =>
    call<{ component_check_id: string; repair_id: string; operation_reference: string }>("POST", "record_repair_component_check", { ...body }).then((r) => r.data),
  recordRepairInstallation: (body: RepairInstallationRequest) =>
    call<{ installation_id: string }>("POST", "record_repair_installation", { ...body }).then((r) => r.data),
  repairReplacementCandidates: (company_id: string, repair_id: string, installation_id: string) =>
    call<{ repair_id: string; installation_id: string; candidates: RepairReplacementCandidate[] }>("GET", "repair_replacement_candidates",
      { company_id, repair_id, installation_id }, "no-store").then((r) => r.data),
  recordRepairReplacement: (body: RepairReplacementRequest) =>
    call<{ replacement_id: string; repair_id: string; installation_id: string; operation_reference: string }>("POST", "record_repair_replacement", { ...body }).then((r) => r.data),
  issueRepairPart: (body: { company_id: string; repair_id: string; product_id: string; location_id: string; quantity: number; operation_reference: string; part_serial?: string }) =>
    call<{ activity_id: string; stock_entry: string; part_serial?: string }>("POST", "issue_repair_part", body).then((r) => r.data),
  recordRepairLabor: (body: { company_id: string; repair_id: string; minutes: number; hourly_cost: string; operation_reference: string }) =>
    call<{ activity_id: string }>("POST", "record_repair_labor", body).then((r) => r.data),
  issueRepairInvoice: (body: { company_id: string; repair_id: string; fee: string; billing?: BillingDetails }) =>
    call<Invoice>("POST", "issue_repair_invoice", body).then((r) => r.data),
  printRepairInvoice: (company_id: string, repair_id: string) =>
    call<{ html: string }>("GET", "print_repair_invoice", { company_id, repair_id, locale: locale.value }).then((r) => r.data.html),
  portalAccounts: () => call<{ accounts: PortalAccount[] }>("GET", "portal_accounts", {}).then((r) => r.data),
  portalOrders: (account_id: string, page: number, search?:string) =>
    call<{ orders: PortalOrder[]; page: number; has_more: boolean }>("GET", "portal_orders", { account_id, page, search }).then((r) => r.data),
  portalRepairs: (account_id: string, page: number, search?:string) =>
    call<{ repairs: (Pick<Repair, "repair_id" | "display_code" | "device" | "serial_number" | "status" | "invoice"> & { reference: string })[]; page: number; has_more: boolean }>("GET", "portal_repairs", { account_id, page, search }).then((r) => r.data),
  portalRepairInvoice: (account_id: string, repair_id: string) =>
    call<{ pdf_base64: string }>("GET", "portal_repair_invoice", { account_id, repair_id, locale: locale.value }).then((r) => r.data),
  portalDocument: (scope: PortalScope, kind: "invoice" | "delivery_note") =>
    call<{ pdf_base64: string }>("GET", "portal_document", { ...scope, kind, format: "pdf", locale: locale.value }).then((r) => r.data),
  portalWarranties: (scope: PortalScope) =>
    call<{ devices: { serial: string; warranty_expiry: string | null }[] }>("GET", "portal_warranties", scope).then((r) => r.data),
  requestPortalReturn: (payload: PortalScope & { reason: string }) =>
    call<{ request_id: string; status: string }>("POST", "request_portal_return", payload).then((r) => r.data),
  portalStaffAccess: (company_id: string, customer_id: string) =>
    call<{ contacts: PortalContact[] }>("GET", "portal_staff_access", { company_id, customer_id }).then((r) => r.data),
  setPortalAccess: (payload: { company_id: string; customer_id: string; user: string; active: boolean }) =>
    call<{ grant_id: string; active: boolean }>("POST", "set_portal_access", payload).then((r) => r.data),
  portalStaffReturns: (company_id: string, order_id: string) =>
    call<{ returns: PortalReturn[] }>("GET", "portal_staff_returns", { company_id, order_id }).then((r) => r.data),
  decidePortalReturn: (payload: { company_id: string; order_id: string; request_id: string; status: "authorized" | "rejected" }) =>
    call<{ request_id: string; status: string }>("POST", "decide_portal_return", payload).then((r) => r.data),
  login,
  requestReset,
  logout,
  draftKey: (company_id:string,warehouse:string)=>
    call<{key:string;partition:string}>("POST","receiving_draft_key",{company_id,warehouse}).then(r=>r.data),
  delivery: (scope: DeliveryScope, cache?: RequestCache) =>
    call<{ lines: DeliveryLine[]; supervisor: boolean }>("GET", "delivery_lines", {...scope}, cache).then(r => r.data),
  changeLine: (scope: DeliveryScope, change: Record<string, unknown>) =>
    call<DeliveryLine>("POST", "change_delivery_line", {...scope, ...change}).then(r => r.data),
  supervisors: (company_id: string, user: string, warehouse?: string, enabled?: number) =>
    call<{ assignments: { warehouse: string; label: string; enabled: boolean }[] }>("POST", "receiving_supervisors", {company_id,user,warehouse,enabled}).then(r => r.data.assignments),
  saveDashboard: (company_id: string, view: string) =>
    call<{ dashboard_view: string }>("POST", "set_dashboard_view", { company_id, view }),
  context: (company_id?: string) => call<Context>("GET", "context", { company_id }).then((r) => r.data),
  products: (company_id: string, search?: string, exact = false, signal?: AbortSignal) =>
    call<{ products: Product[]; total: number }>(
      "GET", "list_products", { company_id, search, exact: exact ? 1 : undefined, active: 1, page_size: 100 }, undefined, signal,
    ).then((r) => r.data),
  locations: (company_id: string, search?: string, page=1) =>
    call<{ locations: Location[]; total: number }>("GET", "list_locations", { company_id, search, page, page_size: 100 }).then((r) => r.data),
  balances: (company_id: string, search?: string, page = 1) =>
    call<BalancePage>("GET", "list_balances", { company_id, search, page, page_size: 100 }, "no-store")
      .then(r => verifiedBalancePage(r.data, page)),
  advanceRma: (company_id: string, unit_key: string, status: string, receipt?: string) =>
    call("POST", "advance_supplier_rma", { company_id, unit_key, status, receipt }),
  shelfContents: (company_id: string, search?: string, page=1,warehouse_id?:string, location_id?: string) =>
    call<ShelfContents>("GET", "list_shelf_contents", { company_id, warehouse_id, location_id, search, page, page_size: 100 }, "no-store").then((r) => r.data),
  movements: (company_id: string, page = 1, product_id?: string) =>
    call<{ movements: Movement[]; page: number; page_size: number; total: number }>(
      "GET", "list_movements", { company_id, page, page_size: 10, product_id }, "no-store",
    ).then((r) => r.data),
  members: (company_id: string) =>
    call<{ members: Member[]; total: number }>("GET", "list_members", { company_id }).then((r) => r.data),
  updateMember: (body: { company_id: string; user: string; role?: string; active?: number; can_receive?: number; configure_pc?: number; assemble_pc?: number; pick_orders?: number; dispatch_orders?: number }) =>
    call<Member>("POST", "update_member", body).then((r) => r.data),
  catalog: (company_id: string, search?: string, active?: 1, page = 1) =>
    call<{ products: Product[]; total: number }>("GET", "list_products", { company_id, search, active, page, page_size: 100 }).then((r) => r.data),
  validateCatalogImport: (company_id: string, rows: DraftCatalogRow[], signal?: AbortSignal) => {
    const expectedRows = rows.length;
    if (expectedRows < 1 || expectedRows > 500) {
      return Promise.reject(new ApiError("validation_error", 400, "Select a catalog file with 1 to 500 rows."));
    }
    return call<unknown>("POST", "validate_catalog_import", { company_id, rows }, "no-store", signal)
      .then(({ data }) => readCatalogImportReview(data, expectedRows));
  },
  createProduct: (body: { company_id: string; sku: string; name: string; unit_code: string; barcode?: string; tracking?: TrackingMode }) =>
    call<Product>("POST", "create_product", body).then((r) => r.data),
  traceInventory: (company_id: string, product_id: string, kind: string, identifier: string, page: number, after_movement?: string) =>
    call<InventoryTrace>("GET", "trace_inventory", { company_id, product_id, kind, identifier, page, after_movement }, "no-store").then((r) => r.data),
  product: (company_id: string, product_id: string) =>
    call<Product & { approved_rate: string | null; sales_rate?: string | null }>("GET", "get_product", { company_id, product_id }, "no-store").then((r) => r.data),
  exportProducts: (company_id:string,product_ids:string[],locale:string)=>
    call<{file:string}>("POST","export_products",{company_id,product_ids,locale}).then(r=>r.data.file),
  updateProduct: (body: { revision?:string; company_id: string; product_id: string; name?: string; barcode?: string; carton?: Carton; approved_rate?: string; sales_rate?: string; active?: number }) =>
    call<Product>("POST", "update_product", body).then((r) => r.data),
  orders: (company_id: string, page = 1, order_reference = "", status = "", search?:string, stage?:string, pageSize = 100) =>
    call<{ orders: Order[]; total: number; page?: number; page_size?: number }>("GET", "list_orders", {
      company_id, page, page_size: pageSize, order_reference, status, search, stage,
    }).then((r) => r.data),
  waitingOrderPreview: (company_id: string) => {
    const pageSize = 5;
    const stages = new Set(["imported", "shortage", "confirmed", "assembling", "picking", "picked",
      "partially_dispatched", "return_pending", "return_inspection"]);
    type PreviewRow = Pick<Order, "order_id" | "external_order_id" | "seller_account" | "marketplace" | "status">;
    return call<{ company_id: string; stage: string; orders: PreviewRow[]; total: number; page: number; page_size: number }>(
      "GET", "list_orders", { company_id, page: 1, page_size: pageSize, stage: "waiting" }, "no-store",
    ).then(({ data }) => {
      if (data?.company_id !== company_id || data.stage !== "waiting" || data.page !== 1 || data.page_size !== pageSize
          || !Number.isSafeInteger(data.total) || data.total < 0 || !Array.isArray(data.orders)
          || data.orders.length > pageSize || data.orders.some(row => !row || !stages.has(row.status)
            || typeof row.order_id !== "string" || !row.order_id || typeof row.external_order_id !== "string")) {
        throw new ApiError("server", 502, "Waiting orders did not match the requested company and scope.");
      }
      return { orders: data.orders, total: data.total };
    });
  },
  orderById: (company_id: string, order_id: string) =>
    call<{ orders: Order[]; total: number; page?: number; page_size?: number }>("GET", "list_orders", {
      company_id, order_id, page: 1, page_size: 1,
    }, "no-store").then(r => r.data),
  cancellationOrderLookup: (company_id: string, order_reference: string) =>
    call<{ orders: Order[] }>("GET", "list_orders", { company_id, order_reference }, "no-store").then(r => r.data),
  sales: (company_id: string, search?:string) =>
    call<{ business_date: string; pricing?: Record<string, {cost: number | null; price: number | null}>; customers: SalesCustomer[]; price_lists: SalesPriceList[]; quotes: SalesQuote[] }>("GET", "list_sales", { company_id, search }).then((r) => r.data),
  orderFulfillmentRehearsal: (company_id: string, order_id: string, signal?: AbortSignal) =>
    call<unknown>("GET", "order_fulfillment_rehearsal", { company_id, order_id }, "no-store", signal)
      .then(({ data }) => readFulfillmentRehearsal(data, company_id, order_id)),
  orderProfitabilityRehearsal: (company_id: string, order_id: string) =>
    call<OrderProfitabilityRehearsal>("GET", "order_profitability_rehearsal", { company_id, order_id }, "no-store").then(r => r.data),
  supplierPayablesChoices: (company_id: string, search = "") =>
    call<SupplierPayableChoices>("GET", "supplier_payables_rehearsal_options", { company_id, search }, "no-store").then(r => r.data),
  supplierPayablesSnapshot: (company_id: string, supplier_id: string, as_of: string) =>
    call<SupplierPayableSnapshot>("GET", "supplier_payables_rehearsal",
      { company_id, supplier_id, as_of, credit_view: "1" }, "no-store").then(r => r.data),
  receivablesRehearsalOptions: (company_id: string, search = "") =>
    call<{ company_id: string; search: string; business_date: string; has_more: boolean; customers: Pick<SalesCustomer, "customer_id" | "display_name">[] }>(
      "GET", "customer_receivables_rehearsal_options", { company_id, search }, "no-store").then(r => r.data),
  receivablesRehearsal: (company_id: string, customer_id: string, as_of: string) =>
    call<ReceivablesRehearsal>("GET", "customer_receivables_rehearsal", { company_id, customer_id, as_of }, "no-store").then(r => r.data),
  getSalesQuote: (company_id: string, quote_id: string) =>
    call<SalesQuote & { company_id: string }>("GET", "get_sales_quote",
      { company_id, quote_id: quote_id.trim().toLowerCase() }, "no-store",
    ).then(({ data }) => {
      if (data?.company_id !== company_id || data.quote_id !== quote_id.trim().toLowerCase()) {
        throw new ApiError("server", 502, "The returned quote did not match the selected company and reference.");
      }
      const { quote_id: id, customer_id, price_list_id, valid_until, currency, order_id, total, lines } = data;
      return { quote_id: id, customer_id, price_list_id, valid_until, currency, order_id, total, lines };
    }),
  createSalesCustomer: (body: { company_id: string; display_name: string; shipping_address: string; destination_country: string; buyer_type?: "b2b" | "b2c" }) =>
    call<SalesCustomer>("POST", "create_sales_customer", body).then((r) => r.data),
  salesPriceList: (company_id: string, price_list_id: string) =>
    call<SalesPriceList>("GET", "get_sales_price_list", { company_id, price_list_id }).then((r) => r.data),
  saveSalesPriceList: (body: { company_id: string; title: string; price_list_id?: string; expected_revision?: string; prices: Record<string, string> }) =>
    call<SalesPriceList>("POST", "save_sales_price_list", body).then((r) => r.data),
  createSalesQuote: (body: QuoteSubmission) =>
    call<SalesQuote & { company_id?: string; operation_ref?: string }>("POST", "create_sales_quote", body).then(({ data }) => {
      if (!body.operation_ref) return data;
      if (data?.company_id !== body.company_id || data.operation_ref !== body.operation_ref
          || typeof data.quote_id !== "string" || !data.quote_id.trim()
          || data.customer_id !== body.customer_id || data.valid_until !== body.valid_until
          || (data.price_list_id ?? null) !== (body.price_list_id ?? null)
          || !Array.isArray(data.lines) || data.lines.length !== body.lines.length
          || data.lines.some((line, index) => line?.product_id !== body.lines[index].product_id
            || line.quantity !== body.lines[index].quantity)) {
        throw new ApiError("server", 502, "Quote acknowledgement did not match the pending submission.");
      }
      const { quote_id, customer_id, price_list_id, valid_until, currency, order_id, total, lines } = data;
      return { quote_id, customer_id, price_list_id: price_list_id ?? null, valid_until, currency, order_id, total, lines };
    }),
  convertSalesQuote: (body: { company_id: string; quote_id: string }) =>
    call<SalesQuote>("POST", "convert_sales_quote", body).then((r) => r.data),
  salesQuotePdf: (company_id: string, quote_id: string, language = locale.value) =>
    call<{ company_id: string; quote_id: string; locale: string; pdf_base64: string }>(
      "GET", "print_sales_quote", { company_id, quote_id, format: "pdf", locale: language }, "no-store",
    ).then(({ data }) => {
      if (data?.company_id !== company_id || data.quote_id !== quote_id || data.locale !== language
          || typeof data.pdf_base64 !== "string" || !data.pdf_base64.startsWith("JVBERi0")) {
        throw new ApiError("server", 502, "The PDF did not match the requested quote and language.");
      }
      return { pdf_base64: data.pdf_base64 };
    }),
  importOrders: (body: { company_id: string; seller_account: string; marketplace: string; file_text: string; dry_run: string }) =>
    call<ImportResult>("POST", "import_orders", body).then((r) => r.data),
  importReviews: (company_id: string, page = 1) =>
    call<{ reviews: ImportReview[]; page?: number; page_size?: number; total?: number }>(
      "GET", "list_import_reviews", { company_id, page, page_size: 100 },
    ).then((r) => r.data),
  resolveReview: (body: { company_id: string; review_id: string }): Promise<{ status: string }> =>
    call<{ status: string }>("POST", "resolve_import_review", body).then((r) => r.data),
  suppliers: (company_id: string): Promise<{ suppliers: Supplier[] }> =>
    call<{ suppliers: Supplier[] }>("GET", "list_suppliers", { company_id }).then((r) => r.data),
  addSupplier: (body: { company_id: string; name: string; email: string }): Promise<Supplier> =>
    call<Supplier>("POST", "add_supplier", body).then((r) => r.data),
  supplierReceipts: (company_id: string, order_id: string) =>
    call<{ receipts: SupplierReceipt[] }>("GET", "list_supplier_receipts", { company_id, order_id }, "no-store").then((r) => r.data),
  previewSupplierBill: (body: { company_id: string; order_id: string; lines: { receipt_line_id: string; quantity: number }[] }) =>
    call<SupplierBillPreview>("POST", "preview_supplier_bill", body, "no-store").then((r) => r.data),
  reviewPartialSupplierBills: (company_id: string, order_id: string) =>
    call<SupplierPartialBillReview>("GET", "review_partial_supplier_bills", { company_id, order_id }, "no-store").then(r => r.data),
  previewPartialSupplierBill: (body: { company_id: string; order_id: string; reference: string;
    lines: { receipt_line_id: string; quantity: number }[] }) =>
    call<SupplierNativeBillPreview>("POST", "preview_partial_supplier_bill", body, "no-store").then(r => r.data),
  supplierInvoiceLotEvidence: (company_id: string, order_id: string) =>
    call<SupplierInvoiceLotEvidence>("GET", "supplier_invoice_lot_evidence", { company_id, order_id }, "no-store").then((r) => r.data),
  supplierOrders: (company_id: string): Promise<{ orders: SupplierOrder[]; pricing_currency?: string; amendment_proposals?: true }> =>
    call<{ orders: SupplierOrder[]; pricing_currency?: string; amendment_proposals?: true }>("GET", "list_supplier_orders", { company_id }, "no-store").then((r) => r.data),
  supplierOrderLookup: (company_id: string, order_id: string) =>
    call<{ orders: SupplierOrder[] }>("GET", "list_supplier_orders", { company_id, order_id }, "no-store").then(r => r.data),
  supplierOutstandingPrice: (company_id: string, order_id: string, product_id: string) =>
    call<SupplierPriceSnapshot>("GET", "supplier_outstanding_price", { company_id, order_id, product_id }, "no-store").then((r) => r.data),
  proposeSupplierPrice: (body: SupplierPriceProposalRequest) =>
    call<SupplierPriceProposal>("POST", "propose_supplier_price", { ...body }, "no-store").then((r) => r.data),
  reviewSupplierPriceProposal: (company_id: string, proposal_id: string) =>
    call<SupplierPriceReview>("GET", "review_supplier_price_proposal", { company_id, proposal_id }, "no-store").then((r) => r.data),
  approveSupplierPriceProposal: (body: {company_id: string; proposal_id: string; review_reason: string}) =>
    call<{ proposal_id: string; status: "approved"; price_revision: number }>("POST", "approve_supplier_price_proposal", body, "no-store").then((r) => r.data),
  reorderRules: (company_id: string) =>
    call<{ rules: ReorderRule[] }>("GET", "reorder_rules", { company_id }).then((r) => r.data),
  setReorderRule: (body: { company_id: string; product_id: string; supplier_id: string | null; minimum?: number; target?: number; lead_days?: number }) =>
    call<{ product_id: string }>("POST", "set_reorder_rule", body).then((r) => r.data),
  createReorderDraft: (body: { company_id: string; product_id: string; supplier_id: string; quantity: number; operation_reference: string }) =>
    call<SupplierOrder>("POST", "create_reorder_draft", body).then((r) => r.data),
  createSupplierOrder: (body: { company_id: string; supplier_id: string; operation_reference?: string; product_id?: string; quantity?: number;
    currency?: string; agreed_currency?: string; lines?: { product_id: string; quantity: number; unit_cost?: string; agreed_unit_rate?: string }[] }): Promise<SupplierOrder> =>
    call<SupplierOrder>("POST", "create_supplier_order", body).then((r) => r.data),
  receiveSupplierOrder: (body: { company_id: string; order_id: string; location_id: string; lines?: { product_id: string; quantity: number; serial_numbers?: string[]; batch_number?: string }[]; reference?: string }) =>
    call<SupplierOrder & { receipt_stock_entry?: string; receipt_company_id?: string; receipt_reference?: string | null }>(
      "POST", "receive_supplier_order", body,
    ).then((r) => r.data),
  reverseSupplierOrder: (body: { company_id: string; order_id: string; action: "cancel" | "return";
    expected_status: "draft" | "partial" | "received"; stock_entry: string | null;
    invoice_reference: string | null; payment_entry?: string | null }): Promise<SupplierOrder> =>
    call<SupplierOrder>("POST", "reverse_supplier_order", body).then((r) => r.data),
  recordSupplierInvoice: (body: { company_id: string; order_id: string; amount: string; reference: string }): Promise<SupplierOrder> =>
    call<SupplierOrder>("POST", "record_supplier_invoice", body).then((r) => r.data),
  recordSupplierPayment: (body: { company_id: string; order_id: string; amount: string; reference: string; expected_invoice?: string }) =>
    call<SupplierOrder>("POST", "record_supplier_payment", body).then((r) => r.data),
  printBuildPickList: (company_id: string, work_order: string) => {
    const language = locale.value;
    return call<{ document: string; html: string; scope: {
      company_id: string; work_order: string; locale: string;
    } }>("GET", "print_build_pick_list", { company_id, work_order, locale: language }, "no-store").then(({ data }) => {
      if (data?.document !== "build_pick_list" || data.scope?.company_id !== company_id || data.scope.work_order !== work_order
          || data.scope.locale !== language || typeof data.html !== "string" || !data.html.trim()) {
        throw new ApiError("server", 502, "The parts list did not match the selected work order.");
      }
      return data.html;
    });
  },
  dailyReceipts: (company_id: string, day: string) =>
    call<{ day: string; totals: DailyReceipt[] }>("GET", "daily_receipts", { company_id, day }, "no-store").then(r => r.data),
  recordCustomerPayment: (body: CustomerPayment) =>
    call<PaymentBalance & { payment_entry: string }>("POST", "record_customer_payment", { ...body }).then(r => r.data),
  issueInvoice: (body: { company_id: string; order_id: string; operation_reference: string; billing?: BillingDetails; shipment_id?: string }) =>
    call<Invoice>("POST", "issue_invoice", body).then((r) => r.data),
  getInvoice: (company_id: string, order_id: string, shipment_id?: string) => call<Invoice>("GET", "get_invoice", { company_id, order_id, shipment_id }, "no-store").then((r) => r.data),
  printInvoice: (company_id: string, order_id: string, shipment_id: string | undefined, invoice: string) => {
    const language = locale.value;
    return call<{ document: string; html: string; scope: {
      company_id: string; order_id: string; shipment_id: string | null; invoice: string; locale: string;
    } }>("GET", "print_invoice", { company_id, order_id, shipment_id, locale: language }, "no-store").then(({ data }) => {
      if (data?.document !== "invoice" || data.scope?.company_id !== company_id || data.scope.order_id !== order_id
          || data.scope.shipment_id !== (shipment_id ?? null) || data.scope.invoice !== invoice || data.scope.locale !== language
          || typeof data.html !== "string" || !data.html.trim()) {
        throw new ApiError("server", 502, "The printout did not match the selected invoice and shipment.");
      }
      return data.html;
    });
  },
  stockReport: (company_id: string) =>
    call<{ company_id: string; filename: string; csv: string; rows: number }>("GET", "stock_report_csv", { company_id }, "no-store").then((r) => r.data),
  previewBlindCount: (scope: BlindCountSelection) =>
    call<BlindCountScope>("GET", "preview_blind_count_scope", scope, "no-store").then((r) => r.data),
  startBlindCount: (body: BlindCountStart) =>
    call<{ baseline_id: string; state: Exclude<BlindCountState, "changed"> }>("POST", "start_blind_count", body).then((r) => r.data),
  blindCountStatus: (scope: BlindCountBaseline) =>
    call<{ state: BlindCountState }>("GET", "blind_count_status", scope, "no-store").then((r) => r.data),
  findBlindRecount: (scope: BlindCountSelection) =>
    call<BlindRecountLookup>("GET", "find_blind_recount", scope, "no-store").then((r) => r.data),
  blindRecountStatus: (scope: BlindCountBaseline) =>
    call<BlindRecountReadiness>("GET", "blind_recount_status", scope, "no-store").then((r) => r.data),
  resumeBlindCount: (body: BlindCountBaseline) =>
    call<{ state: "active" }>("POST", "resume_blind_count", body).then((r) => r.data),
  saveFirstBlindCount: (body: BlindCountSave) =>
    call<{ attempt_id: string }>("POST", "save_first_blind_count", body).then((r) => r.data),
  findBlindCountReview: (scope: BlindCountSelection) =>
    call<BlindCountReviewLookup>("GET", "find_blind_count_review", scope, "no-store").then((r) => r.data),
  previewBlindCountReview: (scope: BlindCountBaseline) =>
    call<BlindCountReview>("GET", "preview_blind_count_review", scope, "no-store").then((r) => r.data),
  saveBlindRecount: (body: BlindCountSave) =>
    call<{ attempt_id: string }>("POST", "save_blind_recount", body).then((r) => r.data),
  countStock: (body: { company_id: string; location_id: string; product_id: string; counted_quantity: number; operation_reference: string }) =>
    call<StockCount & { company_id: string; operation_reference: string }>("POST", "count_stock", body).then((r) => r.data),
  listCounts: (company_id: string) => call<{ counts: StockCount[] }>("GET", "list_counts", { company_id }).then((r) => r.data),
  retryTransfer: (body: { company_id: string; invoice: string; operation_reference: string; earlier_posting?: "posted" | "not_posted"; external_reference?: string }) =>
    call<InvoiceSync & { invoice: string }>("POST", "retry_transfer", body).then((r) => r.data),
  returnableItems: (company_id: string, order_id: string, shipment_id?: string) =>
    call<{ company_id: string; order_id: string; shipment_id: string | null; lines: ReturnOption[] }>(
      "GET", "returnable_items", { company_id, order_id, shipment_id }, "no-store",
    ).then(({ data }) => {
      if (data?.company_id !== company_id || data.order_id !== order_id ||
        data.shipment_id !== (shipment_id ?? null) || !Array.isArray(data.lines)) {
        throw new ApiError("server", 502, "Could not verify the return items for this order and shipment.");
      }
      return { lines: data.lines };
    }),
  returnHistory: (company_id: string, order_id: string, shipment_id?: string) =>
    call<{ returns: ShipmentReturn[] }>("GET", "return_history", { company_id, order_id, shipment_id }, "no-store").then((r) => r.data),
  returnShipment: (body: { company_id: string; order_id: string; operation_reference: string; shipment_id?: string; lines?: ReturnLine[] }) =>
    call<{ order_id: string; delivery_note: string; delivery_return: string; status: string; credit_note: string | null }>("POST", "return_shipment", body).then((r) => r.data),
  returnLocations: (company_id: string) =>
    call<{ locations: Pick<Location, "location_id" | "location_code" | "warehouse_name">[] }>("GET", "return_locations", { company_id }).then((r) => r.data),
  inspectReturn: (body: { company_id: string; order_id: string; operation_reference: string; disposition: "restock" | "scrap"; location_id?: string; return_id?: string; shipment_id?: string }) =>
    call<ReturnInspectionAcknowledgement>("POST", "inspect_return", body).then((r) => r.data),
  datevBatches: (company_id: string, batch_id?: string) =>
    call<{ batches: DatevBatch[] }>("GET", "list_datev_batches", { company_id, batch_id }, "no-store").then((r) => r.data),
  createDatevBatch: (body: { company_id: string; period_start: string; period_end: string }) =>
    call<DatevBatch>("POST", "create_datev_batch", body).then((r) => r.data),
  downloadDatevBatch: (company_id: string, batch_id: string) =>
    call<{ filename: string; file_base64: string }>("GET", "download_datev_batch", { company_id, batch_id }).then((r) => r.data),
  decideDatevBatch: (body: { company_id: string; batch_id: string; status: "accepted" | "rejected" | "voided"; reference: string }) =>
    call<DatevBatch>("POST", "decide_datev_batch", body).then((r) => r.data),
  operationsSummary: (company_id: string, period_start?: string, period_end?: string) =>
    call<OperationsSummary>("GET", "operations_summary", { company_id, period_start, period_end }, "no-store").then(({ data }) => {
      const businessDate = data?.business_date;
      const expectedStart = period_start ?? (typeof businessDate === "string" ? businessDate.slice(0, 8) + "01" : undefined);
      const expectedEnd = period_end ?? businessDate;
      if (data?.company_id !== company_id || typeof businessDate !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(businessDate)
          || data.period_start !== expectedStart || data.period_end !== expectedEnd) {
        throw new ApiError("server", 502, "Operations summary did not match the requested company and period.");
      }
      return data;
    }),
  manufacturingOverview: (company_id: string, period_start: string, period_end: string) =>
    call<ManufacturingOverview & { company_id: string; period_start: string; period_end: string }>(
      "GET", "manufacturing_overview", { company_id, period_start, period_end }, "no-store",
    ).then(({ data }) => {
      if (data?.company_id !== company_id || data.period_start !== period_start || data.period_end !== period_end
          || !Array.isArray(data.work_orders) || !Array.isArray(data.capacity)) {
        throw new ApiError("server", 502, "Manufacturing plan did not match the requested company and period.");
      }
      const { currency, work_orders, capacity } = data;
      return { currency, work_orders, capacity } satisfies ManufacturingOverview;
    }),
  manufacturingBoms: (company_id: string, search?: string) =>
    call<{ boms: { name: string; item_name: string }[] }>("GET", "manufacturing_boms", { company_id, search }).then((r) => r.data),
  scheduleBuild: (body: { company_id: string; bom: string; quantity: number; planned_start: string; operation_reference: string }) =>
    call<typeof body & { work_order: string | null; status: string; shortages: { item_code: string; missing: number }[] }>(
      "POST", "schedule_build", body,
    ).then(({ data }) => {
      if (data?.company_id !== body.company_id || data.operation_reference !== body.operation_reference
          || data.bom !== body.bom || data.quantity !== body.quantity || data.planned_start !== body.planned_start
          || !Array.isArray(data.shortages)
          || (data.status === "released" ? typeof data.work_order !== "string" || !data.work_order.trim()
            : data.status !== "awaiting_stock" || data.work_order !== null)) {
        throw new ApiError("server", 502, "Build acknowledgement did not match the pending release.");
      }
      const { work_order, status, shortages } = data;
      return { work_order, status, shortages };
    }),
  operationsAudit: (company_id: string, page: number) =>
    call<{ company_id: string; rows: AuditRow[]; page: number; page_size: number; total: number }>(
      "GET", "operations_audit", { company_id, page }, "no-store",
    ).then(({ data }) => {
      if (data?.company_id !== company_id || data.page !== page || !Number.isSafeInteger(data.page_size)
          || data.page_size < 1 || !Number.isSafeInteger(data.total) || data.total < 0
          || !Array.isArray(data.rows) || data.rows.length > data.page_size) {
        throw new ApiError("server", 502, "Audit history did not match the requested company and page.");
      }
      return data;
    }),
  stockAgeing: (company_id: string, as_of: string) =>
    call<{ company_id: string; as_of: string; filename: string; csv: string }>("GET", "stock_ageing_csv", { company_id, as_of }, "no-store").then((r) => r.data),
  recordAssemblyInspection: (body: AssemblyInspectionRequest) =>
    call<{ inspection_id: string; passed: boolean }>("POST", "record_assembly_inspection", body).then((r) => r.data),
  latestAssemblyInspection: (company_id: string, order_id: string) =>
    call<AssemblyInspection>("GET", "latest_assembly_inspection", { company_id, order_id }).then((r) => r.data),
  failBuildComponent: (body: ComponentAction & { reason: string }) =>
    call<Build>("POST", "fail_build_component", body).then((r) => r.data),
  replaceBuildComponent: (body: ComponentAction) =>
    call<Build>("POST", "replace_build_component", body).then((r) => r.data),
  cancelBuild: (body: BuildRequest) =>
    call("POST", "cancel_build", body),
  confirmBuildReturn: (body: BuildRequest & { inspected: true; return_revision?: string }) =>
    call("POST", "confirm_build_return", body),
  assembleOrder: (body: { company_id: string; order_id: string; components?: PCPart[]; save_only?: boolean }) =>
    call<{ order_id: string; status: string; work_order: string | null; skus?: Record<string, string>; shortages: { item_code: string; missing: number }[] }>("POST", "assemble_order", body).then((r) => r.data),
  pickBuild: (body: BuildRequest & { operation_reference: string; serial_numbers: string[] }) =>
    call<{ work_order: string; status: string }>("POST", "pick_build", body).then((r) => r.data),
  buildCompletionOptions: (company_id: string, work_order: string) =>
    call<{ serial_mode: "none" | "serial" | "unsupported" }>("GET", "build_completion_options", { company_id, work_order }).then((r) => r.data),
  completeBuild: (body: { company_id: string; work_order: string; operation_reference: string; device_serial?: string }) =>
    call<{ work_order: string; status: string; device_serial?: string }>("POST", "complete_build", body).then((r) => r.data),
  confirmOrder: (body: { company_id: string; order_id: string }) =>
    call<{ order_id: string; status: string }>("POST", "confirm_order", body).then((r) => r.data),
  cancelOrder: (body: { company_id: string; order_id: string }) =>
    call<{ order_id: string; status: string }>("POST", "cancel_order", body).then((r) => r.data),
  assignedPickList: (company_id: string, reference: string) =>
    call<{ order_id: string; external_order_id: string; display_code?: string; status: string; lines: PickLine[]; picked?: PickLine[] }>(
      "GET", "assigned_pick_list", { company_id, reference }, "no-store",
    ).then((r) => r.data),
  assignedPickByReference: (company_id: string, reference: string) =>
    call<AssignedPickReferenceResult>("GET", "assigned_pick_by_reference", { company_id, reference }, "no-store").then((r) => r.data),
  issueAssignedPickReference: (company_id: string, order_id: string) =>
    call<{ reference: string; expires_in: number }>("POST", "issue_assigned_pick_reference", { company_id, order_id }).then((r) => r.data),
  assignedPickPreview: (company_id: string, order_id: string) =>
    call<AssignedPickPreview>("GET", "assigned_pick_preview", { company_id, order_id }, "no-store").then((r) => r.data),
  pickList: (company_id: string, order_id: string) =>
    call<{ company_id: string; order_id: string; lines: PickLine[]; picked?: PickLine[] }>(
      "GET", "get_pick_list", { company_id, order_id }, "no-store",
    ).then(({ data }) => {
      if (data?.company_id !== company_id || data.order_id !== order_id || !Array.isArray(data.lines)
          || (data.picked !== undefined && !Array.isArray(data.picked))) {
        throw new ApiError("server", 502, "Could not verify the pick list for this order.");
      }
      return { lines: data.lines, ...(data.picked === undefined ? {} : { picked: data.picked }) };
    }),
  printDocument: (company_id: string, order_id: string, document: "pick_list" | "delivery_note", shipment_id?: string, delivery_note?: string) => {
    const language = locale.value;
    const query = { company_id, order_id, shipment_id, locale: language };
    if (document === "pick_list") {
      return call<{ document: string; html: string; scope: { company_id: string; order_id: string; locale: string } }>(
        "GET", "print_pick_list", { company_id, order_id, locale: language }, "no-store",
      ).then(({ data }) => {
        if (data?.document !== "pick_list" || data.scope?.company_id !== company_id || data.scope.order_id !== order_id
            || data.scope.locale !== language || typeof data.html !== "string" || !data.html.trim()) {
          throw new ApiError("server", 502, "The pick list did not match the selected order.");
        }
        return data.html;
      });
    }
    return call<{ document: string; html: string; scope: {
      company_id: string; order_id: string; shipment_id: string | null; delivery_note: string; locale: string;
    } }>("GET", "print_delivery_note", query, "no-store").then(({ data }) => {
      if (data?.document !== "delivery_note" || data.scope?.company_id !== company_id || data.scope.order_id !== order_id
          || data.scope.shipment_id !== (shipment_id ?? null) || data.scope.locale !== language
          || typeof data.scope.delivery_note !== "string" || !data.scope.delivery_note.trim()
          || (delivery_note !== undefined && data.scope.delivery_note !== delivery_note)
          || typeof data.html !== "string" || !data.html.trim()) {
        throw new ApiError("server", 502, "The delivery note did not match the selected order and shipment.");
      }
      return data.html;
    });
  },
  confirmPick: (body: { company_id: string; order_id: string; picked?: { reservation_id?: string; location_id: string; sku: string; quantity: number; serial_numbers?: string[] }[] }) =>
    call<{ status: string }>("POST", "confirm_pick", body).then((r) => r.data),
  shipmentOptions: (company_id: string, order_id: string) =>
    call<{ company_id: string; order_id: string; lines: (ReturnLine & { sku: string })[] }>(
      "GET", "shipment_options", { company_id, order_id }, "no-store",
    ).then(({ data }) => {
      if (data?.company_id !== company_id || data.order_id !== order_id || !Array.isArray(data.lines)) {
        throw new ApiError("server", 502, "Could not verify the remaining items for this order.");
      }
      return { lines: data.lines };
    }),
  carrierLabel: (scope: ShipmentScope) =>
    call<{ carriers: string[]; label: CarrierLabel | null; test_mode: boolean }>("GET", "carrier_label", { ...scope }, "no-store").then((r) => r.data),
  quoteCarrierLabel: (body: ShipmentScope & { carrier: string; recipient: Record<string, string>; parcel: Record<string, string> }) =>
    call<CarrierLabel>("POST", "quote_carrier_label", body).then((r) => r.data),
  purchaseCarrierLabel: (body: ShipmentScope & { rate_id: string }) =>
    call<CarrierLabel>("POST", "purchase_carrier_label", body).then((r) => r.data),
  reconcileCarrierLabel: (body: ShipmentScope & { transaction_id?: string }) =>
    call<CarrierLabel & { label_url: string | null }>("POST", "reconcile_carrier_label", body).then((r) => r.data),
  dispatchResult: (company_id: string, order_id: string, operation_reference: string) =>
    call<{ company_id: string; order_id: string; operation_reference: string } &
      ({ status: "unconfirmed" } | { status: "recorded"; shipment_id: string; delivery_note: string })>(
      "GET", "dispatch_result", { company_id, order_id, operation_reference }, "no-store",
    ).then(({ data }) => {
      if (data?.company_id !== company_id || data.order_id !== order_id || data.operation_reference !== operation_reference ||
          (data.status !== "unconfirmed" && !(data.status === "recorded" &&
            typeof data.shipment_id === "string" && data.shipment_id.trim() &&
            typeof data.delivery_note === "string" && data.delivery_note.trim()))) {
        throw new ApiError("server", 502, "Could not verify the shipment confirmation.");
      }
      return data;
    }),
  dispatchOrder: (body: { company_id: string; order_id: string; operation_reference?: string; lines?: ReturnLine[] }) =>
    call<{ status: string; delivery_note: string; company_id?: string; order_id?: string;
      operation_reference?: string; shipment_id?: string }>("POST", "dispatch_order", body).then(({ data }) => {
      // A success response is not enough to discard a retry reference: it must
      // acknowledge this persisted shipment. An uncertain reply keeps retries idempotent.
      if (body.operation_reference && (data?.company_id !== body.company_id || data.order_id !== body.order_id ||
          data.operation_reference !== body.operation_reference ||
          typeof data.shipment_id !== "string" || !data.shipment_id.trim() ||
          typeof data.delivery_note !== "string" || !data.delivery_note.trim())) {
        throw new ApiError("server", 502, "Could not verify the shipment confirmation.");
      }
      return data;
    }),
  confirmReturn: (body: { company_id: string; order_id: string }) =>
    call<{ status: string }>("POST", "confirm_return", body).then((r) => r.data),
  warehouses: (company_id: string) =>
    call<{ warehouses: Warehouse[] }>("GET", "list_warehouses", { company_id }).then((r) => r.data),
  createWarehouse: (body: { company_id: string; name: string }) =>
    call<Warehouse>("POST", "create_warehouse", body).then((r) => r.data),
  shelves: (company_id: string, warehouse_id: string) =>
    call<{ warehouse_id: string; locations: ShelfRow[] }>("GET", "list_company_locations", { company_id, warehouse_id }, "no-store").then((r) => r.data),
  createShelf: (body: { company_id: string; warehouse_id: string; location_code: string; label?: string }) =>
    call<ShelfRow>("POST", "create_location", body).then((r) => r.data),
  updateShelf: (body: { company_id: string; location_id: string; label?: string; active?: number }) =>
    call<ShelfRow>("POST", "update_location", body).then((r) => r.data),
  profile: (company_id: string) =>
    call<CompanyProfile>("GET", "get_company_profile", { company_id }).then((r) => r.data),
  saveProfile: (body: { company_id: string; legal_name: string; contact_email: string; address: string;
    notify_dispatch?: boolean; max_line_quantity?: number; expected_revision?: string }) =>
    call<CompanyProfile>("POST", "update_company_profile", body).then((r) => r.data),
  setNotifications: (body: { company_id: string; notify_dispatch: boolean }): Promise<{ notify_dispatch: boolean }> =>
    call<{ notify_dispatch: boolean }>("POST", "set_notifications", body).then((r) => r.data),
  setOrderLimit: (body: { company_id: string; max_line_quantity: number }): Promise<{ max_line_quantity: number }> =>
    call<{ max_line_quantity: number }>("POST", "set_order_limit", body).then((r) => r.data),
  transferOwnership: (body: { company_id: string; user: string }) =>
    call<{ company_id: string; owner: string; previous_owner: string }>("POST", "transfer_ownership", body).then((r) => r.data),
  invitations: (company_id: string) =>
    call<{ invitations: Invitation[] }>("GET", "list_invitations", { company_id }).then((r) => r.data),
  invite: (body: { company_id: string; email: string; role: string; can_receive?: number }) =>
    call<Invitation & { accept_path: string }>("POST", "create_invitation", body).then((r) => r.data),
  revokeInvitation: (body: { company_id: string; invitation_id: string }) =>
    call<{ invitation_id: string; status: string }>("POST", "revoke_invitation", body).then((r) => r.data),
  acceptInvitation: (token: string) =>
    call<{ company_id: string; role: string }>("POST", "accept_invitation", { token }).then((r) => r.data),
  receiptResult: (company_id: string, warehouse_id: string, operation_ref: string) =>
    call<{ status: "unconfirmed" } | { status: "recorded"; receipt: ReceiptResult }>(
      "GET", "receipt_result", { company_id, warehouse_id, operation_ref }, "no-store",
    ).then((r) => r.data),
  postReceipt: async (request: ReceiptRequest) => {
    const response = await call<ReceiptResult>("POST", "post_receipt", { ...request });
    const { movement_id, operation_ref } = response.data;
    if (operation_ref !== request.operation_ref || typeof movement_id !== "string" || !movement_id.trim()) {
      throw new ApiError("receipt_unconfirmed", response.status, "Missing or mismatched receipt acknowledgement.");
    }
    return response;
  },
};

export interface DailyReceipt {
  method: "cash" | "card_terminal";
  currency: string;
  count: number;
  amount: string;
  exceptions: number;
}

export interface PaymentBalance {
  terminal_due?: string;
  payment_status?: "unpaid" | "partial" | "paid" | null;
  total_amount?: string | null;
  paid_amount?: string | null;
  outstanding_amount?: string | null;
  currency?: string;
}

export interface CustomerPayment {
  company_id: string;
  order_id: string;
  operation_reference: string;
  amount: string;
  payment_method: "cash" | "bank_transfer" | "check" | "card_terminal";
  terminal_confirmed?: boolean;
  reference_number?: string;
  reference_date?: string;
}
