<script setup lang="ts">
import LabelButton from "./LabelButton.vue";
import { agreedRateFromKeypad, isUnitRate as validAgreedRate } from "./supplier-price-proposal";
import { matchSupplierBill, supplierInvoiceAmountInput, type SupplierBillAttempt } from "./supplier-invoice-readback";
import { matchSupplierPayment, type SupplierPaymentAttempt } from "./supplier-payment-readback";
import { readSupplierReturn, readSupplierReturnHolds, persistSupplierReturnHold, supplierReturnHoldKey, type SupplierReturnTarget } from "./supplier-return-readback";
import { salesPriceInput } from "./sales-price-keypad";
import { normalizeDecimalInput } from "./decimal-input";
import { previewTotalsMatch } from "./bill-preview-totals";
import { useDraft } from "./useDraft";
import CatalogBatch from "./CatalogBatch.vue";
import CatalogImportReview from "./CatalogImportReview.vue";
import RecordTable from "./RecordTable.vue";
import Pager from "./Pager.vue";
import { useListing } from "./useListing";
import CatalogPanel from "./CatalogPanel.vue";
import { computed, reactive, onBeforeUnmount, onMounted, ref, shallowRef, watch } from "vue";
import { api, ApiError, type Product, type ShelfRow, type StockCount, type Supplier, type SupplierOrder, type SupplierBillPreview, type SupplierInvoiceLotEvidence, type SupplierNativeBillPreview, type SupplierReceipt, type TrackingMode, type Warehouse } from "./api";
import ActiveSkuPicker, { type SkuSelection } from "./ActiveSkuPicker.vue";
import InventoryTrace from "./InventoryTrace.vue";
import Replenishment from "./Replenishment.vue";
import { displayDate, locale, t } from "./i18n";
import SerialInput from "./SerialInput.vue";
import SupplierPriceProposal from "./SupplierPriceProposal.vue";
import { parseReceiptLines, type ReceiptInputError } from "./supplier-receipt";
import { loadPriceProposal, priceProposalKey } from "./supplier-price-proposal";
import { directCountQuantity, normalizeUnitDigits, wholeUnitQuantity } from "./unit-quantity";

const props = defineProps<{ userLogin:string; reorder?: string; record?: string; companyId: string; initial?: string; status?: string; importReviewEnabled?: boolean }>();
const emit = defineEmits<{ "session-changed": [error: ApiError] }>();
const products = ref<Product[]>([]);
const productSearch = ref("");
const productQuery = computed(() => productSearch.value.trim());
const productMatches = ref<Product[]>([]);
const productMatchCount = ref(0);
const productSearching = ref(false);
const productSearchError = ref<ApiError | null>(null);
const displayedProducts = computed(() => productQuery.value ? productMatches.value : products.value);
let productSearchRevision = 0;
let productSearchTimer: ReturnType<typeof setTimeout> | undefined;

function scheduleProductSearch(query: string, debounce: boolean) {
  const revision = ++productSearchRevision;
  clearTimeout(productSearchTimer);
  productSearchError.value = null;
  productSearching.value = !!query;
  if (!query) {
    productMatches.value = [];
    productMatchCount.value = 0;
    return;
  }
  const search = async () => {
    try {
      const result = await api.catalog(props.companyId, query);
      if (revision !== productSearchRevision) return;
      productMatches.value = result.products;
      productMatchCount.value = result.total;
    } catch (failure) {
      if (revision === productSearchRevision) productSearchError.value = failure as ApiError;
    } finally {
      if (revision === productSearchRevision) productSearching.value = false;
    }
  };
  if (debounce) productSearchTimer = setTimeout(search, 250);
  else void search();
}
watch(productQuery, (query) => scheduleProductSearch(query, true), { flush: "sync" });
onBeforeUnmount(() => {
  ++productSearchRevision;
  clearTimeout(productSearchTimer);
});
const warehouses = ref<Warehouse[]>([]);
const shelves = ref<ShelfRow[]>([]);
const warehouseId = ref("");
const loadingShelves = ref(false);
const shelfError = ref<ApiError | null>(null);
const canRetryShelves = computed(() => {
  const issue = shelfError.value;
  return issue !== null && (issue.uncertain || issue.status >= 500);
});
let shelfRevision = 0;
const activeShelves = computed(() => loadingShelves.value || shelfError.value
  ? [] : shelves.value.filter((shelf) => shelf.active && shelf.warehouse_id === warehouseId.value));
const hasShelf = (id: string | undefined) => activeShelves.value.some((shelf) => shelf.location_id === id);
const warehouseName = ref("");
const tabs = [
  ["products", "catalogTitle"], ["add", "productAdd"], ["shelves", "shelvesTitle"],
  ["suppliers", "suppliersTitle"], ["orders", "supplierOrdersTitle"],
  ["count", "countTitle"], ["trace", "serialTraceTab"],
] as const;
type CatalogTab = typeof tabs[number][0];
const activeTab = ref<CatalogTab>(props.record || props.reorder ? "orders" : "products");
const loadError = ref<ApiError | null>(null);
const supplierLoadError = ref<ApiError | null>(null);
const errors = reactive<Partial<Record<CatalogTab, ApiError>>>({});
const fieldError = ref("");
// Hardening readback flows assign error.value directly; route that to the
// active tab's error slot so tab-scoped errors (main) keep working.
const error = computed({
  get: () => errors[activeTab.value] ??
    (activeTab.value === "suppliers" || activeTab.value === "orders" ? supplierLoadError.value : null),
  set: (value: ApiError | null) => {
    if (value) errors[activeTab.value] = value;
    else delete errors[activeTab.value];
  },
});

function navigateTabs(event: KeyboardEvent, index: number) {
  const button = event.currentTarget as HTMLButtonElement;
  const forward = getComputedStyle(button).direction === "rtl" ? -1 : 1;
  let next: number;
  switch (event.key) {
    case "Home": next = 0; break;
    case "End": next = tabs.length - 1; break;
    case "ArrowRight": next = index + forward; break;
    case "ArrowLeft": next = index - forward; break;
    default: return;
  }
  event.preventDefault();
  activeTab.value = tabs[(next + tabs.length) % tabs.length][0];
  document.getElementById("catalog-tab-" + activeTab.value)?.focus();
}

const busy = ref(false);
const loaded = ref(false);
const sku = ref("");
const name = ref("");
const barcode = ref("");
const tracking = ref<TrackingMode>("none");
const shelfCode = ref("");
const shelfLabel = ref("");
const countProduct = shallowRef<SkuSelection | null>(null);
const countShelf = ref("");
const countQty = ref("");
const counts = ref<StockCount[]>([]);
const suppliers = ref<Supplier[]>([]);
const supplierName = ref("");
const supplierEmail = ref("");
const supplierOrders = ref<SupplierOrder[]>([]);
const supplierProposalsEnabled = ref(false);
const proposalTarget = ref<{orderId: string; productId: string; sku: string} | null>(null);
function canProposePrice(order: SupplierOrder, line: SupplierOrder["lines"][number]) {
  if (!supplierProposalsEnabled.value || !order.agreed_currency || !line.agreed_unit_rate) return false;
  return (['draft', 'partial'].includes(order.status) && remainingFor(line) > 0)
    || !!loadPriceProposal(priceProposalKey(props.companyId, props.userLogin, order.order_id, line.product_id),
      props.companyId, order.order_id, line.product_id);
}
type VerifiedInvoiceLots = Extract<SupplierInvoiceLotEvidence, { status: "verified" }>;
const invoiceEvidence = ref<{ order: string; invoice: string; state: "loading" | "unverified" | "error" | "ready"; value?: VerifiedInvoiceLots } | null>(null);
let invoiceEvidenceRevision = 0;
onBeforeUnmount(() => { ++invoiceEvidenceRevision; });
async function toggleInvoiceEvidence(order: SupplierOrder) {
  const invoice = order.purchase_invoice;
  if (!invoice) return;
  const revision = ++invoiceEvidenceRevision;
  if (invoiceEvidence.value?.order === order.order_id && invoiceEvidence.value.invoice === invoice && invoiceEvidence.value.state !== "error") {
    invoiceEvidence.value = null;
    return;
  }
  const company = props.companyId;
  const current = () => revision === invoiceEvidenceRevision && company === props.companyId;
  const opened = { order: order.order_id, invoice };
  invoiceEvidence.value = { ...opened, state: "loading" };
  try {
    const read = await api.supplierInvoiceLotEvidence(company, order.order_id);
    if (!current()) return;
    if (read?.order_id !== order.order_id || read.scope !== "linked_invoice_only") {
      invoiceEvidence.value = { ...opened, state: "error" };
    } else if (read.status !== "verified") {
      invoiceEvidence.value = { ...opened, state: "unverified" };
    } else if (read.purchase_invoice === invoice && /^[A-Z]{3}$/.test(read.currency) && read.lines?.length
      && read.lines.every(line => !!line.receipt_line_id && !!line.stock_entry && !!line.item_code && Number.isSafeInteger(line.quantity)
        && line.quantity > 0 && /^\d+(?:\.\d+)?$/.test(line.unit_rate) && Number(line.unit_rate) > 0)) {
      invoiceEvidence.value = { ...opened, state: "ready", value: read };
    } else {
      invoiceEvidence.value = { ...opened, state: "error" };
    }
  } catch {
    if (current()) invoiceEvidence.value = { ...opened, state: "error" };
  }
}
const partialBillReview = shallowRef<{ orderId: string; loading: boolean; data?: Awaited<ReturnType<typeof api.reviewPartialSupplierBills>> } | null>(null);
let partialBillReviewRevision = 0;
let partialNativePreviewRevision = 0;
const partialNativeReference = ref("");
const partialNativeQuantities = ref(new Map<string, string>());
const partialNativePreview = shallowRef<{ state: "invalid" | "pending" | "error" | "ready"; data?: SupplierNativeBillPreview } | null>(null);
function invalidatePartialNativePreview() {
  partialNativePreviewRevision++;
  partialNativePreview.value = null;
}
function resetPartialNativePreview() {
  invalidatePartialNativePreview();
  partialNativeReference.value = "";
  partialNativeQuantities.value.clear();
}
watch(() => props.companyId, () => {
  partialBillReviewRevision++;
  partialBillReview.value = null;
  resetPartialNativePreview();
}, { flush: "sync" });
onBeforeUnmount(() => {
  partialBillReviewRevision++;
  invalidatePartialNativePreview();
});
const validPartialMoney = (value: unknown): value is string => typeof value === "string" && /^\d+(?:\.\d+)?$/.test(value);
const canonicalPartialMoney = (value: string) => value.includes(".") ? value.replace(/0+$/, "").replace(/\.$/, "") : value;
function partialNativeProductLabel(order: SupplierOrder, receiptLine: string) {
  const product = partialBillReview.value?.data?.receipt_lines.find(row => row.receipt_line_id === receiptLine)?.product_id;
  return order.lines.find(row => row.product_id === product)?.sku || product;
}
function setPartialNativeQuantity(lot: string, event: Event) {
  partialNativeQuantities.value.set(lot, (event.target as HTMLInputElement).value);
  invalidatePartialNativePreview();
}
async function previewPartialNativeBill(order: SupplierOrder) {
  const panel = partialBillReview.value;
  const evidence = panel?.data;
  if (panel?.orderId !== order.order_id || evidence?.native_preview_available !== true ||
      partialNativePreview.value?.state === "pending") return;
  const reference = partialNativeReference.value.trim();
  const selected = new Map<string, { quantity: number; stockEntry: string; unitRate: string }>();
  let invalid = !reference || reference.length > 64;
  for (const lot of evidence.receipt_lines) {
    const value = normalizeUnitDigits(partialNativeQuantities.value.get(lot.receipt_line_id) ?? "").trim();
    if (!value || value === "0") continue;
    const quantity = wholeUnitQuantity(value);
    if (quantity == null || quantity <= 0 || quantity > lot.unbilled_quantity) invalid = true;
    else selected.set(lot.receipt_line_id, { quantity, stockEntry: lot.stock_entry, unitRate: lot.unit_rate });
  }
  if (invalid || !selected.size || selected.size > 100) {
    partialNativePreview.value = { state: "invalid" };
    return;
  }
  const company_id = props.companyId, revision = ++partialNativePreviewRevision;
  const current = () => revision === partialNativePreviewRevision && props.companyId === company_id;
  partialNativePreview.value = { state: "pending" };
  try {
    const data = await api.previewPartialSupplierBill({ company_id, order_id: order.order_id, reference,
      lines: [...selected].map(([receipt_line_id, row]) => ({ receipt_line_id, quantity: row.quantity })) });
    if (!current()) return;
    if (data.order_id !== order.order_id || data.currency !== evidence.currency || data.posted !== false ||
        typeof data.native_grand_total !== "string" || !/^[0-9]{1,28}[.][0-9]{2}$/.test(data.native_grand_total) ||
        !Array.isArray(data.lines) || data.lines.length !== selected.size || !previewTotalsMatch(data.lines, data.receipt_subtotal) ||
        new Set(data.lines.map(line => line.receipt_line_id)).size !== selected.size ||
        data.lines.some(line => {
          const expected = selected.get(line.receipt_line_id);
          return !expected || line.stock_entry !== expected.stockEntry || line.quantity !== expected.quantity ||
            !validPartialMoney(line.unit_rate) || canonicalPartialMoney(line.unit_rate) !== canonicalPartialMoney(expected.unitRate) ||
            !validPartialMoney(line.subtotal);
        })) throw new Error("Unverified preview");
    partialNativePreview.value = { state: "ready", data };
  } catch {
    if (current()) partialNativePreview.value = { state: "error" };
  }
}
async function togglePartialBillReview(order: SupplierOrder) {
  if (!order.partial_bill_review_available) return;
  resetPartialNativePreview();
  if (partialBillReview.value?.orderId === order.order_id && (partialBillReview.value.loading || partialBillReview.value.data)) {
    partialBillReviewRevision++;
    partialBillReview.value = null;
    return;
  }
  await readPartialBillReview(order);
}
async function refreshPartialBillAvailability(order: SupplierOrder) {
  if (partialBillReview.value?.orderId !== order.order_id || partialBillReview.value.loading) return;
  invalidatePartialNativePreview();
  partialNativeQuantities.value.clear();
  await readPartialBillReview(order);
}
async function readPartialBillReview(order: SupplierOrder) {
  const revision = ++partialBillReviewRevision;
  const company = props.companyId;
  const current = () => revision === partialBillReviewRevision && company === props.companyId;
  partialBillReview.value = { orderId: order.order_id, loading: true };
  try {
    const data = await api.reviewPartialSupplierBills(company, order.order_id);
    if (!current()) return;
    if (data.order_id !== order.order_id || !/^[A-Z]{3}$/.test(data.currency) || !Array.isArray(data.invoices) ||
        !Array.isArray(data.receipt_lines) ||
        new Set(data.receipt_lines.map(row => row.receipt_line_id)).size !== data.receipt_lines.length ||
        data.invoices.some(row => !row.purchase_invoice || !row.reference || !validPartialMoney(row.amount) || !validPartialMoney(row.outstanding_amount)) ||
        data.receipt_lines.some(row => !row.receipt_line_id || !row.product_id || !row.stock_entry ||
          ![row.received_quantity, row.billed_quantity, row.unbilled_quantity].every(q => Number.isSafeInteger(q) && q >= 0) ||
          row.billed_quantity + row.unbilled_quantity !== row.received_quantity || !validPartialMoney(row.unit_rate))) throw new Error("Unverified summary");
    partialBillReview.value = { orderId: order.order_id, loading: false, data };
  } catch {
    if (current()) partialBillReview.value = { orderId: order.order_id, loading: false };
  }
}
const replenishmentRevision = ref(0);
const supplierHistory = ref<{ orderId: string; rows?: SupplierReceipt[]; error?: ApiError } | null>(null);
let supplierHistoryRevision = 0;
let supplierPreviewRevision = 0;
type PreviewQty = { receipt_line_id: string; quantity: number };
const supplierPreviewChoice = ref<{ entry: string; quantities: Record<string, string>; invalid: boolean } | null>(null);
const supplierPreview = ref<{ entry: string; status: "pending" | "error" | "ready"; value?: SupplierBillPreview } | null>(null);
function clearSupplierPreview() {
  ++supplierPreviewRevision;
  supplierPreview.value = null;
}
function resetSupplierPreview() {
  clearSupplierPreview();
  supplierPreviewChoice.value = null;
}
onBeforeUnmount(() => { ++supplierHistoryRevision; resetSupplierPreview(); });

function closeSupplierHistory(orderId: string) {
  if (supplierHistory.value?.orderId === orderId) {
    ++supplierHistoryRevision;
    resetSupplierPreview();
    supplierHistory.value = null;
  }
}
async function toggleSupplierHistory(orderId: string) {
  if (supplierHistory.value?.orderId === orderId) {
    closeSupplierHistory(orderId);
    return;
  }
  const revision = ++supplierHistoryRevision;
  resetSupplierPreview();
  supplierHistory.value = { orderId };
  try {
    const result = await api.supplierReceipts(props.companyId, orderId);
    if (revision === supplierHistoryRevision) supplierHistory.value = { orderId, rows: result.receipts };
  } catch (failure) {
    if (revision === supplierHistoryRevision) supplierHistory.value = { orderId, error: failure as ApiError };
  }
}

function togglePreviewChoice(receipt: SupplierReceipt) {
  clearSupplierPreview();
  supplierPreviewChoice.value = supplierPreviewChoice.value?.entry === receipt.stock_entry ? null
    : { entry: receipt.stock_entry, quantities: Object.create(null) as Record<string, string>, invalid: false };
}
function editPreviewQuantity(receipt: SupplierReceipt, line: string, value: string) {
  const choice = supplierPreviewChoice.value;
  if (choice?.entry !== receipt.stock_entry) return;
  clearSupplierPreview();
  choice.quantities[line] = value;
  choice.invalid = false;
}
function previewSelectedQuantities(orderId: string, receipt: SupplierReceipt) {
  const choice = supplierPreviewChoice.value;
  if (choice?.entry !== receipt.stock_entry) return;
  const selected: PreviewQty[] = [];
  for (const line of receipt.bill_preview_lines ?? []) {
    const entered = choice.quantities[line.receipt_line_id]?.trim();
    if (!entered) continue;
    const qty = wholeUnitQuantity(entered);
    if (qty === null || qty < 1 || qty > line.quantity) {
      choice.invalid = true;
      return;
    }
    selected.push({ receipt_line_id: line.receipt_line_id, quantity: qty });
  }
  choice.invalid = selected.length === 0;
  if (!choice.invalid) return showSupplierBillPreview(orderId, receipt, selected);
}

async function showSupplierBillPreview(orderId: string, receipt: SupplierReceipt, selected?: PreviewQty[]) {
  if (supplierHistory.value?.orderId !== orderId || !receipt.bill_preview_lines?.length) return;
  const currentCompany = props.companyId;
  const request = ++supplierPreviewRevision;
  const entry = receipt.stock_entry;
  if (!selected) supplierPreviewChoice.value = null;
  const lines = selected ?? receipt.bill_preview_lines.map(({ receipt_line_id, quantity }) => ({ receipt_line_id, quantity }));
  supplierPreview.value = { entry, status: "pending" };
  try {
    const result = await api.previewSupplierBill({ company_id: currentCompany, order_id: orderId, lines });
    if (request !== supplierPreviewRevision || props.companyId !== currentCompany) return;
    const named = new Map(lines.map(line => [line.receipt_line_id, line.quantity]));
    const recordedRates = new Map(receipt.bill_preview_lines.map(line => [line.receipt_line_id, line.unit_rate]));
    const matching = result?.order_id === orderId && result.posted === false && /^[A-Z]{3}$/.test(result.currency)
      && result.currency === receipt.posted_cost?.currency
      && /^\d+\.\d{2}$/.test(result.receipt_subtotal) && result.lines?.length === named.size
      && result.lines.every(line => line.stock_entry === entry && named.get(line.receipt_line_id) === line.quantity
        && recordedRates.get(line.receipt_line_id) === line.unit_rate
        && /^\d+(?:\.\d+)?(?:[eE][+-]?\d+)?$/.test(line.unit_rate)
        && Number.isFinite(Number(line.unit_rate)) && Number(line.unit_rate) > 0
        && /^\d+\.\d{2}$/.test(line.subtotal))
      && new Set(result.lines.map(line => line.receipt_line_id)).size === named.size
      && previewTotalsMatch(result.lines, result.receipt_subtotal);
    supplierPreview.value = matching ? { entry, status: "ready", value: result } : { entry, status: "error" };
  } catch {
    if (request === supplierPreviewRevision && props.companyId === currentCompany) supplierPreview.value = { entry, status: "error" };
  }
}

const orderSupplier = ref("");
const purchaseCurrencies=ref<string[]>([]), purchaseCurrency=ref(""), unitCost=ref("");
onMounted(async()=>{
  try{
    const config=await api.currencies(props.companyId);
    purchaseCurrencies.value=config.currencies;
    if(config.currencies.length>1&&!agreedDraftCurrency.value&&!purchaseCurrency.value&&!pendingLines.value.length)purchaseCurrency.value=config.purchase_currency;
  }catch{ /* Existing approved-rate purchase drafts remain available. */ }
});
const orderProduct = shallowRef<SkuSelection | null>(null);
const orderQty = ref("");
const priceIntakeCurrency = ref("");
const agreedDraftCurrency = ref("");
const orderUnitRate = ref("");
const normalizedAgreedRate = computed(() => agreedRateFromKeypad(orderUnitRate.value));
const pricedDraftUnavailable = computed(() => !!agreedDraftCurrency.value && agreedDraftCurrency.value !== priceIntakeCurrency.value);
watch(() => orderProduct.value?.product_id, () => { orderUnitRate.value = ""; }, { flush: "sync" });
const orderInvalid = ref(false);
type DraftLine = { unit_cost?: string; product_id: string; quantity: number; sku: string; agreed_unit_rate?: string };
const pendingLines = ref<DraftLine[]>([]);
const receiveShelf = ref<Record<string, string>>({});
const unitScans = ref<Record<string,string>>({});
const lots = ref<Record<string,string>>({});
const partQty = ref<Record<string, string>>({});
const partInputError = ref<Record<string, ReceiptInputError>>({});
const partKey = (orderId: string, productId: string) => orderId + ":" + productId;
const remainingFor = (line: SupplierOrder["lines"][number]) => line.remaining_quantity ?? line.quantity - (line.received_quantity ?? 0);
const showsPartialReceipt = (order: SupplierOrder) => order.status === "partial" || order.lines.length > 1 ||
  order.lines.some(line => remainingFor(line) > 1);
const hasReceiptDraft = (order: SupplierOrder) => order.lines.some((line) => {
  const draft = (partQty.value[partKey(order.order_id, line.product_id)] ?? "").trim();
  return draft !== "" && !/^0+$/.test(draft);
});
type SupplierReceiptAttempt = {
  request: Required<Parameters<typeof api.receiveSupplierOrder>[0]>;
  supplier: string;
  summary: string;
};
const supplierReceiptKey = "smartstock:pending-supplier-receipt:" + JSON.stringify([props.companyId, props.userLogin]);
const pendingReceipt = ref<SupplierReceiptAttempt | null>(readPendingSupplierReceipt());
const savedSupplierReceipt = ref<{ reference: string; stockEntry: string } | null>(null);
const receiptStorageError = ref(false);
const supplierOrderRefreshError = ref(false);
const supplierOrdersRefreshing = ref(false);

function readPendingSupplierReceipt(): SupplierReceiptAttempt | null {
  try {
    const saved: SupplierReceiptAttempt | null = JSON.parse(sessionStorage.getItem(supplierReceiptKey) ?? "null");
    const request = saved?.request;
    if (request?.company_id === props.companyId && typeof request.order_id === "string" &&
        typeof request.location_id === "string" && typeof request.reference === "string" &&
        Array.isArray(request.lines) && request.lines.length > 0 &&
        request.lines.every((line) => typeof line?.product_id === "string" && Number.isInteger(line.quantity) && line.quantity > 0) &&
        typeof saved?.supplier === "string" && typeof saved?.summary === "string") return saved;
  } catch { /* A new receipt requires usable storage before it can be sent. */ }
  return null;
}
const pendingOrder = (id: string) => pendingReceipt.value?.request.order_id === id;
function clearSupplierReceipt(attempt: SupplierReceiptAttempt) {
  pendingReceipt.value = null;
  try {
    if (readPendingSupplierReceipt()?.request.reference === attempt.request.reference) sessionStorage.removeItem(supplierReceiptKey);
  } catch { /* Replaying an acknowledged receipt with the same reference is safe. */ }
}
let supplierListRevision = 0;
let supplierRefreshRevision = 0;
onBeforeUnmount(() => { ++supplierListRevision; ++supplierRefreshRevision; });
async function loadSupplierOrders() {
  const revision = ++supplierListRevision;
  try {
    const result = await api.supplierOrders(props.companyId);
    if (revision !== supplierListRevision) return;
    supplierOrders.value = result.orders;
    priceIntakeCurrency.value = /^[A-Z]{3}$/.test(result.pricing_currency ?? "") ? result.pricing_currency! : "";
    supplierProposalsEnabled.value = result.amendment_proposals === true;
    if (!supplierProposalsEnabled.value) proposalTarget.value = null;
  } catch (failure) {
    // An older failure should not obscure the current list either.
    if (revision === supplierListRevision) throw failure;
  }
}
async function refreshSupplierOrders() {
  const refresh = ++supplierRefreshRevision;
  supplierOrdersRefreshing.value = true;
  supplierOrderRefreshError.value = false;
  try {
    await loadSupplierOrders();
  } catch {
    if (refresh === supplierRefreshRevision) supplierOrderRefreshError.value = true;
  } finally {
    if (refresh === supplierRefreshRevision) supplierOrdersRefreshing.value = false;
  }
}
const invoiceAmount = ref<Record<string, string>>({});
// Keep the original financial request in this open view only.
const pendingSupplierBill = shallowRef<SupplierBillAttempt | null>(null);
const supplierBillOutcome = ref<"absent" | "conflict" | "unavailable" | null>(null);
const confirmedSupplierBill = shallowRef<SupplierOrder | null>(null);
const invoiceRef = ref<Record<string, string>>({});
function confirmSupplierBill(order: SupplierOrder) {
  rememberSupplierOrder(order);
  confirmedSupplierBill.value = order;
  pendingSupplierBill.value = null;
  supplierBillOutcome.value = null;
}
async function checkSupplierBill() {
  const attempt = pendingSupplierBill.value;
  if (!attempt || busy.value) return;
  busy.value = true;
  error.value = null;
  supplierBillOutcome.value = null;
  try {
    const result = await api.supplierOrderLookup(attempt.request.company_id, attempt.request.order_id);
    if (!returnViewActive) return;
    const outcome = matchSupplierBill(attempt, result.orders);
    if (outcome.state === "found") confirmSupplierBill(outcome.order);
    else supplierBillOutcome.value = outcome.state;
  } catch {
    if (returnViewActive) supplierBillOutcome.value = "unavailable";
  } finally { busy.value = false; }
}
const paymentAmount = ref<Record<string, string>>({});
const paymentRef = ref<Record<string, string>>({});
const pendingSupplierPayment = shallowRef<SupplierPaymentAttempt | null>(null);
const supplierPaymentOutcome = ref<"absent" | "conflict" | "unavailable" | null>(null);
const confirmedSupplierPayment = ref("");
const countInvalid = ref(false);
async function saveSupplier() {
  await run("suppliers", async () => {
    await api.addSupplier({ company_id: props.companyId, name: supplierName.value.trim(), email: supplierEmail.value.trim() });
    supplierName.value = "";
    supplierEmail.value = "";
    suppliers.value = (await api.suppliers(props.companyId)).suppliers;
    await loadSupplierOrders();
  });
}
function currentLine(): DraftLine | null {
  const q = normalizeUnitDigits(orderQty.value);
  const product = orderProduct.value;
  const quantity = Number(q);
  if (!product || !/^\d{1,7}$/.test(q) || quantity < 1 || quantity > 1000000) return null;
  if (pendingLines.value.some((line) => line.product_id === product.product_id)) return null;
  const normalizedUnitCost = normalizeDecimalInput(unitCost.value);
  if(purchaseCurrency.value && !(normalizedUnitCost !== null && /^\d{1,12}(?:\.\d{1,9})?$/.test(normalizedUnitCost) && Number(normalizedUnitCost)>0))return null;
  const rate = normalizedAgreedRate.value;
  if (agreedDraftCurrency.value && (pricedDraftUnavailable.value || rate === null)) return null;
  return { product_id: product.product_id, quantity, sku: product.sku, ...(purchaseCurrency.value ? {unit_cost:normalizedUnitCost!} : {}),
    ...(agreedDraftCurrency.value && rate !== null ? { agreed_unit_rate: rate } : {}) };
}
function addLine() {
  const line = currentLine();
  orderInvalid.value = !line;
  if (!line) return;
  pendingLines.value.push(line);
  unitCost.value="";
  orderProduct.value = null;
  orderQty.value = "";
  orderUnitRate.value = "";
}
const productsById = computed(() => new Map(products.value.map(product => [product.product_id, product])));
const skuOf = (id: string) => productsById.value.get(id)?.sku ?? "";
type SupplierOrderLine = SupplierOrder["lines"][number];
const supplierSku = (line: SupplierOrderLine) => line.sku || skuOf(line.product_id) || line.product_id;
const supplierLines = (order: SupplierOrder): SupplierOrderLine[] =>
  order.lines?.length ? order.lines : [{ product_id: order.product_id, quantity: order.quantity }];
function orderLineSku(order: SupplierOrder, productId: string) {
  const line = supplierLines(order).find(candidate => candidate.product_id === productId);
  return line ? supplierSku(line) : skuOf(productId) || productId;
}
function partErrorLabel(order: SupplierOrder, failure: ReceiptInputError) {
  if (failure.code === "empty") return t("supplierPartEmpty");
  const sku = orderLineSku(order, failure.productId ?? "");
  return failure.code === "invalid" ? t("supplierPartInvalid", { sku })
    : t("supplierPartTooMany", { sku, remaining: failure.remaining ?? 0 });
}
const supplierStatusLabels = {
  draft: "supplierOrderDraft", partial: "supplierOrderPartial", received: "supplierOrderReceived",
  cancelled: "supplierOrderCancelled", returned: "supplierOrderReturned",
} as const;
type SupplierStatus = keyof typeof supplierStatusLabels;
const supplierStatusLabel = (status: string) => t(supplierStatusLabels[status as SupplierStatus] ?? "supplierOrderDraft");
const supplierOrderStatus = ref<SupplierStatus | "">("");
const supplierOrderSearch = ref("");
const supplierOrderNeedle = computed(() => supplierOrderSearch.value.trim().toLowerCase());
const supplierOrderFiltersActive = computed(() => !!(supplierOrderStatus.value || supplierOrderNeedle.value));
const matchingSupplierOrders = computed(() => supplierOrders.value.filter(order => {
  if (supplierOrderStatus.value && order.status !== supplierOrderStatus.value) return false;
  const needle = supplierOrderNeedle.value;
  if (!needle) return true;
  const items = supplierLines(order).flatMap(line => [supplierSku(line), line.product_name || productsById.value.get(line.product_id)?.name]);
  return [order.supplier, order.order_id, order.invoice_reference, order.purchase_invoice, order.purchase_credit, order.stock_entry, order.return_stock_entry,
    ...(order.receipt_stock_entries ?? []), ...items].some(value => value?.toLowerCase().includes(needle));
}));
const SUPPLIER_ORDER_PAGE_SIZE = 25;
const supplierOrderPage = ref(1);
const supplierOrderPages = computed(() => Math.max(1, Math.ceil(matchingSupplierOrders.value.length / SUPPLIER_ORDER_PAGE_SIZE)));
const visibleSupplierOrders = computed(() => {
  const start = (supplierOrderPage.value - 1) * SUPPLIER_ORDER_PAGE_SIZE;
  return matchingSupplierOrders.value.slice(start, start + SUPPLIER_ORDER_PAGE_SIZE);
});
watch([supplierOrderNeedle, supplierOrderStatus], () => { supplierOrderPage.value = 1; }, { flush: "sync" });
watch(supplierOrderPages, pages => { supplierOrderPage.value = Math.min(supplierOrderPage.value, pages); }, { flush: "sync" });
function goToSupplierOrderPage(page: number) {
  supplierOrderPage.value = Math.max(1, Math.min(page, supplierOrderPages.value));
}
function rememberSupplierOrder(updated: SupplierOrder & { receipt_stock_entry?: string | null }) {
  // A read started before this acknowledged write/read-back cannot replace it.
  ++supplierListRevision;
  const previous = supplierOrders.value.find(order => order.order_id === updated.order_id);
  const entries = new Set([...(previous?.receipt_stock_entries ?? []), ...(updated.receipt_stock_entries ?? []),
    previous?.stock_entry, updated.stock_entry, updated.receipt_stock_entry].filter((entry): entry is string => !!entry));
  const row = { ...updated, receipt_stock_entries: [...entries] };
  supplierOrders.value = previous ? supplierOrders.value.map(order => order.order_id === row.order_id ? row : order)
    : [...supplierOrders.value, row];
}
function clearSupplierOrderFilters() {
  supplierOrderSearch.value = "";
  supplierOrderStatus.value = "";
}
type DraftRequest = {
  currency?:string;
  company_id: string;
  supplier_id: string;
  operation_reference: string;
  agreed_currency?: string;
  lines: { product_id: string; quantity: number; agreed_unit_rate?: string }[];
};
type DraftAttempt = { request: DraftRequest; summary: string };
const draftKey = "smartstock:pending-supplier-draft:" + JSON.stringify([props.companyId, props.userLogin]);
function readSupplierDraft(): DraftAttempt | null {
  try {
    const saved: DraftAttempt | null = JSON.parse(sessionStorage.getItem(draftKey) ?? "null");
    if (saved?.request?.company_id === props.companyId && typeof saved.request.operation_reference === "string" &&
        typeof saved.request.supplier_id === "string" && Array.isArray(saved.request.lines) &&
        saved.request.lines.length > 0 && (saved.request.agreed_currency === undefined ||
          (typeof saved.request.agreed_currency === "string" && /^[A-Z]{3}$/.test(saved.request.agreed_currency))) &&
        saved.request.lines.every(line => typeof line?.product_id === "string" && Number.isInteger(line.quantity) && line.quantity > 0 &&
          (saved.request.agreed_currency ? validAgreedRate(line.agreed_unit_rate) : line.agreed_unit_rate === undefined)) &&
        typeof saved.summary === "string") return saved;
  } catch { /* No readable pending draft. */ }
  return null;
}
const pendingSupplierDraft = ref(readSupplierDraft());
const savedSupplierDraft = ref(false);
const draftStorageError = ref(false);
const draftConflict = ref(false);
const supplierDraftLocked = computed(() =>
  busy.value || !!pendingSupplierDraft.value || supplierOrdersRefreshing.value || supplierOrderRefreshError.value);

function clearSupplierDraft(attempt: DraftAttempt) {
  pendingSupplierDraft.value = null;
  try {
    if (readSupplierDraft()?.request.operation_reference === attempt.request.operation_reference) sessionStorage.removeItem(draftKey);
  } catch { /* The saved operation reference still prevents a duplicate. */ }
}
async function postSupplierDraft(attempt: DraftAttempt, retry: boolean) {
  if (busy.value || !loaded.value || supplierOrdersRefreshing.value) return;
  busy.value = true;
  delete errors.orders;
  savedSupplierDraft.value = false;
  draftConflict.value = false;
  try {
    const saved = await api.createSupplierOrder(attempt.request);
    if (!saved?.order_id) throw new ApiError("server", 0, "The draft acknowledgement did not identify an order.");
    clearSupplierDraft(attempt);
    savedSupplierDraft.value = true;
    ++replenishmentRevision.value;
    rememberSupplierOrder(saved);
    if (!supplierOrderFiltersActive.value) {
      const index = matchingSupplierOrders.value.findIndex(order => order.order_id === saved.order_id);
      if (index >= 0) goToSupplierOrderPage(Math.floor(index / SUPPLIER_ORDER_PAGE_SIZE) + 1);
    }
    orderQty.value = "";
    orderUnitRate.value = "";
    pendingLines.value = [];
    unitCost.value = "";
    agreedDraftCurrency.value = "";
  } catch (failure) {
    const apiError = failure instanceof ApiError ? failure : new ApiError("server", 0, "The draft acknowledgement could not be read.");
    // A fresh rejection need not be retried. A retry can be refused for lost
    // permission even if the first attempt saved, so keep that reference.
    // Do not discard a committed draft's reference when a gateway could not return its acknowledgement.
    draftConflict.value = apiError.status === 409 && apiError.code === "idempotency_conflict";
    if ((!retry && !apiError.uncertain && apiError.status < 500) || draftConflict.value) clearSupplierDraft(attempt);
    if (!draftConflict.value) errors.orders = apiError;
    return;
  } finally {
    busy.value = false;
  }
  await refreshSupplierOrders();
}
function retrySupplierDraft() {
  if (pendingSupplierDraft.value) return postSupplierDraft(pendingSupplierDraft.value, true);
}
async function saveSupplierOrder() {
  if (!loaded.value || supplierDraftLocked.value || pricedDraftUnavailable.value) return;
  const last = currentLine();
  const filled = !!orderProduct.value || !!orderQty.value.trim() || !!orderUnitRate.value.trim();
  orderInvalid.value = !orderSupplier.value || (filled && !last) || (!last && pendingLines.value.length === 0);
  if (orderInvalid.value) return;
  const staged = [...pendingLines.value, ...(last ? [last] : [])];
  const lines = staged.map(({ product_id, quantity, unit_cost, agreed_unit_rate }) => ({ product_id, quantity, ...(unit_cost ? {unit_cost} : {}),
    ...(agreed_unit_rate !== undefined ? { agreed_unit_rate } : {}) }));
  draftStorageError.value = false;
  const attempt: DraftAttempt = {
    request: { company_id: props.companyId, supplier_id: orderSupplier.value, ...(purchaseCurrency.value ? {currency:purchaseCurrency.value} : {}), lines, operation_reference: crypto.randomUUID(),
      ...(agreedDraftCurrency.value ? { agreed_currency: agreedDraftCurrency.value } : {}) },
    summary: [suppliers.value.find(s => s.supplier_id === orderSupplier.value)?.name,
      ...staged.map(line => `${line.sku} × ${line.quantity}` + (line.agreed_unit_rate ? ` @ ${line.agreed_unit_rate} ${agreedDraftCurrency.value}` : ""))].filter(Boolean).join(" · "),
  };
  try {
    sessionStorage.setItem(draftKey, JSON.stringify(attempt));
  } catch {
    draftStorageError.value = true;
    return;
  }
  pendingSupplierDraft.value = attempt;
  await postSupplierDraft(attempt, false);
}
function receiveOrder(o: SupplierOrder) {
  const shelf = activeShelves.value.find(row => row.location_id === receiveShelf.value[o.order_id]);
  if (busy.value || supplierOrdersRefreshing.value || supplierOrderRefreshError.value ||
      pendingReceipt.value || hasReceiptDraft(o) || returnHeld(o.order_id) || !shelf) return;
  const lines = o.lines.map(line => ({ product_id: line.product_id, quantity: remainingFor(line) }))
    .filter(line => line.quantity > 0);
  if (!lines.length) return;
  return stageSupplierReceipt(o, shelf, lines, "FULL");
}
async function postSupplierReceipt(attempt: SupplierReceiptAttempt, retry: boolean) {
  if (busy.value || supplierOrdersRefreshing.value) return;
  busy.value = true;
  delete errors.orders;
  savedSupplierReceipt.value = null;
  try {
    const updated = await api.receiveSupplierOrder(attempt.request);
    if (updated?.order_id !== attempt.request.order_id || updated.receipt_company_id !== attempt.request.company_id ||
        updated.receipt_reference !== attempt.request.reference ||
        typeof updated.receipt_stock_entry !== "string" || !updated.receipt_stock_entry.trim()) {
      throw new ApiError("server", 502, "Could not verify the saved supplier receipt.");
    }
    savedSupplierReceipt.value = { reference: attempt.request.reference, stockEntry: updated.receipt_stock_entry };
    clearSupplierReceipt(attempt);
    ++replenishmentRevision.value;
    closeSupplierHistory(attempt.request.order_id);
    rememberSupplierOrder(updated);
    for (const line of attempt.request.lines) {
      const key = partKey(attempt.request.order_id, line.product_id);
      delete partQty.value[key]; delete lots.value[key]; delete unitScans.value[key];
    }
  } catch (failure) {
    const apiError = failure as ApiError;
    // An excess-quantity response is definitive even on a retry: the server
    // checks the saved reference before testing the remaining quantity.
    const quantityChanged = apiError.code === "receipt_exceeds_order" && apiError.status === 409;
    const receiptUncertain = apiError.uncertain || apiError.status >= 500;
    if (quantityChanged || (!retry && !receiptUncertain)) clearSupplierReceipt(attempt);
    errors.orders = apiError;
    if (!quantityChanged) return;
  } finally {
    busy.value = false;
  }
  // Read the latest quantities without resending a rejected or acknowledged receipt.
  await refreshSupplierOrders();
}
function retrySupplierReceipt() {
  if (pendingReceipt.value) return postSupplierReceipt(pendingReceipt.value, true);
}
function receivePart(o: SupplierOrder) {
  if (returnHeld(o.order_id) || busy.value || pendingReceipt.value || supplierOrdersRefreshing.value || supplierOrderRefreshError.value) return;
  receiptStorageError.value = false;
  const shelf = activeShelves.value.find((row) => row.location_id === receiveShelf.value[o.order_id]);
  if (!shelf) return;
  delete errors.orders;
  delete partInputError.value[o.order_id];
  const parsed = parseReceiptLines(o.lines.map((line) => ({
    productId: line.product_id,
    raw: partQty.value[partKey(o.order_id, line.product_id)] ?? "",
    remaining: remainingFor(line),
  })));
  if ("error" in parsed) {
    partInputError.value[o.order_id] = parsed.error;
    return;
  }
  return stageSupplierReceipt(o, shelf, parsed.lines, "PART");
}
function stageSupplierReceipt(o: SupplierOrder, shelf: ShelfRow, lines: SupplierReceiptAttempt["request"]["lines"], tag: "FULL" | "PART") {
  receiptStorageError.value = false;
  const warehouse = warehouses.value.find((row) => row.warehouse_id === shelf.warehouse_id)?.name;
  for (const line of lines) {
    const product = o.lines.find(p => p.product_id === line.product_id);
    const key = partKey(o.order_id, line.product_id);
    if (product?.has_serial_no) {
      const scans = (unitScans.value[key] ?? "").split(/[\r\n,]+/).map(s => s.trim()).filter(Boolean);
      if (scans.length !== line.quantity || new Set(scans.map(s => s.toLowerCase())).size !== line.quantity) {
        partInputError.value[o.order_id] = { code: "invalid", productId: line.product_id };
        return;
      }
      line.serial_numbers = scans;
    }
    if (product?.has_batch_no) {
      line.batch_number = lots.value[key]?.trim();
      if (!line.batch_number) {
        partInputError.value[o.order_id] = { code: "invalid", productId: line.product_id };
        return;
      }
    }
  }
  const attempt: SupplierReceiptAttempt = {
    request: { company_id: props.companyId, order_id: o.order_id, location_id: shelf.location_id,
      reference: `${tag}-${crypto.randomUUID()}`, lines },
    supplier: o.supplier,
    summary: [warehouse, shelf.location_code, ...lines.map((line) => `${orderLineSku(o, line.product_id)} × ${line.quantity}`)].filter(Boolean).join(" · "),
  };
  try {
    sessionStorage.setItem(supplierReceiptKey, JSON.stringify(attempt));
  } catch {
    receiptStorageError.value = true;
    return;
  }
  pendingReceipt.value = attempt;
  return postSupplierReceipt(attempt, false);
}
type ReturnShelfLine = { key: string; shelf: string; sku: string; quantity: number };
type ReturnReview = { order: SupplierOrder; rows?: ReturnShelfLine[]; failure?: ApiError };
const returnReview = shallowRef<ReturnReview | null>(null);
const returnHoldKey = supplierReturnHoldKey(props.companyId, props.userLogin);
const returnStorageIssue = ref(false);
function recoverReturnHolds() {
  try { return readSupplierReturnHolds(sessionStorage, returnHoldKey, props.companyId); }
  catch { returnStorageIssue.value = true; return []; }
}
const returnHolds = ref(recoverReturnHolds());
const returnChecking = ref("");
const returnReadState = ref<Record<string, "unavailable" | "unverified">>({});
const checkedReturn = ref<SupplierOrder | null>(null);
let returnViewActive = true;
onBeforeUnmount(() => { returnViewActive = false; returnReview.value = null; });
const returnHeld = (id: string) => returnHolds.value.some(hold => hold.orderId === id);
function saveReturnHold(target: SupplierReturnTarget, keep: boolean) {
  try {
    persistSupplierReturnHold(sessionStorage, returnHoldKey, target, keep);
    returnHolds.value = recoverReturnHolds();
    return true;
  } catch {
    returnStorageIssue.value = true;
    return false;
  }
}
async function checkSupplierReturn(target: SupplierReturnTarget) {
  if (returnChecking.value || busy.value || target.companyId !== props.companyId || !returnHeld(target.orderId)) return;
  returnChecking.value = target.orderId;
  delete returnReadState.value[target.orderId];
  checkedReturn.value = null;
  try {
    const recorded = await readSupplierReturn(target, api.supplierOrderLookup);
    if (!returnViewActive || !returnHeld(target.orderId)) return;
    if (!recorded) {
      returnReadState.value[target.orderId] = "unverified";
      return;
    }
    rememberSupplierOrder(recorded);
    checkedReturn.value = recorded;
    saveReturnHold(target, false);
    ++replenishmentRevision.value;
  } catch {
    // One failed read is not evidence that the return was not recorded.
    if (returnViewActive && returnHeld(target.orderId)) returnReadState.value[target.orderId] = "unavailable";
  } finally {
    returnChecking.value = "";
  }
}
async function reviewReturn(order: SupplierOrder) {
  if (returnStorageIssue.value || returnHeld(order.order_id) || pendingSupplierPayment.value?.request.order_id === order.order_id) return;
  const review: ReturnReview = { order };
  returnReview.value = review;
  try {
    const { receipts } = await api.supplierReceipts(props.companyId, order.order_id);
    if (returnReview.value !== review) return;
    const last = receipts[receipts.length - 1];
    if (!last || last.stock_entry !== order.stock_entry) {
      returnReview.value = { order, failure: new ApiError("supplier_order_changed", 409, "Receipt history changed.") };
      await refreshSupplierOrders();
      return;
    }
    const rows = new Map<string, ReturnShelfLine>();
    for (const receipt of receipts) {
      const shelf = [receipt.warehouse_name, receipt.location_code].filter(Boolean).join(" / ") || t("supplierReturnReviewUnknownShelf");
      for (const line of receipt.lines) {
        const key = JSON.stringify([receipt.location_id ?? receipt.stock_entry, line.product_id]);
        const row = rows.get(key);
        if (row) row.quantity += line.quantity;
        else rows.set(key, { key, shelf, sku: line.sku || skuOf(line.product_id) || line.product_id, quantity: line.quantity });
      }
    }
    returnReview.value = { order, rows: [...rows.values()] };
  } catch (failure) {
    if (returnReview.value === review) returnReview.value = { order, failure: failure as ApiError };
  }
}
function confirmReturn() {
  const review = returnReview.value;
  if (!review?.rows?.length || review.failure || busy.value || supplierOrdersRefreshing.value || supplierOrderRefreshError.value || pendingOrder(review.order.order_id)) return;
  return reverseOrder(review.order, review);
}
async function reverseOrder(o: SupplierOrder, review?: ReturnReview) {
  if (busy.value || supplierOrdersRefreshing.value || supplierOrderRefreshError.value || pendingOrder(o.order_id)
    || pendingSupplierPayment.value?.request.order_id === o.order_id) return;
  if (o.status !== "draft" && o.status !== "partial" && o.status !== "received") return;
  const expected = o.status;
  const target = expected !== "draft" && o.stock_entry ? {
    companyId: props.companyId, orderId: o.order_id, supplierId: o.supplier_id,
    receiptEntry: o.stock_entry, purchaseInvoice: o.purchase_invoice || undefined,
  } : null;
  if (expected !== "draft" && (!target || returnStorageIssue.value || returnHeld(o.order_id) || !saveReturnHold(target, true))) return;
  await run("orders", async () => {
    try {
      const updated = await api.reverseSupplierOrder({
        company_id: props.companyId, order_id: o.order_id, action: expected === "draft" ? "cancel" : "return",
        expected_status: expected, stock_entry: o.stock_entry, invoice_reference: o.invoice_reference,
        payment_entry: o.payment_entry,
      });
      if (review && returnReview.value === review) returnReview.value = null;
      if (target) {
        const recorded = await readSupplierReturn(target, async () => ({ orders: [updated] }));
        if (!recorded) return;
        saveReturnHold(target, false);
      }
      if (!returnViewActive) return;
      rememberSupplierOrder(updated);
      ++replenishmentRevision.value;
    } catch (failure) {
      // A proxy can report a 5xx after either the stock issue or linked credit was saved.
      if (target && (failure instanceof TypeError ||
          (failure instanceof ApiError && (failure.uncertain || failure.status >= 500)))) {
        if (returnReview.value === review) returnReview.value = null;
        return;
      }
      if (target) saveReturnHold(target, false);
      if (review && returnReview.value === review) {
        if ((failure as ApiError).code === "supplier_credit_review_required") {
          returnReview.value = { ...review, failure: failure as ApiError };
          return;
        }
        returnReview.value = null;
      }
      if ((failure as ApiError).code === "supplier_order_changed") {
        closeSupplierHistory(o.order_id);
        await refreshSupplierOrders();
      }
      throw failure;
    }
  });
}
async function sendSupplierBill(attempt: SupplierBillAttempt, retry: boolean) {
  busy.value = true;
  error.value = null;
  fieldError.value = "";
  supplierBillOutcome.value = null;
  let confirmed = false;
  try {
    const order = await api.recordSupplierInvoice(attempt.request);
    if (!returnViewActive) return;
    const outcome = matchSupplierBill(attempt, [order]);
    if (outcome.state !== "found") throw new ApiError("server", 502, "Missing matching supplier invoice confirmation.");
    confirmSupplierBill(outcome.order);
    confirmed = true;
  } catch (failure) {
    if (!returnViewActive) return;
    const known = failure instanceof ApiError ? failure : new ApiError("server", 0, "Supplier invoice result is unknown.");
    // A server error still needs an exact read of the supplier order and bill.
    if (!retry && !known.uncertain && known.status < 500 && known.code !== "idempotency_conflict") pendingSupplierBill.value = null;
    if (known.code === "idempotency_conflict") supplierBillOutcome.value = "conflict";
    error.value = known;
  } finally { busy.value = false; }
  if (confirmed && returnViewActive) await refreshSupplierOrders();
}
function saveInvoice(o: SupplierOrder) {
  if (busy.value || pendingSupplierBill.value) return;
  const amount = supplierInvoiceAmountInput(invoiceAmount.value[o.order_id] || "");
  const reference = (invoiceRef.value[o.order_id] || "").trim();
  if (amount === null || !reference) {
    error.value = new ApiError("validation_error", 400, "Enter a positive supplier invoice amount and reference.");
    return;
  }
  const attempt = { request: { company_id: props.companyId, order_id: o.order_id, amount, reference }, supplierId: o.supplier_id };
  confirmedSupplierBill.value = null;
  pendingSupplierBill.value = attempt;
  return sendSupplierBill(attempt, false);
}
function retryExactSupplierBill() {
  if (busy.value || !pendingSupplierBill.value || supplierBillOutcome.value !== "absent") return;
  return sendSupplierBill(pendingSupplierBill.value, true);
}
function confirmSupplierPayment(order: SupplierOrder, paymentEntry: string) {
  rememberSupplierOrder(order);
  confirmedSupplierPayment.value = paymentEntry;
  delete paymentAmount.value[order.order_id];
  delete paymentRef.value[order.order_id];
  pendingSupplierPayment.value = null;
  supplierPaymentOutcome.value = null;
}
async function checkSupplierPayment() {
  const attempt = pendingSupplierPayment.value;
  if (!attempt || busy.value) return;
  busy.value = true;
  error.value = null;
  supplierPaymentOutcome.value = null;
  try {
    const result = await api.supplierOrderLookup(attempt.request.company_id, attempt.request.order_id);
    if (!returnViewActive) return;
    const outcome = matchSupplierPayment(attempt, result.orders);
    if (outcome.state === "found") confirmSupplierPayment(outcome.order, outcome.payment.payment_entry);
    else supplierPaymentOutcome.value = outcome.state;
  } catch {
    if (returnViewActive) supplierPaymentOutcome.value = "unavailable";
  } finally { busy.value = false; }
}
async function sendSupplierPayment(attempt: SupplierPaymentAttempt, retry: boolean) {
  busy.value = true;
  error.value = null;
  supplierPaymentOutcome.value = null;
  try {
    const order = await api.recordSupplierPayment({ ...attempt.request, expected_invoice: attempt.invoiceId });
    if (!returnViewActive) return;
    const outcome = matchSupplierPayment(attempt, [order]);
    if (outcome.state !== "found") throw new ApiError("server", 502, "Missing matching payment allocation.");
    confirmSupplierPayment(outcome.order, outcome.payment.payment_entry);
  } catch (failure) {
    if (!returnViewActive) return;
    const known = failure instanceof ApiError ? failure : new ApiError("server", 0, "Supplier payment result is unknown.");
    // Do not let a gateway failure reopen payment entry before the allocation is checked.
    if (!retry && !known.uncertain && known.status < 500 && known.code !== "idempotency_conflict") pendingSupplierPayment.value = null;
    if (known.code === "idempotency_conflict") supplierPaymentOutcome.value = "conflict";
    error.value = known;
  } finally { busy.value = false; }
}
function recordPayment(order: SupplierOrder) {
  if (busy.value || pendingSupplierPayment.value || !order.purchase_invoice) return;
  const amount = supplierInvoiceAmountInput(paymentAmount.value[order.order_id] || "");
  const reference = (paymentRef.value[order.order_id] || "").trim();
  if (amount === null || !reference) {
    error.value = new ApiError("validation_error", 400, "Enter a positive supplier payment amount and reference.");
    return;
  }
  const attempt = { request: { company_id: props.companyId, order_id: order.order_id, amount, reference },
    supplierId: order.supplier_id, invoiceId: order.purchase_invoice };
  confirmedSupplierPayment.value = "";
  pendingSupplierPayment.value = attempt;
  return sendSupplierPayment(attempt, false);
}
function retryExactSupplierPayment() {
  if (busy.value || !pendingSupplierPayment.value || supplierPaymentOutcome.value !== "absent") return;
  return sendSupplierPayment(pendingSupplierPayment.value, true);
}
type CountRequest = Parameters<typeof api.countStock>[0];
type CountAttempt = { request: CountRequest; sku: string; shelf: string };
const countKey = "smartstock:pending-count:" + JSON.stringify([props.companyId, props.userLogin]);
const pendingCount = ref<CountAttempt | null>(readPendingCount());
const countError = ref<ApiError | null>(null);
const countStorageError = ref(false);
const countSaved = ref(false);
const historyError = ref(false);
const historyLoading = ref(false);

function readPendingCount(): CountAttempt | null {
  try {
    const attempt: CountAttempt | null = JSON.parse(sessionStorage.getItem(countKey) ?? "null");
    const request = attempt?.request;
    if (request?.company_id === props.companyId && typeof request.operation_reference === "string" &&
        typeof request.product_id === "string" && typeof request.location_id === "string" &&
        Number.isInteger(request.counted_quantity) && request.counted_quantity >= 0 &&
        typeof attempt?.sku === "string" && typeof attempt?.shelf === "string") return attempt;
  } catch {
    // Storage may be disabled; require it before posting a new count.
  }
  return null;
}
function clearCountAttempt(attempt: CountAttempt) {
  pendingCount.value = null;
  try {
    if (readPendingCount()?.request.operation_reference === attempt.request.operation_reference) {
      sessionStorage.removeItem(countKey);
    }
  } catch { /* A stale stored attempt can only replay. */ }
}
async function refreshCountHistory() {
  historyLoading.value = true;
  historyError.value = false;
  try {
    counts.value = (await api.listCounts(props.companyId)).counts;
  } catch {
    historyError.value = true;
  } finally {
    historyLoading.value = false;
  }
}
async function postCount(attempt: CountAttempt, retry: boolean) {
  if (busy.value || historyLoading.value) return;
  busy.value = true;
  countError.value = null;
  countSaved.value = false;
  try {
    const saved = await api.countStock(attempt.request);
    const target = attempt.request;
    if (saved?.company_id !== target.company_id || saved.operation_reference !== target.operation_reference ||
        saved.location_id !== target.location_id || saved.product_id !== target.product_id ||
        saved.counted_quantity !== target.counted_quantity || typeof saved.count_id !== "string" || !saved.count_id.trim()) {
      throw new ApiError("server", 502, "Could not verify the saved stock count.");
    }
  } catch (failure) {
    const error = failure as ApiError;
    if (!retry && !error.uncertain && error.status < 500) clearCountAttempt(attempt);
    countError.value = error;
    return;
  } finally {
    busy.value = false;
  }
  // The write was confirmed. Failure to reload history must not retry the write.
  clearCountAttempt(attempt);
  countQty.value = "";
  countSaved.value = true;
  ++replenishmentRevision.value;
  await refreshCountHistory();
}
function saveCount() {
  if (pendingCount.value || busy.value || historyLoading.value) return;
  countStorageError.value = false;
  countError.value = null;
  countSaved.value = false;
  const product = countProduct.value;
  const shelf = activeShelves.value.find((row) => row.location_id === countShelf.value);
  const quantity = directCountQuantity(countQty.value);
  if (!product || !shelf || quantity === null) {
    countInvalid.value = true;
    return;
  }
  countInvalid.value = false;
  const attempt: CountAttempt = {
    request: { company_id: props.companyId, location_id: shelf.location_id, product_id: product.product_id,
      counted_quantity: quantity, operation_reference: crypto.randomUUID() },
    sku: product.sku, shelf: (warehouses.value.find((row) => row.warehouse_id === shelf.warehouse_id)?.name ?? "") + " / " + shelf.location_code,
  };
  try {
    sessionStorage.setItem(countKey, JSON.stringify(attempt));
  } catch {
    countStorageError.value = true;
    return;
  }
  pendingCount.value = attempt;
  return postCount(attempt, false);
}
function retryCount() {
  if (pendingCount.value) return postCount(pendingCount.value, true);
}
const editing = ref<{ product_id: string; sku: string; name: string; barcode: string; rate: string; salesRate: string; hadApprovedRate: boolean; revision?: string; carton?: { barcode: string; units: string } } | null>(null);
const cartonText = computed(() => ({
  en: { code: "Carton barcode", units: "Pieces per carton", error: "Use a separate barcode and 2–999999 pieces, or clear both fields." },
  de: { code: "Karton-Barcode", units: "Stück pro Karton", error: "Einen eigenen Barcode und 2–999999 Stück eingeben oder beide Felder leeren." },
  ar: { code: "باركود الكرتونة", units: "عدد القطع في الكرتونة", error: "استخدم باركودًا مختلفًا وعدد قطع بين ٢ و٩٩٩٩٩٩، أو اترك الحقلين فارغين." },
})[locale.value]);
const cartonChange = computed(() => {
  const carton = editing.value?.carton;
  if (!carton) return undefined;
  const barcode = carton.barcode.trim();
  if (!barcode && !carton.units.trim()) return { barcode: "", units: 0 };
  const units = wholeUnitQuantity(carton.units);
  if (units === null || units < 2 || units > 999999 || !/^[a-z0-9._/-]{1,64}$/i.test(barcode)
      || barcode.toLowerCase() === editing.value?.barcode.trim().toLowerCase()) return null;
  return { barcode, units };
});
const productEditConflict = ref(false);
type ProductSaveAttempt = { sku: string; body: Parameters<typeof api.updateProduct>[0] };
const productSavePending = shallowRef<ProductSaveAttempt | null>(null);
const productSaveEvidence = ref<"matched" | "different" | null>(null);
const productReceiptRate = computed(() => salesPriceInput(editing.value?.rate ?? ""));
const productSalesRate = computed(() => salesPriceInput(editing.value?.salesRate ?? ""));
const invalidReceiptRate = computed(() => !!editing.value
  && (editing.value.hadApprovedRate || !!editing.value.rate.trim()) && productReceiptRate.value === null);
const invalidSalesRate = computed(() => !!editing.value?.salesRate.trim() && productSalesRate.value === null);
const loadingProduct = ref(false);
const productDetailMismatch = ref(false);
let editRevision = 0;
onBeforeUnmount(() => { ++editRevision; });

const input = "field";
const button = "action";
const card = "panel";

async function load(origin?: CatalogTab) {
  try {
    const [p, w] = await Promise.all([api.catalog(props.companyId), api.warehouses(props.companyId)]);
    loadError.value = null;
    products.value = p.products;
    if (productQuery.value) scheduleProductSearch(productQuery.value, false);
    total.value = p.total;
    if (searchText.value || page.value > 1) await search();
    warehouses.value = w.warehouses;
    const selectedWarehouse = warehouses.value.some((x) => x.warehouse_id === warehouseId.value)
      ? warehouseId.value : warehouses.value[0]?.warehouse_id ?? "";
    if (selectedWarehouse !== warehouseId.value) warehouseId.value = selectedWarehouse;
    else await loadShelves(selectedWarehouse);
    await refreshCountHistory();
    try {
      suppliers.value = (await api.suppliers(props.companyId)).suppliers;
      supplierLoadError.value = null;
    } catch (failure) {
      supplierLoadError.value = failure as ApiError;
    }
    try {
      await loadSupplierOrders();
      supplierOrderRefreshError.value = false;
    } catch (failure) {
      supplierOrderRefreshError.value = true;
      throw failure;
    }
  } catch (e) {
    if (origin) errors[origin] ??= e as ApiError;
    else loadError.value = e as ApiError;
  } finally {
    loaded.value = true;
    if (!origin && props.record && activeTab.value === "orders") {
      const index = matchingSupplierOrders.value.findIndex(order => order.order_id === props.record);
      if (index >= 0) {
        goToSupplierOrderPage(Math.floor(index / SUPPLIER_ORDER_PAGE_SIZE) + 1);
        requestAnimationFrame(() => document.querySelector<HTMLElement>("#catalog-panel-orders .highlighted")?.scrollIntoView({ block: "center" }));
      }
    }
  }
}

async function run(tab: CatalogTab, action: () => Promise<unknown>) {
  busy.value = true;
  delete errors[tab];
  try {
    await action();
  } catch (e) {
    errors[tab] = e as ApiError;
  } finally {
    busy.value = false;
    await load(tab);
  }
}

const addProduct = () =>
  run("add", async () => {
    await api.createProduct({ company_id: props.companyId, sku: sku.value, name: name.value, unit_code: "pcs", barcode: barcode.value.trim() || undefined, tracking: tracking.value });
    sku.value = name.value = barcode.value = "";
    tracking.value = "none";
  });
async function edit(p: Pick<Product, "product_id" | "sku">) {
  if (busy.value || productSavePending.value) return;
  const request = ++editRevision;
  editing.value = null;
  productEditConflict.value = false;
  productDetailMismatch.value = false;
  productSaveEvidence.value = null;
  loadingProduct.value = true;
  delete errors.products;
  try {
    const full = await api.product(props.companyId, p.product_id);
    if (request !== editRevision) return;
    if (full?.product_id !== p.product_id || full.sku !== p.sku) {
      productDetailMismatch.value = true;
      return;
    }
    const carton = full.carton && full.tracking === "none" && full.revision
      ? { barcode: full.carton.barcode, units: full.carton.units ? String(full.carton.units) : "" } : undefined;
    editing.value = { product_id: p.product_id, sku: p.sku, name: full.name, barcode: full.barcode ?? "", rate: full.approved_rate ?? "", salesRate: full.sales_rate ?? "", hadApprovedRate: full.approved_rate != null, revision: full.revision, carton };
  } catch (e) {
    if (request === editRevision) errors.products = e as ApiError;
  } finally {
    if (request === editRevision) loadingProduct.value = false;
  }
}
function saveEdit() {
  const e = editing.value;
  if (!e || busy.value || productSavePending.value || productEditConflict.value
      || invalidReceiptRate.value || invalidSalesRate.value || cartonChange.value === null) return;
  const approvedRate = productReceiptRate.value;
  const body = { company_id: props.companyId, product_id: e.product_id, name: e.name,
    revision: e.revision, barcode: e.barcode.trim(),
    ...(cartonChange.value ? { carton: cartonChange.value } : {}),
    ...(approvedRate === null ? {} : { approved_rate: approvedRate }), sales_rate: productSalesRate.value ?? "" };
  const revision = editRevision;
  productSaveEvidence.value = null;
  return run("products", async () => {
    try {
      const saved = await api.updateProduct(body);
      if (revision !== editRevision) return;
      if (saved?.product_id !== body.product_id || (body.carton &&
          (saved.carton?.barcode !== body.carton.barcode || saved.carton?.units !== body.carton.units))) {
        throw new ApiError("server", 502, "Missing or mismatched product save confirmation.");
      }
      editing.value = null;
    } catch (failure) {
      if (revision !== editRevision) return;
      if (failure instanceof ApiError && (failure.uncertain || failure.status >= 500)) {
        productSavePending.value = { sku: e.sku, body };
      } else if (failure instanceof ApiError && failure.code === "idempotency_conflict") {
        productEditConflict.value = true;
      } else throw failure;
    }
  });
}

function checkProductSave() {
  const attempt = productSavePending.value;
  if (!attempt || busy.value || attempt.body.company_id !== props.companyId) return;
  const revision = editRevision;
  const body = attempt.body;
  return run("products", async () => {
    const saved = await api.product(body.company_id, body.product_id);
    if (revision !== editRevision || productSavePending.value !== attempt) return;
    if (saved?.product_id !== body.product_id || saved.sku !== attempt.sku || !saved.revision
        || typeof saved.name !== "string") {
      productDetailMismatch.value = true;
      return;
    }
    productDetailMismatch.value = false;
    // The request encoder omits empty optional values. Compare only fields we sent.
    const matchesRate = (actual: string | null | undefined, expected?: string) =>
      !expected || (!!actual && salesPriceInput(actual) !== null && Number(actual) === Number(expected));
    const matches = saved.name === body.name?.trim()
      && (!body.barcode || saved.barcode === body.barcode)
      && (!body.carton || (saved.carton?.barcode === body.carton.barcode && saved.carton?.units === body.carton.units))
      && matchesRate(saved.approved_rate, body.approved_rate) && matchesRate(saved.sales_rate, body.sales_rate);
    productSavePending.value = null;
    productSaveEvidence.value = matches ? "matched" : "different";
    if (matches) editing.value = null;
    else productEditConflict.value = true; // Keep draft for review; do not replay a stale revision.
  });
}
const toggleProduct = (p: Product) => run("products", () => api.updateProduct({ company_id: props.companyId, product_id: p.product_id, active: p.active ? 0 : 1 }));
const addWarehouse = () => run("shelves", async () => {
  const warehouse = await api.createWarehouse({ company_id: props.companyId, name: warehouseName.value.trim() });
  warehouseId.value = warehouse.warehouse_id;
  warehouseName.value = "";
});
const addShelf = () =>
  run("shelves", async () => {
    await api.createShelf({ company_id: props.companyId, warehouse_id: warehouseId.value, location_code: shelfCode.value, label: shelfLabel.value.trim() || undefined });
    shelfCode.value = shelfLabel.value = "";
  });
const toggleShelf = (s: ShelfRow) => run("shelves", () => api.updateShelf({ company_id: props.companyId, location_id: s.location_id, active: s.active ? 0 : 1 }));
async function loadShelves(id: string) {
  const request = ++shelfRevision;
  shelfError.value = null;
  loadingShelves.value = !!id;
  if (!id) return;
  try {
    const result = await api.shelves(props.companyId, id);
    if (request !== shelfRevision) return;
    if (result?.warehouse_id !== id || !Array.isArray(result.locations)
        || result.locations.some(row => row?.warehouse_id !== id || !row.location_id
          || typeof row.location_code !== "string" || typeof row.active !== "boolean")) {
      throw new ApiError("server", 502, "Shelf list did not match the selected warehouse.");
    }
    shelves.value = result.locations;
  } catch (failure) {
    if (request === shelfRevision) {
      shelves.value = [];
      shelfError.value = failure instanceof ApiError ? failure : new ApiError("unknown", 0, "Could not read shelves.");
    }
  } finally {
    if (request === shelfRevision) loadingShelves.value = false;
  }
}
function retryShelves() {
  if (warehouseId.value && canRetryShelves.value && !loadingShelves.value) void loadShelves(warehouseId.value);
}
watch(warehouseId, (id) => {
  shelves.value = [];
  countShelf.value = "";
  receiveShelf.value = {};
  void loadShelves(id);
}, { flush: "sync" });
onBeforeUnmount(() => { ++shelfRevision; });
onMounted(() => load());
const results = ref<Product[]>([]);
const { searchText, stage, page, total, failed, fetching, changePage, run: search } =
  useListing(props.initial ?? "", props.status ?? "", async (text, status, index) => {
    const response = await api.catalog(props.companyId, text, undefined, index);
    if (text !== searchText.value.trim() || status !== stage.value || index !== page.value) return;
    results.value = response.products;
    total.value = response.total;
  });
const matching = computed(() => searchText.value.trim() || stage.value || page.value > 1 ? results.value : products.value);
const { status: productDraft, canRetryRead: canRetryProductDraft, retryRead: retryProductDraft } = useDraft(props.companyId,"product",{sku,name,barcode,tracking});
const { status: purchaseDraft, canRetryRead: canRetryPurchaseDraft, retryRead: retryPurchaseDraft } = useDraft(props.companyId,"purchase",{orderSupplier,orderProduct,orderQty,pendingLines,purchaseCurrency,unitCost,agreedDraftCurrency,orderUnitRate});
const catalogColumns=computed(()=>[
  {id:"sku",title:"SKU",value:(p:Product)=>p.sku},
  {id:"name",title:t("productName"),value:(p:Product)=>p.name},
  {id:"active",title:t("memberStatus"),value:(p:Product)=>p.active?"✓ "+t("memberActive"):"– "+t("archived")},
]);
</script>

<template>
  <section class="space-y-6" data-test="catalog">
    <p v-if="loadError" role="alert" class="text-red-800 dark:text-red-300" data-test="catalog-load-error">
      {{ t("errors." + loadError.code) }}
    </p>
    <template v-if="loaded && loadError?.code !== 'permission_denied'">
      <div class="section-links" role="tablist" :aria-label="t('catalogTitle')">
        <button v-for="([id, label], index) in tabs" :key="id" type="button" role="tab"
          :id="'catalog-tab-' + id" :data-test="'catalog-tab-' + id" :aria-controls="'catalog-panel-' + id"
          :aria-selected="activeTab === id" :tabindex="activeTab === id ? 0 : -1"
          @click="activeTab = id" @keydown="navigateTabs($event, index)">
          {{ t(label) }}
        </button>
      </div>
      <div role="tabpanel" :id="'catalog-panel-' + activeTab" :aria-labelledby="'catalog-tab-' + activeTab"
        tabindex="0" class="space-y-6">
        <div v-if="error" role="alert" class="rounded border border-red-600 bg-red-50 p-3 text-red-900" data-test="catalog-error">
          ✕ {{ t("errors." + error.code) }}
          <p v-if="activeTab === 'orders' && error.code === 'stock_in_use' && error.fields?.shelf" data-test="supplier-return-shortage">
            {{ t("supplierReturnShortage", error.fields) }}
          </p>
        </div>
        <div v-if="activeTab === 'shelves' || activeTab === 'orders' || activeTab === 'count'" :class="card">
          <label class="block"><span class="font-medium">{{ t("warehouse") }}</span>
            <select v-model="warehouseId" :class="input" data-test="warehouse"><option v-for="w in warehouses" :key="w.warehouse_id" :value="w.warehouse_id">{{ w.name }} ({{ w.locations }})</option></select>
          </label>
          <p v-if="loadingShelves" role="status" class="mt-3" data-test="shelves-loading">{{ t("loading") }}</p>
          <div v-else-if="shelfError" class="mt-3 space-y-2">
          <p role="alert" class="text-red-800 dark:text-red-300">{{ t(canRetryShelves ? "loadFailed" : "errors." + shelfError.code) }}</p>
          <button v-if="canRetryShelves" type="button" :class="button" data-test="shelf-read-retry" @click="retryShelves">{{ t("retry") }}</button>
        </div>
        </div>
        <KeepAlive>
          <CatalogPanel :key="activeTab" :tab="activeTab">
            <template #products>
              <div :class="card">
                <h2 id="catalogTitle" tabindex="-1" class="mb-3 text-xl font-semibold">{{ t("catalogTitle") }}</h2>
                <div class="record-filter">
                  <input v-model="searchText" type="search" data-test="catalog-search" class="field" :placeholder="t('recordSearch')" :aria-label="t('recordSearch')" />
                </div>
                <CatalogBatch :company="companyId" :rows="matching" :query="searchText" @refresh="load('products')"/>
                <Pager :total="total" :page="page" @change="changePage"/>
                <button v-if="failed" class="action" @click="search">{{ t("loadFailed") }} · {{ t("retry") }}</button>
                <p v-else-if="fetching" role="status">{{ t("loading") }}</p>
                <p v-else-if="products.length && !matching.length" data-test="catalog-search-empty" role="status" class="subtle">{{ t("noRecords") }}</p>
                <RecordTable :company="companyId" category="catalog-table" :rows="matching" :identify="p=>p.product_id" test="product" :columns="catalogColumns">
                  <template #actions="{row:p}"><button type="button" :class="[button, 'me-1 border border-slate-500']" :disabled="busy || !!productSavePending" data-test="edit-product" @click="edit(p)">{{ t("edit") }}</button><button type="button" :class="[button, 'border border-slate-500']" :disabled="busy" data-test="toggle-product" @click="toggleProduct(p)">{{ p.active ? t("archive") : t("restore") }}</button></template>
                </RecordTable>
              </div>

              <p v-if="loadingProduct" role="status" data-test="edit-loading">{{ t("loading") }}</p>
              <p v-else-if="productDetailMismatch" role="alert" class="text-red-800 dark:text-red-300" data-test="edit-product-unverified">
                {{ t("loadFailed") }}
              </p>
              <p v-if="productSaveEvidence === 'matched'" role="status" data-test="edit-product-save-matched">{{ t("profileSaveMatches") }}</p>
              <form v-if="editing" novalidate :class="[card, 'space-y-3']" data-test="edit-form" @submit.prevent="saveEdit">
                <h2 class="text-lg font-semibold">{{ t("edit") }} <span class="code">{{ editing.sku }}</span></h2>
                <fieldset :disabled="busy || !!productSavePending" class="space-y-3">
                <label class="block"><span class="font-medium">{{ t("productName") }}</span><input v-model="editing.name" autocomplete="off" :class="input" data-test="edit-name" /></label>
                <label class="block"><span class="font-medium">{{ t("productBarcode") }}</span><input v-model="editing.barcode" autocomplete="off" :class="input" data-test="edit-barcode" /></label>
                <template v-if="editing.carton">
                  <label class="block">{{ cartonText.code }}<input v-model="editing.carton.barcode" dir="ltr" autocomplete="off" maxlength="64" :class="input" data-test="carton-barcode" /></label>
                  <label class="block">{{ cartonText.units }}<input v-model="editing.carton.units" dir="ltr" autocomplete="off" inputmode="numeric" :class="input" data-test="carton-units" /></label>
                  <p v-if="cartonChange === null" role="alert" class="text-red-800 dark:text-red-300">{{ cartonText.error }}</p>
                </template>
                <label class="block"><span class="font-medium">{{ t("productRate") }}</span><input v-model="editing.rate" inputmode="decimal" autocomplete="off" :class="input" dir="ltr" :aria-invalid="invalidReceiptRate" data-test="edit-rate" /><span v-if="invalidReceiptRate" class="block text-sm text-red-800 dark:text-red-300">{{ t("quoteInvalidPrice") }}</span></label>
                <label class="block"><span class="font-medium">{{ t("productSalesRate") }}</span><input v-model="editing.salesRate" inputmode="decimal" autocomplete="off" :class="input" dir="ltr" :aria-invalid="invalidSalesRate" data-test="edit-sales-rate" /><span v-if="invalidSalesRate" class="block text-sm text-red-800 dark:text-red-300">{{ t("quoteInvalidPrice") }}</span></label>
                </fieldset>
                <p v-if="productSavePending" role="alert" class="text-red-800 dark:text-red-300">{{ t("profileCheckAfterSave") }}</p>
                <p v-if="productEditConflict" role="alert" class="text-red-800 dark:text-red-300" data-test="edit-product-conflict">
                  {{ t(productSaveEvidence === "different" ? "profileSaveDiffers" : "productEditConflict") }}
                </p>
                <div class="flex flex-wrap gap-2">
                  <button v-if="productSavePending" type="button" :class="button" :disabled="busy" data-test="edit-product-check-save" @click="checkProductSave">{{ t("profileCheckSaveButton") }}</button>
                  <button v-if="productEditConflict" type="button" :class="button" :disabled="busy" data-test="edit-product-reload" @click="edit(editing)">{{ t("productEditLoadLatest") }}</button>
                  <button type="submit" :class="[button, 'bg-blue-700 text-white']" :disabled="busy || !!productSavePending || productEditConflict || invalidReceiptRate || invalidSalesRate || cartonChange === null" data-test="edit-save">{{ t("save") }}</button>
                  <button type="button" :class="[button, 'border border-slate-500']" :disabled="busy || !!productSavePending" data-test="edit-cancel" @click="editing = null">{{ t("cancel") }}</button>
                </div>
              </form>
              <CatalogImportReview v-if="importReviewEnabled" :company-id="companyId" @session-changed="emit('session-changed', $event)" />
            </template>
            <template #add>
              <form novalidate :class="[card, 'space-y-3']" @submit.prevent="addProduct">
                <h2 id="productAdd" tabindex="-1" class="text-lg font-semibold">{{ t("productAdd") }}</h2>
                <small v-if="productDraft" role="status">{{ t(productDraft) }}</small>
                <button v-if="canRetryProductDraft" type="button" :class="button" data-test="productDraft-read-retry" @click="retryProductDraft">{{ t("draftReloadSaved") }}</button>
                <label class="block"><span class="font-medium">SKU</span><input v-model="sku" autocomplete="off" :class="input" :aria-invalid="!!errors.add?.fields && 'sku' in errors.add.fields" data-test="product-sku" /></label>
                <label class="block"><span class="font-medium">{{ t("productName") }}</span><input v-model="name" autocomplete="off" :class="input" data-test="product-name" /></label>
                <label class="block"><span class="font-medium">{{ t("productBarcode") }}</span><input v-model="barcode" autocomplete="off" :class="input" data-test="product-barcode" /></label>
                <label class="block">{{ t("trackingMode") }}
                  <select v-model="tracking" :class="input" data-test="product-tracking">
                    <option value="none">{{ t("trackingNone") }}</option>
                    <option value="serial">{{ t("trackingSerialNumber") }}</option>
                    <option value="batch">{{ t("trackingBatchNumber") }}</option>
                    <option value="serial_batch">{{ t("trackingBoth") }}</option>
                  </select>
                </label>
                <button type="submit" :class="[button, 'bg-blue-700 text-white']" :disabled="busy" data-test="product-add">{{ t("productAdd") }}</button>
              </form>
            </template>
            <template #shelves>
              <form :class="card" @submit.prevent="addWarehouse">
                <label class="block">{{ t("warehouseName") }}<input v-model="warehouseName" maxlength="60" :class="input" required data-test="warehouse-name"></label>
                <button type="submit" :class="[button, 'mt-3 bg-blue-700 text-white']" :disabled="busy || !warehouseName.trim()" data-test="warehouse-add">{{ t("warehouseAdd") }}</button>
              </form>

              <div :class="card">
                <h2 id="shelvesTitle" tabindex="-1" class="mb-3 text-lg font-semibold">{{ t("shelvesTitle") }}</h2>
                <ul class="mt-3 space-y-2" :aria-busy="loadingShelves">
                  <li v-for="s in shelves" :key="s.location_id" class="flex flex-wrap items-center gap-3 text-sm" data-test="shelf">
                    <span class="code">{{ s.location_code }}</span>
                    <LabelButton :title="warehouses.find(w => w.warehouse_id === s.warehouse_id)?.name || s.warehouse_id" :value="s.location_code" />
                    <span :class="s.active ? 'text-green-800 dark:text-green-300' : 'text-slate-700 dark:text-slate-300'">{{ s.active ? "✓ " + t("memberActive") : "– " + t("archived") }}</span>
                    <button type="button" :class="[button, 'border border-slate-500']" :disabled="busy || loadingShelves" data-test="toggle-shelf" @click="toggleShelf(s)">{{ s.active ? t("archive") : t("restore") }}</button>
                  </li>
                </ul>
                <form novalidate class="mt-4 space-y-3" @submit.prevent="addShelf">
                  <label class="block"><span class="font-medium">{{ t("shelfCode") }}</span><input v-model="shelfCode" autocomplete="off" :class="input" data-test="shelf-code" /></label>
                  <button type="submit" :class="[button, 'bg-blue-700 text-white']" :disabled="busy || !warehouseId" data-test="shelf-add">{{ t("shelfAdd") }}</button>
                </form>
              </div>
            </template>
            <template #suppliers>
              <form novalidate :class="[card, 'space-y-3']" data-test="supplier-form" @submit.prevent="saveSupplier">
                <h2 id="suppliersTitle" tabindex="-1" class="text-lg font-semibold">{{ t("suppliersTitle") }}</h2>
                <ul v-if="suppliers.length" class="space-y-1 text-sm">
                  <li v-for="s in suppliers" :key="s.supplier_id" data-test="supplier"><span class="font-medium">{{ s.name }}</span><span v-if="s.email" class="ms-2 code">{{ s.email }}</span></li>
                </ul>
                <p v-else class="text-sm" data-test="suppliers-empty">{{ t("suppliersEmpty") }}</p>
                <label class="block"><span class="font-medium">{{ t("supplierName") }}</span><input v-model="supplierName" autocomplete="off" :class="input" data-test="supplier-name" /></label>
                <label class="block"><span class="font-medium">{{ t("supplierEmail") }}</span><input v-model="supplierEmail" type="email" autocomplete="off" :class="input" data-test="supplier-email" /></label>
                <button type="submit" :class="[button, 'bg-blue-700 text-white']" :disabled="busy || !supplierName.trim()" data-test="supplier-add">{{ t("supplierAdd") }}</button>
              </form>
            </template>
            <template #orders>
              <Replenishment :highlight="reorder" :class="card" :company-id="companyId" :user-login="userLogin" :coverage-revision="replenishmentRevision" :products="products" :suppliers="suppliers" :input="input" :button="button" @draft="refreshSupplierOrders" />

              <form novalidate :class="[card, 'space-y-3']" data-test="supplier-order-form" @submit.prevent="saveSupplierOrder">
                <h2 id="supplierOrdersTitle" tabindex="-1" class="text-lg font-semibold">{{ t("supplierOrdersTitle") }}</h2>
                <small v-if="purchaseDraft" role="status">{{ t(purchaseDraft) }}</small>
                <button v-if="canRetryPurchaseDraft" type="button" :class="button" data-test="purchaseDraft-read-retry" @click="retryPurchaseDraft">{{ t("draftReloadSaved") }}</button>
                <p class="text-sm">{{ t("supplierOrdersHelp") }}</p>
                <p v-if="draftConflict" role="alert">{{ t("supplierDraftConflict") }}</p>
                <p v-if="draftStorageError" role="alert" data-test="supplier-draft-storage-error">{{ t("supplierDraftStorageError") }}</p>
                <div v-if="pendingSupplierDraft && !busy" class="space-y-2" data-test="supplier-draft-pending">
                  <p role="status">{{ t("supplierDraftPending") }} <bdi>{{ pendingSupplierDraft.summary }}</bdi></p>
                  <button type="button" :class="[button, 'border border-slate-500']" :disabled="!loaded || supplierOrdersRefreshing" data-test="supplier-draft-retry" @click="retrySupplierDraft">{{ t("pendingRetry") }}</button>
                </div>
                <p v-if="savedSupplierDraft" role="status" data-test="supplier-draft-saved">{{ t("supplierDraftSaved") }}</p>
                <p v-if="receiptStorageError" role="alert">{{ t("receiptStorageError") }}</p>
                <div v-if="pendingReceipt && !busy" class="space-y-2" data-test="supplier-receipt-pending">
                  <p role="status">{{ t("supplierReceiptPending") }} <bdi>{{ pendingReceipt.supplier }} · {{ pendingReceipt.summary }}</bdi></p>
                  <button type="button" :class="[button, 'border border-slate-500']" :disabled="supplierOrdersRefreshing" data-test="supplier-receipt-retry" @click="retrySupplierReceipt">{{ t("pendingRetry") }}</button>
                </div>
                <p v-if="savedSupplierReceipt" role="status" data-test="supplier-receipt-saved">
                  {{ t("supplierReceiptSaved") }} <bdi>{{ savedSupplierReceipt.reference }} · {{ savedSupplierReceipt.stockEntry }}</bdi>
                </p>
                <div v-if="supplierOrderRefreshError" data-test="supplier-order-refresh-error">
                  <p role="alert">{{ t("supplierOrderRefreshError") }}</p>
                  <button type="button" :class="[button, 'border border-slate-500']" :disabled="busy || supplierOrdersRefreshing" data-test="supplier-order-refresh" @click="refreshSupplierOrders">{{ t("retry") }}</button>
                </div>
                <div v-if="supplierOrders.length" class="flex flex-wrap items-end gap-3">
                  <label class="grow"><span>{{ t("supplierOrderSearch") }}</span>
                    <input v-model="supplierOrderSearch" maxlength="140" type="search" autocomplete="off" :class="input" data-test="supplier-order-search" @keydown.enter.prevent />
                  </label>
                  <label><span>{{ t("supplierOrderStatusFilter") }}</span>
                    <select v-model="supplierOrderStatus" :class="input" data-test="supplier-order-status">
                      <option value="">{{ t("supplierOrderAllStatuses") }}</option>
                      <option v-for="(label, status) in supplierStatusLabels" :key="status" :value="status">{{ t(label) }}</option>
                    </select>
                  </label>
                  <button v-if="supplierOrderFiltersActive" type="button" :class="[button, 'border border-slate-500']" data-test="supplier-order-clear-filters" @click="clearSupplierOrderFilters">{{ t("supplierOrderClearFilters") }}</button>
                </div>
                <p v-if="supplierOrderFiltersActive" class="text-sm" role="status" data-test="supplier-order-filter-count">
                  {{ t("supplierOrderFilterCount", { shown: matchingSupplierOrders.length, total: supplierOrders.length }) }}
                </p>
                <div v-if="supplierOrderPages > 1" class="flex flex-wrap items-center gap-2" data-test="supplier-order-pagination">
                  <button type="button" :class="[button, 'border border-slate-500']" :disabled="supplierOrderPage === 1"
                    data-test="supplier-order-prev" @click="goToSupplierOrderPage(supplierOrderPage - 1)">{{ t("reportPrevious") }}</button>
                  <p role="status" class="text-sm">{{ t("ordersPage", { page: supplierOrderPage, pages: supplierOrderPages }) }}</p>
                  <button type="button" :class="[button, 'border border-slate-500']" :disabled="supplierOrderPage === supplierOrderPages"
                    data-test="supplier-order-next" @click="goToSupplierOrderPage(supplierOrderPage + 1)">{{ t("reportNext") }}</button>
                </div>
          <p v-if="returnStorageIssue" role="alert">{{ t("supplierReturnStorageIssue") }}</p>
          <div v-if="pendingSupplierBill && !busy" :class="[card, 'space-y-2']" data-test="supplier-bill-pending">
            <p role="status">{{ t(supplierBillOutcome === "absent" ? "supplierBillReadAbsent" : supplierBillOutcome === "conflict" ? "supplierBillReadConflict" : supplierBillOutcome === "unavailable" ? "supplierBillReadUnavailable" : "supplierBillReadPending") }} <bdi>{{ pendingSupplierBill.request.order_id }}</bdi></p>
            <button type="button" :class="button" @click="checkSupplierBill" data-test="supplier-bill-check">{{ t("supplierBillReadCheck") }}</button>
            <button v-if="supplierBillOutcome === 'absent'" type="button" :class="button" @click="retryExactSupplierBill" data-test="supplier-bill-retry">{{ t("supplierBillReadRetry") }}</button>
          </div>
          <p v-if="confirmedSupplierBill" role="status" data-test="supplier-bill-confirmed">
            {{ t(confirmedSupplierBill.purchase_invoice ? "supplierBillNativeConfirmed" : "supplierBillReferenceConfirmed") }}
            <bdi>{{ confirmedSupplierBill.purchase_invoice || confirmedSupplierBill.invoice_reference }}</bdi>
          </p>
          <div v-if="pendingSupplierPayment && !busy" :class="[card, 'space-y-2']" data-test="supplier-payment-pending">
            <p role="status">{{ t(supplierPaymentOutcome === "absent" ? "supplierPaymentReadAbsent" : supplierPaymentOutcome === "conflict" ? "supplierPaymentReadConflict" : supplierPaymentOutcome === "unavailable" ? "supplierPaymentReadUnavailable" : "supplierPaymentReadPending") }} <bdi>{{ pendingSupplierPayment.invoiceId }}</bdi></p>
            <button type="button" :class="button" @click="checkSupplierPayment" data-test="supplier-payment-check">{{ t("supplierPaymentReadCheck") }}</button>
            <button v-if="supplierPaymentOutcome === 'absent'" type="button" :class="button" @click="retryExactSupplierPayment" data-test="supplier-payment-retry">{{ t("supplierPaymentReadRetry") }}</button>
          </div>
          <p v-if="confirmedSupplierPayment" role="status" data-test="supplier-payment-confirmed">{{ t("supplierPaymentConfirmed") }} <bdi>{{ confirmedSupplierPayment }}</bdi></p>
          <div v-for="hold in returnHolds" :key="hold.orderId" class="my-2" data-test="supplier-return-hold">
            <p role="status">{{ t("supplierReturnUnconfirmed") }} <bdi>{{ hold.orderId }}</bdi></p>
            <p v-if="returnReadState[hold.orderId]" role="status" data-test="supplier-return-read-result">
              {{ t(returnReadState[hold.orderId] === "unavailable" ? "supplierReturnReadUnavailable" : "supplierReturnReadUnverified") }}
            </p>
            <button type="button" :class="button" :disabled="busy || !!returnChecking" data-test="supplier-return-check"
              @click="checkSupplierReturn(hold)">{{ t("supplierReturnStatusCheck") }}</button>
          </div>
          <p v-if="checkedReturn" role="status" data-test="supplier-return-recovered">
            {{ t("supplierReturnStockEntry") }} <bdi>{{ checkedReturn.return_stock_entry }}</bdi>
            <template v-if="checkedReturn.purchase_credit"> · {{ t("supplierCreditPosted") }} <bdi>{{ checkedReturn.purchase_credit }}</bdi></template>
            <template v-else-if="checkedReturn.invoice_reference"> · {{ t("supplierReturnCreditUnverified") }}</template>
          </p>
                <ul v-if="visibleSupplierOrders.length" class="space-y-1 text-sm">
                  <li v-for="o in visibleSupplierOrders" :class="{highlighted:record===o.order_id}" :key="o.order_id" class="flex flex-wrap items-center gap-2" data-test="supplier-order">
                    <bdi v-if="o.currency">{{ o.currency }} × {{ o.exchange_rate }} · {{ o.base_total }} {{ o.base_currency }}</bdi>
                    <span><span class="font-medium">{{ o.supplier }}</span> · {{ supplierLines(o).map((l) => supplierSku(l) + " × " + (o.status === "partial" ? (l.received_quantity ?? 0) + "/" : "") + l.quantity).join(", ") }} · {{ supplierStatusLabel(o.status) }}</span>
                    <div v-if="o.agreed_currency" class="basis-full" data-test="supplier-saved-agreement">
                      <span>{{ t("supplierSavedAgreement") }}</span>
                      <ul class="flex flex-wrap gap-3">
                        <li v-for="line in supplierLines(o).filter(line => line.agreed_unit_rate)" :key="line.product_id">
                          <bdi>{{ supplierSku(line) }}</bdi> · <bdi dir="ltr">{{ line.agreed_unit_rate }} {{ o.agreed_currency }}</bdi>
                          <button v-if="canProposePrice(o, line)" type="button" :class="button" data-test="supplier-proposal-open"
                            @click="proposalTarget = { orderId: o.order_id, productId: line.product_id, sku: supplierSku(line) }">{{ t("supplierProposalOpen") }}</button>
                        </li>
                      </ul>
                    </div>
                    <p v-else-if="o.agreement_unavailable" class="basis-full" data-test="supplier-saved-agreement-unavailable">
                      {{ t("supplierSavedAgreementUnavailable") }}
                    </p>
                    <SupplierPriceProposal v-if="proposalTarget?.orderId === o.order_id" :key="proposalTarget.orderId + ':' + proposalTarget.productId"
                      :company-id="companyId" :user-login="userLogin" :order-id="proposalTarget.orderId" :product-id="proposalTarget.productId"
                      :sku="proposalTarget.sku" :input="input" :button="button" @close="proposalTarget = null" />
                    <template v-if="o.status === 'draft' || o.status === 'partial'">
                      <label v-for="l in showsPartialReceipt(o) ? o.lines : []" :key="l.product_id" class="flex items-center gap-1" data-test="part-line">{{ supplierSku(l) }}
                        <input v-model="partQty[partKey(o.order_id, l.product_id)]" @input="delete partInputError[o.order_id]" :aria-invalid="partInputError[o.order_id]?.productId === l.product_id" inputmode="numeric" dir="ltr" autocomplete="off" :class="[input, 'w-16']" :placeholder="String(remainingFor(l))" :aria-label="t('supplierOrderPartQty', { sku: supplierSku(l) })" data-test="part-qty" /></label>
                      <fieldset v-for="l in o.lines.filter(p => remainingFor(p) && (p.has_serial_no || p.has_batch_no))" :key="'scan'+l.product_id">
                        <legend>{{ supplierSku(l) }}</legend>
                        <SerialInput v-if="l.has_serial_no" v-model="unitScans[partKey(o.order_id,l.product_id)]"
                          :quantity="Number(partQty[partKey(o.order_id,l.product_id)] || remainingFor(l))" />
                        <label v-if="l.has_batch_no">{{ t("trackingBatchNumber") }}<input v-model="lots[partKey(o.order_id,l.product_id)]" :class="input"></label>
                      </fieldset>
                      <select v-model="receiveShelf[o.order_id]" :class="[input, 'w-auto']" :aria-label="t('colShelf')" data-test="order-shelf"><option value="">–</option><option v-for="s in activeShelves" :key="s.location_id" :value="s.location_id">{{ s.location_code }}</option></select>
                      <button type="button" :class="[button, 'bg-blue-700 text-white']" :disabled="busy || supplierOrdersRefreshing || supplierOrderRefreshError || !!pendingReceipt || hasReceiptDraft(o) || returnHeld(o.order_id) || !hasShelf(receiveShelf[o.order_id])" data-test="order-receive" @click="receiveOrder(o)">{{ t("supplierOrderReceive") }}</button>
                      <button v-if="showsPartialReceipt(o)" type="button" :class="[button, 'border border-slate-500']" :disabled="busy || !!pendingReceipt || supplierOrdersRefreshing || supplierOrderRefreshError || returnHeld(o.order_id) || !hasShelf(receiveShelf[o.order_id])" data-test="order-receive-part" @click="receivePart(o)">{{ t("supplierOrderReceivePart") }}</button>
                      <p v-if="partInputError[o.order_id]" class="basis-full text-red-800 dark:text-red-300" role="alert" data-test="part-input-error">{{ partErrorLabel(o, partInputError[o.order_id]) }}</p>
                      <p v-else-if="hasReceiptDraft(o)" class="basis-full text-slate-600 dark:text-slate-300">{{ t("supplierPartDraftHelp") }}</p>
                      <button v-if="o.status === 'draft'" type="button" :class="[button, 'border border-slate-500']" :disabled="busy || supplierOrdersRefreshing || supplierOrderRefreshError" data-test="order-cancel" @click="reverseOrder(o)">{{ t("supplierOrderCancel") }}</button>
                      <button v-else type="button" :class="[button, 'border border-slate-500']" :disabled="busy || supplierOrdersRefreshing || supplierOrderRefreshError || pendingOrder(o.order_id) || returnStorageIssue || returnHeld(o.order_id) || pendingSupplierPayment?.request.order_id === o.order_id" data-test="order-return" @click="reviewReturn(o)">{{ t("supplierOrderReturn") }}</button>
                    </template>
                    <span v-else-if="o.purchase_credit" data-test="supplier-credit-posted">
                      {{ t("supplierCreditPosted") }} <bdi class="code">{{ o.purchase_credit }}</bdi>
                    </span>
                    <span v-else-if="o.invoice_voided" data-test="order-invoice-voided">{{ t("supplierOrderInvoiceVoided", { amount: o.invoice_amount ?? "", reference: o.invoice_reference ?? "" }) }}</span>
                    <template v-else-if="o.status === 'cancelled' || o.status === 'returned'" />
                    <template v-else-if="o.invoice_amount">
                      <span data-test="order-invoice">{{ t("supplierOrderInvoiced", { amount: o.invoice_amount ?? "", reference: o.invoice_reference ?? "" }) }}</span>
                      <span v-if="o.purchase_invoice" class="code">{{ o.purchase_invoice }}</span>
                      <button v-if="o.purchase_invoice" type="button" :class="button" data-test="supplier-invoice-lot-open"
                        :aria-expanded="invoiceEvidence?.order === o.order_id && invoiceEvidence.invoice === o.purchase_invoice"
                        @click="toggleInvoiceEvidence(o)">{{ t("supplierInvoiceLotsOpen") }}</button>
                      <div v-if="invoiceEvidence?.order === o.order_id && invoiceEvidence.invoice === o.purchase_invoice"
                        class="basis-full" data-test="supplier-invoice-lot-evidence">
                        <p v-if="invoiceEvidence.state === 'loading'" role="status">{{ t("loading") }}</p>
                        <p v-else-if="invoiceEvidence.state === 'error'" role="alert">{{ t("supplierInvoiceLotsError") }}</p>
                        <p v-else-if="invoiceEvidence.state === 'unverified'" data-test="supplier-invoice-lots-unverified">{{ t("supplierInvoiceLotsUnverified") }}</p>
                        <template v-else-if="invoiceEvidence.value">
                          <p>{{ t("supplierInvoiceLotsScope") }}</p>
                          <ul>
                            <li v-for="(line, i) in invoiceEvidence.value.lines" :key="line.receipt_line_id + ':' + i" data-test="supplier-invoice-lot-row">
                              <bdi>{{ line.stock_entry }}</bdi> · <bdi data-test="supplier-invoice-lot-sku">{{ typeof line.sku === "string" && line.sku.trim() ? line.sku : line.item_code }}</bdi> ·
                              <bdi dir="ltr">{{ line.quantity }} × {{ line.unit_rate }} {{ invoiceEvidence.value.currency }}</bdi>
                              <span v-if="line.posted_on && /^\d{4}-\d{2}-\d{2}$/.test(line.posted_on)"> · {{ t("supplierInvoiceLotPostingDate") }}
                                <bdi dir="ltr" data-test="supplier-invoice-lot-date">{{ line.posted_on }}</bdi>
                              </span>
                              <span v-if="line.shelf_code"> · {{ t("supplierInvoiceLotOriginalShelf") }}
                                <bdi data-test="supplier-invoice-lot-shelf">{{ line.shelf_code }}</bdi>
                              </span>
                            </li>
                          </ul>
                        </template>
                      </div>
                      <span v-if="o.outstanding_amount != null" data-test="supplier-outstanding">{{ t("supplierPaymentOutstanding", { amount: o.outstanding_amount }) }}</span>
                      <ul v-if="o.payments?.length" class="basis-full">
                        <li v-for="payment in o.payments" :key="payment.payment_entry" data-test="supplier-payment">
                          {{ t("supplierPaymentEntry") }} <span class="code">{{ payment.payment_entry }}</span> · {{ payment.amount }} · {{ payment.reference || displayDate(payment.posting_date) }}
                        </li>
                      </ul>
                      <template v-if="o.purchase_invoice && Number(o.outstanding_amount) > 0">
                        <label class="block">{{ t("supplierPaymentAmount") }}<input v-model="paymentAmount[o.order_id]" inputmode="decimal" dir="ltr" :class="input" data-test="supplier-payment-amount"></label>
                        <label class="block">{{ t("supplierPaymentRef") }}<input v-model="paymentRef[o.order_id]" maxlength="64" :class="input" data-test="supplier-payment-reference"></label>
                        <button type="button" :class="[button, 'border border-slate-500']" :disabled="!!pendingSupplierPayment || busy || !paymentAmount[o.order_id]?.trim() || !paymentRef[o.order_id]?.trim()" data-test="supplier-payment-submit" @click="recordPayment(o)">{{ t("supplierPaymentRecord") }}</button>
                      </template>
                      <button type="button" :class="[button, 'border border-slate-500']" :disabled="busy || supplierOrdersRefreshing || supplierOrderRefreshError || pendingOrder(o.order_id) || returnStorageIssue || returnHeld(o.order_id) || pendingSupplierPayment?.request.order_id === o.order_id" data-test="order-return" @click="reviewReturn(o)">{{ t("supplierOrderReturn") }}</button>
                    </template>
                    <template v-else>
                      <input v-model="invoiceAmount[o.order_id]" inputmode="decimal" dir="ltr" autocomplete="off" :class="[input, 'w-28']" :placeholder="t('supplierInvoiceAmount')" :aria-label="t('supplierInvoiceAmount')" data-test="invoice-amount" />
                      <input v-model="invoiceRef[o.order_id]" autocomplete="off" :class="[input, 'w-32']" :placeholder="t('supplierInvoiceRef')" :aria-label="t('supplierInvoiceRef')" data-test="invoice-ref" />
                      <button type="button" :class="[button, 'bg-blue-700 text-white']" :disabled="!!pendingSupplierBill || busy" data-test="invoice-save" @click="saveInvoice(o)">{{ t("supplierInvoiceSave") }}</button>
                      <button type="button" :class="[button, 'border border-slate-500']" :disabled="busy || supplierOrdersRefreshing || supplierOrderRefreshError || pendingOrder(o.order_id) || returnStorageIssue || returnHeld(o.order_id) || pendingSupplierPayment?.request.order_id === o.order_id" data-test="order-return" @click="reviewReturn(o)">{{ t("supplierOrderReturn") }}</button>
                    </template>
                    <div v-if="o.partial_bill_review_available" class="basis-full">
                      <button type="button" :class="button" data-test="partial-bill-review-open"
                        :aria-expanded="partialBillReview?.orderId === o.order_id" @click="togglePartialBillReview(o)">
                        {{ t("partialBillFixtureReview") }}
                      </button>
                      <div v-if="partialBillReview?.orderId === o.order_id" data-test="partial-bill-review">
                        <p v-if="partialBillReview.loading" role="status">{{ t("loading") }}</p>
                        <div v-else-if="!partialBillReview.data">
                          <p role="alert">{{ t("partialBillFixtureUnavailable") }}</p>
                          <button type="button" :class="button" data-test="partial-bill-review-refresh" @click="refreshPartialBillAvailability(o)">
                            {{ t("partialBillNativeRefresh") }}
                          </button>
                        </div>
                        <template v-else>
                          <p>{{ t("partialBillFixtureReadOnly") }}</p>
                          <ul>
                            <li v-for="bill in partialBillReview.data.invoices" :key="bill.purchase_invoice" data-test="partial-bill-reviewed-invoice">
                              <bdi>{{ bill.purchase_invoice }}</bdi> · <bdi>{{ bill.reference }}</bdi> ·
                              <bdi>{{ bill.amount }} {{ partialBillReview.data.currency }}</bdi> ·
                              {{ t("supplierPaymentOutstanding", { amount: bill.outstanding_amount + " " + partialBillReview.data.currency }) }}
                            </li>
                          </ul>
                          <ul>
                            <li v-for="line in partialBillReview.data.receipt_lines" :key="line.receipt_line_id" data-test="partial-bill-reviewed-lot">
                              <bdi>{{ line.stock_entry }}</bdi> · <bdi>{{ o.lines.find(row => row.product_id === line.product_id)?.sku || line.product_id }}</bdi> ·
                              {{ t("partialBillFixtureLot", { received: line.received_quantity, billed: line.billed_quantity, unbilled: line.unbilled_quantity }) }}
                              <label v-if="partialBillReview.data.native_preview_available === true && line.unbilled_quantity > 0" class="block break-words">
                                {{ t("partialBillNativeUnits", { sku: o.lines.find(row => row.product_id === line.product_id)?.sku || line.product_id,
                                                               receipt: line.stock_entry, quantity: line.unbilled_quantity }) }}
                                <input :value="partialNativeQuantities.get(line.receipt_line_id) ?? ''" @input="setPartialNativeQuantity(line.receipt_line_id, $event)"
                                  dir="ltr" inputmode="numeric" autocomplete="off" maxlength="10" :class="[input, 'w-24']" data-test="partial-bill-native-qty" />
                              </label>
                            </li>
                          </ul>
                          <div v-if="partialBillReview.data.native_preview_available === true" class="mt-2 space-y-2" data-test="partial-bill-native-controls">
                            <label class="block">{{ t("supplierInvoiceRef") }}
                              <input v-model="partialNativeReference" @input="invalidatePartialNativePreview" maxlength="64"
                                autocomplete="off" :class="input" data-test="partial-bill-native-reference" />
                            </label>
                            <button type="button" :class="button" @click="previewPartialNativeBill(o)"
                              :disabled="partialNativePreview?.state === 'pending'" data-test="partial-bill-native-preview">{{ t("supplierBillPreviewSelected") }}</button>
                            <p v-if="partialNativePreview?.state === 'invalid'" role="alert">{{ t("partialBillNativeInvalid") }}</p>
                            <p v-else-if="partialNativePreview?.state === 'pending'" role="status">{{ t("loading") }}</p>
                            <div v-else-if="partialNativePreview?.state === 'error'">
                              <p role="alert">{{ t("supplierBillPreviewFailed") }}</p>
                              <button type="button" :class="button" data-test="partial-bill-review-refresh" @click="refreshPartialBillAvailability(o)">
                                {{ t("partialBillNativeRefresh") }}
                              </button>
                            </div>
                            <div v-else-if="partialNativePreview?.data" role="status" data-test="partial-bill-native-result">
                              <ul class="space-y-1 break-words">
                                <li v-for="line in partialNativePreview.data.lines" :key="line.receipt_line_id" data-test="partial-bill-native-result-line">
                                  <bdi>{{ line.stock_entry }}</bdi> · <bdi>{{ partialNativeProductLabel(o, line.receipt_line_id) }}</bdi> ·
                                  {{ t("supplierBillPreviewLineQty") }} <bdi>{{ line.quantity }}</bdi> ·
                                  {{ t("supplierBillPreviewLineRate") }} <bdi>{{ line.unit_rate }} {{ partialNativePreview.data.currency }}</bdi> ·
                                  {{ t("supplierBillPreviewLineAmount") }} <bdi>{{ line.subtotal }} {{ partialNativePreview.data.currency }}</bdi>
                                </li>
                              </ul>
                              <p>{{ t("supplierBillPreviewSubtotal") }}: <bdi>{{ partialNativePreview.data.receipt_subtotal }} {{ partialNativePreview.data.currency }}</bdi></p>
                              <p>{{ t("partialBillNativeEstimated") }}: <bdi>{{ partialNativePreview.data.native_grand_total }} {{ partialNativePreview.data.currency }}</bdi></p>
                            </div>
                          </div>
                        </template>
                      </div>
                    </div>
                    <div v-if="returnReview && returnReview.order.order_id === o.order_id" class="basis-full space-y-2 rounded border border-amber-500 p-3" data-test="supplier-return-review">
                      <p class="font-semibold">{{ t("supplierReturnReviewTitle") }} <bdi>{{ returnReview.order.supplier }}</bdi></p>
                      <p>{{ t("supplierReturnReviewStock") }}</p>
                      <p v-if="returnReview.failure" role="alert" data-test="supplier-return-review-error">{{ t("errors." + returnReview.failure.code) }}</p>
                      <p v-if="!returnReview.failure && !returnReview.rows" role="status">{{ t("loading") }}</p>
                      <ul v-if="returnReview.rows" class="list-inside list-disc">
                        <li v-for="line in returnReview.rows" :key="line.key" data-test="supplier-return-shelf-line">
                          <bdi>{{ line.shelf }}</bdi> · <bdi>{{ line.sku }} × {{ line.quantity }}</bdi>
                        </li>
                      </ul>
                      <p v-if="!returnReview.failure && returnReview.order.invoice_amount" data-test="supplier-return-invoice-effect">
                        {{ t(returnReview.order.purchase_invoice ? "supplierReturnReviewCredit" : "supplierReturnReviewReferenceOnly") }}
                        <bdi>{{ returnReview.order.invoice_reference }}</bdi>
                      </p>
                      <div class="flex flex-wrap gap-2">
                        <button type="button" :class="[button, 'border border-red-700 text-red-800 dark:text-red-300']" :disabled="busy || !!returnReview.failure || supplierOrdersRefreshing || supplierOrderRefreshError || pendingOrder(o.order_id) || returnStorageIssue || returnHeld(o.order_id) || !returnReview.rows?.length" data-test="supplier-return-confirm" @click="confirmReturn">{{ t("supplierReturnConfirm") }}</button>
                        <button type="button" :class="[button, 'border border-slate-500']" data-test="supplier-return-dismiss" @click="returnReview = null">{{ t("supplierReturnKeepOrder") }}</button>
                      </div>
                    </div>
                    <span v-if="o.status === 'returned' && o.return_stock_entry" data-test="supplier-return-stock-entry">
                      {{ t("supplierReturnStockEntry") }} <bdi class="code">{{ o.return_stock_entry }}</bdi>
                    </span>
                    <button v-if="o.stock_entry" type="button" :class="[button, 'border border-slate-500']"
                      :aria-expanded="supplierHistory?.orderId === o.order_id" data-test="supplier-receipt-history" @click="toggleSupplierHistory(o.order_id)">{{ t("supplierReceiptHistory") }}</button>
                    <div v-if="supplierHistory?.orderId === o.order_id" class="basis-full rounded border border-slate-300 p-2" data-test="supplier-receipt-list">
                      <p v-if="supplierHistory.error" role="alert">{{ t("errors." + supplierHistory.error.code) }}</p>
                      <p v-else-if="!supplierHistory.rows" role="status">{{ t("loading") }}</p>
                      <p v-else-if="!supplierHistory.rows.length" role="status">{{ t("supplierReceiptHistoryEmpty") }}</p>
                      <ol v-else class="space-y-1">
                        <li v-for="receipt in supplierHistory.rows" :key="receipt.stock_entry" data-test="supplier-receipt-row">
                          <bdi>{{ receipt.stock_entry }}</bdi><template v-if="receipt.reference"> · <bdi>{{ receipt.reference }}</bdi></template>
                          <template v-if="receipt.location_code"> · {{ receipt.warehouse_name }} / <bdi>{{ receipt.location_code }}</bdi></template>
                          <template v-for="line in receipt.lines" :key="line.product_id">
                            <LabelButton v-for="serial in line.serial_numbers" :key="serial" :title="line.sku || skuOf(line.product_id)" :value="serial" show-value />
                          </template>
                          · {{ receipt.lines.map((line) => (line.sku || skuOf(line.product_id) || "–") + " × " + line.quantity).join(", ") }}
                          <span v-if="receipt.posted_cost" class="block" data-test="supplier-receipt-posted-cost">
                            {{ t("supplierReceiptPostedCost") }}: <bdi dir="ltr">{{ receipt.posted_cost.amount }} {{ receipt.posted_cost.currency }}</bdi>
                          </span>
                          <span v-else-if="receipt.posted_cost_unavailable" class="block">{{ t("supplierReceiptCostUnavailable") }}</span>
                          <template v-if="receipt.bill_preview_lines?.length && ['partial', 'received'].includes(o.status) && !o.invoice_reference">
                            <button type="button" :class="button" :disabled="supplierPreview?.status === 'pending'"
                              data-test="supplier-bill-preview" @click="showSupplierBillPreview(o.order_id, receipt)">{{ t("supplierBillPreviewOpen") }}</button>
                            <button type="button" :class="button" :aria-expanded="supplierPreviewChoice?.entry === receipt.stock_entry"
                              data-test="supplier-bill-preview-select" @click="togglePreviewChoice(receipt)">{{ t("supplierBillPreviewSelect") }}</button>
                            <div v-if="supplierPreviewChoice?.entry === receipt.stock_entry" class="space-y-2" data-test="supplier-bill-preview-choices">
                              <label v-for="lot in receipt.bill_preview_lines" :key="lot.receipt_line_id" class="block">
                                {{ t("supplierBillPreviewQty", { sku: lot.sku || lot.receipt_line_id, quantity: lot.quantity }) }}
                                <input :value="supplierPreviewChoice.quantities[lot.receipt_line_id] ?? ''" :class="[input, 'w-24']" dir="ltr"
                                  :disabled="supplierPreview?.status === 'pending'" inputmode="numeric" maxlength="12" autocomplete="off"
                                  data-test="supplier-bill-preview-quantity" @keydown.enter.prevent
                                  @input="editPreviewQuantity(receipt, lot.receipt_line_id, ($event.target as HTMLInputElement).value)" />
                              </label>
                              <p v-if="supplierPreviewChoice.invalid" role="alert" data-test="supplier-bill-preview-quantity-error">{{ t("supplierBillPreviewInvalidQty") }}</p>
                              <button type="button" :class="button" :disabled="supplierPreview?.status === 'pending'" data-test="supplier-bill-preview-selected"
                                @click="previewSelectedQuantities(o.order_id, receipt)">{{ t("supplierBillPreviewSelected") }}</button>
                            </div>
                            <template v-if="supplierPreview?.entry === receipt.stock_entry">
                              <p v-if="supplierPreview.status === 'pending'" role="status">{{ t("loading") }}</p>
                              <p v-else-if="supplierPreview.status === 'error'" role="alert">{{ t("supplierBillPreviewFailed") }}</p>
                              <div v-else-if="supplierPreview.value" data-test="supplier-bill-preview-result">
                                <p>{{ t("supplierBillPreviewSubtotal") }}: <bdi dir="ltr" data-test="supplier-bill-preview-total">{{ supplierPreview.value.receipt_subtotal }} {{ supplierPreview.value.currency }}</bdi></p>
                                <ul class="list-inside list-disc">
                                  <li v-for="line in supplierPreview.value.lines" :key="line.receipt_line_id" data-test="supplier-bill-preview-result-line">
                                    <bdi>{{ receipt.bill_preview_lines?.find(lot => lot.receipt_line_id === line.receipt_line_id)?.sku || line.receipt_line_id }}</bdi>
                                    <span> · {{ t("supplierBillPreviewLineQty") }} <bdi dir="ltr">{{ line.quantity }}</bdi></span>
                                    <span> · {{ t("supplierBillPreviewLineRate") }} <bdi dir="ltr">{{ line.unit_rate }} {{ supplierPreview.value.currency }}</bdi></span>
                                    <span> · {{ t("supplierBillPreviewLineAmount") }} <bdi dir="ltr">{{ line.subtotal }} {{ supplierPreview.value.currency }}</bdi></span>
                                  </li>
                                </ul>
                                <p>{{ t("supplierBillPreviewOnly") }}</p>
                              </div>
                            </template>
                          </template>
                        </li>
                      </ol>
                    </div>
                  </li>
                </ul>
                <p v-else-if="supplierOrderFiltersActive" class="text-sm" data-test="supplier-orders-no-match">{{ t("supplierOrderNoMatches") }}</p>
                <p v-else class="text-sm" data-test="supplier-orders-empty">{{ t("supplierOrdersEmpty") }}</p>
                <fieldset class="space-y-3" :disabled="supplierDraftLocked">
                  <label class="block"><span class="font-medium">{{ t("supplier") }}</span>
                    <select v-model="orderSupplier" :class="input" :disabled="!!agreedDraftCurrency && (!!orderUnitRate || pendingLines.length > 0)" data-test="order-supplier"><option value="">–</option><option v-for="s in suppliers" :key="s.supplier_id" :value="s.supplier_id">{{ s.name }}</option></select>
                  </label>
                  <label v-if="purchaseCurrencies.length && !agreedDraftCurrency">{{ t("exportBuy") }}
                    <select class="field" v-model="purchaseCurrency" :disabled="!!pendingLines.length"><option value="">–</option><option v-for="c in purchaseCurrencies" :key="c">{{ c }}</option></select>
                  </label>
                  <label v-if="purchaseCurrency">{{ t("exportCost") }} ({{ purchaseCurrency }})<input class="field" data-test="order-unit-cost" v-model="unitCost" inputmode="decimal" dir="ltr" autocomplete="off"></label>
                  <label v-if="!purchaseCurrency && (priceIntakeCurrency || agreedDraftCurrency)" class="block">
                    <input type="checkbox" :checked="!!agreedDraftCurrency" :disabled="pendingLines.length > 0 || !!orderUnitRate || !priceIntakeCurrency"
                      data-test="supplier-agreement-mode" @change="agreedDraftCurrency = ($event.target as HTMLInputElement).checked ? priceIntakeCurrency : ''" />
                    {{ t("supplierAgreementMode", { currency: agreedDraftCurrency || priceIntakeCurrency }) }}
                  </label>
                  <ul v-if="pendingLines.length" class="text-sm" data-test="order-lines">
                    <li v-for="(l, i) in pendingLines" :key="l.product_id" data-test="order-line">
                      {{ l.sku }} × {{ l.quantity }} {{ l.unit_cost }} {{ purchaseCurrency }}
                      <template v-if="l.agreed_unit_rate">
                        · <bdi dir="ltr">{{ l.agreed_unit_rate }} {{ agreedDraftCurrency }}</bdi>
                        <button type="button" :class="button" :aria-label="t('supplierAgreementRemove', { sku: l.sku })"
                          data-test="supplier-agreement-remove" @click="pendingLines.splice(i, 1)">{{ t("supplierAgreementRemove", { sku: l.sku }) }}</button>
                      </template>
                    </li>
                  </ul>
                  <ActiveSkuPicker v-model="orderProduct" :company-id="companyId" :products="products"
                    :input-class="input" :button-class="button" search-test="supplier-draft" select-test="order-product" />
                  <label class="block"><span class="font-medium">{{ t("supplierOrderQty") }}</span>
                    <input v-model="orderQty" inputmode="numeric" dir="ltr" autocomplete="off" :class="input" :aria-invalid="orderInvalid" data-test="order-qty" />
                  </label>
                  <label v-if="agreedDraftCurrency" class="block"><span class="font-medium">{{ t("supplierAgreementUnitRate", { currency: agreedDraftCurrency }) }}</span>
                    <input v-model="orderUnitRate" dir="ltr" inputmode="decimal" maxlength="14" autocomplete="off" :disabled="!orderSupplier || !orderProduct" :class="input"
                      :aria-invalid="(orderInvalid || !!orderUnitRate) && normalizedAgreedRate === null" data-test="supplier-agreement-rate" />
                    <span v-if="(orderInvalid || !!orderUnitRate) && normalizedAgreedRate === null" class="block text-sm text-red-800 dark:text-red-300">{{ t("supplierAgreementInvalidRate") }}</span>
                  </label>
                  <div v-if="pricedDraftUnavailable" data-test="supplier-agreement-unavailable">
                    <p role="alert">{{ t("supplierAgreementUnavailable") }}</p>
                    <button type="button" :class="button" data-test="supplier-agreement-discard" @click="pendingLines = []; orderUnitRate = ''; agreedDraftCurrency = ''">
                      {{ t("supplierAgreementDiscard") }}
                    </button>
                  </div>
                  <p v-else-if="orderInvalid" role="alert" class="text-red-800 dark:text-red-300" data-test="order-invalid">✕ {{ t(agreedDraftCurrency ? "supplierAgreementInvalid" : "countInvalid") }}</p>
                  <div class="flex flex-wrap gap-2">
                    <button type="button" :class="[button, 'border border-slate-500']" :disabled="busy || pricedDraftUnavailable" data-test="order-add-line" @click="addLine">{{ t("supplierOrderAddLine") }}</button>
                    <button type="submit" :class="[button, 'bg-blue-700 text-white']" :disabled="busy || pricedDraftUnavailable" data-test="order-add">{{ t("supplierOrderAdd") }}</button>
                  </div>
                </fieldset>
              </form>
            </template>
            <template #count>
              <form novalidate :class="[card, 'space-y-3']" data-test="count-form" @submit.prevent="saveCount">
                <h2 id="countTitle" tabindex="-1" class="text-lg font-semibold">{{ t("countTitle") }}</h2>
                <p class="text-sm">{{ t("countHelp") }}</p>
                <ActiveSkuPicker v-model="countProduct" :company-id="companyId" :products="products"
                  :input-class="input" :button-class="button" search-test="count" select-test="count-product" />
                <label class="block"><span class="font-medium">{{ t("colShelf") }} ({{ warehouses.find((w) => w.warehouse_id === warehouseId)?.name }})</span>
                  <select v-model="countShelf" :class="input" data-test="count-shelf"><option value="">–</option><option v-for="s in activeShelves" :key="s.location_id" :value="s.location_id">{{ s.location_code }}</option></select>
                </label>
                <label class="block"><span class="font-medium">{{ t("countCounted") }}</span>
                  <input v-model="countQty" inputmode="numeric" dir="ltr" autocomplete="off" :class="input" :aria-invalid="countInvalid" data-test="count-qty" />
                </label>
                <p v-if="countInvalid" role="alert" class="text-red-800 dark:text-red-300" data-test="count-invalid">✕ {{ t("countInvalid") }}</p>
                <button type="submit" :class="[button, 'bg-blue-700 text-white']" :disabled="busy || !!pendingCount || historyLoading" data-test="count-save">{{ t("countSave") }}</button>
                <p v-if="countStorageError" role="alert">{{ t("countStorageError") }}</p>
                <div v-if="pendingCount && !busy" class="space-y-2" data-test="count-pending">
                  <p role="status">{{ t("countPending") }} <span class="code">{{ pendingCount.sku }} · {{ pendingCount.shelf }} · {{ pendingCount.request.counted_quantity }}</span></p>
                  <button type="button" :class="[button, 'border border-slate-500']" :disabled="historyLoading" data-test="count-retry" @click="retryCount">{{ t("pendingRetry") }}</button>
                </div>
                <p v-if="countError" role="alert">{{ t("errors." + countError.code) }}</p>
                <p v-if="countSaved" role="status" data-test="count-saved">{{ t("countSaved") }}</p>
                <div v-if="historyError" data-test="count-history-error">
                  <p role="alert">{{ t("countHistoryError") }}</p>
                  <button type="button" :class="[button, 'border border-slate-500']" :disabled="busy || historyLoading" data-test="count-history-refresh" @click="refreshCountHistory">{{ t("retry") }}</button>
                </div>
                <ul class="text-sm" data-test="count-list">
                  <li v-for="c in counts" :key="c.count_id" data-test="count-row">
                    <bdi>{{ c.sku ?? (skuOf(c.product_id) || "–") }}</bdi> ·
                    <template v-if="c.warehouse_name">{{ c.warehouse_name }} / </template>
                    <bdi>{{ c.location_code ?? shelves.find((s) => s.location_id === c.location_id)?.location_code ?? "–" }}</bdi>:
                    {{ c.system_quantity }} → {{ c.counted_quantity }} ({{ c.difference > 0 ? "+" : "" }}{{ c.difference }})
                  </li>
                </ul>
              </form>
            </template>
            <template #trace>
              <InventoryTrace :class="card" :company-id="companyId" :products="products" :input="input" :button="button" />
            </template>
          </CatalogPanel>
        </KeepAlive>
      </div>
    </template>
    <p v-else-if="loaded && loadError?.code === 'permission_denied'" data-test="catalog-denied">{{ t("noCatalogAccess") }}</p>
  </section>
</template>
